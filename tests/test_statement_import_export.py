"""Tests for in-memory CSV/XLSX bank statement ingestion, SHA-256 deduplication, and export."""

from __future__ import annotations

import io

import pandas as pd


def test_csv_statement_import_deduplicates_reuploads(make_authed_client):
    c, _ = make_authed_client("stmt_csv_user")

    csv_content = (
        b"Date,Narration,Withdrawal Amt.,Deposit Amt.\n"
        b"01/05/26,ACME Payroll,,4200.00\n"
        b"02/05/26,Whole Foods Market,124.55,\n"
        b"03/05/26,City Transit,18.25,\n"
    )

    first = c.post(
        "/api/v1/transactions/import",
        files={"file": ("statement_may.csv", csv_content, "text/csv")},
    )
    assert first.status_code == 200
    body1 = first.json()
    assert body1["inserted_count"] == 3
    assert body1["skipped_duplicates"] == 0
    assert body1["total_rows"] == 3

    # Re-upload exact same statement -> 0 inserted, 3 duplicates skipped
    second = c.post(
        "/api/v1/transactions/import",
        files={"file": ("statement_may.csv", csv_content, "text/csv")},
    )
    assert second.status_code == 200
    body2 = second.json()
    assert body2["inserted_count"] == 0
    assert body2["skipped_duplicates"] == 3

    # Overlapping statement with 1 new row + 1 existing row
    overlap_csv = (
        b"Date,Narration,Withdrawal Amt.,Deposit Amt.\n"
        b"03/05/26,City Transit,18.25,\n"
        b"04/05/26,Fiber Internet,79.99,\n"
    )
    third = c.post(
        "/api/v1/transactions/import",
        files={"file": ("statement_overlap.csv", overlap_csv, "text/csv")},
    )
    assert third.status_code == 200
    assert third.json()["inserted_count"] == 1
    assert third.json()["skipped_duplicates"] == 1

    # Verify exact Decimal balance: 4200.00 - (124.55 + 18.25 + 79.99) = 3977.21
    ledger = c.get("/api/v1/transactions").json()
    assert ledger["total_records"] == 4
    assert ledger["global_balance"] == "3977.21"


def test_xlsx_import_keeps_identical_rows_and_exports_round_trip(make_authed_client):
    c, _ = make_authed_client("stmt_xlsx_user")

    df = pd.DataFrame(
        [
            {"Date": "2026-06-01", "Category": "Consulting", "Amount": "1500.00", "Type": "income"},
            {"Date": "2026-06-02", "Category": "AWS Hosting", "Amount": "84.40", "Type": "expense"},
            # Two identical charges on the same day are two real transactions.
            {"Date": "2026-06-02", "Category": "AWS Hosting", "Amount": "84.40", "Type": "expense"},
        ]
    )
    xlsx_buf = io.BytesIO()
    with pd.ExcelWriter(xlsx_buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Sheet1")
    xlsx_file = (
        "june.xlsx",
        xlsx_buf.getvalue(),
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )

    resp = c.post("/api/v1/transactions/import", files={"file": xlsx_file})
    assert resp.status_code == 200
    assert resp.json()["inserted_count"] == 3
    assert resp.json()["skipped_duplicates"] == 0

    # Re-uploading the same file is a no-op, including for the repeated row.
    again = c.post("/api/v1/transactions/import", files={"file": xlsx_file})
    assert again.json()["inserted_count"] == 0
    assert again.json()["skipped_duplicates"] == 3

    ledger = c.get("/api/v1/transactions").json()
    assert ledger["global_expense"] == "168.80"
    assert ledger["global_balance"] == "1331.20"

    csv_export = c.get("/api/v1/transactions/export?format=csv")
    assert csv_export.status_code == 200
    assert "text/csv" in csv_export.headers["content-type"]
    assert "1500.00" in csv_export.text
    assert csv_export.text.count("84.40") == 2

    xlsx_export = c.get("/api/v1/transactions/export?format=xlsx")
    assert xlsx_export.status_code == 200
    assert "spreadsheetml" in xlsx_export.headers["content-type"]
    exported_df = pd.read_excel(io.BytesIO(xlsx_export.content))
    assert len(exported_df) == 3
    assert set(exported_df["Category"].tolist()) == {"Consulting", "AWS Hosting"}

    # An Axiom export can be imported back without creating duplicates.
    round_trip = c.post(
        "/api/v1/transactions/import",
        files={"file": ("export.csv", csv_export.content, "text/csv")},
    )
    assert round_trip.json()["inserted_count"] == 0
    assert round_trip.json()["skipped_duplicates"] == 3


def test_overlapping_statements_keep_repeated_rows_once(make_authed_client):
    c, _ = make_authed_client("stmt_overlap_user")
    header = b"Date,Narration,Withdrawal Amt.,Deposit Amt.\n"
    coffee = b"07/05/26,Blue Tokai,4.50,\n"

    first = c.post(
        "/api/v1/transactions/import",
        files={"file": ("week1.csv", header + coffee + coffee, "text/csv")},
    )
    assert first.json()["inserted_count"] == 2

    # Next statement repeats both coffees and adds a third on the same day.
    second = c.post(
        "/api/v1/transactions/import",
        files={"file": ("week1b.csv", header + coffee + coffee + coffee, "text/csv")},
    )
    assert second.json()["skipped_duplicates"] == 2
    assert second.json()["inserted_count"] == 1
    assert c.get("/api/v1/transactions").json()["global_expense"] == "13.50"


def test_invalid_rows_are_counted_not_silently_dropped(make_authed_client):
    c, _ = make_authed_client("stmt_invalid_rows")
    content = (
        b"Date,Category,Amount,Type\n"
        b"2026-07-01,Salary,3000.00,income\n"
        b"not-a-date,Groceries,20.00,expense\n"
        b"2026-07-02,Groceries,,expense\n"
    )
    resp = c.post("/api/v1/transactions/import", files={"file": ("july.csv", content, "text/csv")})
    body = resp.json()
    assert body["inserted_count"] == 1
    assert body["skipped_invalid"] == 2
    assert body["total_rows"] == 3


def test_export_neutralizes_spreadsheet_formula_injection(make_authed_client):
    c, _ = make_authed_client("stmt_formula_user")
    c.post(
        "/api/v1/transactions",
        json={
            "date": "2026-06-01",
            "category": '=HYPERLINK("http://x")',
            "amount": "1.00",
            "type": "expense",
        },
    )
    exported = c.get("/api/v1/transactions/export?format=csv").text
    assert "'=HYPERLINK" in exported


def test_import_rejects_unsupported_extension(make_authed_client):
    c, _ = make_authed_client("stmt_bad_ext")
    resp = c.post(
        "/api/v1/transactions/import",
        files={"file": ("notes.txt", b"hello world", "text/plain")},
    )
    assert resp.status_code == 400
    assert resp.json()["error"]["code"] == "unsupported_file_type"
