import React, { useCallback, useEffect, useRef, useState } from 'react';
import {
  ArrowDownLeft,
  ArrowUpRight,
  Check,
  ChevronLeft,
  ChevronRight,
  Download,
  Edit3,
  FileSpreadsheet,
  Layers,
  Plus,
  Search,
  Trash2,
  Upload,
  Wallet,
  X,
} from 'lucide-react';
import { api, generateIdempotencyKey } from '../api.js';
import { formatCurrency, todayISO } from '../format.js';

const SUGGESTED_CATEGORIES = [
  'Salary & Payroll',
  'Advisory & Consulting',
  'Rent & Housing',
  'Groceries & Market',
  'Dining & Coffee',
  'Utilities & Internet',
  'Cloud & Subscriptions',
  'Transit & Fuel',
  'Shopping & Gear',
  'Health & Fitness',
  'Entertainment',
];

const AMOUNT_PATTERN = /^(?!0+(\.0{1,2})?$)\d{1,10}(\.\d{1,2})?$/;

function createEmptyRow() {
  return {
    key: Math.random().toString(36).slice(2, 10),
    date: todayISO(),
    category: '',
    amount: '',
    type: 'expense',
  };
}

export default function LedgerTab({ notify }) {
  const [data, setData] = useState(null);
  const [categories, setCategories] = useState([]);
  const [loading, setLoading] = useState(true);

  // Filters & pagination
  const [page, setPage] = useState(1);
  const [perPage, setPerPage] = useState(20);
  const [search, setSearch] = useState('');
  const [debouncedSearch, setDebouncedSearch] = useState('');
  const [typeFilter, setTypeFilter] = useState('all');
  const [categoryFilter, setCategoryFilter] = useState('');

  // Composer mode: 'single' | 'batch'
  const [composerMode, setComposerMode] = useState('single');
  const [singleForm, setSingleForm] = useState({
    date: todayISO(),
    category: '',
    amount: '',
    type: 'expense',
  });
  const [batchRows, setBatchRows] = useState([createEmptyRow(), createEmptyRow()]);
  const [submitting, setSubmitting] = useState(false);
  const [lastIdemKey, setLastIdemKey] = useState('');

  // Inline edit state
  const [editingId, setEditingId] = useState(null);
  const [editDraft, setEditDraft] = useState({ date: '', category: '', amount: '', type: 'expense' });
  const [savingEdit, setSavingEdit] = useState(false);

  // Statement import
  const fileInputRef = useRef(null);

  // One Idempotency-Key per logical submission: kept across retries of an
  // unchanged form (so a timed-out request is never double-applied) and
  // discarded once the write succeeds or the user edits the form.
  const singleKeyRef = useRef(null);
  const batchKeyRef = useRef(null);
  useEffect(() => {
    singleKeyRef.current = null;
  }, [singleForm]);
  useEffect(() => {
    batchKeyRef.current = null;
  }, [batchRows]);
  const [dragging, setDragging] = useState(false);
  const [importing, setImporting] = useState(false);
  const [importSummary, setImportSummary] = useState(null);

  useEffect(() => {
    const timer = setTimeout(() => {
      setDebouncedSearch(search);
      setPage(1);
    }, 220);
    return () => clearTimeout(timer);
  }, [search]);

  const fetchLedger = useCallback(async () => {
    setLoading(true);
    try {
      const [txRes, cats] = await Promise.all([
        api.listTransactions({
          page,
          per_page: perPage,
          search: debouncedSearch || undefined,
          type: typeFilter,
          category: categoryFilter || undefined,
        }),
        api.getCategories(),
      ]);
      setData(txRes);
      setCategories(cats);
    } catch (err) {
      notify(err.message || 'Failed to load ledger.', 'error');
    } finally {
      setLoading(false);
    }
  }, [page, perPage, debouncedSearch, typeFilter, categoryFilter, notify]);

  useEffect(() => {
    fetchLedger();
  }, [fetchLedger]);

  async function handleSingleSubmit(e) {
    e.preventDefault();
    if (!AMOUNT_PATTERN.test(singleForm.amount.trim())) {
      notify('Amount must be a positive number with at most 2 decimal places.', 'error');
      return;
    }
    setSubmitting(true);
    singleKeyRef.current ??= generateIdempotencyKey();
    const key = singleKeyRef.current;
    try {
      await api.createTransaction(
        {
          date: singleForm.date,
          category: singleForm.category.trim(),
          amount: singleForm.amount,
          type: singleForm.type,
        },
        key
      );
      setLastIdemKey(key);
      setSingleForm({ date: singleForm.date, category: '', amount: '', type: singleForm.type });
      notify('Transaction recorded.', 'success');
      fetchLedger();
    } catch (err) {
      notify(err.message || 'Could not record transaction.', 'error');
    } finally {
      setSubmitting(false);
    }
  }

  async function handleBatchSubmit(e) {
    e.preventDefault();
    // Untouched rows are ignored; half-filled rows are an error rather than
    // being dropped silently from a financial batch.
    const filledRows = batchRows.filter((r) => r.category.trim() || r.amount.trim());
    const invalidIndex = filledRows.findIndex(
      (r) => !r.date || !r.category.trim() || !AMOUNT_PATTERN.test(r.amount.trim())
    );
    if (filledRows.length === 0) {
      notify('Enter at least one row with a category and a positive amount.', 'error');
      return;
    }
    if (invalidIndex !== -1) {
      notify(
        `Row ${batchRows.indexOf(filledRows[invalidIndex]) + 1} needs a date, category, and an amount with at most 2 decimals.`,
        'error'
      );
      return;
    }
    const validRows = filledRows.map((r) => ({
      date: r.date,
      category: r.category.trim(),
      amount: r.amount.trim(),
      type: r.type,
    }));

    setSubmitting(true);
    batchKeyRef.current ??= generateIdempotencyKey();
    const key = batchKeyRef.current;
    try {
      const res = await api.batchCreateTransactions(validRows, key);
      setLastIdemKey(key);
      setBatchRows([createEmptyRow(), createEmptyRow()]);
      notify(`Batch committed: ${res.inserted_count} transactions added.`, 'success');
      fetchLedger();
    } catch (err) {
      notify(err.message || 'Batch submission failed.', 'error');
    } finally {
      setSubmitting(false);
    }
  }

  function updateBatchRow(key, field, value) {
    setBatchRows((rows) => rows.map((r) => (r.key === key ? { ...r, [field]: value } : r)));
  }

  function removeBatchRow(key) {
    setBatchRows((rows) => (rows.length > 1 ? rows.filter((r) => r.key !== key) : rows));
  }

  async function handleFileUpload(file) {
    if (!file) return;
    setImporting(true);
    setImportSummary(null);
    try {
      const res = await api.importStatement(file);
      setImportSummary(res);
      notify(
        `Statement processed: ${res.inserted_count} imported, ${res.skipped_duplicates} duplicates skipped` +
          (res.skipped_invalid ? `, ${res.skipped_invalid} unreadable rows.` : '.'),
        'success'
      );
      fetchLedger();
    } catch (err) {
      notify(err.message || 'Statement import failed.', 'error');
    } finally {
      setImporting(false);
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  }

  async function handleExport(format) {
    try {
      await api.downloadExport(format);
      notify(`Exported ledger as ${format.toUpperCase()}.`, 'info');
    } catch (err) {
      notify(err.message || 'Export failed.', 'error');
    }
  }

  function startEdit(tx) {
    setEditingId(tx.id);
    setEditDraft({
      date: tx.date,
      category: tx.category,
      amount: String(tx.amount),
      type: tx.type,
    });
  }

  async function saveEdit(id) {
    setSavingEdit(true);
    try {
      await api.updateTransaction(id, {
        date: editDraft.date,
        category: editDraft.category.trim(),
        amount: editDraft.amount,
        type: editDraft.type,
      });
      setEditingId(null);
      notify('Transaction updated.', 'success');
      fetchLedger();
    } catch (err) {
      notify(err.message || 'Update failed.', 'error');
    } finally {
      setSavingEdit(false);
    }
  }

  async function handleDelete(id) {
    try {
      await api.deleteTransaction(id);
      notify('Transaction deleted.', 'info');
      fetchLedger();
    } catch (err) {
      notify(err.message || 'Delete failed.', 'error');
    }
  }

  const globalIncome = Number(data?.global_income || 0);
  const globalExpense = Number(data?.global_expense || 0);
  const globalBalance = Number(data?.global_balance || 0);
  const savingsRate = globalIncome > 0 ? ((globalBalance / globalIncome) * 100).toFixed(1) : '0.0';

  return (
    <div className="stack-20">
      {/* Global KPI Strip */}
      <div className="kpi-grid">
        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Net Ledger Balance</span>
            <Wallet size={15} />
          </div>
          <div
            className={`kpi-value tabular-nums ${
              globalBalance >= 0 ? 'text-positive' : 'text-negative'
            }`}
          >
            {formatCurrency(globalBalance)}
          </div>
          <div className="kpi-meta tabular-nums">
            {data ? `${data.total_records} total entries` : 'Loading ledger...'}
          </div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Cumulative Inflow</span>
            <ArrowDownLeft size={15} style={{ color: 'var(--positive)' }} />
          </div>
          <div className="kpi-value tabular-nums">{formatCurrency(globalIncome)}</div>
          <div className="kpi-meta">Exact NUMERIC(12,2) credits</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Cumulative Outflow</span>
            <ArrowUpRight size={15} style={{ color: 'var(--negative)' }} />
          </div>
          <div className="kpi-value tabular-nums">{formatCurrency(globalExpense)}</div>
          <div className="kpi-meta">All debits across ledger</div>
        </div>

        <div className="kpi-card">
          <div className="kpi-label-row">
            <span>Lifetime Savings Rate</span>
            <Layers size={15} style={{ color: 'var(--accent-hover)' }} />
          </div>
          <div className="kpi-value tabular-nums">{savingsRate}%</div>
          <div className="kpi-meta">Net balance / total income</div>
        </div>
      </div>

      {/* Composer + Statement Import */}
      <div className="grid-asymmetric">
        {/* Quick Add & Batch Composer */}
        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">
                <Plus size={16} style={{ color: 'var(--accent-hover)' }} />
                Ledger Entry Composer
              </h2>
              <p className="card-subtitle">
                Every write sends a unique <code className="mono">Idempotency-Key</code> UUID to prevent duplicate postings.
              </p>
            </div>
            <div className="nav-tabs">
              <button
                type="button"
                className={`nav-tab ${composerMode === 'single' ? 'active' : ''}`}
                onClick={() => setComposerMode('single')}
              >
                Quick Add
              </button>
              <button
                type="button"
                className={`nav-tab ${composerMode === 'batch' ? 'active' : ''}`}
                onClick={() => setComposerMode('batch')}
              >
                Multi-Row Batch
              </button>
            </div>
          </div>

          <div className="card-body">
            <datalist id="axiom-categories">
              {[...new Set([...SUGGESTED_CATEGORIES, ...categories])].map((c) => (
                <option key={c} value={c} />
              ))}
            </datalist>

            {composerMode === 'single' ? (
              <form
                onSubmit={handleSingleSubmit}
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'repeat(auto-fit, minmax(140px, 1fr))',
                  gap: 12,
                  alignItems: 'end',
                }}
              >
                <div className="field">
                  <label htmlFor="tx-date">Date</label>
                  <input
                    id="tx-date"
                    className="input"
                    type="date"
                    value={singleForm.date}
                    onChange={(e) => setSingleForm({ ...singleForm, date: e.target.value })}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="tx-category">Category</label>
                  <input
                    id="tx-category"
                    className="input"
                    list="axiom-categories"
                    placeholder="e.g. Groceries & Market"
                    value={singleForm.category}
                    onChange={(e) => setSingleForm({ ...singleForm, category: e.target.value })}
                    required
                    maxLength={50}
                  />
                </div>
                <div className="field">
                  <label htmlFor="tx-amount">Amount ($)</label>
                  <input
                    id="tx-amount"
                    className="input tabular-nums"
                    type="number"
                    step="0.01"
                    min="0.01"
                    placeholder="0.00"
                    value={singleForm.amount}
                    onChange={(e) => setSingleForm({ ...singleForm, amount: e.target.value })}
                    required
                  />
                </div>
                <div className="field">
                  <label htmlFor="tx-type">Type</label>
                  <select
                    id="tx-type"
                    className="select"
                    value={singleForm.type}
                    onChange={(e) => setSingleForm({ ...singleForm, type: e.target.value })}
                  >
                    <option value="expense">Expense</option>
                    <option value="income">Income</option>
                  </select>
                </div>
                <button type="submit" className="btn btn-primary" disabled={submitting}>
                  <Plus size={14} />
                  {submitting ? 'Posting...' : 'Record Entry'}
                </button>
              </form>
            ) : (
              <form onSubmit={handleBatchSubmit} className="stack-20" style={{ gap: 12 }}>
                <div style={{ display: 'grid', gap: 8 }}>
                  {batchRows.map((row) => (
                    <div
                      key={row.key}
                      style={{
                        display: 'grid',
                        gridTemplateColumns: '130px 1.4fr 110px 105px 34px',
                        gap: 8,
                        alignItems: 'center',
                      }}
                    >
                      <input
                        className="input"
                        type="date"
                        value={row.date}
                        onChange={(e) => updateBatchRow(row.key, 'date', e.target.value)}
                        required
                      />
                      <input
                        className="input"
                        list="axiom-categories"
                        placeholder="Category"
                        value={row.category}
                        onChange={(e) => updateBatchRow(row.key, 'category', e.target.value)}
                        maxLength={50}
                      />
                      <input
                        className="input tabular-nums"
                        type="number"
                        step="0.01"
                        min="0.01"
                        placeholder="0.00"
                        value={row.amount}
                        onChange={(e) => updateBatchRow(row.key, 'amount', e.target.value)}
                      />
                      <select
                        className="select"
                        value={row.type}
                        onChange={(e) => updateBatchRow(row.key, 'type', e.target.value)}
                      >
                        <option value="expense">Expense</option>
                        <option value="income">Income</option>
                      </select>
                      <button
                        type="button"
                        className="btn btn-danger-ghost"
                        onClick={() => removeBatchRow(row.key)}
                        aria-label="Remove row"
                      >
                        <X size={15} />
                      </button>
                    </div>
                  ))}
                </div>
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 10 }}>
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => setBatchRows((r) => [...r, createEmptyRow()])}
                  >
                    <Plus size={13} />
                    Add Row
                  </button>
                  <button type="submit" className="btn btn-primary" disabled={submitting}>
                    {submitting ? 'Committing Batch...' : `Commit ${batchRows.length} Rows`}
                  </button>
                </div>
              </form>
            )}

            {lastIdemKey && (
              <div
                style={{
                  marginTop: 12,
                  fontSize: 11.5,
                  color: 'var(--text-muted)',
                  display: 'flex',
                  alignItems: 'center',
                  gap: 6,
                }}
              >
                <span className="badge badge-neutral mono">Idempotency-Key: {lastIdemKey.slice(0, 18)}…</span>
                <span>Verified &amp; persisted</span>
              </div>
            )}
          </div>
        </div>

        {/* Bank Statement Importer & Export */}
        <div className="card">
          <div className="card-header">
            <div>
              <h2 className="card-title">
                <FileSpreadsheet size={16} style={{ color: 'var(--positive)' }} />
                Statement Import &amp; Export
              </h2>
              <p className="card-subtitle">
                In-memory CSV/XLS/XLSX ingestion with SHA-256 deduplication.
              </p>
            </div>
            <div style={{ display: 'flex', gap: 6 }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => handleExport('csv')}
              >
                <Download size={13} />
                CSV
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => handleExport('xlsx')}
              >
                <Download size={13} />
                Excel
              </button>
            </div>
          </div>

          <div className="card-body">
            <input
              ref={fileInputRef}
              type="file"
              accept=".csv,.xls,.xlsx"
              style={{ display: 'none' }}
              onChange={(e) => handleFileUpload(e.target.files?.[0])}
            />
            <div
              className={`dropzone ${dragging ? 'dragging' : ''}`}
              onClick={() => fileInputRef.current?.click()}
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                handleFileUpload(e.dataTransfer.files?.[0]);
              }}
            >
              <Upload size={20} style={{ color: 'var(--accent-hover)', marginBottom: 6 }} />
              <div style={{ fontSize: 13, fontWeight: 600 }}>
                {importing ? 'Fingerprinting & importing rows...' : 'Drop bank statement or click to browse'}
              </div>
              <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 3 }}>
                Supports <code className="mono">.csv</code>, <code className="mono">.xlsx</code>,{' '}
                <code className="mono">.xls</code> (Bank Narration or Standard format)
              </div>
            </div>

            {importSummary && (
              <div
                style={{
                  marginTop: 12,
                  display: 'flex',
                  alignItems: 'center',
                  justifyContent: 'space-between',
                  gap: 8,
                  padding: '10px 12px',
                  borderRadius: 8,
                  background: 'var(--bg-page)',
                  border: '1px solid var(--border-subtle)',
                  fontSize: 12.5,
                }}
              >
                <span className="badge badge-income tabular-nums">
                  +{importSummary.inserted_count} Imported
                </span>
                <span className="badge badge-warning tabular-nums">
                  {importSummary.skipped_duplicates} Duplicates Skipped
                </span>
                {importSummary.skipped_invalid > 0 && (
                  <span className="badge badge-warning tabular-nums">
                    {importSummary.skipped_invalid} Unreadable Rows
                  </span>
                )}
                <span className="text-muted tabular-nums">{importSummary.total_rows} rows in file</span>
              </div>
            )}
          </div>
        </div>
      </div>

      {/* Paginated Searchable Ledger Table */}
      <div className="card">
        <div className="card-header">
          <div>
            <h2 className="card-title">Transaction Ledger</h2>
            <p className="card-subtitle tabular-nums">
              {data
                ? `Showing ${data.items.length} of ${data.total_count} matching entries`
                : 'Loading...'}
            </p>
          </div>

          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8, alignItems: 'center' }}>
            <div style={{ position: 'relative', width: 210 }}>
              <Search
                size={14}
                style={{
                  position: 'absolute',
                  left: 10,
                  top: '50%',
                  transform: 'translateY(-50%)',
                  color: 'var(--text-muted)',
                }}
              />
              <input
                className="input"
                style={{ paddingLeft: 32 }}
                placeholder="Search category..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
            </div>

            <select
              className="select"
              style={{ width: 125 }}
              value={typeFilter}
              onChange={(e) => {
                setTypeFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="all">All Types</option>
              <option value="income">Income</option>
              <option value="expense">Expense</option>
            </select>

            <select
              className="select"
              style={{ width: 175 }}
              value={categoryFilter}
              onChange={(e) => {
                setCategoryFilter(e.target.value);
                setPage(1);
              }}
            >
              <option value="">All Categories</option>
              {categories.map((cat) => (
                <option key={cat} value={cat}>
                  {cat}
                </option>
              ))}
            </select>

            <select
              className="select"
              style={{ width: 95 }}
              value={perPage}
              onChange={(e) => {
                setPerPage(Number(e.target.value));
                setPage(1);
              }}
            >
              <option value={10}>10 / pg</option>
              <option value={20}>20 / pg</option>
              <option value={50}>50 / pg</option>
            </select>
          </div>
        </div>

        <div className="table-wrap">
          <table className="data-table">
            <thead>
              <tr>
                <th>Date</th>
                <th>Category</th>
                <th>Type</th>
                <th className="text-right">Amount</th>
                <th className="text-right" style={{ width: 110 }}>
                  Actions
                </th>
              </tr>
            </thead>
            <tbody>
              {loading && !data ? (
                <tr>
                  <td colSpan={5} style={{ textAlign: 'center', padding: 36, color: 'var(--text-muted)' }}>
                    Loading ledger entries...
                  </td>
                </tr>
              ) : !data || data.items.length === 0 ? (
                <tr>
                  <td colSpan={5} style={{ textAlign: 'center', padding: 36, color: 'var(--text-muted)' }}>
                    No transactions match the current filters. Add an entry above or import a statement.
                  </td>
                </tr>
              ) : (
                data.items.map((tx) => {
                  const isEditing = editingId === tx.id;
                  return (
                    <tr key={tx.id}>
                      <td className="tabular-nums mono" style={{ fontSize: 12.5 }}>
                        {isEditing ? (
                          <input
                            className="input"
                            type="date"
                            value={editDraft.date}
                            onChange={(e) => setEditDraft({ ...editDraft, date: e.target.value })}
                          />
                        ) : (
                          tx.date
                        )}
                      </td>
                      <td style={{ fontWeight: 500 }}>
                        {isEditing ? (
                          <input
                            className="input"
                            value={editDraft.category}
                            onChange={(e) =>
                              setEditDraft({ ...editDraft, category: e.target.value })
                            }
                            maxLength={50}
                          />
                        ) : (
                          tx.category
                        )}
                      </td>
                      <td>
                        {isEditing ? (
                          <select
                            className="select"
                            value={editDraft.type}
                            onChange={(e) => setEditDraft({ ...editDraft, type: e.target.value })}
                          >
                            <option value="expense">Expense</option>
                            <option value="income">Income</option>
                          </select>
                        ) : (
                          <span
                            className={`badge ${
                              tx.type === 'income' ? 'badge-income' : 'badge-expense'
                            }`}
                          >
                            {tx.type === 'income' ? 'Income' : 'Expense'}
                          </span>
                        )}
                      </td>
                      <td
                        className={`text-right tabular-nums mono ${
                          tx.type === 'income' ? 'text-positive' : ''
                        }`}
                        style={{ fontWeight: 600 }}
                      >
                        {isEditing ? (
                          <input
                            className="input tabular-nums"
                            type="number"
                            step="0.01"
                            min="0.01"
                            value={editDraft.amount}
                            onChange={(e) => setEditDraft({ ...editDraft, amount: e.target.value })}
                          />
                        ) : (
                          `${tx.type === 'income' ? '+' : '-'}${formatCurrency(tx.amount)}`
                        )}
                      </td>
                      <td className="text-right">
                        {isEditing ? (
                          <div style={{ display: 'inline-flex', gap: 4 }}>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={savingEdit}
                              onClick={() => saveEdit(tx.id)}
                              aria-label="Save edit"
                            >
                              <Check size={13} />
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => setEditingId(null)}
                              aria-label="Cancel edit"
                            >
                              <X size={13} />
                            </button>
                          </div>
                        ) : (
                          <div style={{ display: 'inline-flex', gap: 2 }}>
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => startEdit(tx)}
                              aria-label="Edit transaction"
                            >
                              <Edit3 size={14} />
                            </button>
                            <button
                              type="button"
                              className="btn btn-danger-ghost"
                              onClick={() => handleDelete(tx.id)}
                              aria-label="Delete transaction"
                            >
                              <Trash2 size={14} />
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })
              )}
            </tbody>
          </table>
        </div>

        {/* Pagination Footer */}
        {data && data.total_pages > 1 && (
          <div
            style={{
              padding: '12px 20px',
              borderTop: '1px solid var(--border-subtle)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'space-between',
              fontSize: 12.5,
              color: 'var(--text-secondary)',
            }}
          >
            <span className="tabular-nums">
              Page {data.page} of {data.total_pages}
            </span>
            <div style={{ display: 'flex', gap: 8 }}>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={data.page <= 1}
                onClick={() => setPage((p) => Math.max(1, p - 1))}
              >
                <ChevronLeft size={14} />
                Prev
              </button>
              <button
                type="button"
                className="btn btn-secondary btn-sm"
                disabled={data.page >= data.total_pages}
                onClick={() => setPage((p) => Math.min(data.total_pages, p + 1))}
              >
                Next
                <ChevronRight size={14} />
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
