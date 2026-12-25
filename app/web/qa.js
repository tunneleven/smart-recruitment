// UC08 — Trang Hỏi đáp CV: câu trả lời ngắn, danh sách để làm việc, CV mở bên cạnh.
import { api } from './api.js';
import { $, dialog, download, load, problem as explain, toast } from './shell.js';
import { clip, csv, esc, highlight, locate, num } from './text.js';

const KEEP = 'hoi-dap', PAGE = 50, MAX_CHOSEN = 50, SHORT = 3;
const EXAMPLES = ['Ai có trên 3 năm Python và từng dùng Docker?', 'Ứng viên nào có kinh nghiệm PostgreSQL trong lĩnh vực fintech?', 'Ai từng xây dựng pipeline dữ liệu bằng Airflow?'];
const REVIEW = 'Điểm mạnh và điểm yếu của người này là gì?';
/** F7.8 — Thứ tự và tên các nhóm; `also` là người có trong câu trả lời nhưng không có trong danh sách quét. */
const GROUPS = { estimated: 'Theo số năm', confirmed: 'Phù hợp', also: 'Có thể liên quan', unchecked: 'Chưa xem kỹ', mentioned: 'Chỉ nhắc tới' };
const S = { session: '', turns: [], open: -1, view: 'list', cv: null, quote: null, shown: {}, more: false, people: {}, texts: {}, asks: {}, draft: {}, ready: null };
const LIVE = { ctl: null, t0: 0 };

// Câu báo lỗi chung khuyên đổi phương pháp xếp hạng, không hợp với trang này.
const problem = e => e.code === 'llm_unavailable' ? 'Mô hình ngôn ngữ chưa sẵn sàng. Hãy thử lại sau ít phút.' : explain(e);
const upper = t => t.charAt(0).toUpperCase() + t.slice(1);
const turn = () => S.turns[S.open];
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');

// ---------- dữ liệu ----------
async function text(id) {
  if (!S.texts[id] || S.texts[id].fail) try { S.texts[id] = { text: (await api.cv(id)).anon_text || '' }; } catch (e) { S.texts[id] = { fail: problem(e) }; }
  return S.texts[id].text || '';
}
/** AGENTS §6 điều 7 — Chỉ giữ ý có trích dẫn nguyên văn trong CV nguồn. */
async function checked(claims) {
  const ok = await Promise.all(claims.map(async c => {
    const cv = c.sources && c.sources[0] && c.sources[0].cv_id, found = cv && c.quote && locate(await text(cv), c.quote);
    return found ? { cv_id: cv, text: upper(String(c.text || '').replaceAll(cv, '').replace(/^[\s:–-]+/, '').trim()), quote: found.quote } : null;
  }));
  return ok.filter(Boolean);
}
/** Mỗi người một dòng: gộp danh sách quét với câu kể việc đã làm. */
function people(t) {
  const a = t.answer || {}, claims = new Map((a.claims || []).map(c => [c.cv_id, c])), list = (a.matches || []).map(m => ({ cv_id: m.cv_id, group: m.verdict || 'unchecked', years: m.total_years, quotes: (m.evidence || []).map(e => e.quote).filter(Boolean) }));
  for (const c of claims.values()) if (!list.some(m => m.cv_id === c.cv_id)) list.push({ cv_id: c.cv_id, group: list.length && a.matches && a.matches.length ? 'also' : 'confirmed', quotes: [] });
  for (const m of list) { const c = claims.get(m.cv_id); if (c) { m.line = c.text; m.quotes = [...new Set([c.quote, ...m.quotes])]; } }
  return Object.keys(GROUPS).flatMap(g => list.filter(m => m.group === g));
}
const role = id => { const p = S.people[id] || {}; return clip(p.headline || ((p.experiences || [])[0] || {}).title, 60); };
const years = m => { const y = typeof m.years === 'number' ? m.years : (S.people[m.cv_id] || {}).total_years; return typeof y === 'number' ? `khoảng ${num(Math.round(y * 10) / 10)} năm` : 'chưa rõ số năm'; };
let loading = false;
/** Chức danh của những người đang hiện; thiếu thì dùng mã CV. */
async function loadPeople() {
  if (loading || !turn()) return; loading = true;
  const t = turn(), todo = people(t).filter(m => m.group !== 'mentioned' || S.shown.mentioned).slice(0, 200).map(m => m.cv_id).filter(id => !(id in S.people));
  await Promise.all(Array.from({ length: 6 }, async () => {
    for (let id = todo.shift(); id; id = todo.shift()) try { S.people[id] = (await api.extracted(id)).data || {}; } catch { S.people[id] = {}; }
  }));
  loading = false; if (S.view === 'list') draw();
}
function remember() {
  // Chỉ trong tab này: câu trả lời đã ẩn danh; mất khi đóng tab hoặc bấm “Bắt đầu lại”.
  try { sessionStorage.setItem(KEEP, JSON.stringify({ session: S.session, open: S.open, turns: S.turns })); } catch { /* hết chỗ hoặc bị chặn */ }
}

// ---------- danh sách ----------
const wait = () => Math.round((Date.now() - LIVE.t0) / 1000);
function group(t, g, all) {
  const rows = all.filter(m => m.group === g); if (!rows.length) return '';
  const busy = t.phase === 'scan', closed = g === 'mentioned' && !S.shown.mentioned, max = S.shown[g] || PAGE, on = rows.filter(m => t.picked.includes(m.cv_id)).length;
  const head = `<div class="row between"><h3>${g === 'unchecked' && busy ? 'Đang xem kỹ' : GROUPS[g]} (${rows.length})</h3>${closed ? `<button class="link" id="show-${g}" data-act="show" data-v="${g}">Hiện ${rows.length} người</button>` : `<label><input type="checkbox" id="all-${g}" data-all="${g}"${on === rows.length ? ' checked' : ''}> Chọn cả nhóm</label>`}</div>${g === 'mentioned' ? '<p class="mute small">Có nhắc tới nhưng có vẻ chưa đáp ứng câu hỏi.</p>' : ''}`;
  if (closed) return `<section>${head}</section>`;
  const line = m => { const id = esc(m.cv_id), r = role(m.cv_id); return `<tr data-act="open" data-v="${id}"><td><input type="checkbox" id="c-${id}" data-pick="${id}" aria-label="Chọn ${id}"${t.picked.includes(m.cv_id) ? ' checked' : ''}></td><td><button class="link" id="o-${id}" data-act="open" data-v="${id}">${esc(r || m.cv_id)}</button><br><span class="mute small">${r ? `${id}, ` : ''}${years(m)}</span></td><td>${m.line ? esc(m.line) : m.quotes.slice(0, 2).map(q => `<q>${esc(q)}</q>`).join(' ') || '<span class="mute">CV không ghi mốc thời gian.</span>'}</td></tr>`; };
  return `<section>${head}<div class="tw res who"><table><thead><tr><th aria-label="Chọn"></th><th>Ứng viên</th><th>Trong CV</th></tr></thead><tbody>${rows.slice(0, max).map(line).join('')}</tbody></table>${rows.length > max ? `<p class="more">Đang hiện ${max} trên ${rows.length} người. <button class="link" id="more-${g}" data-act="more" data-v="${g}">Hiện thêm</button></p>` : ''}</div></section>`;
}
function body(t) {
  const a = t.answer, all = people(t), again = `<button class="link" id="again" data-act="again">Hỏi lại</button>`;
  const status = t.phase === 'wait' ? `<p class="load" role="status">Đang tìm trong kho CV… <span id="sec">${wait()}</span> giây</p>` : t.phase === 'scan' ? `<p class="load" role="status">Đang xem kỹ từng người… <span id="sec">${wait()}</span> giây. Bạn có thể mở CV ngay.</p>` : '';
  const trouble = t.phase === 'lost' ? `<p class="note">${esc(t.error || 'Đã dừng.')} ${a ? 'Chưa xem kỹ hết những người dưới đây.' : ''} ${LIVE.ctl ? '' : again}</p>` : '';
  if (!a) return status + trouble;
  if (a.status === 'refused') return `<div class="doc plain"><b>Câu hỏi này không được trả lời.</b> ${esc(a.answer)}</div>`;
  const hidden = t.dropped && !all.length;
  const lead = hidden ? '<p class="note">Không đối chiếu được trích dẫn với CV nguồn nên câu trả lời bị ẩn. Hãy hỏi lại.</p>' : `<p class="lead">${esc(a.answer)}</p>`;
  return `${lead}${status}${trouble}${Object.keys(GROUPS).map(g => group(t, g, all)).join('')}${typeof a.scanned_cvs === 'number' && t.phase === 'done' ? `<p class="mute small">Đã tìm trong ${a.scanned_cvs} CV.</p>` : ''}`;
}
function list() {
  if (!S.turns.length) return `<div class="stack start"><div><h2>Tìm người theo câu hỏi</h2><p class="mute">Hỏi về kỹ năng hay kinh nghiệm. Bạn nhận được danh sách ứng viên, mở được CV của từng người và chuyển người phù hợp sang Sàng lọc.</p></div>${S.ready === 0 ? '<p class="note">Chưa có CV nào sẵn sàng. <a class="link" href="../sang-loc/">Tải CV ở trang Sàng lọc</a></p>' : ''}<div><h3>Câu hỏi mẫu</h3><ul class="ex">${EXAMPLES.map((q, i) => `<li><button class="link" id="ex${i}" data-act="example" data-v="${i}">${esc(q)}</button></li>`).join('')}</ul></div></div>`;
  const old = S.open >= SHORT && !S.more ? S.open - 1 : 0;
  return `${old ? `<p><button class="link" id="older" data-act="older">Hiện ${old} câu hỏi trước</button></p>` : ''}${S.turns.map((t, i) => i < old ? '' : i === S.open ? `<article class="turn stack" id="now"><h2>${esc(t.question)}</h2>${body(t)}</article>` : `<button class="was" id="t${i}" data-act="turn" data-v="${i}"><b>${esc(t.question)}</b><span class="mute small">${esc(t.answer ? t.answer.status === 'refused' ? 'Không được trả lời' : t.answer.answer : t.error || 'Đang tìm…')}</span></button>`).join('')}`;
}

// ---------- một người ----------
const thread = () => S.asks[S.cv] || [];
/** Mọi trích dẫn đang có về người này: từ danh sách và từ các câu đã hỏi riêng. */
function evidence() {
  const m = people(turn()).find(x => x.cv_id === S.cv), t = S.texts[S.cv] && S.texts[S.cv].text, rows = (m ? m.quotes : []).map((q, i) => [`e${i}`, q]);
  thread().forEach((a, n) => (a.quotes || []).forEach((q, i) => rows.push([`p${n}-${i}`, q])));
  return rows.map(([id, q]) => ({ id, quote: q, at: t ? locate(t, q) : null })).filter(r => !t || r.at);
}
const quoteBtn = r => `<button class="qt" id="q-${r.id}" data-act="quote" data-v="${r.id}" aria-pressed="${S.quote === r.id}"><q>${esc(r.quote)}</q></button>`;
function prose(t) {
  // Dòng kết thúc bằng ":" là tiêu đề phần, dòng "- " là gạch đầu dòng.
  let html = '', items = [];
  const flush = () => { if (items.length) html += `<ul class="dash">${items.map(x => `<li>${esc(x)}</li>`).join('')}</ul>`; items = []; };
  for (const l of String(t || '').split('\n').map(x => x.trim()).filter(Boolean)) if (l.startsWith('- ')) items.push(l.slice(2)); else { flush(); html += l.endsWith(':') ? `<h4>${esc(l.slice(0, -1))}</h4>` : `<p>${esc(l)}</p>`; }
  flush(); return html;
}
function paintAsks() {
  const box = $('#asks'); if (!box) return;
  const rows = evidence(), had = document.activeElement && box.contains(document.activeElement) && document.activeElement.id;
  box.innerHTML = thread().map((a, n) => { const own = rows.filter(r => r.id.startsWith(`p${n}-`)); return `<article class="pa"><h4>${esc(a.question)}</h4>${a.wait ? load('Đang đọc CV…') : a.error ? `<p class="note err" role="alert">${esc(a.error)} <button class="link" data-act="reask" data-v="${n}">Hỏi lại</button></p>` : `${prose(a.text)}${own.length ? `<details${own.some(r => r.id === S.quote) ? ' open' : ''}><summary>Xem trong CV</summary>${own.map(quoteBtn).join('')}</details>` : ''}`}</article>`; }).reverse().join('');
  if (had) { const e = document.getElementById(had); if (e) e.focus({ preventScroll: true }); }
  $('#pask').disabled = thread().some(a => a.wait); $('#review').disabled = $('#pask').disabled;
}
function paintCv(jump) {
  const box = $('#cv'), t = S.texts[S.cv]; if (!box) return;
  const rows = evidence();
  if (!rows.some(r => r.id === S.quote)) S.quote = rows.length ? rows[0].id : null;
  $('#ev').innerHTML = rows.filter(r => r.id.startsWith('e')).map(quoteBtn).join('');
  paintAsks();
  box.innerHTML = !t ? load('Đang tải CV…') : t.fail ? `<p class="note err" style="margin:0 24px" role="alert">${esc(t.fail)}</p>` : !t.text ? '<p class="pad">CV này không có văn bản ẩn danh để hiển thị.</p>'
    : `<div class="cv">${highlight(t.text, rows.map(r => ({ ...r.at, req_id: r.id })), rows.map(r => ({ req_id: r.id, requirement: r.quote, evidence: [{ quote: r.at.quote, verified: true }] })), S.quote)}</div>`;
  const cur = jump && $('.cv mark.cur'); if (cur) cur.scrollIntoView({ block: 'center' });
}
function person() {
  const t = turn(), all = people(t).filter(m => m.group !== 'mentioned' || S.shown.mentioned || m.cv_id === S.cv), i = all.findIndex(m => m.cv_id === S.cv), m = all[i], r = role(S.cv), on = t.picked.includes(S.cv);
  return `<div class="dh"><div><button class="link" id="back" data-act="list">← Danh sách</button><h2>${esc(r || S.cv)}, ${years(m)}</h2><p class="small mute">${r ? `${esc(S.cv)}. ` : ''}${esc(t.question)}</p></div><div class="row"><button class="btn ${on ? 'on' : ''}" id="pick1" data-act="pick" aria-pressed="${on}">${on ? 'Đã chọn' : 'Chọn'}</button><button class="btn" id="prev" data-act="nav" data-v="${i ? esc(all[i - 1].cv_id) : ''}"${i ? '' : ' disabled'}>Người trước</button><button class="btn" id="next" data-act="nav" data-v="${i < all.length - 1 ? esc(all[i + 1].cv_id) : ''}"${i < all.length - 1 ? '' : ' disabled'}>Người sau</button></div></div>
<div class="panes"><section class="pane" aria-label="Thông tin tìm được"><div class="pad stack">${m.line ? `<p class="lead">${esc(m.line)}</p>` : ''}<div id="ev"></div><form id="pf" class="stack"><label class="f">Hỏi về người này<input id="pq" maxlength="500" autocomplete="off" value="${esc(S.draft[S.cv])}"></label><div class="row"><button class="btn pri" id="pask">Hỏi</button><button class="btn" id="review" type="button" data-act="review">Điểm mạnh, điểm yếu</button></div></form><div id="asks"></div></div></section>
<section class="pane" aria-label="CV đã ẩn danh"><h3 style="padding:12px 24px">CV đã ẩn danh</h3><div id="cv"></div></section></div>`;
}

// ---------- vẽ ----------
function strip() {
  const t = turn(), n = t ? t.picked.length : 0, over = n > MAX_CHOSEN;
  $('#picked').innerHTML = n && S.view === 'list' ? `<p><b>Đã chọn ${n} CV</b>${over ? ` <span class="small">Mỗi lượt sàng lọc tối đa ${MAX_CHOSEN} CV.</span>` : ''}</p><div class="row"><button class="link" id="unpick" data-act="unpick">Bỏ chọn</button><button class="btn" id="csv" data-act="csv">Tải CSV</button><button class="btn pri" id="screen" data-act="screen"${over ? ' disabled' : ''}>Sàng lọc các CV này</button></div>` : '';
}
function draw(to) {
  const m = $('#content'), had = document.activeElement && m.contains(document.activeElement) && document.activeElement.id, y = m.scrollTop, detail = S.view === 'cv' && turn();
  m.className = detail ? 'fill' : 'qa';
  try { m.innerHTML = detail ? person() : list(); } catch (e) { m.innerHTML = `<p class="note err" role="alert">${esc(problem(e))}</p>`; }
  strip();
  $('#ask').hidden = !!detail; $('#fresh').disabled = !S.turns.length;
  $('#send').hidden = !!LIVE.ctl; $('#stop').hidden = !LIVE.ctl;
  if (detail) paintCv(true); else m.scrollTop = y;
  const e = had && document.getElementById(had); if (e) e.focus({ preventScroll: true });
  const now = to === 'now' && $('#now'); if (now) now.scrollIntoView({ block: 'start' });
}
setInterval(() => { if ($('#sec')) $('#sec').textContent = wait(); }, 1000);

// ---------- hỏi ----------
async function ask(question) {
  question = question.trim(); if (!question || LIVE.ctl) return false;
  const t = { question, answer: null, phase: 'wait', error: '', picked: [] }, ctl = new AbortController();
  S.session ||= newId(); S.turns.push(t); Object.assign(S, { open: S.turns.length - 1, view: 'list', shown: {}, more: false }); LIVE.ctl = ctl; LIVE.t0 = Date.now(); draw('now');
  const update = () => { remember(); if (LIVE.ctl === ctl || !LIVE.ctl) { if (S.view === 'list') draw(); if (turn() === t) loadPeople(); } };
  try {
    let last = null;
    for await (const a of api.askSteps(question, S.session, ctl.signal)) {
      const claims = await checked(a.claims || []);
      if (ctl.signal.aborted) break;
      t.dropped = (a.claims || []).length > 0 && !claims.length;
      last = t.answer = { status: a.status, answer: a.answer, matches: a.matches || [], scanned_cvs: a.scanned_cvs, claims }; t.phase = 'scan'; update();
    }
    t.phase = last && !ctl.signal.aborted ? 'done' : 'lost';
  } catch (e) { t.phase = 'lost'; t.error = ctl.signal.aborted ? '' : problem(e); }
  if (LIVE.ctl === ctl) LIVE.ctl = null;
  if (S.turns.includes(t)) { if (S.view === 'cv' && t.phase === 'done') toast('Đã xem kỹ xong. Quay lại danh sách để xem kết quả.'); update(); }
  return true;
}
async function askPerson(question) {
  question = question.trim(); const cv = S.cv, mine = S.asks[cv] ||= [];
  if (!question || mine.some(a => a.wait)) return;
  const a = { question, wait: true }; mine.push(a); S.draft[cv] = ''; $('#pq').value = ''; paintAsks();
  try {
    const r = await api.askPerson(cv, question), t = await text(cv);
    a.text = r.answer; a.quotes = [...new Set((r.claims || []).map(c => c.quote).filter(q => q && locate(t, q)))];
  } catch (e) { a.error = problem(e); }
  a.wait = false; if (S.cv === cv && S.view === 'cv') paintCv();
}
async function openCv(id) {
  Object.assign(S, { view: 'cv', cv: id, quote: null }); draw();
  if (!(id in S.people)) { try { S.people[id] = (await api.extracted(id)).data || {}; } catch { S.people[id] = {}; } if (S.cv === id && S.view === 'cv' && document.activeElement !== $('#pq')) draw(); }
  if (S.texts[id] && !S.texts[id].fail) return;
  await text(id); if (S.cv === id && S.view === 'cv') paintCv(true);
}
const toggle = (ids, on) => { const t = turn(), rest = t.picked.filter(x => !ids.includes(x)); t.picked = on ? [...rest, ...ids] : rest; remember(); };
const ACT = {
  example: v => ask(EXAMPLES[+v]), again: () => ask(turn().question),
  stop: () => { LIVE.ctl.abort(); $('#q').focus(); },
  turn: v => { S.open = +v; S.shown = {}; remember(); draw('now'); loadPeople(); },
  older: () => { S.more = true; draw(); },
  show: v => { S.shown[v] = PAGE; draw(); loadPeople(); }, more: v => { S.shown[v] = (S.shown[v] || PAGE) + PAGE; draw(); },
  open: openCv, nav: openCv,
  list: () => { S.view = 'list'; draw(); const e = document.getElementById(`o-${S.cv}`); if (e) { e.focus({ preventScroll: true }); e.scrollIntoView({ block: 'center' }); } loadPeople(); },
  pick: (v, b) => { const on = !turn().picked.includes(S.cv); toggle([S.cv], on); b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); b.textContent = on ? 'Đã chọn' : 'Chọn'; },
  unpick: () => { turn().picked = []; remember(); draw(); },
  quote: v => { S.quote = v; paintCv(true); }, req: v => { S.quote = v; paintCv(); const e = document.getElementById(`q-${v}`); if (e) e.scrollIntoView({ block: 'nearest' }); },
  review: () => askPerson(REVIEW),
  reask: v => { const [a] = S.asks[S.cv].splice(+v, 1); askPerson(a.question); },
  screen: () => { location.href = `../sang-loc/?cv_ids=${turn().picked.join(',')}`; },
  csv: () => { const t = turn(), rows = (t.answer.matches || []), pick = people(t).filter(m => t.picked.includes(m.cv_id)); download(new Blob([csv(['cv_id', 'verdict', 'total_years', 'evidence'], pick.map(p => { const m = rows.find(x => x.cv_id === p.cv_id); return m ? [m.cv_id, m.verdict, m.total_years, (m.evidence || []).map(e => e.quote).join(' | ')] : [p.cv_id, '', p.years, p.quotes.join(' | ')]; }))], { type: 'text/csv' }), 'cv_da_chon.csv'); },
  fresh: () => dialog('<h2>Bắt đầu lại?</h2><p>Các câu hỏi và câu trả lời ở đây sẽ bị xóa.</p><div class="row"><button class="btn" data-act="close">Giữ lại</button><button class="btn pri" data-act="wipe">Bắt đầu lại</button></div>'),
  close: () => $('#dlg').close(),
  wipe: () => { $('#dlg').close(); if (LIVE.ctl) LIVE.ctl.abort(); LIVE.ctl = null; Object.assign(S, { session: '', turns: [], open: -1, view: 'list', cv: null, asks: {}, draft: {}, texts: {}, shown: {} }); sessionStorage.removeItem(KEEP); draw(); $('#q').focus(); },
};
const fail = e => { toast(problem(e)); };
document.addEventListener('click', e => {
  if (e.target.closest('label,input,textarea,summary')) return;
  const b = e.target.closest('[data-act]'); if (!b || b.disabled) return;
  $('#toast').textContent = ''; Promise.resolve(ACT[b.dataset.act](b.dataset.v, b)).catch(fail);
});
document.addEventListener('change', e => {
  const t = e.target;
  if (t.dataset.pick) toggle([t.dataset.pick], t.checked);
  else if (t.dataset.all) toggle(people(turn()).filter(m => m.group === t.dataset.all).map(m => m.cv_id), t.checked);
  else return;
  setTimeout(draw);
});
document.addEventListener('input', e => { if (e.target.id === 'pq') S.draft[S.cv] = e.target.value; });
document.addEventListener('submit', e => {
  e.preventDefault();
  if (e.target.id === 'pf') askPerson($('#pq').value).catch(fail);
  else if (e.target.id === 'ask' && !LIVE.ctl && $('#q').value.trim()) { const q = $('#q').value; $('#q').value = ''; ask(q).catch(fail); }
});
// Enter để gửi, Shift+Enter xuống dòng; bỏ qua khi bộ gõ tiếng Việt đang ghép chữ.
$('#q').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!LIVE.ctl) $('#ask').requestSubmit(); } });

// ---------- khởi động ----------
let kept = {}; try { kept = JSON.parse(sessionStorage.getItem(KEEP)) || {}; } catch { /* dữ liệu cũ hỏng */ }
if (Array.isArray(kept.turns)) {
  S.session = kept.session; S.open = kept.open;
  S.turns = kept.turns.map(t => t.phase === 'done' || t.phase === 'lost' ? t : { ...t, phase: 'lost', error: 'Trang đã được tải lại giữa chừng.' });
}
draw('now'); loadPeople();
const passed = sessionStorage.getItem('hoi-dap-cau');
if (passed) { sessionStorage.removeItem('hoi-dap-cau'); ask(passed).catch(fail); }
api.count('indexed').then(n => { S.ready = n; if (!S.turns.length) draw(); }, e => { if (!S.turns.length) toast(problem(e)); });
