// Authentication rides on the HttpOnly session cookie set by the API. The SPA is
// served from the same origin (Vercel routes / Vite proxy), so the token never
// needs to be readable from JavaScript, which keeps it out of reach of XSS.

export function generateIdempotencyKey() {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return `idem_${Date.now()}_${Math.random().toString(16).slice(2, 12)}`;
}

let unauthorizedHandler = null;

/** Register a callback for 401s on authenticated calls (expired session, purged sandbox). */
export function onUnauthorized(handler) {
  unauthorizedHandler = handler;
}

export class ApiError extends Error {
  constructor(message, { status, code, type, param, requestId } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.code = code;
    this.type = type;
    this.param = param;
    this.requestId = requestId;
  }
}

const RETRYABLE_STATUS = new Set([502, 503, 504]);
const RETRY_DELAYS_MS = [300, 1200];

function sleep(ms) {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchWithRetry(path, init) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      const res = await fetch(path, init);
      if (!RETRYABLE_STATUS.has(res.status) || attempt >= RETRY_DELAYS_MS.length) return res;
    } catch (err) {
      if (attempt >= RETRY_DELAYS_MS.length) throw err;
    }
    // Full jitter keeps simultaneous clients from retrying in lockstep.
    await sleep(Math.random() * RETRY_DELAYS_MS[attempt]);
  }
}

async function request(path, options = {}) {
  const { method = 'GET', body, headers = {}, idempotencyKey, isFormData = false } = options;

  const finalHeaders = { ...headers };
  if (!isFormData && body !== undefined) {
    finalHeaders['Content-Type'] = 'application/json';
  }
  if (idempotencyKey) {
    finalHeaders['Idempotency-Key'] = idempotencyKey;
  }

  const init = {
    method,
    headers: finalHeaders,
    credentials: 'include',
    body: body === undefined ? undefined : isFormData ? body : JSON.stringify(body),
  };
  // Only requests carrying an Idempotency-Key are safe to resend automatically:
  // the server replays the original result instead of writing twice.
  const res = idempotencyKey ? await fetchWithRetry(path, init) : await fetch(path, init);

  const contentType = res.headers.get('content-type') || '';
  const isJson = contentType.includes('application/json');
  const data = isJson ? await res.json().catch(() => null) : null;

  if (!res.ok) {
    const errObj = data?.error || {};
    if (res.status === 401 && !path.startsWith('/api/v1/auth/') && unauthorizedHandler) {
      unauthorizedHandler();
    }
    throw new ApiError(errObj.message || `Request failed (${res.status})`, {
      status: res.status,
      code: errObj.code || 'request_failed',
      type: errObj.type || 'api_error',
      param: errObj.param || null,
      requestId: errObj.request_id || res.headers.get('x-request-id'),
    });
  }

  return {
    data,
    headers: res.headers,
    replayed: res.headers.get('x-idempotent-replayed') === 'true',
  };
}

export const api = {
  async me() {
    const { data } = await request('/api/v1/auth/me');
    return data;
  },

  async login(username, password) {
    const { data } = await request('/api/v1/auth/login', {
      method: 'POST',
      body: { username, password },
    });
    return data;
  },

  async register(username, password) {
    const { data } = await request('/api/v1/auth/register', {
      method: 'POST',
      body: { username, password },
    });
    return data;
  },

  async launchDemo() {
    const { data } = await request('/api/v1/auth/demo', { method: 'POST' });
    return data;
  },

  async logout() {
    await request('/api/v1/auth/logout', { method: 'POST' });
  },

  async listTransactions(params = {}) {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (v !== undefined && v !== null && v !== '') {
        qs.set(k, String(v));
      }
    });
    const { data } = await request(`/api/v1/transactions?${qs.toString()}`);
    return data;
  },

  async createTransaction(payload, idempotencyKey = generateIdempotencyKey()) {
    const res = await request('/api/v1/transactions', {
      method: 'POST',
      body: payload,
      idempotencyKey,
    });
    return { ...res.data, _idempotencyKey: idempotencyKey, _replayed: res.replayed };
  },

  async batchCreateTransactions(transactions, idempotencyKey = generateIdempotencyKey()) {
    const res = await request('/api/v1/transactions/batch', {
      method: 'POST',
      body: { transactions },
      idempotencyKey,
    });
    return { ...res.data, _idempotencyKey: idempotencyKey, _replayed: res.replayed };
  },

  async updateTransaction(id, payload) {
    const { data } = await request(`/api/v1/transactions/${id}`, {
      method: 'PATCH',
      body: payload,
    });
    return data;
  },

  async deleteTransaction(id) {
    const { data } = await request(`/api/v1/transactions/${id}`, {
      method: 'DELETE',
    });
    return data;
  },

  async importStatement(file) {
    const formData = new FormData();
    formData.append('file', file);
    const { data } = await request('/api/v1/transactions/import', {
      method: 'POST',
      body: formData,
      isFormData: true,
    });
    return data;
  },

  async downloadExport(format = 'csv') {
    const res = await fetch(`/api/v1/transactions/export?format=${encodeURIComponent(format)}`, {
      credentials: 'include',
    });
    if (!res.ok) {
      throw new ApiError('Export failed', { status: res.status });
    }
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = format === 'xlsx' ? 'axiom-transactions.xlsx' : 'axiom-transactions.csv';
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(url);
  },

  async getAnalytics(params = {}) {
    const qs = new URLSearchParams();
    Object.entries(params).forEach(([k, v]) => {
      if (Array.isArray(v) && v.length > 0) {
        qs.set(k, v.join(','));
      } else if (v !== undefined && v !== null && v !== '') {
        qs.set(k, String(v));
      }
    });
    const { data } = await request(`/api/v1/analytics?${qs.toString()}`);
    return data;
  },

  async getCategories() {
    const { data } = await request('/api/v1/analytics/categories');
    return data;
  },

  async runProjection(payload) {
    const { data } = await request('/api/v1/analytics/projection', {
      method: 'POST',
      body: payload,
    });
    return data;
  },
};
