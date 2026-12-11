"""Exact financial arithmetic helpers using Python Decimal and minor-unit integers.

Zero IEEE-754 binary floating-point arithmetic is permitted on monetary values.
All rounding uses banker-transparent standard financial HALF_UP to 2 decimal places.
"""

from __future__ import annotations

from collections.abc import Iterable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MoneyInput = Decimal | int | str | float

ZERO = Decimal("0.00")
CENT = Decimal("0.01")
HUNDRED = Decimal("100")


def to_decimal(value: MoneyInput) -> Decimal:
    """Convert a monetary input into an exact 2-decimal-place Decimal (ROUND_HALF_UP)."""
    if isinstance(value, bool):
        raise ValueError("Boolean values cannot be converted to money.")

    if isinstance(value, Decimal):
        raw = value
    elif isinstance(value, int):
        raw = Decimal(value)
    elif isinstance(value, str):
        cleaned = (
            value.strip().replace(",", "").replace("₹", "").replace("$", "").replace("€", "").replace("£", "")
        )
        if not cleaned:
            raise ValueError("Empty string cannot be converted to money.")
        try:
            raw = Decimal(cleaned)
        except InvalidOperation as exc:
            raise ValueError(f"Invalid monetary value: {value!r}") from exc
    elif isinstance(value, float):
        # Convert through str() to recover the decimal representation rather than raw binary mantissa.
        try:
            raw = Decimal(str(value))
        except InvalidOperation as exc:
            raise ValueError(f"Invalid monetary value: {value!r}") from exc
    else:
        raise ValueError(f"Unsupported monetary input type: {type(value).__name__}")

    if not raw.is_finite():
        raise ValueError("Monetary values must be finite numbers.")

    return raw.quantize(CENT, rounding=ROUND_HALF_UP)


def decimal_to_cents(value: MoneyInput) -> int:
    """Convert a monetary value into exact minor units (cents/paise) as an integer."""
    dec = to_decimal(value)
    return int((dec * HUNDRED).to_integral_value(rounding=ROUND_HALF_UP))


def cents_to_decimal(cents: int) -> Decimal:
    """Convert an integer minor-unit amount (cents/paise) into a 2dp Decimal."""
    if isinstance(cents, bool) or not isinstance(cents, int):
        raise ValueError("Minor units must be an integer.")
    return (Decimal(cents) / HUNDRED).quantize(CENT, rounding=ROUND_HALF_UP)


CURRENCY_CODE = "INR"
CURRENCY_SYMBOL = "\u20b9"  # ₹


def format_money(value: MoneyInput) -> str:
    """Return canonical two-decimal string representation, e.g. '1250.50'."""
    return f"{to_decimal(value):.2f}"


def format_inr(value: MoneyInput, *, signed: bool = False) -> str:
    """Format for display with Indian digit grouping, e.g. '₹12,34,567.89'.

    The last three integer digits form one group and every two digits above
    that form the next (lakh, crore), matching how amounts are written in India.
    """
    dec = to_decimal(value)
    whole, frac = f"{abs(dec):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    grouped = ",".join([*groups, tail])
    sign = "-" if dec < ZERO else ("+" if signed and dec > ZERO else "")
    return f"{sign}{CURRENCY_SYMBOL}{grouped}.{frac}"


def sum_decimals(values: Iterable[MoneyInput]) -> Decimal:
    """Exact sum of monetary values returning a 2dp Decimal."""
    total = ZERO
    for v in values:
        total += to_decimal(v)
    return total.quantize(CENT, rounding=ROUND_HALF_UP)


def safe_divide(
    numerator: MoneyInput,
    denominator: MoneyInput,
    *,
    default: Decimal = ZERO,
    quant: Decimal = CENT,
) -> Decimal:
    """Zero-division safe exact Decimal division."""
    num = to_decimal(numerator)
    den = Decimal(str(denominator)) if not isinstance(denominator, Decimal) else denominator
    if not den.is_finite() or den == 0:
        return default.quantize(quant, rounding=ROUND_HALF_UP)
    return (num / den).quantize(quant, rounding=ROUND_HALF_UP)


def pct_change(current: MoneyInput, previous: MoneyInput) -> Decimal | None:
    """Compute exact percentage change rounded to 1 decimal place; None if previous == 0."""
    curr = to_decimal(current)
    prev = to_decimal(previous)
    if prev == ZERO:
        return None
    delta = ((curr - prev) / prev) * HUNDRED
    return delta.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)


def pct_of(part: MoneyInput, total: MoneyInput) -> Decimal:
    """Compute exact percentage share rounded to 1 decimal place; 0.0 if total == 0."""
    p = to_decimal(part)
    t = to_decimal(total)
    if t == ZERO:
        return Decimal("0.0")
    return ((p / t) * HUNDRED).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
