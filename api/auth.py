"""Authentication, JWT session cookies, bcrypt hashing, and per-visitor demo sandboxes."""

from __future__ import annotations

import random
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import bcrypt
import jwt
from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from api.config import get_settings
from api.errors import AxiomAPIError
from api.models import (
    DemoSandbox,
    IdempotencyRecord,
    Transaction,
    TransactionFingerprint,
    User,
    get_db,
    utcnow_naive,
)
from api.money import to_decimal
from api.schemas import (
    AuthResponse,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    UserOut,
)

DEMO_USERNAME_PREFIX = "demo_"
# A syntactically invalid bcrypt hash: checkpw() rejects it, so sandbox accounts
# can only be reached through the session issued when they were created.
UNUSABLE_PASSWORD_HASH = "!sandbox-no-password"
# Compared against on unknown usernames so login latency does not reveal
# whether an account exists.
_TIMING_EQUALIZER_HASH = bcrypt.hashpw(b"timing-equalizer", bcrypt.gensalt(rounds=12)).decode()

router = APIRouter(prefix="/api/v1/auth", tags=["auth"])


def hash_password(plain_password: str) -> str:
    """Hash a plaintext password using bcrypt."""
    hashed = bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt(rounds=12))
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Constant-time bcrypt password verification."""
    try:
        return bcrypt.checkpw(
            plain_password.encode("utf-8"),
            hashed_password.encode("utf-8"),
        )
    except (ValueError, TypeError):
        return False


def create_access_token(user: User, *, expires_minutes: int | None = None) -> str:
    """Issue a signed HS256 JWT for the given user."""
    settings = get_settings()
    now = datetime.now(UTC)
    lifetime = expires_minutes if expires_minutes is not None else settings.jwt_expiry_minutes
    payload = {
        "sub": str(user.id),
        "username": user.username,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(minutes=lifetime)).timestamp()),
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(payload, settings.secret_key, algorithm=settings.jwt_algorithm)


def decode_access_token(token: str) -> dict:
    """Verify and decode a signed JWT."""
    settings = get_settings()
    try:
        return jwt.decode(
            token,
            settings.secret_key,
            algorithms=[settings.jwt_algorithm],
        )
    except jwt.ExpiredSignatureError as exc:
        raise AxiomAPIError(
            status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code="token_expired",
            message="Your session has expired. Please sign in again.",
        ) from exc
    except jwt.InvalidTokenError as exc:
        raise AxiomAPIError(
            status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code="invalid_token",
            message="Invalid authentication credentials.",
        ) from exc


def set_auth_cookie(response: Response, token: str, *, max_age_minutes: int | None = None) -> None:
    """Attach HttpOnly, SameSite=Lax JWT cookie."""
    settings = get_settings()
    lifetime = max_age_minutes if max_age_minutes is not None else settings.jwt_expiry_minutes
    response.set_cookie(
        key=settings.auth_cookie_name,
        value=token,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        max_age=lifetime * 60,
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    """Clear the session cookie on logout."""
    settings = get_settings()
    response.delete_cookie(
        key=settings.auth_cookie_name,
        httponly=True,
        samesite="lax",
        secure=settings.cookie_secure,
        path="/",
    )


def _extract_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        token = auth_header[7:].strip()
        if token:
            return token
    settings = get_settings()
    cookie_token = request.cookies.get(settings.auth_cookie_name)
    if cookie_token:
        return cookie_token
    return None


def get_current_user(
    request: Request,
    db: Session = Depends(get_db),
) -> User:
    """Resolve authenticated User from Bearer header or HttpOnly cookie."""
    token = _extract_token(request)
    if not token:
        raise AxiomAPIError(
            status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code="authentication_required",
            message="Authentication credentials were not provided.",
        )

    payload = decode_access_token(token)
    sub = payload.get("sub")
    if not sub:
        raise AxiomAPIError(
            status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code="invalid_token",
            message="Invalid token subject.",
        )

    try:
        user_id = int(sub)
    except (ValueError, TypeError) as exc:
        raise AxiomAPIError(
            status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code="invalid_token",
            message="Invalid token subject.",
        ) from exc

    user = db.get(User, user_id)
    if user is None:
        raise AxiomAPIError(
            status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code="user_not_found",
            message="Authenticated user no longer exists.",
        )
    return user


def seed_demo_transactions(db: Session, user_id: int) -> int:
    """Add 12 months of deterministic, realistic transactions for a demo user.

    Rows are added to the session but not committed; the caller owns the
    transaction so a sandbox is never visible half-seeded.
    """
    rng = random.Random(42)
    today = datetime.now(UTC).replace(tzinfo=None, hour=10, minute=0, second=0, microsecond=0)
    # Build 12 monthly anchors ending in the current month
    months: list[tuple[int, int]] = []
    year, month = today.year, today.month
    for _ in range(12):
        months.append((year, month))
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    months.reverse()

    # (category, min paise, max paise). Amounts are in rupees, sized for a
    # salaried professional in an Indian metro.
    expense_templates: list[tuple[str, int, int]] = [
        ("Groceries & Market", 60000, 350000),  # ₹600 - ₹3,500
        ("Dining & Coffee", 25000, 220000),  # ₹250 - ₹2,200
        ("Cloud & Subscriptions", 19900, 149900),  # ₹199 - ₹1,499
        ("Transit & Fuel", 15000, 180000),  # ₹150 - ₹1,800
        ("Shopping & Gear", 80000, 950000),  # ₹800 - ₹9,500
        ("Health & Fitness", 50000, 400000),  # ₹500 - ₹4,000
        ("Entertainment", 30000, 250000),  # ₹300 - ₹2,500
    ]

    txs: list[Transaction] = []
    for idx, (yr, mo) in enumerate(months):
        max_day = min(today.day, 28) if (yr == today.year and mo == today.month) else 28

        # Primary salary (1st of month)
        salary_cents = 11000000 + (idx * 100000)  # ₹1,10,000 -> ₹1,21,000 gradual growth
        txs.append(
            Transaction(
                user_id=user_id,
                date=datetime(yr, mo, 1, 9, 0),
                category="Salary & Payroll",
                amount=to_decimal(Decimal(salary_cents) / Decimal(100)),
                type="income",
            )
        )

        # Consulting / Advisory income (most months)
        if idx % 2 == 0 and max_day >= 12:
            advisory_cents = rng.randint(1500000, 3500000)  # ₹15,000 - ₹35,000
            txs.append(
                Transaction(
                    user_id=user_id,
                    date=datetime(yr, mo, min(14, max_day), 15, 30),
                    category="Advisory & Consulting",
                    amount=to_decimal(Decimal(advisory_cents) / Decimal(100)),
                    type="income",
                )
            )

        # Quarterly dividend
        if mo in (3, 6, 9, 12) and max_day >= 15:
            txs.append(
                Transaction(
                    user_id=user_id,
                    date=datetime(yr, mo, min(18, max_day), 11, 0),
                    category="Dividends & Yield",
                    amount=to_decimal(Decimal(rng.randint(250000, 600000)) / Decimal(100)),  # ₹2,500 - ₹6,000
                    type="income",
                )
            )

        # Fixed Housing / Rent
        if max_day >= 2:
            txs.append(
                Transaction(
                    user_id=user_id,
                    date=datetime(yr, mo, 2, 8, 30),
                    category="Rent & Housing",
                    amount=Decimal("28000.00"),
                    type="expense",
                )
            )

        # Utilities & Fiber
        if max_day >= 5:
            util_cents = rng.randint(220000, 380000)  # ₹2,200 - ₹3,800
            txs.append(
                Transaction(
                    user_id=user_id,
                    date=datetime(yr, mo, 5, 10, 15),
                    category="Utilities & Internet",
                    amount=to_decimal(Decimal(util_cents) / Decimal(100)),
                    type="expense",
                )
            )

        # Realistic variable monthly transactions
        tx_count = 14 if max_day >= 15 else max(4, max_day)
        for _ in range(tx_count):
            day = rng.randint(1, max(1, max_day))
            cat, lo_c, hi_c = rng.choice(expense_templates)
            cents = rng.randint(lo_c, hi_c)
            txs.append(
                Transaction(
                    user_id=user_id,
                    date=datetime(yr, mo, day, rng.randint(8, 21), rng.randint(0, 59)),
                    category=cat,
                    amount=to_decimal(Decimal(cents) / Decimal(100)),
                    type="expense",
                )
            )

    db.add_all(txs)
    return len(txs)


@router.post("/register", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def register(
    payload: RegisterRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    if payload.username.lower().startswith(DEMO_USERNAME_PREFIX):
        raise AxiomAPIError(
            status.HTTP_400_BAD_REQUEST,
            error_type="invalid_request_error",
            code="username_reserved",
            message=f"Usernames starting with '{DEMO_USERNAME_PREFIX}' are reserved for demo sandboxes.",
            param="username",
        )
    existing = db.execute(select(User).where(User.username == payload.username)).scalar_one_or_none()
    if existing is not None:
        raise AxiomAPIError(
            status.HTTP_409_CONFLICT,
            error_type="invalid_request_error",
            code="username_taken",
            message="That username is already registered. Choose another username.",
            param="username",
        )

    user = User(
        username=payload.username,
        password=hash_password(payload.password),
    )
    db.add(user)
    try:
        db.commit()
        db.refresh(user)
    except IntegrityError as exc:
        db.rollback()
        raise AxiomAPIError(
            status.HTTP_409_CONFLICT,
            error_type="invalid_request_error",
            code="username_taken",
            message="That username is already registered. Choose another username.",
            param="username",
        ) from exc

    token = create_access_token(user)
    set_auth_cookie(response, token)
    return AuthResponse(user=UserOut.model_validate(user), access_token=token)


@router.post("/login", response_model=AuthResponse)
def login(
    payload: LoginRequest,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    user = db.execute(select(User).where(User.username == payload.username)).scalar_one_or_none()
    if user is None:
        verify_password(payload.password, _TIMING_EQUALIZER_HASH)
    if user is None or not verify_password(payload.password, user.password):
        raise AxiomAPIError(
            status.HTTP_401_UNAUTHORIZED,
            error_type="authentication_error",
            code="invalid_credentials",
            message="Incorrect username or password.",
            param="password",
        )

    token = create_access_token(user)
    set_auth_cookie(response, token)
    return AuthResponse(user=UserOut.model_validate(user), access_token=token)


@router.post("/logout", response_model=LogoutResponse)
def logout(response: Response) -> LogoutResponse:
    clear_auth_cookie(response)
    return LogoutResponse()


@router.get("/me", response_model=UserOut)
def get_me(current_user: User = Depends(get_current_user)) -> UserOut:
    return UserOut.model_validate(current_user)


def purge_expired_demo_sandboxes(db: Session, *, now: datetime | None = None) -> int:
    """Delete sandbox users older than the TTL along with everything they own.

    Child rows are deleted explicitly rather than relying on ON DELETE CASCADE,
    so cleanup behaves the same on databases created before the FK existed.
    """
    settings = get_settings()
    cutoff = (now or utcnow_naive()) - timedelta(hours=settings.demo_sandbox_ttl_hours)
    expired_ids = list(
        db.execute(select(DemoSandbox.user_id).where(DemoSandbox.created_at < cutoff)).scalars()
    )
    if not expired_ids:
        return 0
    for model in (TransactionFingerprint, IdempotencyRecord, Transaction, DemoSandbox):
        db.execute(delete(model).where(model.user_id.in_(expired_ids)))
    db.execute(delete(User).where(User.id.in_(expired_ids)))
    db.commit()
    return len(expired_ids)


@router.post("/demo", response_model=AuthResponse, status_code=status.HTTP_201_CREATED)
def demo_sandbox_login(
    response: Response,
    db: Session = Depends(get_db),
) -> AuthResponse:
    """Create a private, pre-seeded sandbox workspace and sign into it.

    Every call gets its own user, so visitors never see or overwrite each
    other's edits. Sandboxes are deleted after DEMO_SANDBOX_TTL_HOURS.
    """
    settings = get_settings()
    purge_expired_demo_sandboxes(db)

    active = db.execute(select(func.count()).select_from(DemoSandbox)).scalar_one()
    if active >= settings.demo_sandbox_max_active:
        raise AxiomAPIError(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            error_type="api_error",
            code="demo_capacity_reached",
            message="The demo is at capacity right now. Please try again later or create an account.",
            headers={"Retry-After": "3600"},
        )

    user = User(
        username=f"{DEMO_USERNAME_PREFIX}{secrets.token_hex(4)}",
        password=UNUSABLE_PASSWORD_HASH,
    )
    db.add(user)
    db.flush()
    db.add(DemoSandbox(user_id=user.id))
    seed_demo_transactions(db, user.id)
    db.commit()

    lifetime_minutes = min(settings.jwt_expiry_minutes, settings.demo_sandbox_ttl_hours * 60)
    token = create_access_token(user, expires_minutes=lifetime_minutes)
    set_auth_cookie(response, token, max_age_minutes=lifetime_minutes)
    return AuthResponse(user=UserOut.model_validate(user), access_token=token)
