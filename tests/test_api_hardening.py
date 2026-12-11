"""Input validation, storage representation, key expiry, and startup safety checks."""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update

from api.config import ConfigurationError, Settings
from api.models import IdempotencyRecord, utcnow


def test_malformed_dates_are_rejected_not_ignored(make_authed_client):
    c, _ = make_authed_client("date_validation_user")

    bad = c.get("/api/v1/transactions", params={"start_date": "2026-13-45"})
    assert bad.status_code == 422
    assert bad.json()["error"]["param"] == "start_date"

    reversed_range = c.get("/api/v1/analytics", params={"start_date": "2026-03-01", "end_date": "2026-02-01"})
    assert reversed_range.status_code == 400
    assert reversed_range.json()["error"]["code"] == "invalid_date_range"

    bad_month = c.get("/api/v1/analytics", params={"compare_m1": "2026-1"})
    assert bad_month.status_code == 422


def test_search_treats_like_wildcards_literally(make_authed_client):
    c, _ = make_authed_client("like_escape_user")
    for category in ["100% Juice", "1000 Juice", "Snack_Bar", "SnackXBar"]:
        c.post(
            "/api/v1/transactions",
            json={"date": "2026-01-01", "category": category, "amount": "1.00", "type": "expense"},
        )

    pct = c.get("/api/v1/transactions", params={"search": "100%"}).json()
    assert [i["category"] for i in pct["items"]] == ["100% Juice"]

    underscore = c.get("/api/v1/transactions", params={"search": "snack_"}).json()
    assert [i["category"] for i in underscore["items"]] == ["Snack_Bar"]


def test_sqlite_stores_integer_minor_units(make_authed_client, db_session_factory):
    c, _ = make_authed_client("cents_storage_user")
    for amount in ["0.10", "0.20", "1999.99"]:
        c.post(
            "/api/v1/transactions",
            json={"date": "2026-01-01", "category": "Probe", "amount": amount, "type": "income"},
        )

    with db_session_factory() as db:
        dialect = db.get_bind().dialect.name
        raw = db.execute(text("SELECT amount FROM transactions ORDER BY amount")).scalars().all()
    if dialect == "sqlite":
        # Integers, so ORDER BY and SUM() are numeric and exact inside SQLite.
        assert raw == [10, 20, 199999]
    else:
        assert raw == [Decimal("0.10"), Decimal("0.20"), Decimal("1999.99")]
    assert c.get("/api/v1/transactions").json()["global_income"] == "2000.29"


def test_expired_idempotency_key_can_be_reused(make_authed_client, db_session_factory):
    c, _ = make_authed_client("idem_expiry_user")
    key = {"Idempotency-Key": "expiring-key"}
    body = {"date": "2026-05-01", "category": "Rent", "amount": "900.00", "type": "expense"}

    first = c.post("/api/v1/transactions", json=body, headers=key)
    assert first.status_code == 201

    with db_session_factory() as db:
        db.execute(update(IdempotencyRecord).values(created_at=utcnow() - timedelta(hours=25)))
        db.commit()

    # Past the retention window the key is free again, even with a different payload.
    reused = c.post("/api/v1/transactions", json={**body, "amount": "950.00"}, headers=key)
    assert reused.status_code == 201
    assert reused.headers.get("X-Idempotent-Replayed") is None
    assert reused.json()["id"] != first.json()["id"]

    with db_session_factory() as db:
        records = db.execute(select(IdempotencyRecord)).scalars().all()
        assert len(records) == 1


def test_production_refuses_to_start_without_a_strong_secret(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    with pytest.raises(ConfigurationError):
        Settings(environment="production")

    monkeypatch.setenv("SECRET_KEY", "too-short")
    with pytest.raises(ConfigurationError):
        Settings(environment="production")

    monkeypatch.setenv("SECRET_KEY", "x" * 48)
    assert Settings(environment="production").secret_key == "x" * 48


def test_development_falls_back_to_dev_secret(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    assert Settings(environment="development").secret_key


def test_deleting_a_transaction_frees_its_import_fingerprint(make_authed_client):
    c, _ = make_authed_client("fingerprint_cascade_user")
    statement = b"Date,Category,Amount,Type\n2026-08-01,Gym,45.00,expense\n"
    upload = {"file": ("aug.csv", statement, "text/csv")}

    tx_id = c.post("/api/v1/transactions/import", files=upload).json()["transactions"][0]["id"]
    assert c.delete(f"/api/v1/transactions/{tx_id}").status_code == 200

    # ON DELETE CASCADE removed the fingerprint, so re-importing restores the row.
    again = c.post("/api/v1/transactions/import", files=upload).json()
    assert again["inserted_count"] == 1
