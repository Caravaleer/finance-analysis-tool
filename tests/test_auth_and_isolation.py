"""Tests for authentication, JWT cookies/headers, Demo Sandbox, and strict user isolation."""

from __future__ import annotations


def test_healthz_and_request_id(client):
    resp = client.get("/api/healthz")
    assert resp.status_code == 200
    assert resp.json()["status"] == "ok"
    assert resp.json()["database"] == "connected"
    assert resp.headers["X-Request-Id"].startswith("req_")


def test_legacy_insecure_endpoints_removed(client):
    from api.index import app

    paths = {getattr(route, "path", "") for route in app.routes}
    # The Flask app exposed an unauthenticated schema reset and a state-changing GET.
    assert "/init-db" not in paths
    assert not any(path.startswith("/delete") for path in paths)
    assert client.get("/api/init-db").status_code == 404
    # Updates are PATCH only; PUT used to be wired to the same partial-update handler.
    assert client.put("/api/v1/transactions/1", json={}).status_code == 405


def test_auth_lifecycle_cookie_and_bearer(client):
    # Unauthenticated /me fails with a structured error envelope
    unauth = client.get("/api/v1/auth/me")
    assert unauth.status_code == 401
    assert unauth.json()["error"]["code"] == "authentication_required"

    # Register
    reg = client.post(
        "/api/v1/auth/register",
        json={"username": "alice_fin", "password": "Password123!"},
    )
    assert reg.status_code == 201
    token = reg.json()["access_token"]
    assert reg.json()["user"]["username"] == "alice_fin"
    assert "axiom_session" in reg.cookies

    # Duplicate registration returns 409
    dup = client.post(
        "/api/v1/auth/register",
        json={"username": "alice_fin", "password": "Password123!"},
    )
    assert dup.status_code == 409
    assert dup.json()["error"]["code"] == "username_taken"

    # Cookie-based /me works
    me_cookie = client.get("/api/v1/auth/me")
    assert me_cookie.status_code == 200
    assert me_cookie.json()["username"] == "alice_fin"

    # Logout clears cookie
    out = client.post("/api/v1/auth/logout")
    assert out.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 401

    # Bearer token still authenticates cleanly
    me_bearer = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert me_bearer.status_code == 200
    assert me_bearer.json()["username"] == "alice_fin"

    # Invalid credentials return 401
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"username": "alice_fin", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401
    assert bad_login.json()["error"]["code"] == "invalid_credentials"


def test_demo_sandbox_provisions_private_seeded_workspace(client):
    resp = client.post("/api/v1/auth/demo")
    assert resp.status_code == 201
    data = resp.json()
    assert data["user"]["username"].startswith("demo_")
    assert data["user"]["is_demo"] is True
    assert data["access_token"]

    ledger = client.get("/api/v1/transactions").json()
    assert ledger["total_records"] >= 100

    analytics = client.get("/api/v1/analytics").json()
    assert len(analytics["monthly"]) >= 12
    assert len(analytics["by_category"]) >= 5


def test_each_demo_visitor_gets_an_isolated_sandbox(db_session_factory):
    from fastapi.testclient import TestClient

    from api.index import app

    with TestClient(app) as first, TestClient(app) as second:
        a = first.post("/api/v1/auth/demo").json()["user"]
        b = second.post("/api/v1/auth/demo").json()["user"]
        assert a["id"] != b["id"]

        # One visitor wiping their sandbox must not affect the other.
        victim = first.get("/api/v1/transactions", params={"per_page": 1}).json()["items"][0]
        assert first.delete(f"/api/v1/transactions/{victim['id']}").status_code == 200
        assert second.get(f"/api/v1/transactions/{victim['id']}").status_code == 404
        before = second.get("/api/v1/transactions").json()["total_records"]
        assert before == first.get("/api/v1/transactions").json()["total_records"] + 1


def test_demo_sandbox_cannot_be_logged_into_with_a_password(client):
    username = client.post("/api/v1/auth/demo").json()["user"]["username"]
    for guess in ["", "password", "demo", "!sandbox-no-password"]:
        resp = client.post("/api/v1/auth/login", json={"username": username, "password": guess or "x"})
        assert resp.status_code == 401


def test_expired_demo_sandboxes_are_purged(db_session_factory):
    from datetime import timedelta

    from fastapi.testclient import TestClient
    from sqlalchemy import func, select

    from api.auth import purge_expired_demo_sandboxes
    from api.index import app
    from api.models import DemoSandbox, Transaction, User, utcnow_naive

    with TestClient(app) as c:
        user_id = c.post("/api/v1/auth/demo").json()["user"]["id"]

    with db_session_factory() as db:
        assert purge_expired_demo_sandboxes(db) == 0
        assert purge_expired_demo_sandboxes(db, now=utcnow_naive() + timedelta(hours=25)) == 1
        assert db.get(User, user_id) is None
        assert db.execute(select(func.count()).select_from(DemoSandbox)).scalar_one() == 0
        remaining = db.execute(
            select(func.count()).select_from(Transaction).where(Transaction.user_id == user_id)
        ).scalar_one()
        assert remaining == 0


def test_demo_prefix_is_reserved_for_sandboxes(client):
    resp = client.post("/api/v1/auth/register", json={"username": "demo_admin", "password": "Password123!"})
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "username_reserved"


def test_password_longer_than_bcrypt_limit_is_rejected(client):
    resp = client.post("/api/v1/auth/register", json={"username": "longpass", "password": "é" * 40})
    assert resp.status_code == 422
    assert resp.json()["error"]["param"] == "password"


def test_cross_user_isolation(make_authed_client):
    alice, _ = make_authed_client("user_alice")
    bob, _ = make_authed_client("user_bob")

    created = alice.post(
        "/api/v1/transactions",
        json={"date": "2026-04-10", "category": "Private Payroll", "amount": "5000.00", "type": "income"},
    )
    assert created.status_code == 201
    tx_id = created.json()["id"]

    # Bob cannot see Alice's transaction in list, get, update, delete, export, or analytics
    bob_list = bob.get("/api/v1/transactions").json()
    assert bob_list["total_records"] == 0
    assert bob_list["items"] == []

    assert bob.get(f"/api/v1/transactions/{tx_id}").status_code == 404
    assert bob.patch(f"/api/v1/transactions/{tx_id}", json={"amount": "1.00"}).status_code == 404
    assert bob.delete(f"/api/v1/transactions/{tx_id}").status_code == 404

    bob_analytics = bob.get("/api/v1/analytics").json()
    assert bob_analytics["summary"]["total_income"] == "0.00"
    assert bob_analytics["summary"]["total_tx_count"] == 0

    # Alice still sees her unmodified transaction
    alice_tx = alice.get(f"/api/v1/transactions/{tx_id}")
    assert alice_tx.status_code == 200
    assert alice_tx.json()["amount"] == "5000.00"
