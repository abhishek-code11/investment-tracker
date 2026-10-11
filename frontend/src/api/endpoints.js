import { api } from './client';

export const auth = {
  me: () => api.get('/auth/me/'),
  login: (identifier, password) => api.post('/auth/login/', { identifier, password }),
  logout: () => api.post('/auth/logout/'),
  changePassword: (current_password, new_password) =>
    api.post('/auth/password/', { current_password, new_password }),
};

export const investments = {
  list: (params, options) => api.get('/investments/', { ...options, params }),
  // One row per sale - what the "Closed" view lists.
  sales: (params, options) => api.get('/investments/sales/', { ...options, params }),
  get: (id, options) => api.get(`/investments/${id}/`, options),
  create: (payload) => api.post('/investments/', payload),
  update: (id, payload) => api.patch(`/investments/${id}/`, payload),
  remove: (id) => api.delete(`/investments/${id}/`),
  // Chosen holdings, or every one in scope. The server decides whose.
  erase: (payload) => api.post('/investments/delete/', payload),
  buy: (id, payload) => api.post(`/investments/${id}/buy/`, payload),
  sell: (id, payload) => api.post(`/investments/${id}/sell/`, payload),
  close: (id, payload) => api.post(`/investments/${id}/close/`, payload),
  demerge: (id, payload) => api.post(`/investments/${id}/demerge/`, payload),
  mark: (id, payload) => api.post(`/investments/${id}/valuations/`, payload),
  refreshPrices: (params) => api.post('/investments/refresh-prices/', {}, { params }),
  refreshPrice: (id) => api.post(`/investments/${id}/refresh-price/`),
  updateTransaction: (id, txnId, payload) =>
    api.patch(`/investments/${id}/transactions/${txnId}/`, payload),
  deleteTransaction: (id, txnId) => api.delete(`/investments/${id}/transactions/${txnId}/`),
  sipDue: (id) => api.get(`/investments/${id}/sip-instalments/`),
  sipPost: (id) => api.post(`/investments/${id}/sip-instalments/`),
};

/**
 * Rates by market rather than by holding: one gold rate covers every gold
 * holding, so this is the shape the user actually has.
 */
export const marketPrices = {
  list: (options) => api.get('/market-prices/', options),
  set: (group, price_per_unit, as_of) =>
    api.post('/market-prices/', { group, price_per_unit, as_of }),
};

export const securities = {
  search: (q, kind, options) => api.get('/securities/', { ...options, params: { q, kind } }),
};

/**
 * Broker imports. One endpoint previews and commits, so what the preview
 * promised and what the import did cannot drift apart.
 */
export const imports = {
  upload: (files, { broker, owner, confirm, openings, demergers } = {}) => {
    const form = new FormData();
    // One field name, repeated: several tradebooks reconcile as one batch, so
    // a sale in one file can find the shares another file bought.
    [].concat(files).forEach((file) => form.append('file', file));
    if (broker) form.append('broker', broker);
    if (owner) form.append('owner', owner);
    if (confirm) form.append('confirm', 'true');
    // Opening purchases for holdings the file cannot account for - demerged or
    // merged shares, or a position older than the earliest export. Sent with
    // the file rather than saved first, so an abandoned import still leaves
    // nothing behind.
    if (openings && openings.length) form.append('openings', JSON.stringify(openings));
    // Demergers divide a holding's cost with the company split off it, so both
    // ends have to be named before the preview can price either.
    if (demergers && demergers.length) form.append('demergers', JSON.stringify(demergers));
    return api.post('/imports/', form);
  },
};

/**
 * Notices are derived from the ledger on every call rather than stored, so this
 * is a plain read; `mark` records the only part that is kept - seen, dismissed.
 */
export const notifications = {
  list: (options) => api.get('/notifications/', options),
  mark: (payload) => api.post('/notifications/', payload),
};

export const ipos = {
  gmp: (params, options) => api.get('/ipos/gmp/', { ...options, params }),
};

export const dashboard = {
  load: (params, options) => api.get('/dashboard/', { ...options, params }),
};

export const reports = {
  categories: (params, options) => api.get('/reports/categories/', { ...options, params }),
  users: (options, params) => api.get('/reports/users/', { ...options, params }),
  history: (params, options) => api.get('/reports/history/', { ...options, params }),
  churn: (params, options) => api.get('/reports/churn/', { ...options, params }),
  performance: (params, options) => api.get('/reports/performance/', { ...options, params }),
  maturities: (params, options) => api.get('/reports/maturities/', { ...options, params }),
};

export const families = {
  list: (options) => api.get('/families/', options),
  create: (payload) => api.post('/families/', payload),
  update: (id, payload) => api.patch(`/families/${id}/`, payload),
  remove: (id) => api.delete(`/families/${id}/`),
};

export const users = {
  list: (options, params) => api.get('/users/', { ...options, params }),
  create: (payload) => api.post('/users/', payload),
  update: (id, payload) => api.patch(`/users/${id}/`, payload),
  resetPassword: (id, new_password) =>
    api.post(`/users/${id}/reset-password/`, { new_password }),
  remove: (id) => api.delete(`/users/${id}/`),
};
