/**
 * The single place that talks to Django.
 *
 * Auth is a httpOnly session cookie, so there is no token to store or refresh -
 * the browser attaches it. Django's CSRF token is readable and echoed back on
 * every unsafe method.
 */

const BASE = '/api';

class ApiError extends Error {
  constructor(message, { status, errors } = {}) {
    super(message);
    this.name = 'ApiError';
    this.status = status;
    this.errors = errors || null;
  }

  /** Field errors for a form, flattened to `{ field: 'first message' }`. */
  get fieldErrors() {
    return flatten(this.errors);
  }
}

function flatten(errors, prefix = '') {
  if (!errors || typeof errors !== 'object') return {};
  return Object.entries(errors).reduce((acc, [key, value]) => {
    const path = prefix ? `${prefix}.${key}` : key;
    if (Array.isArray(value)) acc[path] = String(value[0]);
    else if (value && typeof value === 'object') Object.assign(acc, flatten(value, path));
    else acc[path] = String(value);
    return acc;
  }, {});
}

function readCookie(name) {
  const match = document.cookie.match(new RegExp(`(^|;\\s*)${name}=([^;]*)`));
  return match ? decodeURIComponent(match[2]) : null;
}

let csrfReady = null;

/** Django only sets the CSRF cookie once something asks for it. */
export function ensureCsrf() {
  if (!readCookie('csrftoken')) {
    csrfReady = csrfReady || fetch(`${BASE}/auth/csrf/`, { credentials: 'include' });
    return csrfReady;
  }
  return Promise.resolve();
}

async function request(path, { method = 'GET', body, params, signal } = {}) {
  const url = new URL(`${BASE}${path}`, window.location.origin);
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value !== undefined && value !== null && value !== '') url.searchParams.set(key, value);
  });

  // A file upload must go as multipart, and the browser has to set that header
  // itself - it is the only one that knows the boundary.
  const isForm = typeof FormData !== 'undefined' && body instanceof FormData;
  const headers = { Accept: 'application/json' };
  if (body !== undefined && !isForm) headers['Content-Type'] = 'application/json';
  if (method !== 'GET' && method !== 'HEAD') {
    await ensureCsrf();
    headers['X-CSRFToken'] = readCookie('csrftoken') || '';
  }

  let response;
  try {
    response = await fetch(url, {
      method,
      headers,
      credentials: 'include',
      signal,
      body: body === undefined || isForm ? body : JSON.stringify(body),
    });
  } catch (cause) {
    if (cause.name === 'AbortError') throw cause;
    throw new ApiError('We could not reach the server. Check your connection and try again.');
  }

  if (response.status === 204) return null;

  const payload = await response.json().catch(() => null);
  if (response.ok) return payload;

  throw new ApiError(payload?.detail || fallbackMessage(response.status), {
    status: response.status,
    errors: payload?.errors,
  });
}

function fallbackMessage(status) {
  if (status === 401 || status === 403) return 'You are not allowed to do that.';
  if (status === 404) return 'We could not find that.';
  if (status === 429) return 'Too many attempts. Please wait a moment and try again.';
  return 'Something went wrong. Please try again.';
}

export const api = {
  get: (path, options) => request(path, options),
  post: (path, body, options) => request(path, { ...options, method: 'POST', body }),
  patch: (path, body, options) => request(path, { ...options, method: 'PATCH', body }),
  delete: (path, options) => request(path, { ...options, method: 'DELETE' }),
};

export { ApiError };
