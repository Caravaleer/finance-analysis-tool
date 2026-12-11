"""Tests for Idempotency-Key replay and 409 payload-conflict detection."""

from __future__ import annotations


def test_single_transaction_idempotency_replay_and_conflict(make_authed_client):
    c, _ = make_authed_client("idem_single_user")
    payload = {
        "date": "2026-05-01",
        "category": "Cloud Infrastructure",
        "amount": "149.95",
        "type": "expense",
    }
    key = "idem-tx-001"

    first = c.post(
        "/api/v1/transactions",
        json=payload,
        headers={"Idempotency-Key": key},
    )
    assert first.status_code == 201
    assert first.headers.get("X-Idempotent-Replayed") is None
    tx_id = first.json()["id"]

    # Replay with exact same key & payload returns saved response with replay header
    replay = c.post(
        "/api/v1/transactions",
        json=payload,
        headers={"Idempotency-Key": key},
    )
    assert replay.status_code == 201
    assert replay.headers.get("X-Idempotent-Replayed") == "true"
    assert replay.json() == first.json()
    assert replay.json()["id"] == tx_id

    # Verify only ONE row exists in the ledger
    ledger = c.get("/api/v1/transactions").json()
    assert ledger["total_records"] == 1

    # Reusing same key with modified payload returns 409 Conflict
    conflict = c.post(
        "/api/v1/transactions",
        json={**payload, "amount": "199.95"},
        headers={"Idempotency-Key": key},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["type"] == "idempotency_error"
    assert conflict.json()["error"]["code"] == "idempotency_key_conflict"
    assert conflict.json()["error"]["param"] == "Idempotency-Key"


def test_batch_transaction_idempotency_replay_and_conflict(make_authed_client):
    c, _ = make_authed_client("idem_batch_user")
    batch_payload = {
        "transactions": [
            {"date": "2026-05-02", "category": "Groceries", "amount": "45.25", "type": "expense"},
            {"date": "2026-05-02", "category": "Coffee", "amount": "6.75", "type": "expense"},
        ]
    }
    key = "idem-batch-999"

    first = c.post(
        "/api/v1/transactions/batch",
        json=batch_payload,
        headers={"Idempotency-Key": key},
    )
    assert first.status_code == 201
    assert first.json()["inserted_count"] == 2

    replay = c.post(
        "/api/v1/transactions/batch",
        json=batch_payload,
        headers={"Idempotency-Key": key},
    )
    assert replay.status_code == 201
    assert replay.headers.get("X-Idempotent-Replayed") == "true"
    assert replay.json() == first.json()

    # Ledger still contains exactly 2 transactions (not 4)
    ledger = c.get("/api/v1/transactions").json()
    assert ledger["total_records"] == 2
    assert ledger["global_expense"] == "52.00"

    # Reusing batch key with different payload -> 409
    conflict = c.post(
        "/api/v1/transactions/batch",
        json={
            "transactions": [
                {"date": "2026-05-02", "category": "Groceries", "amount": "99.00", "type": "expense"}
            ]
        },
        headers={"Idempotency-Key": key},
    )
    assert conflict.status_code == 409
    assert conflict.json()["error"]["code"] == "idempotency_key_conflict"


def test_idempotency_keys_are_scoped_per_user(make_authed_client):
    user_a, _ = make_authed_client("idem_user_a")
    user_b, _ = make_authed_client("idem_user_b")

    shared_key = "shared-client-uuid-123"
    r_a = user_a.post(
        "/api/v1/transactions",
        json={"date": "2026-05-01", "category": "Rent", "amount": "1200.00", "type": "expense"},
        headers={"Idempotency-Key": shared_key},
    )
    r_b = user_b.post(
        "/api/v1/transactions",
        json={"date": "2026-05-01", "category": "Bonus", "amount": "500.00", "type": "income"},
        headers={"Idempotency-Key": shared_key},
    )
    assert r_a.status_code == 201
    assert r_b.status_code == 201
    assert r_a.json()["id"] != r_b.json()["id"]
