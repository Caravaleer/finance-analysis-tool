import React, { Suspense, lazy, useCallback, useEffect, useState } from 'react';
import {
  Activity,
  BarChart3,
  BookOpen,
  LogOut,
  Moon,
  Sun,
  User as UserIcon,
} from 'lucide-react';
import { api, onUnauthorized } from './api.js';
import AuthScreen from './components/AuthScreen.jsx';
import LedgerTab from './components/LedgerTab.jsx';
// Recharts is ~400 kB; load it only when the Analytics tab is opened.
const AnalyticsTab = lazy(() => import('./components/AnalyticsTab.jsx'));

export default function App() {
  const [user, setUser] = useState(null);
  const [authChecked, setAuthChecked] = useState(false);
  const [activeTab, setActiveTab] = useState('ledger');
  const [theme, setTheme] = useState(() => {
    try {
      return localStorage.getItem('axiom_theme') || 'dark';
    } catch {
      return 'dark';
    }
  });
  const [toasts, setToasts] = useState([]);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    try {
      localStorage.setItem('axiom_theme', theme);
    } catch {
      // Ignore storage errors
    }
  }, [theme]);

  const notify = useCallback((message, variant = 'info') => {
    const id = `${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    setToasts((prev) => [...prev.slice(-3), { id, message, variant }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4200);
  }, []);

  useEffect(() => {
    let active = true;
    api
      .me()
      .then((u) => {
        if (active) setUser(u);
      })
      .catch(() => {
        if (active) setUser(null);
      })
      .finally(() => {
        if (active) setAuthChecked(true);
      });
    return () => {
      active = false;
    };
  }, []);

  function toggleTheme() {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  }

  useEffect(() => {
    onUnauthorized(() => {
      setUser((current) => {
        if (current) notify('Your session has ended. Please sign in again.', 'info');
        return null;
      });
    });
    return () => onUnauthorized(null);
  }, [notify]);

  async function handleLogout() {
    try {
      await api.logout();
    } catch {
      // The cookie is HttpOnly; if the request fails it simply expires on its own.
    }
    setUser(null);
    setActiveTab('ledger');
    notify('Signed out.', 'info');
  }

  if (!authChecked) {
    return (
      <div
        style={{
          minHeight: '100vh',
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: 'var(--text-secondary)',
          fontSize: 14,
        }}
      >
        Initializing Axiom workspace...
      </div>
    );
  }

  if (!user) {
    return (
      <>
        <AuthScreen
          theme={theme}
          onToggleTheme={toggleTheme}
          onAuthenticated={(u, msg) => {
            setUser(u);
            if (msg) notify(msg, 'success');
          }}
        />
        <div className="toast-stack">
          {toasts.map((t) => (
            <div key={t.id} className={`toast ${t.variant}`}>
              {t.message}
            </div>
          ))}
        </div>
      </>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="topbar-inner">
          <div className="brand">
            <span className="brand-mark">
              <Activity size={16} />
            </span>
            <span>Axiom</span>
            {user.is_demo && <span className="sandbox-badge">Demo sandbox</span>}
          </div>

          <nav className="nav-tabs" aria-label="Primary sections">
            <button
              type="button"
              className={`nav-tab ${activeTab === 'ledger' ? 'active' : ''}`}
              onClick={() => setActiveTab('ledger')}
            >
              <BookOpen size={14} />
              Ledger
            </button>
            <button
              type="button"
              className={`nav-tab ${activeTab === 'analytics' ? 'active' : ''}`}
              onClick={() => setActiveTab('analytics')}
            >
              <BarChart3 size={14} />
              Analytics
            </button>
          </nav>

          <div className="topbar-actions">
            <span className="user-pill">
              <UserIcon size={13} />
              {user.username}
            </span>
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              onClick={toggleTheme}
              aria-label="Toggle color theme"
            >
              {theme === 'dark' ? <Sun size={14} /> : <Moon size={14} />}
            </button>
            <button type="button" className="btn btn-ghost btn-sm" onClick={handleLogout}>
              <LogOut size={14} />
              Sign out
            </button>
          </div>
        </div>
      </header>

      <main className="main-container">
        {activeTab === 'ledger' ? (
          <LedgerTab notify={notify} />
        ) : (
          <Suspense fallback={<div className="card" style={{ padding: 24 }}>Loading analytics…</div>}>
            <AnalyticsTab notify={notify} />
          </Suspense>
        )}
      </main>

      <div className="toast-stack">
        {toasts.map((t) => (
          <div key={t.id} className={`toast ${t.variant}`}>
            {t.message}
          </div>
        ))}
      </div>
    </div>
  );
}
