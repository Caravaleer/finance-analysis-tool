"""Tests verifying exact Decimal arithmetic and zero IEEE-754 float drift."""

from __future__ import annotations

from decimal import Decimal

import pytest

from api.money import (
    cents_to_decimal,
    decimal_to_cents,
    format_money,
    pct_change,
    safe_divide,
    sum_decimals,
    to_decimal,
)


def test_decimal_unit_precision_and_minor_units():
    # Classic IEEE-754 trap: 0.1 + 0.2 == 0.30000000000000004 in float
    a = to_decimal("0.10")
    b = to_decimal("0.20")
    assert a + b == Decimal("0.30")
    assert sum_decimals(["0.10", "0.20"]) == Decimal("0.30")
    assert decimal_to_cents(a + b) == 30
    assert cents_to_decimal(30) == Decimal("0.30")
    assert format_money(a + b) == "0.30"

    # ROUND_HALF_UP behavior
    assert to_decimal("1.005") == Decimal("1.01")
    assert to_decimal("2.344") == Decimal("2.34")
    assert to_decimal("$1,234.50") == Decimal("1234.50")

    # Zero-division protection
    assert safe_divide("100.00", 0) == Decimal("0.00")
    assert pct_change("50.00", "0.00") is None
    assert pct_change("150.00", "100.00") == Decimal("50.0")


def test_money_rejects_invalid_inputs():
    for bad in [True, False, "", "NaN", "Infinity", "abc"]:
        with pytest.raises(ValueError):
            to_decimal(bad)  # type: ignore[arg-type]


def test_end_to_end_decimal_ledger_precision(make_authed_client):
    c, _ = make_authed_client("decimal_user")

    r1 = c.post(
        "/api/v1/transactions",
        json={"date": "2026-03-01", "category": "Micro Deposit", "amount": "0.10", "type": "income"},
    )
    assert r1.status_code == 201
    assert r1.json()["amount"] == "0.10"
    assert r1.json()["amount_cents"] == 10

    r2 = c.post(
        "/api/v1/transactions",
        json={"date": "2026-03-02", "category": "Micro Deposit", "amount": "0.20", "type": "income"},
    )
    assert r2.status_code == 201
    assert r2.json()["amount"] == "0.20"
    assert r2.json()["amount_cents"] == 20

    # Verify global totals have zero float drift (exact "0.30" and 30 cents)
    ledger = c.get("/api/v1/transactions").json()
    assert ledger["global_income"] == "0.30"
    assert ledger["global_income_cents"] == 30
    assert ledger["global_balance"] == "0.30"
    assert ledger["global_balance_cents"] == 30

    # Subtract 0.10 -> exact 0.20
    r3 = c.post(
        "/api/v1/transactions",
        json={"date": "2026-03-03", "category": "Micro Fee", "amount": "0.10", "type": "expense"},
    )
    assert r3.status_code == 201

    analytics = c.get("/api/v1/analytics").json()
    assert analytics["summary"]["total_income"] == "0.30"
    assert analytics["summary"]["total_expense"] == "0.10"
    assert analytics["summary"]["net_savings"] == "0.20"
    assert analytics["summary"]["net_savings_cents"] == 20


def test_validation_rejects_non_positive_or_excess_precision(make_authed_client):
    c, _ = make_authed_client("validation_user")

    for bad_amount in ["0", "0.00", "-5.00", "12.345"]:
        resp = c.post(
            "/api/v1/transactions",
            json={"date": "2026-03-01", "category": "Test", "amount": bad_amount, "type": "expense"},
        )
        assert resp.status_code == 422
        body = resp.json()
        assert body["error"]["type"] == "invalid_request_error"
        assert body["error"]["code"] == "validation_error"
        assert body["error"]["request_id"].startswith("req_")


def test_inr_display_uses_indian_digit_grouping():
    from api.money import format_inr

    assert format_inr("0") == "₹0.00"
    assert format_inr("999.5") == "₹999.50"
    assert format_inr("1000") == "₹1,000.00"
    assert format_inr("100000") == "₹1,00,000.00"
    assert format_inr("1234567.89") == "₹12,34,567.89"
    assert format_inr("9999999999.99") == "₹9,99,99,99,999.99"
    assert format_inr("-2500") == "-₹2,500.00"
    assert format_inr("42.10", signed=True) == "+₹42.10"
    assert to_decimal("₹1,23,456.70") == Decimal("123456.70")


def test_analytics_insights_are_in_rupees(make_authed_client):
    c, _ = make_authed_client("inr_insights_user")
    c.post(
        "/api/v1/transactions/batch",
        json={
            "transactions": [
                {"date": "2026-03-01", "category": "Salary", "amount": "125000.00", "type": "income"},
                {"date": "2026-03-02", "category": "Rent", "amount": "28000.00", "type": "expense"},
            ]
        },
    )
    texts = " ".join(i["title"] + " " + i["text"] for i in c.get("/api/v1/analytics").json()["insights"])
    assert "₹28,000.00" in texts
    assert "₹1,25,000.00" in texts
    assert "$" not in texts
