// F10.1, T60 — Trang chủ: việc đang dở, kho CV và tình trạng hệ thống.
import { api, message, POLL_MS } from './api.js';
import { $, load, problem } from './shell.js';
import { clip, date, esc, many, METHODS } from './text.js';

const RECENT = 6, MAX_JDS = 5;
const LOOK = { needs_ocr: 'scanned, not read yet', failed: 'failed to process', duplicate: 'duplicated', uploaded: 'waiting to be processed' };
/** F10.1 — Dịch vụ hỏng thì người dùng không làm được việc gì. */
const DOWN = {
  db: 'Database: saved data cannot be read.',
  ingestion: 'CV intake: new CVs cannot be uploaded.',
  llm: 'Language model: JD analysis, Q&A and per-requirement scoring are unavailable.',
  embedding: 'Meaning search model: “Meaning match” and the methods built on it cannot run.',
  vector_db: 'Search index: “Meaning match” and the methods built on it may not run.',
  reranker: 'Re-reading model: “Combine and re-read” and “AI scores each requirement” cannot run.',
};
const read = k => { try { return JSON.parse(sessionStorage.getItem(k)) || {}; } catch { return {}; } };
const broken = (e, what) => `<h2>${what}</h2><p class="note err" role="alert" style="margin-top:8px">${esc(problem(e))} <button class="link" data-act="retry">Try again</button></p>`;

function runs(page) {
  const rows = page.items.slice(0, RECENT);
  if (!rows.length) return `<h2>Get started</h2><ol class="ex"><li><a class="link" href="../screening/?cvs=">Upload CVs</a><br><span class="mute small">PDF or DOCX.</span></li><li><a class="link" href="../screening/?jd=new">Add a job description</a><br><span class="mute small">The system splits it into requirements for you to edit and lock.</span></li><li><b>Run screening</b><br><span class="mute small">Results will appear here to reopen.</span></li></ol>`;
  return `<h2>Recent screenings</h2><div class="tw res recent"><table><thead><tr><th>Position</th><th>Method</th><th>Run at</th></tr></thead><tbody>${rows.map(r => `<tr><td><a class="link" href="../screening/?run=${encodeURIComponent(r.run_id)}">${esc(clip(r.jd_title || r.jd_id, 90))}</a>${r.method === 'all' || r.selected_cvs ? '' : `<br><span class="mute small">${many(r.result_count, 'candidate')}</span>`}${r.selected_cvs ? `<br><span class="mute small">${many(r.selected_cvs, 'preselected CV')}</span>` : ''}</td><td>${esc((METHODS[r.method] || [r.method])[0])}</td><td class="num">${date(r.started_at)}</td></tr>`).join('')}</tbody></table></div>${page.total > rows.length ? '<p style="margin-top:8px"><a class="link" href="../screening/?run=">See all saved results</a></p>' : ''}`;
}
/** JD chưa có lượt sàng lọc nào là việc đang dở. */
function waiting(jds, page) {
  const done = new Set(page.items.map(r => r.jd_id)), rows = jds.filter(j => !done.has(j.jd_id));
  // Còn lượt cũ chưa tải về thì không khẳng định được JD nào chưa sàng lọc.
  if (!rows.length || page.total > page.items.length) return '';
  return `<h2>Positions not screened yet${rows.length > MAX_JDS ? ` (${rows.length})` : ''}</h2><ul class="ex">${rows.slice(0, MAX_JDS).map(j => `<li><a class="link" href="../screening/?jd=${encodeURIComponent(j.jd_id)}">${esc(clip(j.title || j.jd_id, 90))}</a></li>`).join('')}</ul>${rows.length > MAX_JDS ? '<p style="margin-top:8px"><a class="link" href="../screening/?jd=">See all</a></p>' : ''}`;
}
async function kho() {
  const [ready, ...rest] = await Promise.all(['indexed', ...Object.keys(LOOK)].map(api.count)), bad = Object.keys(LOOK).map((k, i) => [k, rest[i]]).filter(([, n]) => n);
  return `<h2>CV library</h2><p class="big num">${ready}</p><p>CVs ready</p>${bad.length ? `<ul class="ex">${bad.map(([k, n]) => `<li><a class="link" href="../screening/?cvs=${k}"><span class="num">${n}</span> ${n === 1 ? 'CV' : 'CVs'} ${LOOK[k]}</a></li>`).join('')}</ul>` : ''}<p style="margin-top:12px"><a class="btn" href="../screening/?cvs=">${ready ? 'Open the CV library' : 'Upload CVs'}</a></p>`;
}
function system(h) {
  const down = Object.keys(DOWN).filter(k => h[k] !== 'ok');
  return `<h2>System</h2>${down.length ? `<ul class="ex">${down.map(k => { const [a, b] = DOWN[k].split(': '); return `<li><b>${a}</b><br><span class="small">${b[0].toUpperCase()}${b.slice(1)}</span></li>`; }).join('')}</ul>` : '<p class="mute">All services are running.</p>'}`;
}
/** Lượt đang chạy của tab này, do trang Sàng lọc ghi lại. */
async function job() {
  const { job: j } = read('screening'); if (!j) return;
  for (;;) {
    let s; try { s = await api.job(j.id); } catch { $('#job').innerHTML = ''; return; }
    const title = esc(clip(j.meta.title, 80)), go = '<a class="link" href="../screening/?job=">';
    if (s.status === 'failed') { $('#job').innerHTML = `<p class="note err" role="alert">Screening “${title}” failed. ${esc(message(s.error || 'job_failed'))} ${go}Open Screening</a></p>`; return; }
    if (s.status === 'done') { $('#job').innerHTML = `<p class="note ok" role="status">Finished screening “${title}”. ${go}See results</a></p>`; return; }
    $('#job').innerHTML = `<p class="note live">Screening “${title}”: <span class="num">${Math.round((s.progress || 0) * 100)}%</span>. ${go}See progress</a></p>`;
    await new Promise(r => { setTimeout(r, POLL_MS); });
  }
}
async function part(id, what, f) { try { $(id).innerHTML = await f(); } catch (e) { $(id).innerHTML = broken(e, what); } }
function start() {
  $('#runs').innerHTML = load('Loading…'); $('#jds').innerHTML = '';
  const saved = api.runs({});
  part('#runs', 'Recent screenings', async () => runs(await saved));
  // Danh sách JD chỉ để nhắc việc; lỗi kết nối đã báo ở phần trên.
  Promise.all([api.jds(), saved]).then(([j, p]) => { $('#jds').innerHTML = waiting(j, p); }, () => {});
  part('#cvs', 'CV library', kho);
  part('#sys', 'System', async () => system(await api.health()));
}
document.addEventListener('click', e => {
  if (e.target.closest('[data-act=retry]')) return start();
  const row = e.target.closest('.recent tbody tr'); if (row && !e.target.closest('a')) row.querySelector('a').click();
});
// Câu hỏi chuyển qua sessionStorage, không nằm trên địa chỉ trang hay log máy chủ.
$('#ask').addEventListener('submit', e => {
  e.preventDefault(); const q = $('#q').value.trim(); if (!q) return $('#q').focus();
  sessionStorage.setItem('qa-question', q); location.href = '../qa/';
});
start(); job();
