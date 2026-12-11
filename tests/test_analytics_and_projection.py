"""Tests for Decimal analytics aggregations, period deltas, and zero-division safe projections."""

from __future__ import annotations


def test_analytics_kpis_series_and_period_deltas(make_authed_client):
    c, _ = make_authed_client("analytics_user")

    rows = [
        # Period 1 (January 2026)
        {"date": "2026-01-05", "category": "Salary", "amount": "4000.00", "type": "income"},
        {"date": "2026-01-10", "category": "Rent", "amount": "1000.00", "type": "expense"},
        {"date": "2026-01-15", "category": "Groceries", "amount": "200.00", "type": "expense"},
        # Period 2 (February 2026)
        {"date": "2026-02-05", "category": "Salary", "amount": "5000.00", "type": "income"},
        {"date": "2026-02-10", "category": "Rent", "amount": "1000.00", "type": "expense"},
        {"date": "2026-02-14", "category": "Groceries", "amount": "500.00", "type": "expense"},
    ]
    batch = c.post("/api/v1/transactions/batch", json={"transactions": rows})
    assert batch.status_code == 201

    # Full analytics check
    full = c.get("/api/v1/analytics").json()
    assert full["summary"]["total_income"] == "9000.00"
    assert full["summary"]["total_expense"] == "2700.00"
    assert full["summary"]["net_savings"] == "6300.00"
    assert full["summary"]["savings_rate"] == 70.0
    assert full["summary"]["highest_spend_category"] == "Rent"
    assert full["summary"]["highest_spend_amount"] == "2000.00"

    assert len(full["monthly"]) == 2
    assert full["monthly"][0]["month"] == "2026-01"
    assert full["monthly"][0]["net"] == "2800.00"
    assert full["monthly"][1]["month"] == "2026-02"
    assert full["monthly"][1]["net"] == "3500.00"

    # Cumulative running balance ends at 6300.00
    assert full["cumulative"][-1]["balance"] == "6300.00"

    # Day of week always returns 7 days
    assert len(full["day_of_week"]) == 7

    # Month-over-Month comparison (2026-01 vs 2026-02)
    mom = full["mom_comparison"]
    assert mom["m1"] == "2026-01"
    assert mom["m2"] == "2026-02"
    groceries_mom = next(i for i in mom["items"] if i["category"] == "Groceries")
    assert groceries_mom["m1_amount"] == "200.00"
    assert groceries_mom["m2_amount"] == "500.00"
    assert groceries_mom["diff"] == "300.00"

    # Period-over-period delta for Feb 1..28 (preceding 28-day window covers Jan 4..31)
    feb = c.get("/api/v1/analytics?start_date=2026-02-01&end_date=2026-02-28").json()
    assert feb["summary"]["total_income"] == "5000.00"
    assert feb["summary"]["total_expense"] == "1500.00"
    # Income went from 4000 -> 5000 (+25.0%), Expense from 1200 -> 1500 (+25.0%)
    assert feb["summary"]["prev_change_income_pct"] == 25.0
    assert feb["summary"]["prev_change_expense_pct"] == 25.0


def test_projection_exact_math_and_zero_division_protection(make_authed_client):
    c, _ = make_authed_client("projection_user")

    # Standard projection with explicit simulation inputs
    resp = c.post(
        "/api/v1/analytics/projection",
        json={
            "current_balance": "3000.00",
            "month_expenses": "600.00",
            "target_savings": "1000.00",
            "days_elapsed": 10,
            "days_left": 20,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    # Burn rate = 600 / 10 = 60.00/day
    assert data["daily_burn_rate"] == "60.00"
    # Per-day allowance = (3000 - 1000) / 20 = 100.00/day
    assert data["per_day_allowance"] == "100.00"
    # Projected month expenses = 600 + (60 * 20) = 1800.00
    assert data["projected_month_expenses"] == "1800.00"
    # Projected end balance = 3000 - (60 * 20) = 1800.00 >= 1000.00 -> on_track
    assert data["projected_end_balance"] == "1800.00"
    assert data["status"] == "on_track"

    # Zero-division protection: days_left == 0 AND days_elapsed == 0
    zero_resp = c.post(
        "/api/v1/analytics/projection",
        json={
            "current_balance": "1500.00",
            "month_expenses": "250.00",
            "target_savings": "500.00",
            "days_elapsed": 0,
            "days_left": 0,
        },
    )
    assert zero_resp.status_code == 200
    zdata = zero_resp.json()
    assert zdata["daily_burn_rate"] == "0.00"
    assert zdata["per_day_allowance"] == "0.00"
    assert zdata["projected_month_expenses"] == "250.00"
    assert zdata["status"] == "period_complete"
