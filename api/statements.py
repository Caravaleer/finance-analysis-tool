"""In-memory bank statement import (CSV/XLS/XLSX) with SHA-256 deduplication and export."""

from __future__ import annotations

import csv
import hashlib
import io
from collections import Counter
from datetime import datetime
from decimal import Decimal
from typing import Any

import pandas as pd
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.analytics import serialize_transaction
from api.errors import AxiomAPIError
from api.models import Transaction, TransactionFingerprint
from api.money import ZERO, format_money, to_decimal
from api.schemas import ImportSummaryResponse

ALLOWED_EXTENSIONS = {"csv", "xls", "xlsx"}
MAX_UPLOAD_BYTES = 10 * 1024 * 1024  # 10 MB

DATE_FORMATS = (
    "%Y-%m-%d",
    "%d/%m/%y",
    "%d/%m/%Y",
    "%m/%d/%Y",
    "%d-%m-%Y",
    "%Y/%m/%d",
)


def compute_row_fingerprint(
    *,
    user_id: int,
    iso_date: str,
    category: str,
    amount: Decimal,
    tx_type: str,
    occurrence: int = 1,
) -> str:
    """Deterministic SHA-256 fingerprint of one statement row, scoped to user_id.

    ``occurrence`` is the 1-based index of this row among rows in the same file
    that share (date, description, amount, type). Two identical card swipes on
    the same day are two real transactions: they hash to ``...|1`` and ``...|2``
    and are both kept, while re-uploading the file (or an overlapping statement
    that contains both) reproduces the same two fingerprints and skips them.
    """
    normalized = "|".join(
        (
            str(user_id),
            iso_date,
            category.strip().lower(),
            format_money(amount),
            tx_type.lower(),
            str(occurrence),
        )
    )
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def _parse_date(raw: Any) -> datetime | None:
    if raw is None or (isinstance(raw, float) and pd.isna(raw)):
        return None
    if isinstance(raw, pd.Timestamp):
        if pd.isna(raw):
            return None
        return raw.to_pydatetime().replace(tzinfo=None)
    if isinstance(raw, datetime):
        return raw.replace(tzinfo=None)

    text = str(raw).strip()
    if not text or text.lower() in ("nan", "nat", "none"):
        return None

    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue

    parsed = pd.to_datetime(text, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.to_pydatetime().replace(tzinfo=None)


def _safe_decimal(raw: Any) -> Decimal:
    if raw is None:
        return ZERO
    if isinstance(raw, float) and pd.isna(raw):
        return ZERO
    text = str(raw).strip()
    if not text or text.lower() in ("nan", "none", "-"):
        return ZERO
    try:
        return to_decimal(text)
    except ValueError:
        return ZERO


def _load_dataframe(filename: str, content: bytes) -> pd.DataFrame:
    if not filename or "." not in filename:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="unsupported_file_type",
            message="Unsupported file type. Upload a .csv, .xls, or .xlsx bank statement.",
            param="file",
        )
    ext = filename.rsplit(".", 1)[1].lower()
    if ext not in ALLOWED_EXTENSIONS:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="unsupported_file_type",
            message="Unsupported file type. Upload a .csv, .xls, or .xlsx bank statement.",
            param="file",
        )
    if len(content) == 0:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="empty_file",
            message="Uploaded statement file is empty.",
            param="file",
        )
    if len(content) > MAX_UPLOAD_BYTES:
        raise AxiomAPIError(
            413,
            error_type="invalid_request_error",
            code="file_too_large",
            message="Statement file exceeds the 10 MB limit.",
            param="file",
        )

    buffer = io.BytesIO(content)
    try:
        if ext == "csv":
            df = pd.read_csv(buffer, dtype=str, keep_default_na=False)
        else:
            df = pd.read_excel(buffer)
    except Exception as exc:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="malformed_statement",
            message="Unable to parse the statement file. Check that it is a valid CSV or Excel export.",
            param="file",
        ) from exc

    df.columns = [str(c).strip() for c in df.columns]
    return df


def _extract_rows(df: pd.DataFrame) -> tuple[list[dict[str, Any]], int]:
    """Normalize rows from either supported layout.

    - Bank statement: Date, Narration, Withdrawal Amt., Deposit Amt.
    - Axiom export:   Date, Category, Amount, Type

    Returns (parsed_rows, invalid_row_count). Rows with an unparseable date or a
    missing/zero amount are counted as invalid rather than silently dropped.
    """
    col_lookup = {c.lower(): c for c in df.columns}
    date_col = col_lookup.get("date")
    if not date_col:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="missing_columns",
            message="Statement must include a 'Date' column.",
            param="file",
        )

    has_bank_cols = "withdrawal amt." in col_lookup or "deposit amt." in col_lookup
    has_std_cols = "amount" in col_lookup and "type" in col_lookup
    if not has_bank_cols and not has_std_cols:
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="missing_columns",
            message=(
                "Statement must contain either ('Withdrawal Amt.' / 'Deposit Amt.') "
                "or ('Amount' and 'Type') columns."
            ),
            param="file",
        )

    category_col = col_lookup.get("category") or col_lookup.get("narration") or col_lookup.get("description")
    withdrawal_col = col_lookup.get("withdrawal amt.")
    deposit_col = col_lookup.get("deposit amt.")
    amount_col = col_lookup.get("amount")
    type_col = col_lookup.get("type")

    parsed_rows: list[dict[str, Any]] = []
    invalid_rows = 0
    for _, row in df.iterrows():
        dt = _parse_date(row.get(date_col))
        if dt is None:
            invalid_rows += 1
            continue

        raw_cat = row.get(category_col, "") if category_col else ""
        is_missing = raw_cat is None or (isinstance(raw_cat, float) and pd.isna(raw_cat))
        category = "" if is_missing else str(raw_cat).strip()
        if not category or category.lower() == "nan":
            category = "Uncategorized"
        category = category[:50]

        if has_bank_cols:
            withdrawal = _safe_decimal(row.get(withdrawal_col)) if withdrawal_col else ZERO
            deposit = _safe_decimal(row.get(deposit_col)) if deposit_col else ZERO
            if deposit > ZERO:
                amount = deposit
                tx_type = "income"
            elif withdrawal > ZERO:
                amount = withdrawal
                tx_type = "expense"
            else:
                invalid_rows += 1
                continue
        else:
            amount = _safe_decimal(row.get(amount_col))
            if amount <= ZERO:
                invalid_rows += 1
                continue
            raw_type = str(row.get(type_col, "expense")).strip().lower()
            tx_type = "income" if raw_type in ("income", "credit", "deposit") else "expense"

        parsed_rows.append(
            {
                "date": dt,
                "iso_date": dt.strftime("%Y-%m-%d"),
                "category": category,
                "amount": amount,
                "type": tx_type,
            }
        )

    return parsed_rows, invalid_rows


def import_statement_bytes(
    db: Session,
    *,
    user_id: int,
    filename: str,
    content: bytes,
) -> ImportSummaryResponse:
    """Parse an uploaded statement in memory and insert only rows not seen before.

    The whole file commits as one database transaction: either every new row and
    its fingerprint is written, or none are.
    """
    df = _load_dataframe(filename, content)
    parsed_rows, invalid_rows = _extract_rows(df)

    existing_hashes: set[str] = set(
        db.execute(
            select(TransactionFingerprint.fingerprint).where(TransactionFingerprint.user_id == user_id)
        )
        .scalars()
        .all()
    )

    occurrences: Counter[tuple[str, str, str, str]] = Counter()
    pending: list[tuple[Transaction, str]] = []
    skipped_duplicates = 0

    for row in parsed_rows:
        identity = (
            row["iso_date"],
            row["category"].strip().lower(),
            format_money(row["amount"]),
            row["type"],
        )
        occurrences[identity] += 1
        fp = compute_row_fingerprint(
            user_id=user_id,
            iso_date=row["iso_date"],
            category=row["category"],
            amount=row["amount"],
            tx_type=row["type"],
            occurrence=occurrences[identity],
        )
        if fp in existing_hashes:
            skipped_duplicates += 1
            continue

        tx = Transaction(
            user_id=user_id,
            date=row["date"],
            category=row["category"],
            amount=row["amount"],
            type=row["type"],
        )
        db.add(tx)
        pending.append((tx, fp))

    if pending:
        db.flush()  # assign transaction ids in one round trip
        db.add_all(
            TransactionFingerprint(user_id=user_id, fingerprint=fp, transaction_id=tx.id)
            for tx, fp in pending
        )

    try:
        db.commit()
    except IntegrityError as exc:
        # A concurrent upload of an overlapping statement won the race on
        # uq_tx_fingerprint_user_hash. Nothing from this request was written.
        db.rollback()
        raise AxiomAPIError(
            409,
            error_type="invalid_request_error",
            code="concurrent_import",
            message="Another import for this account touched the same rows. Retry the upload.",
            param="file",
        ) from exc

    inserted_txs = [tx for tx, _ in pending]
    return ImportSummaryResponse(
        inserted_count=len(inserted_txs),
        skipped_duplicates=skipped_duplicates,
        skipped_invalid=invalid_rows,
        total_rows=len(parsed_rows) + invalid_rows,
        transactions=[serialize_transaction(t) for t in inserted_txs],
    )


_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _spreadsheet_safe(text: str) -> str:
    """Neutralize CSV/formula injection: spreadsheet apps execute cells starting with =, +, -, @."""
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text


def export_transactions_payload(
    db: Session,
    *,
    user_id: int,
    export_format: str = "csv",
) -> tuple[bytes, str, str]:
    """Generate in-memory CSV or XLSX export scoped strictly to user_id."""
    fmt = export_format.strip().lower()
    if fmt not in ("csv", "xlsx", "excel"):
        raise AxiomAPIError(
            400,
            error_type="invalid_request_error",
            code="invalid_export_format",
            message="Export format must be 'csv' or 'xlsx'.",
            param="format",
        )

    txs = (
        db.execute(
            select(Transaction)
            .where(Transaction.user_id == user_id)
            .order_by(Transaction.date.desc(), Transaction.id.desc())
        )
        .scalars()
        .all()
    )

    if fmt in ("xlsx", "excel"):
        rows = [
            {
                "ID": t.id,
                "Date": t.date.strftime("%Y-%m-%d"),
                "Category": _spreadsheet_safe(t.category),
                "Amount": format_money(t.amount),
                "Type": t.type,
            }
            for t in txs
        ]
        df = pd.DataFrame(rows, columns=["ID", "Date", "Category", "Amount", "Type"])
        output = io.BytesIO()
        with pd.ExcelWriter(output, engine="openpyxl") as writer:
            df.to_excel(writer, index=False, sheet_name="Transactions")
        return (
            output.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "axiom-transactions.xlsx",
        )

    csv_buf = io.StringIO()
    writer = csv.writer(csv_buf)
    writer.writerow(["ID", "Date", "Category", "Amount", "Type"])
    for t in txs:
        writer.writerow(
            [
                t.id,
                t.date.strftime("%Y-%m-%d"),
                _spreadsheet_safe(t.category),
                format_money(t.amount),
                t.type,
            ]
        )
    return (
        csv_buf.getvalue().encode("utf-8"),
        "text/csv; charset=utf-8",
        "axiom-transactions.csv",
    )
