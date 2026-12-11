import React, { useState } from 'react';
import {
  Activity,
  ArrowRight,
  Fingerprint,
  Lock,
  Moon,
  ShieldCheck,
  Sparkles,
  Sun,
} from 'lucide-react';
import { api } from '../api.js';

export default function AuthScreen({ onAuthenticated, theme, onToggleTheme }) {
  const [mode, setMode] = useState('login');
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [demoLoading, setDemoLoading] = useState(false);

  async function handleSubmit(e) {
    e.preventDefault();
    setError('');
    setLoading(true);
    try {
      const res =
        mode === 'login'
          ? await api.login(username, password)
          : await api.register(username, password);
      onAuthenticated(res.user, mode === 'register' ? 'Account created & signed in.' : 'Signed in.');
    } catch (err) {
      setError(err.message || 'Authentication failed.');
    } finally {
      setLoading(false);
    }
  }

  async function handleDemo() {
    setError('');
    setDemoLoading(true);
    try {
      const res = await api.launchDemo();
      onAuthenticated(res.user, 'Sandbox ready: 12 months of sample data loaded.');
    } catch (err) {
      setError(err.message || 'Could not open the demo sandbox.');
    } finally {
      setDemoLoading(false);
    }
  }

  return (
    <div className="auth-page">
      <section className="auth-hero">
        <div>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <div className="brand">
              <span className="brand-mark">
                <Activity size={17} />
              </span>
              <span>Axiom</span>
              <span className="sandbox-badge">v2.0</span>
            </div>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={onToggleTheme}
              aria-label="Toggle theme"
            >
              {theme === 'dark' ? <Sun size={14} /> : <Moon size={14} />}
              {theme === 'dark' ? 'Light' : 'Dark'}
            </button>
          </div>

          <h1>A personal ledger that gets every cent right.</h1>
          <p>
            Fixed-point Decimal accounting, retry-safe writes, duplicate-proof statement imports,
            and burn-rate projections. Built on FastAPI and PostgreSQL.
          </p>

          <div className="feature-list">
            <div className="feature-item">
              <ShieldCheck size={18} className="feature-icon" />
              <div>
                <strong>Zero-drift Decimal precision</strong>
                <span>Amounts are stored as NUMERIC(12,2) and computed with Decimal, never floats.</span>
              </div>
            </div>
            <div className="feature-item">
              <Fingerprint size={18} className="feature-icon" />
              <div>
                <strong>Idempotent writes &amp; SHA-256 statement deduplication</strong>
                <span>Safe retries with Idempotency-Key replay and duplicate-proof bank imports.</span>
              </div>
            </div>
            <div className="feature-item">
              <Lock size={18} className="feature-icon" />
              <div>
                <strong>Isolated multi-tenant sessions</strong>
                <span>Bcrypt password hashing with signed HttpOnly JWT cookies and strict user scoping.</span>
              </div>
            </div>
          </div>
        </div>

        <div style={{ fontSize: 12, color: 'var(--text-muted)' }}>
          FastAPI + SQLAlchemy 2.x + PostgreSQL (Supabase) · React 18 + Recharts
        </div>
      </section>

      <section className="auth-panel">
        <div className="auth-card">
          <div className="demo-callout">
            <p className="demo-callout-title">
              <Sparkles size={15} style={{ color: 'var(--accent-hover)' }} />
              Try it without signing up
            </p>
            <p className="demo-callout-desc">
              Opens a private workspace seeded with 12 months of sample transactions. Edit anything;
              it is yours alone and is deleted after 24 hours.
            </p>
            <button
              type="button"
              className="btn btn-primary btn-lg"
              style={{ width: '100%' }}
              onClick={handleDemo}
              disabled={demoLoading || loading}
            >
              {demoLoading ? 'Preparing your sandbox...' : 'Open demo sandbox'}
              <ArrowRight size={15} />
            </button>
          </div>

          <div className="divider">or continue with account</div>

          <div className="nav-tabs" style={{ width: '100%', marginBottom: 18 }}>
            <button
              type="button"
              className={`nav-tab ${mode === 'login' ? 'active' : ''}`}
              style={{ flex: 1, justifyContent: 'center' }}
              onClick={() => {
                setMode('login');
                setError('');
              }}
            >
              Sign in
            </button>
            <button
              type="button"
              className={`nav-tab ${mode === 'register' ? 'active' : ''}`}
              style={{ flex: 1, justifyContent: 'center' }}
              onClick={() => {
                setMode('register');
                setError('');
              }}
            >
              Create account
            </button>
          </div>

          <form onSubmit={handleSubmit} style={{ display: 'grid', gap: 14 }}>
            <div className="field">
              <label htmlFor="auth-username">Username</label>
              <input
                id="auth-username"
                className="input"
                type="text"
                placeholder="e.g. alex_finance"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                required
                minLength={3}
                maxLength={50}
                autoComplete="username"
              />
            </div>

            <div className="field">
              <label htmlFor="auth-password">Password</label>
              <input
                id="auth-password"
                className="input"
                type="password"
                placeholder={mode === 'register' ? 'At least 8 characters' : 'Enter your password'}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                required
                minLength={mode === 'register' ? 8 : 1}
                maxLength={72}
                autoComplete={mode === 'register' ? 'new-password' : 'current-password'}
              />
            </div>

            {error && (
              <div
                role="alert"
                style={{
                  fontSize: 12.5,
                  color: 'var(--negative)',
                  background: 'var(--negative-soft)',
                  padding: '9px 12px',
                  borderRadius: 8,
                }}
              >
                {error}
              </div>
            )}

            <button
              type="submit"
              className="btn btn-secondary btn-lg"
              style={{ width: '100%' }}
              disabled={loading || demoLoading}
            >
              {loading
                ? mode === 'login'
                  ? 'Signing in...'
                  : 'Creating account...'
                : mode === 'login'
                  ? 'Sign in'
                  : 'Create account'}
            </button>
          </form>
        </div>
      </section>
    </div>
  );
}
