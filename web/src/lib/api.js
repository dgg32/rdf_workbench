// Thin fetch wrapper for the backend JSON API.

async function request(method, path, params, body) {
  const url = new URL(path, window.location.origin);
  for (const [k, v] of Object.entries(params || {})) {
    if (v !== undefined && v !== null && v !== '') url.searchParams.set(k, v);
  }
  const res = await fetch(url, {
    method,
    headers: body ? { 'Content-Type': 'application/json' } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!res.ok) {
    let msg = `${res.status} ${res.statusText}`;
    let detail = null;
    try {
      const j = await res.json();
      detail = j.detail;
      if (typeof detail === 'string') msg = detail;
      else if (detail?.message) {
        const e = detail.error;
        msg = detail.message + (e ? ` — line ${e.line}, column ${e.col}: ${e.message}` : '');
      } else if (detail) msg = JSON.stringify(detail);
    } catch { /* not JSON */ }
    const err = new Error(msg);
    err.status = res.status;
    err.detail = detail;
    throw err;
  }
  return res.json();
}

export const api = {
  get: (path, params) => request('GET', path, params),
  post: (path, body, params) => request('POST', path, params, body),
};
