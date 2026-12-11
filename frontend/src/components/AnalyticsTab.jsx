import React, { useCallback, useEffect, useState } from 'react';
import {
  Area,
  AreaChart,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  Legend,
  Line,
  Pie,
  PieChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  Calculator,
  Calendar,
  Filter,
  Lightbulb,
  TrendingDown,
  TrendingUp,
} from 'lucide-react';
import { api } from '../api.js';
import { daysAgoISO, formatCompactCurrency, formatCurrency, todayISO } from '../format.js';

const CHART_COLORS = [
  '#635bff',
  '#10b981',
  '#38bdf8',
  '#f59e0b',
  '#f43f5e',
  '#a855f7',
  '#14b8a6',
  '#fb7185',
];

function DeltaBadge({ pct, invert = false }) {
  if (pct === null || pct === undefined) {
    return <span className="text-muted">No prior period</span>;
  }
  const good = invert ? pct <= 0 : pct >= 0;
  return (
    <span className={`badge ${good ? 'badge-income' : 'badge-expense'} tabular-nums`}>
      {pct > 0 ? <TrendingUp size={11} /> : <TrendingDown size={11} />}
      {pct > 0 ? `+${pct}%` : `${pct}%`} vs prev
    </span>
  );
}

function CustomTooltip({ active, payload, label }) {
  if (!active || !payload || payload.length === 0) return null;
  return (
    <div
      style={{
        background: 'var(--bg-surface-elevated)',
        border: '1px solid var(--border-strong)',
        borderRadius: 10,
        padding: '10px 13px',
        boxShadow: 'var(--shadow-md)',
        fontSize: 12.5,
      }}
    >
      {label && <div style={{ fontWeight: 600, marginBottom: 6 }}>{label}</div>}
      {payload.map((entry, idx) => (
        <div
          key={idx}
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 16,
            marginBottom: 2,
          }}
        >
          <span style={{ color: 'var(--text-secondary)', display: 'flex', alignItems: 'center', gap: 6 }}>
            <span
              style={{
                width: 8,
                height: 8,
                borderRadius: 99,
                background: entry.color || entry.fill,
                display: 'inline-block',
              }}
            />
            {entry.name}
          </span>
          <strong className="tabular-nums mono">{formatCurrency(entry.value)}</strong>
        </div>
      ))}
    </div>
  );
}

export default function AnalyticsTab({ notify }) {
  const [analytics, setAnalytics] = useState(null);
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(true);

  // Filters
  const [preset, setPreset] = useState('ALL');
  const [startDate, setStartDate] = useState('');
  const [endDate, setEndDate] = useState('');
  const [typeFilter, setTypeFilter] = useState('all');
  const [selectedCats, setSelectedCats] = useState([]);
  const [compareM1, setCompareM1] = useState('');
  const [compareM2, setCompareM2] = useState('');

  // Burn-rate projection simulator
  const [simTargetSavings, setSimTargetSavings] = useState('1500');
  const [simDaysLeft, setSimDaysLeft] = useState(() => {
    const today = new Date();
    const daysInMonth = new Date(today.getFullYear(), today.getMonth() + 1, 0).getDate();
    return String(Math.max(1, daysInMonth - today.getDate()));
  });
  const [simResult, setSimResult] = useState(null);
  const [simLoading, setSimLoading] = useState(false);

  const fetchAnalytics = useCallback(async () => {
    setLoading(true);
    try {
      const [res, cats] = await Promise.all([
        api.getAnalytics({
          start_date: startDate || undefined,
          end_date: endDate || undefined,
          type: typeFilter,
          categories: selectedCats.length > 0 ? selectedCats : undefined,
          compare_m1: compareM1 || undefined,
          compare_m2: compareM2 || undefined,
        }),
        api.getCategories(),
      ]);
      setAnalytics(res);
      setCategories(cats);
      if (!compareM1 && res.mom_comparison?.m1) setCompareM1(res.mom_comparison.m1);
      if (!compareM2 && res.mom_comparison?.m2) setCompareM2(res.mom_comparison.m2);
    } catch (err) {
      notify(err.message || 'Failed to load analytics.', 'error');
    } finally {
      setLoading(false);
    }
  }, [startDate, endDate, typeFilter, selectedCats, compareM1, compareM2, notify]);

  const runSimulation = useCallback(async () => {
    setSimLoading(true);
    try {
      const res = await api.runProjection({
        target_savings: simTargetSavings === '' ? '0' : simTargetSavings,
        days_left: Math.max(0, Number(simDaysLeft || 0)),
      });
      setSimResult(res);
    } catch (err) {
      notify(err.message || 'Projection calculation failed.', 'error');
    } finally {
      setSimLoading(false);
    }
  }, [simTargetSavings, simDaysLeft, notify]);

  useEffect(() => {
    fetchAnalytics();
  }, [fetchAnalytics]);

  useEffect(() => {
    runSimulation();
  }, [runSimulation]);

  function applyPreset(nextPreset) {
    setPreset(nextPreset);
    const today = todayISO();
    if (nextPreset === '30D') {
      setStartDate(daysAgoISO(30));
      setEndDate(today);
    } else if (nextPreset === '90D') {
      setStartDate(daysAgoISO(90));
      setEndDate(today);
    } else if (nextPreset === 'YTD') {
      setStartDate(`${new Date().getFullYear()}-01-01`);
      setEndDate(today);
    } else if (nextPreset === '1Y') {
      setStartDate(daysAgoISO(365));
      setEndDate(today);
    } else {
      setStartDate('');
      setEndDate('');
    }
  }

  function toggleCategory(cat) {
    setSelectedCats((prev) =>
      prev.includes(cat) ? prev.filter((c) => c !== cat) : [...prev, cat]
    );
  }

  const summary = analytics?.summary;
  const monthlyData = (analytics?.monthly || []).map((m) => ({
    month: m.month,
    Income: Number(m.income),
    Expense: Number(m.expense),
    Net: Number(m.net),
  }));

  const categoryData = (analytics?.by_category || []).map((c) => ({
    name: c.category,
    value: Number(c.amount),
    percentage: c.percentage,
    count: c.count,
  }));

  const cumulativeData = (analytics?.cumulative || []).map((pt) => ({
    date: pt.date,
    Balance: Number(pt.balance),
  }));

  const dowData = (analytics?.day_of_week || []).map((d) => ({
    day: d.day,
    Spend: Number(d.total),
    count: d.count,
  }));

  const momData = (analytics?.mom_comparison?.items || []).slice(0, 8).map((item) => ({
    category: item.category.length > 15 ? `${item.category.slice(0, 14)}…` : item.category,
    [analytics?.mom_comparison?.m1 || 'M1']: Number(item.m1_amount),
    [analytics?.mom_comparison?.m2 || 'M2']: Number(item.m2_amount),
  }));

  return (
    <div className="stack-20">
      {/* Filter Toolbar */}
      <div className="card">
        <div className="card-body" style={{ display: 'grid', gap: 14 }}>
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              alignItems: 'center',
              justifyContent: 'space-between',
              gap: 12,
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12.5, fontWeight: 600, display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                <Calendar size={14} /> Window:
              </span>
              {['30D', '90D', 'YTD', '1Y', 'ALL'].map((p) => (
                <button
                  key={p}
                  type="button"
                  className={`chip ${preset === p ? 'active' : ''}`}
                  onClick={() => applyPreset(p)}
                >
                  {p}
                </button>
              ))}
            </div>

            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <input
                className="input"
                style={{ width: 145 }}
                type="date"
                value={startDate}
                onChange={(e) => {
                  setPreset('CUSTOM');
                  setStartDate(e.target.value);
                }}
              />
              <span className="text-muted">to</span>
              <input
                className="input"
                style={{ width: 145 }}
                type="date"
                value={endDate}
                onChange={(e) => {
                  setPreset('CUSTOM');
                  setEndDate(e.target.value);
                }}
              />
              <select
                className="select"
                style={{ width: 125 }}
                value={typeFilter}
                onChange={(e) => setTypeFilter(e.target.value)}
              >
                <option value="all">All Types</option>
                <option value="income">Income</option>
                <option value="expense">Expense</option>
              </select>
            </div>
          </div>

          {categories.length > 0 && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 12, color: 'var(--text-muted)', display: 'inline-flex', alignItems: 'center', gap: 4, marginRight: 4 }}>
                <Filter size={13} /> Categories:
              </span>
              {selectedCats.length > 0 && (
                <button type="button" className="chip" onClick={() => setSelectedCats([])}>
                  Clear ({selectedCats.length})
                </button>
              )}
              {categories.slice(0, 12).map((cat) => (
                <button
                  key={cat}
                  type="button"
                  className={`chip ${selectedCats.includes(cat) ? 'active' : ''}`}
                  onClick={() => toggleCategory(cat)}
                >
                  {cat}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>

      {/* Filtered KPI Strip */}
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Filtered Income</span>
          </div>
          <div className="kpi-value tabular-nums">{formatCurrency(summary?.total_income || 0)}</div>
          <div className="kpi-meta">
            <DeltaBadge pct={summary?.prev_change_income_pct} />
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Filtered Expenses</span>
          </div>
          <div className="kpi-value tabular-nums">{formatCurrency(summary?.total_expense || 0)}</div>
          <div className="kpi-meta">
            <DeltaBadge pct={summary?.prev_change_expense_pct} invert />
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Net Cashflow</span>
          </div>
          <div
            className={`kpi-value tabular-nums ${
              Number(summary?.net_savings || 0) >= 0 ? 'text-positive' : 'text-negative'
            }`}
          >
            {formatCurrency(summary?.net_savings || 0, { signed: true })}
          </div>
          <div className="kpi-meta tabular-nums">
            Savings rate: <strong>{summary?.savings_rate ?? 0}%</strong>
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Avg Monthly Burn</span>
          </div>
          <div className="kpi-value tabular-nums">
            {formatCurrency(summary?.avg_monthly_spend || 0)}
          </div>
          <div className="kpi-meta tabular-nums">
            Top: <strong>{summary?.highest_spend_category || 'None'}</strong>
          </div>
        </div>
      </div>

      {/* Chart 1 & Chart 2 */}
      <div className="grid-asymmetric">
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Monthly Cashflow &amp; Net Trajectory</h3>
              <p className="card-subtitle">Income vs. Expense bars overlaid with Net Savings line</p>
            </div>
          </div>
          <div className="card-body" style={{ height: 310 }}>
            {loading && !analytics ? (
              <div className="text-muted">Loading chart...</div>
            ) : (
              <ResponsiveContainer width="100%" height="100%">
                <ComposedChart data={monthlyData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
                  <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
                  <XAxis dataKey="month" stroke="var(--chart-axis)" fontSize={11.5} />
                  <YAxis
                    stroke="var(--chart-axis)"
                    fontSize={11.5}
                    tickFormatter={formatCompactCurrency}
                  />
                  <Tooltip content={<CustomTooltip />} />
                  <Legend wrapperStyle={{ fontSize: 12 }} />
                  <Bar dataKey="Income" fill="#10b981" radius={[4, 4, 0, 0]} maxBarSize={26} />
                  <Bar dataKey="Expense" fill="#f43f5e" radius={[4, 4, 0, 0]} maxBarSize={26} />
                  <Line
                    type="monotone"
                    dataKey="Net"
                    stroke="#635bff"
                    strokeWidth={2.5}
                    dot={{ r: 3 }}
                  />
                </ComposedChart>
              </ResponsiveContainer>
            )}
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Spending by Category</h3>
              <p className="card-subtitle">Share of total outflow across expense categories</p>
            </div>
          </div>
          <div className="card-body" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 10, alignItems: 'center', minHeight: 310 }}>
            <div style={{ height: 240 }}>
              <ResponsiveContainer width="100%" height="100%">
                <PieChart>
                  <Pie
                    data={categoryData.slice(0, 7)}
                    dataKey="value"
                    nameKey="name"
                    innerRadius={56}
                    outerRadius={86}
                    paddingAngle={2}
                  >
                    {categoryData.slice(0, 7).map((_, idx) => (
                      <Cell key={idx} fill={CHART_COLORS[idx % CHART_COLORS.length]} />
                    ))}
                  </Pie>
                  <Tooltip content={<CustomTooltip />} />
                </PieChart>
              </ResponsiveContainer>
            </div>
            <div style={{ display: 'grid', gap: 8, fontSize: 12 }}>
              {categoryData.slice(0, 6).map((item, idx) => (
                <div key={item.name} style={{ display: 'grid', gap: 3 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8 }}>
                    <span style={{ display: 'flex', alignItems: 'center', gap: 6, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      <span
                        style={{
                          width: 8,
                          height: 8,
                          borderRadius: 99,
                          background: CHART_COLORS[idx % CHART_COLORS.length],
                          flexShrink: 0,
                        }}
                      />
                      {item.name}
                    </span>
                    <strong className="tabular-nums">{item.percentage}%</strong>
                  </div>
                  <div style={{ fontSize: 11, color: 'var(--text-muted)' }} className="tabular-nums">
                    {formatCurrency(item.value)} · {item.count} tx
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      {/* Chart 3: Cumulative Running Balance */}
      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">Cumulative Running Balance</h3>
            <p className="card-subtitle">Daily Decimal-exact cumulative net worth curve</p>
          </div>
        </div>
        <div className="card-body" style={{ height: 270 }}>
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={cumulativeData} margin={{ top: 8, right: 12, left: 0, bottom: 0 }}>
              <defs>
                <linearGradient id="axiomBalanceGrad" x1="0" y1="0" x2="0" y2="1">
                  <stop offset="5%" stopColor="#635bff" stopOpacity={0.35} />
                  <stop offset="95%" stopColor="#635bff" stopOpacity={0.02} />
                </linearGradient>
              </defs>
              <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
              <XAxis dataKey="date" stroke="var(--chart-axis)" fontSize={11} minTickGap={30} />
              <YAxis
                stroke="var(--chart-axis)"
                fontSize={11.5}
                tickFormatter={formatCompactCurrency}
              />
              <Tooltip content={<CustomTooltip />} />
              <Area
                type="monotone"
                dataKey="Balance"
                stroke="#635bff"
                strokeWidth={2.2}
                fill="url(#axiomBalanceGrad)"
              />
            </AreaChart>
          </ResponsiveContainer>
        </div>
      </div>

      {/* Chart 4 (Day of Week) & Chart 5 (Month-over-Month) */}
      <div className="grid-2">
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Day-of-Week Spend Profile</h3>
              <p className="card-subtitle">Total outflow distribution from Monday through Sunday</p>
            </div>
          </div>
          <div className="card-body" style={{ height: 270 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={dowData} margin={{ top: 8, right: 10, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
                <XAxis dataKey="day" stroke="var(--chart-axis)" fontSize={12} />
                <YAxis
                  stroke="var(--chart-axis)"
                  fontSize={11.5}
                  tickFormatter={formatCompactCurrency}
                />
                <Tooltip content={<CustomTooltip />} />
                <Bar dataKey="Spend" fill="#38bdf8" radius={[5, 5, 0, 0]} maxBarSize={36} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">Month-over-Month Comparison</h3>
              <p className="card-subtitle">Side-by-side category spend variance</p>
            </div>
            {analytics?.mom_comparison?.all_months?.length > 0 && (
              <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
                <select
                  className="select"
                  style={{ width: 112 }}
                  value={compareM1}
                  onChange={(e) => setCompareM1(e.target.value)}
                >
                  {analytics.mom_comparison.all_months.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
                <span className="text-muted">vs</span>
                <select
                  className="select"
                  style={{ width: 112 }}
                  value={compareM2}
                  onChange={(e) => setCompareM2(e.target.value)}
                >
                  {analytics.mom_comparison.all_months.map((m) => (
                    <option key={m} value={m}>
                      {m}
                    </option>
                  ))}
                </select>
              </div>
            )}
          </div>
          <div className="card-body" style={{ height: 270 }}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={momData} margin={{ top: 8, right: 10, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--chart-grid)" vertical={false} />
                <XAxis dataKey="category" stroke="var(--chart-axis)" fontSize={11} />
                <YAxis
                  stroke="var(--chart-axis)"
                  fontSize={11.5}
                  tickFormatter={formatCompactCurrency}
                />
                <Tooltip content={<CustomTooltip />} />
                <Legend wrapperStyle={{ fontSize: 12 }} />
                <Bar
                  dataKey={analytics?.mom_comparison?.m1 || 'M1'}
                  fill="#94a3b8"
                  radius={[4, 4, 0, 0]}
                  maxBarSize={22}
                />
                <Bar
                  dataKey={analytics?.mom_comparison?.m2 || 'M2'}
                  fill="#635bff"
                  radius={[4, 4, 0, 0]}
                  maxBarSize={22}
                />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>
      </div>

      {/* Burn-Rate & Daily Allowance Simulator */}
      <div className="card">
        <div className="card-header">
          <div>
            <h3 className="card-title">
              <Calculator size={16} style={{ color: 'var(--accent-hover)' }} />
              Burn-Rate &amp; Daily Allowance Simulator
            </h3>
            <p className="card-subtitle">
              Real-time Decimal projection against your live balance and current-month spend velocity
            </p>
          </div>
          {simResult && (
            <span
              className={`badge ${
                simResult.status === 'on_track'
                  ? 'badge-income'
                  : simResult.status === 'tight'
                    ? 'badge-warning'
                    : simResult.status === 'period_complete'
                      ? 'badge-info'
                      : 'badge-expense'
              }`}
            >
              {simResult.status.replace('_', ' ').toUpperCase()}
            </span>
          )}
        </div>
        <div className="card-body">
          <form
            onSubmit={(e) => {
              e.preventDefault();
              runSimulation();
            }}
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))',
              gap: 14,
              alignItems: 'end',
            }}
          >
            <div className="field">
              <label htmlFor="sim-savings">Target Savings Buffer ($)</label>
              <input
                id="sim-savings"
                className="input tabular-nums"
                type="number"
                step="0.01"
                min="0"
                value={simTargetSavings}
                onChange={(e) => setSimTargetSavings(e.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="sim-days">Days Remaining in Period</label>
              <input
                id="sim-days"
                className="input tabular-nums"
                type="number"
                min="0"
                max="365"
                value={simDaysLeft}
                onChange={(e) => setSimDaysLeft(e.target.value)}
              />
            </div>
            <button type="submit" className="btn btn-primary" disabled={simLoading}>
              {simLoading ? 'Calculating...' : 'Recalculate Projection'}
            </button>
          </form>

          {simResult && (
            <div className="sim-metric-grid">
              <div className="sim-metric">
                <span>Safe Daily Allowance</span>
                <strong
                  className={`tabular-nums ${
                    Number(simResult.per_day_allowance) > 0 ? 'text-positive' : 'text-negative'
                  }`}
                >
                  {formatCurrency(simResult.per_day_allowance)}/day
                </strong>
              </div>
              <div className="sim-metric">
                <span>Current Daily Burn Rate</span>
                <strong className="tabular-nums">
                  {formatCurrency(simResult.daily_burn_rate)}/day
                </strong>
              </div>
              <div className="sim-metric">
                <span>Projected Month Outflow</span>
                <strong className="tabular-nums">
                  {formatCurrency(simResult.projected_month_expenses)}
                </strong>
              </div>
              <div className="sim-metric">
                <span>Projected End Balance</span>
                <strong
                  className={`tabular-nums ${
                    Number(simResult.projected_end_balance) >= Number(simResult.target_savings)
                      ? 'text-positive'
                      : 'text-negative'
                  }`}
                >
                  {formatCurrency(simResult.projected_end_balance)}
                </strong>
              </div>
            </div>
          )}
        </div>
      </div>

      {/* Rule-Based Financial Insights */}
      {analytics?.insights?.length > 0 && (
        <div className="card">
          <div className="card-header">
            <div>
              <h3 className="card-title">
                <Lightbulb size={16} style={{ color: 'var(--warning)' }} />
                Automated Financial Insights
              </h3>
              <p className="card-subtitle">Deterministic server-side heuristics computed from your filtered ledger</p>
            </div>
          </div>
          <div className="card-body">
            <div className="insight-grid">
              {analytics.insights.map((ins, idx) => (
                <div key={idx} className={`insight-card ${ins.severity}`}>
                  <h4>{ins.title}</h4>
                  <p>{ins.text}</p>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
