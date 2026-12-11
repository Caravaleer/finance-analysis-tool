"""Exact Decimal-precision analytics and burn-rate projection engine for Axiom.

All queries are strictly scoped by user_id and use Python Decimal for every
monetary summation, ratio, running balance, and projection calculation.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from datetime import date as dt_date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from api.models import Transaction
from api.money import (
    CENT,
    ZERO,
    decimal_to_cents,
    format_money,
    pct_change,
    pct_of,
    safe_divide,
    to_decimal,
)
from api.schemas import (
    AnalyticsResponse,
    AnalyticsSummary,
    AvgTransactionItem,
    CategoryBreakdownItem,
    CumulativePoint,
    DayOfWeekPoint,
    FinancialInsight,
    MoMCategoryPoint,
    MoMComparison,
    MonthlyPoint,
    ProjectionRequest,
    ProjectionResponse,
    TransactionOut,
)

DOW_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def serialize_transaction(tx: Transaction) -> TransactionOut:
    """Serialize ORM Transaction into TransactionOut with exact Decimal and minor-unit cents."""
    amount_dec = to_decimal(tx.amount)
    date_str = tx.date.strftime("%Y-%m-%d") if hasattr(tx.date, "strftime") else str(tx.date)[:10]
    return TransactionOut(
        id=tx.id,
        date=date_str,
        category=tx.category,
        amount=amount_dec,
        amount_cents=decimal_to_cents(amount_dec),
        type=tx.type,  # type: ignore[arg-type]
    )


def get_analytics_categories(db: Session, user_id: int) -> list[str]:
    """Return sorted distinct categories for the authenticated user."""
    rows = (
        db.execute(
            select(Transaction.category)
            .where(Transaction.user_id == user_id)
            .distinct()
            .order_by(Transaction.category.asc())
        )
        .scalars()
        .all()
    )
    return [c.strip() for c in rows if c and c.strip()]


def _parse_iso_date(raw: str | dt_date | None) -> dt_date | None:
    if raw is None or raw == "":
        return None
    if isinstance(raw, datetime):
        return raw.date()
    if isinstance(raw, dt_date):
        return raw
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except (ValueError, TypeError):
        return None


def _filter_transactions(
    db: Session,
    *,
    user_id: int,
    start_dt: datetime | None = None,
    end_dt: datetime | None = None,
    categories: list[str] | None = None,
    tx_type: str = "all",
) -> list[Transaction]:
    stmt = select(Transaction).where(Transaction.user_id == user_id)
    if start_dt is not None:
        stmt = stmt.where(Transaction.date >= start_dt)
    if end_dt is not None:
        stmt = stmt.where(Transaction.date <= end_dt)
    if categories:
        stmt = stmt.where(Transaction.category.in_(categories))
    if tx_type in ("income", "expense"):
        stmt = stmt.where(Transaction.type == tx_type)
    stmt = stmt.order_by(Transaction.date.asc(), Transaction.id.asc())
    return list(db.execute(stmt).scalars().all())


def get_analytics_data(
    db: Session,
    *,
    user_id: int,
    start_date: str | dt_date | None = None,
    end_date: str | dt_date | None = None,
    categories: list[str] | None = None,
    tx_type: str = "all",
    compare_m1: str | None = None,
    compare_m2: str | None = None,
) -> AnalyticsResponse:
    """Compute filtered KPIs, chart datasets, MoM comparison, and rule-based insights."""
    parsed_start = _parse_iso_date(start_date)
    parsed_end = _parse_iso_date(end_date)

    start_dt = (
        datetime(parsed_start.year, parsed_start.month, parsed_start.day, 0, 0, 0) if parsed_start else None
    )
    end_dt = (
        datetime(parsed_end.year, parsed_end.month, parsed_end.day, 23, 59, 59, 999999)
        if parsed_end
        else None
    )

    txs = _filter_transactions(
        db,
        user_id=user_id,
        start_dt=start_dt,
        end_dt=end_dt,
        categories=categories,
        tx_type=tx_type,
    )

    total_income = ZERO
    total_expense = ZERO
    monthly_income_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    monthly_expense_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    category_expense_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    category_count_map: dict[str, int] = defaultdict(int)
    daily_net_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    dow_totals: list[Decimal] = [ZERO] * 7
    dow_counts: list[int] = [0] * 7
    expenses_list: list[Transaction] = []

    for tx in txs:
        amt = to_decimal(tx.amount)
        month_key = tx.date.strftime("%Y-%m")
        day_key = tx.date.strftime("%Y-%m-%d")

        if tx.type == "income":
            total_income += amt
            monthly_income_map[month_key] += amt
            daily_net_map[day_key] += amt
        else:
            total_expense += amt
            monthly_expense_map[month_key] += amt
            category_expense_map[tx.category] += amt
            category_count_map[tx.category] += 1
            daily_net_map[day_key] -= amt
            dow_idx = tx.date.weekday()  # 0=Mon .. 6=Sun
            dow_totals[dow_idx] += amt
            dow_counts[dow_idx] += 1
            expenses_list.append(tx)

    total_income = to_decimal(total_income)
    total_expense = to_decimal(total_expense)
    net_savings = to_decimal(total_income - total_expense)
    savings_rate_dec = pct_of(net_savings, total_income) if total_income > ZERO else Decimal("0.0")

    all_months = sorted(set(monthly_income_map.keys()) | set(monthly_expense_map.keys()))
    active_months = max(len(all_months), 1)
    avg_monthly_spend = safe_divide(total_expense, active_months)

    # Category breakdown sorted descending by spend
    sorted_categories = sorted(
        category_expense_map.items(),
        key=lambda item: (item[1], item[0]),
        reverse=True,
    )
    highest_spend_category = sorted_categories[0][0] if sorted_categories else "None"
    highest_spend_amount = to_decimal(sorted_categories[0][1]) if sorted_categories else ZERO

    by_category: list[CategoryBreakdownItem] = [
        CategoryBreakdownItem(
            category=cat,
            amount=to_decimal(amt),
            amount_cents=decimal_to_cents(amt),
            percentage=float(pct_of(amt, total_expense)),
            count=category_count_map[cat],
        )
        for cat, amt in sorted_categories
    ]

    # Period-over-period comparison
    prev_total_income = ZERO
    prev_total_expense = ZERO
    prev_change_expense_pct: float | None = None
    prev_change_income_pct: float | None = None

    if parsed_start and parsed_end and parsed_end >= parsed_start:
        duration_days = (parsed_end - parsed_start).days + 1
        prev_end_date = parsed_start - timedelta(days=1)
        prev_start_date = prev_end_date - timedelta(days=duration_days - 1)
        prev_txs = _filter_transactions(
            db,
            user_id=user_id,
            start_dt=datetime(prev_start_date.year, prev_start_date.month, prev_start_date.day, 0, 0, 0),
            end_dt=datetime(prev_end_date.year, prev_end_date.month, prev_end_date.day, 23, 59, 59, 999999),
            categories=categories,
            tx_type=tx_type,
        )
        for ptx in prev_txs:
            pamt = to_decimal(ptx.amount)
            if ptx.type == "income":
                prev_total_income += pamt
            else:
                prev_total_expense += pamt
        prev_total_income = to_decimal(prev_total_income)
        prev_total_expense = to_decimal(prev_total_expense)
        exp_delta = pct_change(total_expense, prev_total_expense)
        inc_delta = pct_change(total_income, prev_total_income)
        prev_change_expense_pct = float(exp_delta) if exp_delta is not None else None
        prev_change_income_pct = float(inc_delta) if inc_delta is not None else None

    # Monthly series
    monthly: list[MonthlyPoint] = []
    for m in all_months:
        inc = to_decimal(monthly_income_map[m])
        exp = to_decimal(monthly_expense_map[m])
        monthly.append(
            MonthlyPoint(
                month=m,
                income=inc,
                expense=exp,
                net=to_decimal(inc - exp),
            )
        )

    # Cumulative running balance trajectory
    cumulative: list[CumulativePoint] = []
    running = ZERO
    for day in sorted(daily_net_map.keys()):
        running = to_decimal(running + daily_net_map[day])
        cumulative.append(
            CumulativePoint(
                date=day,
                balance=running,
                balance_cents=decimal_to_cents(running),
            )
        )

    # Top 10 largest expenses
    top_expenses_sorted = sorted(
        expenses_list,
        key=lambda t: (to_decimal(t.amount), t.date, t.id),
        reverse=True,
    )[:10]
    top_expenses = [serialize_transaction(t) for t in top_expenses_sorted]

    # Month-over-Month comparison (scoped to all user's months so dropdown stays rich)
    user_all_txs = _filter_transactions(db, user_id=user_id, tx_type="expense")
    user_months = sorted({t.date.strftime("%Y-%m") for t in user_all_txs})
    if not user_months and all_months:
        user_months = list(all_months)

    if not compare_m1 or not compare_m2:
        if len(user_months) >= 2:
            compare_m1 = user_months[-2]
            compare_m2 = user_months[-1]
        elif len(user_months) == 1:
            compare_m1 = user_months[0]
            compare_m2 = user_months[0]
        else:
            now_m = datetime.now(UTC).strftime("%Y-%m")
            compare_m1 = now_m
            compare_m2 = now_m

    mom_m1_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    mom_m2_map: dict[str, Decimal] = defaultdict(lambda: ZERO)
    for t in user_all_txs:
        mk = t.date.strftime("%Y-%m")
        if mk == compare_m1:
            mom_m1_map[t.category] += to_decimal(t.amount)
        if mk == compare_m2:
            mom_m2_map[t.category] += to_decimal(t.amount)

    mom_cats = sorted(
        set(mom_m1_map.keys()) | set(mom_m2_map.keys()),
        key=lambda c: (mom_m1_map[c] + mom_m2_map[c], c),
        reverse=True,
    )
    mom_items = [
        MoMCategoryPoint(
            category=cat,
            m1_amount=to_decimal(mom_m1_map[cat]),
            m2_amount=to_decimal(mom_m2_map[cat]),
            diff=to_decimal(mom_m2_map[cat] - mom_m1_map[cat]),
        )
        for cat in mom_cats
    ]

    # Day of week profile
    day_of_week = [
        DayOfWeekPoint(
            day=DOW_NAMES[i],
            total=to_decimal(dow_totals[i]),
            count=dow_counts[i],
        )
        for i in range(7)
    ]

    # Average transaction size by category
    avg_items = [
        AvgTransactionItem(
            category=cat,
            avg_amount=safe_divide(amt, category_count_map[cat]),
            count=category_count_map[cat],
        )
        for cat, amt in category_expense_map.items()
    ]
    avg_items.sort(key=lambda item: (item.avg_amount, item.category), reverse=True)
    avg_items = avg_items[:10]

    # Rule-based insights
    insights = _build_insights(
        total_income=total_income,
        total_expense=total_expense,
        net_savings=net_savings,
        savings_rate=float(savings_rate_dec),
        highest_spend_category=highest_spend_category,
        highest_spend_amount=highest_spend_amount,
        monthly=monthly,
        prev_change_expense_pct=prev_change_expense_pct,
        prev_total_expense=prev_total_expense,
        day_of_week=day_of_week,
        top_expenses=top_expenses,
    )

    summary = AnalyticsSummary(
        total_income=total_income,
        total_income_cents=decimal_to_cents(total_income),
        total_expense=total_expense,
        total_expense_cents=decimal_to_cents(total_expense),
        net_savings=net_savings,
        net_savings_cents=decimal_to_cents(net_savings),
        savings_rate=float(savings_rate_dec),
        avg_monthly_spend=avg_monthly_spend,
        avg_monthly_spend_cents=decimal_to_cents(avg_monthly_spend),
        highest_spend_category=highest_spend_category,
        highest_spend_amount=highest_spend_amount,
        highest_spend_amount_cents=decimal_to_cents(highest_spend_amount),
        prev_total_income=prev_total_income,
        prev_total_expense=prev_total_expense,
        prev_change_expense_pct=prev_change_expense_pct,
        prev_change_income_pct=prev_change_income_pct,
        total_tx_count=len(txs),
        active_months=active_months,
    )

    return AnalyticsResponse(
        summary=summary,
        monthly=monthly,
        by_category=by_category,
        cumulative=cumulative,
        top_expenses=top_expenses,
        mom_comparison=MoMComparison(
            m1=compare_m1,
            m2=compare_m2,
            all_months=user_months,
            items=mom_items,
        ),
        day_of_week=day_of_week,
        avg_transaction=avg_items,
        insights=insights,
    )


def _build_insights(
    *,
    total_income: Decimal,
    total_expense: Decimal,
    net_savings: Decimal,
    savings_rate: float,
    highest_spend_category: str,
    highest_spend_amount: Decimal,
    monthly: Iterable[MonthlyPoint],
    prev_change_expense_pct: float | None,
    prev_total_expense: Decimal,
    day_of_week: list[DayOfWeekPoint],
    top_expenses: list[TransactionOut],
) -> list[FinancialInsight]:
    insights: list[FinancialInsight] = []

    if highest_spend_category != "None" and total_expense > ZERO:
        share = pct_of(highest_spend_amount, total_expense)
        insights.append(
            FinancialInsight(
                severity="info",
                title=f"Top Spend Driver: {highest_spend_category}",
                text=(
                    f"{highest_spend_category} represents {share}% of expenses "
                    f"(${format_money(highest_spend_amount)}) in the selected window."
                ),
            )
        )

    if total_income > ZERO:
        if savings_rate >= 30.0:
            sev = "positive"
            label = "Strong"
        elif savings_rate >= 15.0:
            sev = "info"
            label = "Healthy"
        elif savings_rate > 0.0:
            sev = "warning"
            label = "Thin Margin"
        else:
            sev = "negative"
            label = "Deficit"
        insights.append(
            FinancialInsight(
                severity=sev,  # type: ignore[arg-type]
                title=f"Savings Rate: {savings_rate:.1f}% ({label})",
                text=(
                    f"Net cashflow is ${format_money(net_savings)} on "
                    f"${format_money(total_income)} of total income."
                ),
            )
        )

    monthly_list = list(monthly)
    if monthly_list:
        best = max(monthly_list, key=lambda m: m.net)
        if best.net > ZERO:
            insights.append(
                FinancialInsight(
                    severity="positive",
                    title=f"Strongest Cashflow Month: {best.month}",
                    text=f"Peak net savings of +${format_money(best.net)} achieved in {best.month}.",
                )
            )

    if prev_change_expense_pct is not None:
        direction = "decreased" if prev_change_expense_pct < 0 else "increased"
        sev = "positive" if prev_change_expense_pct <= 0 else "warning"
        insights.append(
            FinancialInsight(
                severity=sev,  # type: ignore[arg-type]
                title=f"Period Spend Trend: {abs(prev_change_expense_pct):.1f}% {direction}",
                text=(
                    f"Spending {direction} from ${format_money(prev_total_expense)} to "
                    f"${format_money(total_expense)} versus the preceding window."
                ),
            )
        )

    peak_dow = max(day_of_week, key=lambda d: d.total, default=None)
    if peak_dow and peak_dow.total > ZERO:
        insights.append(
            FinancialInsight(
                severity="neutral",
                title=f"Peak Spend Day: {peak_dow.day}",
                text=(
                    f"{peak_dow.day} accounts for ${format_money(peak_dow.total)} across "
                    f"{peak_dow.count} expense transactions."
                ),
            )
        )

    if top_expenses:
        largest = top_expenses[0]
        insights.append(
            FinancialInsight(
                severity="neutral",
                title=f"Largest Single Outflow: ${format_money(largest.amount)}",
                text=f"Recorded under {largest.category} on {largest.date}.",
            )
        )

    return insights


def calculate_projection(
    db: Session,
    *,
    user_id: int,
    payload: ProjectionRequest,
) -> ProjectionResponse:
    """Compute burn-rate and safe daily allowance with exact Decimal & zero-division protection."""
    all_txs = _filter_transactions(db, user_id=user_id)
    now = datetime.now(UTC)

    live_balance = ZERO
    live_month_expenses = ZERO
    for tx in all_txs:
        amt = to_decimal(tx.amount)
        if tx.type == "income":
            live_balance += amt
        else:
            live_balance -= amt
            if tx.date.year == now.year and tx.date.month == now.month:
                live_month_expenses += amt

    current_balance = (
        to_decimal(payload.current_balance)
        if payload.current_balance is not None
        else to_decimal(live_balance)
    )
    month_expenses = (
        to_decimal(payload.month_expenses)
        if payload.month_expenses is not None
        else to_decimal(live_month_expenses)
    )
    target_savings = to_decimal(payload.target_savings)
    days_elapsed = payload.days_elapsed if payload.days_elapsed is not None else now.day
    days_left = payload.days_left

    # Zero-division safe daily burn rate
    daily_burn_rate = (
        safe_divide(month_expenses, days_elapsed, default=ZERO, quant=CENT) if days_elapsed > 0 else ZERO
    )

    projected_remaining_spend = to_decimal(daily_burn_rate * Decimal(days_left))
    projected_month_expenses = to_decimal(month_expenses + projected_remaining_spend)
    projected_end_balance = to_decimal(current_balance - projected_remaining_spend)

    # Zero-division safe daily allowance
    spendable_budget = to_decimal(current_balance - target_savings)
    if days_left <= 0:
        per_day_allowance = ZERO
        status_label = "period_complete"
    else:
        per_day_allowance = safe_divide(spendable_budget, days_left, default=ZERO, quant=CENT)
        if projected_end_balance >= target_savings and per_day_allowance >= daily_burn_rate:
            status_label = "on_track"
        elif per_day_allowance > ZERO:
            status_label = "tight"
        else:
            status_label = "at_risk"

    return ProjectionResponse(
        current_balance=current_balance,
        current_balance_cents=decimal_to_cents(current_balance),
        month_expenses=month_expenses,
        month_expenses_cents=decimal_to_cents(month_expenses),
        target_savings=target_savings,
        days_elapsed=days_elapsed,
        days_left=days_left,
        daily_burn_rate=daily_burn_rate,
        per_day_allowance=per_day_allowance,
        projected_month_expenses=projected_month_expenses,
        projected_end_balance=projected_end_balance,
        status=status_label,  # type: ignore[arg-type]
    )
