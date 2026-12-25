// F5.9, AC-UI.3 — Cửa duy nhất gọi API; mọi lỗi thành ApiError có mã và câu tiếng Việt.
import { MESSAGES } from './messages.js';

const BASE = '/api/v1';
const SLOW = 300_000;
export const POLL_MS = 2000;

export function message(code) {
  if (Object.hasOwn(MESSAGES, code)) return MESSAGES[code];
  return /^[a-z0-9_]{1,60}$/.test(code) ? `Hệ thống không xử lý được yêu cầu (mã lỗi: ${code}).` : 'Hệ thống không xử lý được yêu cầu.';
}
export class ApiError extends Error {
  constructor(code) { super(message(code)); this.code = code; }
}

let onMock = () => {};
export const whenMock = f => { onMock = f; };

async function send(method, path, { json, form, params, headers = {}, timeout = 20_000 } = {}) {
  const query = new URLSearchParams(Object.entries(params || {}).filter(([, v]) => v != null && v !== ''));
  let res;
  try {
    res = await fetch(`${BASE}${path}${query.size ? `?${query}` : ''}`, {
      method, cache: 'no-store', signal: AbortSignal.timeout(timeout),
      headers: json === undefined ? headers : { ...headers, 'Content-Type': 'application/json' },
      body: json === undefined ? form : JSON.stringify(json),
    });
  } catch (e) { throw new ApiError(e.name === 'TimeoutError' ? 'api_timeout' : 'api_unreachable'); }
  if (res.headers.get('X-Mock')) onMock();
  if (res.ok) return res;
  let code; try { code = (await res.json()).error.code; } catch { /* phản hồi không phải JSON */ }
  throw new ApiError(code || { 404: 'not_found', 405: 'method_not_allowed' }[res.status] || 'http_error');
}
async function call(...args) {
  const res = await send(...args);
  try { return await res.json(); } catch { throw new ApiError('invalid_response'); }
}
async function all(path) {
  const items = [];
  for (;;) {
    const page = await call('GET', path, { params: { limit: 200, offset: items.length } });
    if (!Array.isArray(page.items)) throw new ApiError('invalid_response');
    items.push(...page.items);
    if (!page.items.length || items.length >= page.total) return items;
  }
}
const seg = encodeURIComponent;
const formOf = parts => { const f = new FormData(); for (const [k, v] of parts) f.append(k, v); return f; };

export const api = {
  health: () => call('GET', '/health'),
  config: () => call('GET', '/config'),
  skills: () => all('/skills'),
  job: id => call('GET', `/jobs/${seg(id)}`),
  cvs: () => all('/cvs'),
  cv: id => call('GET', `/cvs/${seg(id)}`),
  extracted: id => call('GET', `/cvs/${seg(id)}/extracted`),
  upload: files => call('POST', '/cvs', { form: formOf(files.map(f => ['files', f])), timeout: SLOW }),
  removeCv: id => call('DELETE', `/cvs/${seg(id)}`, { timeout: 60_000 }),
  contact: id => call('GET', `/cvs/${seg(id)}/contact`, { headers: { 'X-Confirm': 'yes' } }),
  jds: () => all('/jds'),
  jd: id => call('GET', `/jds/${seg(id)}`),
  jdVersion: (id, v) => call('GET', `/jds/${seg(id)}/versions/${v}`),
  createJd: (title, text) => call('POST', '/jds', { json: { title, text } }),
  createJdFile: (title, file) => call('POST', '/jds', { form: formOf([...(title ? [['title', title]] : []), ['file', file]]), timeout: 60_000 }),
  analyze: id => call('POST', `/jds/${seg(id)}/analyze`, { timeout: SLOW }),
  saveReqs: (id, requirements) => call('PUT', `/jds/${seg(id)}/requirements`, { json: { requirements } }),
  lock: id => call('POST', `/jds/${seg(id)}/lock`),
  screen: body => call('POST', '/screenings', { json: body, timeout: 60_000 }),
  runs: params => call('GET', '/screenings', { params: { limit: 200, ...params } }),
  run: (id, limit) => call('GET', `/screenings/${seg(id)}`, { params: { limit } }),
  candidate: (run, cv) => call('GET', `/screenings/${seg(run)}/candidates/${seg(cv)}`),
  summary: (run, cv) => call('POST', `/screenings/${seg(run)}/candidates/${seg(cv)}/summary`, { timeout: SLOW }),
  compare: (run, cvs) => call('GET', `/screenings/${seg(run)}/compare`, { params: { cv_ids: cvs.join(',') } }),
  feedback: (run, body) => call('POST', `/screenings/${seg(run)}/feedback`, { json: body }),
  csv: async run => (await send('GET', `/screenings/${seg(run)}/export`, { timeout: 60_000 })).blob(),
};
