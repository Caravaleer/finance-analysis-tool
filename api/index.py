"""Axiom Financial Analytics FastAPI ASGI application entrypoint."""

from __future__ import annotations

import logging
import math
import uuid
from datetime import date, datetime
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, File, Header, Query, Request, Response, UploadFile, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.exceptions import HTTPException as StarletteHTTPException

from api.analytics import (
    calculate_projection,
    get_analytics_categories,
    get_analytics_data,
    serialize_transaction,
)
from api.auth import get_current_user
from api.auth import router as auth_router
from api.config import get_settings
from api.errors import AxiomAPIError
from api.idempotency import (
    compute_payload_hash,
    lookup_idempotency_replay,
    resolve_idempotency_race,
    store_idempotency_record,
    validate_idempotency_key,
)
from api.models import Transaction, User, get_db, init_db
from api.money import ZERO, decimal_to_cents, to_decimal
from api.schemas import (
    AnalyticsResponse,
    BatchTransactionCreate,
    BatchTransactionResponse,
    DeleteTransactionResponse,
    HealthResponse,
    ImportSummaryResponse,
    PaginatedTransactionsResponse,
    ProjectionRequest,
    ProjectionResponse,
    TransactionCreate,
    TransactionOut,
    TransactionUpdate,
)
from api.statements import export_transactions_payload, import_statement_bytes

logger = logging.getLogger("axiom.api")
settings = get_settings()

FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"


app = FastAPI(
    title="Axiom Financial Analytics API",
    version="2.0.0",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
)

# Create missing tables at import time. Serverless runtimes do not reliably run
# ASGI lifespan hooks, and create_all is a no-op once the schema exists.
try:
    init_db()
except SQLAlchemyError as exc:  # pragma: no cover - surfaced by /api/healthz instead
    logger.warning("Schema bootstrap skipped: %s", exc)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["*"],
    expose_headers=["X-Request-Id", "X-Idempotent-Replayed", "Content-Disposition"],
)


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-Id") or f"req_{uuid.uuid4().hex[:16]}"
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-Id"] = request_id
    return response


def _get_request_id(request: Request) -> str:
    return getattr(request.state, "request_id", f"req_{uuid.uuid4().hex[:16]}")


# ---------------------------------------------------------------------------
# Error handlers: every failure renders as {"error": {type, code, message, param, request_id}}
# ---------------------------------------------------------------------------


@app.exception_handler(AxiomAPIError)
async def handle_axiom_error(request: Request, exc: AxiomAPIError) -> JSONResponse:
    req_id = _get_request_id(request)
    headers = {"X-Request-Id": req_id, **exc.headers}
    return JSONResponse(
        status_code=exc.status_code,
        content=exc.to_envelope(req_id),
        headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def handle_validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    req_id = _get_request_id(request)
    errors = exc.errors()
    first = errors[0] if errors else {}
    loc = first.get("loc", ())
    param = ".".join(str(part) for part in loc if part not in ("body", "query", "path")) or None
    msg = first.get("msg", "Request validation failed.")
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "type": "invalid_request_error",
                "code": "validation_error",
                "message": msg,
                "param": param,
                "request_id": req_id,
            }
        },
        headers={"X-Request-Id": req_id},
    )


@app.exception_handler(StarletteHTTPException)
async def handle_http_exception(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    req_id = _get_request_id(request)
    err_type = "not_found_error" if exc.status_code == 404 else "invalid_request_error"
    code = "resource_not_found" if exc.status_code == 404 else f"http_{exc.status_code}"
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "type": err_type,
                "code": code,
                "message": str(exc.detail),
                "param": None,
                "request_id": req_id,
            }
        },
        headers={"X-Request-Id": req_id},
    )


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    req_id = _get_request_id(request)
    logger.exception("Unhandled error [%s]: %s", req_id, exc)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={
            "error": {
                "type": "api_error",
                "code": "internal_server_error",
                "message": "An unexpected internal error occurred.",
                "param": None,
                "request_id": req_id,
            }
        },
        headers={"X-Request-Id": req_id},
    )


# ---------------------------------------------------------------------------
# Health & Auth Routes
# ---------------------------------------------------------------------------


@app.get(
    "/api/healthz",
    response_model=HealthResponse,
    tags=["system"],
    responses={503: {"description": "Database unreachable"}},
)
def healthz(db: Session = Depends(get_db)) -> HealthResponse:
    try:
        db.execute(text("SELECT 1"))
    except SQLAlchemyError as exc:
        raise AxiomAPIError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            error_type="api_error",
            code="database_unavailable",
            message="The database is not reachable.",
        ) from exc
    return HealthResponse(version=settings.app_version)


app.include_router(auth_router)


# ---------------------------------------------------------------------------
# Ledger / Transaction CRUD Routes
# ---------------------------------------------------------------------------


def _compute_global_totals(db: Session, user_id: int) -> tuple:
    """Return (balance, income, expense, row_count) aggregated inside the database.

    SUM over MoneyNumeric stays exact on both dialects (NUMERIC on PostgreSQL,
    integer cents on SQLite), so this never loads ledger rows into Python.
    """
    rows = db.execute(
        select(
            Transaction.type,
            func.coalesce(func.sum(Transaction.amount), 0),
            func.count(Transaction.id),
        )
        .where(Transaction.user_id == user_id)
        .group_by(Transaction.type)
    ).all()
    totals = {tx_type: (to_decimal(amount), count) for tx_type, amount, count in rows}
    income, income_n = totals.get("income", (ZERO, 0))
    expense, expense_n = totals.get("expense", (ZERO, 0))
    return to_decimal(income - expense), income, expense, income_n + expense_n


def _escape_like(term: str) -> str:
    """Escape LIKE wildcards so user input matches literally."""
    return term.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _validate_date_range(start_date: date | None, end_date: date | None) -> None:
    if start_date and end_date and start_date > end_date:
        raise AxiomAPIError(
            status.HTTP_400_BAD_REQUEST,
            error_type="invalid_request_error",
            code="invalid_date_range",
            message="start_date must be on or before end_date.",
            param="start_date",
        )


@app.get(
    "/api/v1/transactions",
    response_model=PaginatedTransactionsResponse,
    tags=["transactions"],
)
def list_transactions(
    page: int = Query(default=1, ge=1),
    per_page: int = Query(default=20, ge=1, le=100),
    search: str | None = Query(default=None, max_length=100),
    type: Literal["all", "income", "expense"] = Query(default="all"),
    category: str | None = Query(default=None, max_length=50),
    start_date: date | None = Query(default=None, description="Inclusive, YYYY-MM-DD"),
    end_date: date | None = Query(default=None, description="Inclusive, YYYY-MM-DD"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedTransactionsResponse:
    _validate_date_range(start_date, end_date)
    stmt = select(Transaction).where(Transaction.user_id == current_user.id)
    count_stmt = select(func.count(Transaction.id)).where(Transaction.user_id == current_user.id)

    if search and search.strip():
        pattern = f"%{_escape_like(search.strip().lower())}%"
        stmt = stmt.where(func.lower(Transaction.category).like(pattern, escape="\\"))
        count_stmt = count_stmt.where(func.lower(Transaction.category).like(pattern, escape="\\"))

    if type in ("income", "expense"):
        stmt = stmt.where(Transaction.type == type)
        count_stmt = count_stmt.where(Transaction.type == type)

    if category and category.strip():
        stmt = stmt.where(Transaction.category == category.strip())
        count_stmt = count_stmt.where(Transaction.category == category.strip())

    if start_date:
        s_dt = datetime(start_date.year, start_date.month, start_date.day)
        stmt = stmt.where(Transaction.date >= s_dt)
        count_stmt = count_stmt.where(Transaction.date >= s_dt)

    if end_date:
        e_dt = datetime(end_date.year, end_date.month, end_date.day, 23, 59, 59, 999999)
        stmt = stmt.where(Transaction.date <= e_dt)
        count_stmt = count_stmt.where(Transaction.date <= e_dt)

    total_count = int(db.execute(count_stmt).scalar_one() or 0)
    total_pages = max(1, math.ceil(total_count / per_page)) if total_count > 0 else 1
    effective_page = min(page, total_pages)
    offset = (effective_page - 1) * per_page

    rows = (
        db.execute(
            stmt.order_by(Transaction.date.desc(), Transaction.id.desc()).limit(per_page).offset(offset)
        )
        .scalars()
        .all()
    )

    global_balance, global_income, global_expense, total_records = _compute_global_totals(db, current_user.id)

    return PaginatedTransactionsResponse(
        items=[serialize_transaction(tx) for tx in rows],
        page=effective_page,
        per_page=per_page,
        total_count=total_count,
        total_pages=total_pages,
        global_balance=global_balance,
        global_balance_cents=decimal_to_cents(global_balance),
        global_income=global_income,
        global_income_cents=decimal_to_cents(global_income),
        global_expense=global_expense,
        global_expense_cents=decimal_to_cents(global_expense),
        total_records=total_records,
    )


@app.post(
    "/api/v1/transactions",
    response_model=TransactionOut,
    status_code=status.HTTP_201_CREATED,
    tags=["transactions"],
)
def create_transaction(
    payload: TransactionCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    endpoint = "POST /api/v1/transactions"
    key = validate_idempotency_key(idempotency_key)
    payload_hash = compute_payload_hash(payload.model_dump(mode="json")) if key else None

    if key and payload_hash:
        replay = lookup_idempotency_replay(
            db,
            user_id=current_user.id,
            idempotency_key=key,
            endpoint=endpoint,
            payload_hash=payload_hash,
        )
        if replay is not None:
            saved_status, saved_body = replay
            return JSONResponse(
                status_code=saved_status,
                content=saved_body,
                headers={"X-Idempotent-Replayed": "true"},
            )

    tx = Transaction(
        user_id=current_user.id,
        date=datetime(payload.date.year, payload.date.month, payload.date.day),
        category=payload.category,
        amount=payload.amount,
        type=payload.type,
    )
    db.add(tx)
    db.flush()

    out = serialize_transaction(tx)
    response_body = jsonable_encoder(out)

    if key and payload_hash:
        store_idempotency_record(
            db,
            user_id=current_user.id,
            idempotency_key=key,
            endpoint=endpoint,
            payload_hash=payload_hash,
            status_code=status.HTTP_201_CREATED,
            response_body=response_body,
        )

    try:
        db.commit()
    except IntegrityError as exc:
        if key and payload_hash:
            saved_status, saved_body = resolve_idempotency_race(
                db,
                user_id=current_user.id,
                idempotency_key=key,
                endpoint=endpoint,
                payload_hash=payload_hash,
                exc=exc,
            )
            return JSONResponse(
                status_code=saved_status,
                content=saved_body,
                headers={"X-Idempotent-Replayed": "true"},
            )
        raise

    return out


@app.post(
    "/api/v1/transactions/batch",
    response_model=BatchTransactionResponse,
    status_code=status.HTTP_201_CREATED,
    tags=["transactions"],
)
def batch_create_transactions(
    payload: BatchTransactionCreate,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    endpoint = "POST /api/v1/transactions/batch"
    key = validate_idempotency_key(idempotency_key)
    payload_hash = compute_payload_hash(payload.model_dump(mode="json")) if key else None

    if key and payload_hash:
        replay = lookup_idempotency_replay(
            db,
            user_id=current_user.id,
            idempotency_key=key,
            endpoint=endpoint,
            payload_hash=payload_hash,
        )
        if replay is not None:
            saved_status, saved_body = replay
            return JSONResponse(
                status_code=saved_status,
                content=saved_body,
                headers={"X-Idempotent-Replayed": "true"},
            )

    created: list[Transaction] = []
    for item in payload.transactions:
        tx = Transaction(
            user_id=current_user.id,
            date=datetime(item.date.year, item.date.month, item.date.day),
            category=item.category,
            amount=item.amount,
            type=item.type,
        )
        db.add(tx)
        created.append(tx)

    db.flush()
    out = BatchTransactionResponse(
        inserted_count=len(created),
        transactions=[serialize_transaction(t) for t in created],
    )
    response_body = jsonable_encoder(out)

    if key and payload_hash:
        store_idempotency_record(
            db,
            user_id=current_user.id,
            idempotency_key=key,
            endpoint=endpoint,
            payload_hash=payload_hash,
            status_code=status.HTTP_201_CREATED,
            response_body=response_body,
        )

    try:
        db.commit()
    except IntegrityError as exc:
        if key and payload_hash:
            saved_status, saved_body = resolve_idempotency_race(
                db,
                user_id=current_user.id,
                idempotency_key=key,
                endpoint=endpoint,
                payload_hash=payload_hash,
                exc=exc,
            )
            return JSONResponse(
                status_code=saved_status,
                content=saved_body,
                headers={"X-Idempotent-Replayed": "true"},
            )
        raise

    return out


@app.post(
    "/api/v1/transactions/import",
    response_model=ImportSummaryResponse,
    tags=["statements"],
)
async def import_statement(
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ImportSummaryResponse:
    content = await file.read()
    return import_statement_bytes(
        db,
        user_id=current_user.id,
        filename=file.filename or "",
        content=content,
    )


@app.get("/api/v1/transactions/export", tags=["statements"])
def export_transactions(
    format: Literal["csv", "xlsx"] = Query(default="csv"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> Response:
    content, media_type, filename = export_transactions_payload(
        db,
        user_id=current_user.id,
        export_format=format,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _get_owned_transaction(db: Session, user_id: int, transaction_id: int) -> Transaction:
    tx = db.execute(
        select(Transaction).where(
            Transaction.id == transaction_id,
            Transaction.user_id == user_id,
        )
    ).scalar_one_or_none()
    if tx is None:
        raise AxiomAPIError(
            status.HTTP_404_NOT_FOUND,
            error_type="not_found_error",
            code="transaction_not_found",
            message=f"Transaction {transaction_id} was not found.",
            param="transaction_id",
        )
    return tx


@app.get(
    "/api/v1/transactions/{transaction_id}",
    response_model=TransactionOut,
    tags=["transactions"],
)
def get_transaction(
    transaction_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransactionOut:
    tx = _get_owned_transaction(db, current_user.id, transaction_id)
    return serialize_transaction(tx)


@app.patch(
    "/api/v1/transactions/{transaction_id}",
    response_model=TransactionOut,
    tags=["transactions"],
)
def update_transaction(
    transaction_id: int,
    payload: TransactionUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TransactionOut:
    tx = _get_owned_transaction(db, current_user.id, transaction_id)
    if payload.date is not None:
        tx.date = datetime(payload.date.year, payload.date.month, payload.date.day)
    if payload.category is not None:
        tx.category = payload.category
    if payload.amount is not None:
        tx.amount = payload.amount
    if payload.type is not None:
        tx.type = payload.type
    db.commit()
    db.refresh(tx)
    return serialize_transaction(tx)


@app.delete(
    "/api/v1/transactions/{transaction_id}",
    response_model=DeleteTransactionResponse,
    tags=["transactions"],
)
def delete_transaction(
    transaction_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> DeleteTransactionResponse:
    tx = _get_owned_transaction(db, current_user.id, transaction_id)
    db.delete(tx)
    db.commit()
    return DeleteTransactionResponse(deleted=True, id=transaction_id)


# ---------------------------------------------------------------------------
# Analytics & Projection Routes
# ---------------------------------------------------------------------------


@app.get(
    "/api/v1/analytics",
    response_model=AnalyticsResponse,
    tags=["analytics"],
)
def get_analytics(
    start_date: date | None = Query(default=None, description="Inclusive, YYYY-MM-DD"),
    end_date: date | None = Query(default=None, description="Inclusive, YYYY-MM-DD"),
    categories: str | None = Query(default=None, description="Comma-separated category names"),
    type: Literal["all", "income", "expense"] = Query(default="all"),
    compare_m1: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    compare_m2: str | None = Query(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> AnalyticsResponse:
    _validate_date_range(start_date, end_date)
    cat_list = [c.strip() for c in categories.split(",") if c.strip()] if categories else None
    return get_analytics_data(
        db,
        user_id=current_user.id,
        start_date=start_date,
        end_date=end_date,
        categories=cat_list,
        tx_type=type,
        compare_m1=compare_m1,
        compare_m2=compare_m2,
    )


@app.get(
    "/api/v1/analytics/categories",
    response_model=list[str],
    tags=["analytics"],
)
def list_analytics_categories(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[str]:
    return get_analytics_categories(db, current_user.id)


@app.post(
    "/api/v1/analytics/projection",
    response_model=ProjectionResponse,
    tags=["analytics"],
)
def run_projection(
    payload: ProjectionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ProjectionResponse:
    return calculate_projection(db, user_id=current_user.id, payload=payload)


# ---------------------------------------------------------------------------
# Static SPA Fallback (when frontend/dist is built)
# ---------------------------------------------------------------------------


if FRONTEND_DIST.exists() and (FRONTEND_DIST / "index.html").exists():
    assets_dir = FRONTEND_DIST / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="spa-assets")

    @app.get("/{full_path:path}", include_in_schema=False)
    def serve_spa(full_path: str):
        if full_path.startswith("api/"):
            raise AxiomAPIError(
                status.HTTP_404_NOT_FOUND,
                error_type="not_found_error",
                code="route_not_found",
                message=f"API route '/{full_path}' does not exist.",
            )
        candidate = (FRONTEND_DIST / full_path).resolve()
        if full_path and candidate.is_file() and str(candidate).startswith(str(FRONTEND_DIST.resolve())):
            return FileResponse(str(candidate))
        return FileResponse(str(FRONTEND_DIST / "index.html"))
