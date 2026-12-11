"""Strict Pydantic v2 request/response schemas and the error envelope."""

from __future__ import annotations

from datetime import date as dt_date
from decimal import Decimal, InvalidOperation
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    computed_field,
    field_validator,
)

from api.money import ZERO, to_decimal

MAX_MONEY = Decimal("9999999999.99")


def _parse_strict_decimal(value: object) -> Decimal:
    """Validate finite Decimal with at most 2 fractional digits."""
    if isinstance(value, bool):
        raise ValueError("Monetary amount cannot be a boolean.")
    if isinstance(value, Decimal):
        dec = value
    elif isinstance(value, (int, str, float)):
        raw_str = str(value).strip().replace(",", "")
        try:
            dec = Decimal(raw_str)
        except InvalidOperation as exc:
            raise ValueError("Amount must be a valid decimal number.") from exc
    else:
        raise ValueError("Amount must be a valid decimal number.")

    if not dec.is_finite():
        raise ValueError("Amount must be a finite number.")

    normalized = dec.normalize()
    exponent = normalized.as_tuple().exponent
    if isinstance(exponent, int) and exponent < -2:
        raise ValueError("Amount can have at most 2 decimal places.")

    return to_decimal(dec)


def _ensure_positive_money(value: Decimal) -> Decimal:
    if value <= ZERO:
        raise ValueError("Amount must be greater than 0.00.")
    if value > MAX_MONEY:
        raise ValueError(f"Amount exceeds maximum allowed value ({MAX_MONEY}).")
    return value


def _ensure_non_negative_money(value: Decimal) -> Decimal:
    if value < ZERO:
        raise ValueError("Amount cannot be negative.")
    if value > MAX_MONEY:
        raise ValueError(f"Amount exceeds maximum allowed value ({MAX_MONEY}).")
    return value


def _serialize_money(value: Decimal) -> str:
    return f"{to_decimal(value):.2f}"


PositiveMoney = Annotated[
    Decimal,
    BeforeValidator(_parse_strict_decimal),
    AfterValidator(_ensure_positive_money),
    PlainSerializer(_serialize_money, return_type=str, when_used="json"),
]

NonNegativeMoney = Annotated[
    Decimal,
    BeforeValidator(_parse_strict_decimal),
    AfterValidator(_ensure_non_negative_money),
    PlainSerializer(_serialize_money, return_type=str, when_used="json"),
]

SignedMoney = Annotated[
    Decimal,
    BeforeValidator(_parse_strict_decimal),
    PlainSerializer(_serialize_money, return_type=str, when_used="json"),
]

TransactionType = Literal["income", "expense"]


# ---------------------------------------------------------------------------
# Error Envelope
# ---------------------------------------------------------------------------


class ErrorDetail(BaseModel):
    type: str
    code: str
    message: str
    param: str | None = None
    request_id: str


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


# ---------------------------------------------------------------------------
# Auth Schemas
# ---------------------------------------------------------------------------


class RegisterRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=3, max_length=50)
    password: str = Field(min_length=8, max_length=72)

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str) -> str:
        cleaned = v.strip()
        if len(cleaned) < 3:
            raise ValueError("Username must be at least 3 characters.")
        if any(ch.isspace() for ch in cleaned):
            raise ValueError("Username cannot contain whitespace.")
        return cleaned

    @field_validator("password")
    @classmethod
    def validate_password_bytes(cls, v: str) -> str:
        # bcrypt only reads the first 72 bytes; reject rather than silently truncate.
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Password must be at most 72 bytes.")
        return v


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    username: str = Field(min_length=1, max_length=50)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("username")
    @classmethod
    def clean_username(cls, v: str) -> str:
        return v.strip()


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str

    @computed_field  # type: ignore[prop-decorator]
    @property
    def is_demo(self) -> bool:
        # The "demo_" prefix is reserved at registration, so it identifies sandboxes.
        return self.username.startswith("demo_")


class AuthResponse(BaseModel):
    user: UserOut
    access_token: str
    token_type: Literal["bearer"] = "bearer"


class LogoutResponse(BaseModel):
    status: Literal["logged_out"] = "logged_out"


# ---------------------------------------------------------------------------
# Transaction Schemas
# ---------------------------------------------------------------------------


class TransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: dt_date
    category: str = Field(min_length=1, max_length=50)
    amount: PositiveMoney
    type: TransactionType

    @field_validator("category")
    @classmethod
    def clean_category(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Category cannot be blank.")
        return cleaned[:50]


class TransactionUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    date: dt_date | None = None
    category: str | None = Field(default=None, min_length=1, max_length=50)
    amount: PositiveMoney | None = None
    type: TransactionType | None = None

    @field_validator("category")
    @classmethod
    def clean_category(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Category cannot be blank.")
        return cleaned[:50]


class BatchTransactionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    transactions: list[TransactionCreate] = Field(min_length=1, max_length=500)


class TransactionOut(BaseModel):
    id: int
    date: str
    category: str
    amount: SignedMoney
    amount_cents: int
    type: TransactionType


class BatchTransactionResponse(BaseModel):
    inserted_count: int
    transactions: list[TransactionOut]


class PaginatedTransactionsResponse(BaseModel):
    items: list[TransactionOut]
    page: int
    per_page: int
    total_count: int
    total_pages: int
    global_balance: SignedMoney
    global_balance_cents: int
    global_income: SignedMoney
    global_income_cents: int
    global_expense: SignedMoney
    global_expense_cents: int
    total_records: int


class DeleteTransactionResponse(BaseModel):
    deleted: bool = True
    id: int


class ImportSummaryResponse(BaseModel):
    inserted_count: int
    skipped_duplicates: int
    skipped_invalid: int = 0
    total_rows: int
    transactions: list[TransactionOut]


# ---------------------------------------------------------------------------
# Analytics & Projection Schemas
# ---------------------------------------------------------------------------


class AnalyticsSummary(BaseModel):
    total_income: SignedMoney
    total_income_cents: int
    total_expense: SignedMoney
    total_expense_cents: int
    net_savings: SignedMoney
    net_savings_cents: int
    savings_rate: float
    avg_monthly_spend: SignedMoney
    avg_monthly_spend_cents: int
    highest_spend_category: str
    highest_spend_amount: SignedMoney
    highest_spend_amount_cents: int
    prev_total_income: SignedMoney
    prev_total_expense: SignedMoney
    prev_change_expense_pct: float | None = None
    prev_change_income_pct: float | None = None
    total_tx_count: int
    active_months: int


class MonthlyPoint(BaseModel):
    month: str
    income: SignedMoney
    expense: SignedMoney
    net: SignedMoney


class CategoryBreakdownItem(BaseModel):
    category: str
    amount: SignedMoney
    amount_cents: int
    percentage: float
    count: int


class CumulativePoint(BaseModel):
    date: str
    balance: SignedMoney
    balance_cents: int


class DayOfWeekPoint(BaseModel):
    day: str
    total: SignedMoney
    count: int


class MoMCategoryPoint(BaseModel):
    category: str
    m1_amount: SignedMoney
    m2_amount: SignedMoney
    diff: SignedMoney


class MoMComparison(BaseModel):
    m1: str
    m2: str
    all_months: list[str]
    items: list[MoMCategoryPoint]


class AvgTransactionItem(BaseModel):
    category: str
    avg_amount: SignedMoney
    count: int


class FinancialInsight(BaseModel):
    severity: Literal["positive", "info", "warning", "negative", "neutral"]
    title: str
    text: str


class AnalyticsResponse(BaseModel):
    summary: AnalyticsSummary
    monthly: list[MonthlyPoint]
    by_category: list[CategoryBreakdownItem]
    cumulative: list[CumulativePoint]
    top_expenses: list[TransactionOut]
    mom_comparison: MoMComparison
    day_of_week: list[DayOfWeekPoint]
    avg_transaction: list[AvgTransactionItem]
    insights: list[FinancialInsight]


class ProjectionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_savings: NonNegativeMoney = Field(default=Decimal("0.00"))
    days_left: int = Field(ge=0, le=365)
    days_elapsed: int | None = Field(default=None, ge=0, le=365)
    current_balance: SignedMoney | None = None
    month_expenses: NonNegativeMoney | None = None


class ProjectionResponse(BaseModel):
    current_balance: SignedMoney
    current_balance_cents: int
    month_expenses: SignedMoney
    month_expenses_cents: int
    target_savings: SignedMoney
    days_elapsed: int
    days_left: int
    daily_burn_rate: SignedMoney
    per_day_allowance: SignedMoney
    projected_month_expenses: SignedMoney
    projected_end_balance: SignedMoney
    status: Literal["on_track", "tight", "at_risk", "period_complete"]


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str = "axiom-api"
    version: str = "2.0.0"
    database: Literal["connected"] = "connected"
