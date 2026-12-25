// UC08 — Trang Hỏi đáp CV: câu trả lời ngắn, danh sách để làm việc, CV mở bên cạnh.
import { api } from './api.js';
import { $, dialog, download, load, problem as explain, toast } from './shell.js';
import { clip, csv, esc, highlight, locate, many } from './text.js';

const KEEP = 'qa', PAGE = 50, MAX_CHOSEN = 50, SHORT = 3;
const EXAMPLES = ['Who has more than 3 years of Python and has used Docker?', 'Which candidates have PostgreSQL experience in fintech?', 'Who has built data pipelines with Airflow?'];
const REVIEW = 'What are the strengths and weaknesses of this person?';
/** F7.8 — Thứ tự và tên các nhóm; `also` là người có trong câu trả lời nhưng không có trong danh sách quét. */
const GROUPS = { estimated: 'By years of experience', confirmed: 'Good match', also: 'Possibly related', unchecked: 'Not checked closely', mentioned: 'Only mentioned' };
const S = { session: '', turns: [], open: -1, view: 'list', cv: null, quote: null, shown: {}, more: false, people: {}, texts: {}, asks: {}, draft: {}, ready: null };
const LIVE = { ctl: null, t0: 0 };

// Câu báo lỗi chung khuyên đổi phương pháp xếp hạng, không hợp với trang này.
const problem = e => e.code === 'llm_unavailable' ? 'The language model is not ready. Try again in a few minutes.' : explain(e);
/** Câu cố định do máy chủ viết bằng tiếng Việt (core/qa/answer.py, core/qa/guard.py). */
const plain = t => t === 'Không tìm thấy ứng viên phù hợp trong dữ liệu.' ? 'No matching candidates were found.'
  : t.startsWith('Hệ thống không lọc hay so sánh ứng viên theo tuổi') ? 'The system does not filter or compare candidates by age, gender, religion, hometown, marital status or other personal traits.'
    : t.replace(/^Tìm thấy (\d+) người liên quan nhất; trong kho có thể còn người khác\.$/, (_, n) => `Found the ${many(+n, 'most relevant person', 'most relevant people')}; the library may hold others.`);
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
const years = m => { const y = typeof m.years === 'number' ? m.years : (S.people[m.cv_id] || {}).total_years; return typeof y === 'number' ? `about ${many(Math.round(y * 10) / 10, 'year')}` : 'years unknown'; };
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
  const head = `<div class="row between"><h3>${g === 'unchecked' && busy ? 'Checking closely' : GROUPS[g]} (${rows.length})</h3>${closed ? `<button class="link" id="show-${g}" data-act="show" data-v="${g}">Show ${many(rows.length, 'person', 'people')}</button>` : `<label><input type="checkbox" id="all-${g}" data-all="${g}"${on === rows.length ? ' checked' : ''}> Select the whole group</label>`}</div>${g === 'mentioned' ? '<p class="mute small">They mention it but do not seem to answer the question.</p>' : ''}`;
  if (closed) return `<section>${head}</section>`;
  const line = m => { const id = esc(m.cv_id), r = role(m.cv_id); return `<tr data-act="open" data-v="${id}"><td><input type="checkbox" id="c-${id}" data-pick="${id}" aria-label="Select ${id}"${t.picked.includes(m.cv_id) ? ' checked' : ''}></td><td><button class="link" id="o-${id}" data-act="open" data-v="${id}">${esc(r || m.cv_id)}</button><br><span class="mute small">${r ? `${id}, ` : ''}${years(m)}</span></td><td>${m.line ? esc(m.line) : m.quotes.slice(0, 2).map(q => `<q>${esc(q)}</q>`).join(' ') || '<span class="mute">The CV gives no dates.</span>'}</td></tr>`; };
  return `<section>${head}<div class="tw res who"><table><thead><tr><th aria-label="Select"></th><th>Candidate</th><th>In the CV</th></tr></thead><tbody>${rows.slice(0, max).map(line).join('')}</tbody></table>${rows.length > max ? `<p class="more">Showing ${max} of ${rows.length} people. <button class="link" id="more-${g}" data-act="more" data-v="${g}">Show more</button></p>` : ''}</div></section>`;
}
function body(t) {
  const a = t.answer, all = people(t), again = `<button class="link" id="again" data-act="again">Ask again</button>`;
  const status = t.phase === 'wait' ? `<p class="load" role="status">Searching the CV library… <span id="sec">${wait()}</span> s</p>` : t.phase === 'scan' ? `<p class="load" role="status">Checking each person closely… <span id="sec">${wait()}</span> s. You can open CVs now.</p>` : '';
  const trouble = t.phase === 'lost' ? `<p class="note">${esc(t.error || 'Stopped.')} ${a ? 'Not everyone below was checked closely.' : ''} ${LIVE.ctl ? '' : again}</p>` : '';
  if (!a) return status + trouble;
  if (a.status === 'refused') return `<div class="doc plain"><b>This question cannot be answered.</b> ${esc(plain(a.answer))}</div>`;
  const hidden = t.dropped && !all.length;
  const lead = hidden ? '<p class="note">The quotes could not be matched with the source CVs, so the answer is hidden. Please ask again.</p>' : `<p class="lead">${esc(plain(a.answer))}</p>`;
  return `${lead}${status}${trouble}${Object.keys(GROUPS).map(g => group(t, g, all)).join('')}${typeof a.scanned_cvs === 'number' && t.phase === 'done' ? `<p class="mute small">Searched ${many(a.scanned_cvs, 'CV')}.</p>` : ''}`;
}
function list() {
  if (!S.turns.length) return `<div class="stack start"><div><h2>Find people by asking</h2><p class="mute">Ask about skills or experience. You get a list of candidates, can open each CV, and can send good matches to Screening.</p></div>${S.ready === 0 ? '<p class="note">No CVs are ready. <a class="link" href="../screening/">Upload CVs on the Screening page</a></p>' : ''}<div><h3>Example questions</h3><ul class="ex">${EXAMPLES.map((q, i) => `<li><button class="link" id="ex${i}" data-act="example" data-v="${i}">${esc(q)}</button></li>`).join('')}</ul></div></div>`;
  const old = S.open >= SHORT && !S.more ? S.open - 1 : 0;
  return `${old ? `<p><button class="link" id="older" data-act="older">Show ${many(old, 'earlier question')}</button></p>` : ''}${S.turns.map((t, i) => i < old ? '' : i === S.open ? `<article class="turn stack" id="now"><h2>${esc(t.question)}</h2>${body(t)}</article>` : `<button class="was" id="t${i}" data-act="turn" data-v="${i}"><b>${esc(t.question)}</b><span class="mute small">${esc(t.answer ? t.answer.status === 'refused' ? 'Not answered' : plain(t.answer.answer) : t.error || 'Searching…')}</span></button>`).join('')}`;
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
  box.innerHTML = thread().map((a, n) => { const own = rows.filter(r => r.id.startsWith(`p${n}-`)); return `<article class="pa"><h4>${esc(a.question)}</h4>${a.wait ? load('Reading the CV…') : a.error ? `<p class="note err" role="alert">${esc(a.error)} <button class="link" data-act="reask" data-v="${n}">Ask again</button></p>` : `${prose(a.text)}${own.length ? `<details${own.some(r => r.id === S.quote) ? ' open' : ''}><summary>See in the CV</summary>${own.map(quoteBtn).join('')}</details>` : ''}`}</article>`; }).reverse().join('');
  if (had) { const e = document.getElementById(had); if (e) e.focus({ preventScroll: true }); }
  $('#pask').disabled = thread().some(a => a.wait); $('#review').disabled = $('#pask').disabled;
}
function paintCv(jump) {
  const box = $('#cv'), t = S.texts[S.cv]; if (!box) return;
  const rows = evidence();
  if (!rows.some(r => r.id === S.quote)) S.quote = rows.length ? rows[0].id : null;
  $('#ev').innerHTML = rows.filter(r => r.id.startsWith('e')).map(quoteBtn).join('');
  paintAsks();
  box.innerHTML = !t ? load('Loading the CV…') : t.fail ? `<p class="note err" style="margin:0 24px" role="alert">${esc(t.fail)}</p>` : !t.text ? '<p class="pad">This CV has no anonymized text to show.</p>'
    : `<div class="cv">${highlight(t.text, rows.map(r => ({ ...r.at, req_id: r.id })), rows.map(r => ({ req_id: r.id, requirement: r.quote, evidence: [{ quote: r.at.quote, verified: true }] })), S.quote)}</div>`;
  const cur = jump && $('.cv mark.cur'); if (cur) cur.scrollIntoView({ block: 'center' });
}
function person() {
  const t = turn(), all = people(t).filter(m => m.group !== 'mentioned' || S.shown.mentioned || m.cv_id === S.cv), i = all.findIndex(m => m.cv_id === S.cv), m = all[i], r = role(S.cv), on = t.picked.includes(S.cv);
  return `<div class="dh"><div><button class="link" id="back" data-act="list">← List</button><h2>${esc(r || S.cv)}, ${years(m)}</h2><p class="small mute">${r ? `${esc(S.cv)}. ` : ''}${esc(t.question)}</p></div><div class="row"><button class="btn ${on ? 'on' : ''}" id="pick1" data-act="pick" aria-pressed="${on}">${on ? 'Selected' : 'Select'}</button><button class="btn" id="prev" data-act="nav" data-v="${i ? esc(all[i - 1].cv_id) : ''}"${i ? '' : ' disabled'}>Previous person</button><button class="btn" id="next" data-act="nav" data-v="${i < all.length - 1 ? esc(all[i + 1].cv_id) : ''}"${i < all.length - 1 ? '' : ' disabled'}>Next person</button></div></div>
<div class="panes"><section class="pane" aria-label="What was found"><div class="pad stack">${m.line ? `<p class="lead">${esc(m.line)}</p>` : ''}<div id="ev"></div><form id="pf" class="stack"><label class="f">Ask about this person<input id="pq" maxlength="500" autocomplete="off" value="${esc(S.draft[S.cv])}"></label><div class="row"><button class="btn pri" id="pask">Ask</button><button class="btn" id="review" type="button" data-act="review">Strengths and weaknesses</button></div></form><div id="asks"></div></div></section>
<section class="pane" aria-label="Anonymized CV"><h3 style="padding:12px 24px">Anonymized CV</h3><div id="cv"></div></section></div>`;
}

// ---------- vẽ ----------
function strip() {
  const t = turn(), n = t ? t.picked.length : 0, over = n > MAX_CHOSEN;
  $('#picked').innerHTML = n && S.view === 'list' ? `<p><b>${many(n, 'CV')} selected</b>${over ? ` <span class="small">Each screening takes at most ${MAX_CHOSEN} CVs.</span>` : ''}</p><div class="row"><button class="link" id="unpick" data-act="unpick">Clear selection</button><button class="btn" id="csv" data-act="csv">Download CSV</button><button class="btn pri" id="screen" data-act="screen"${over ? ' disabled' : ''}>Screen these CVs</button></div>` : '';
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
  if (S.turns.includes(t)) { if (S.view === 'cv' && t.phase === 'done') toast('Finished checking. Go back to the list to see the results.'); update(); }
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
  pick: (v, b) => { const on = !turn().picked.includes(S.cv); toggle([S.cv], on); b.classList.toggle('on', on); b.setAttribute('aria-pressed', on); b.textContent = on ? 'Selected' : 'Select'; },
  unpick: () => { turn().picked = []; remember(); draw(); },
  quote: v => { S.quote = v; paintCv(true); }, req: v => { S.quote = v; paintCv(); const e = document.getElementById(`q-${v}`); if (e) e.scrollIntoView({ block: 'nearest' }); },
  review: () => askPerson(REVIEW),
  reask: v => { const [a] = S.asks[S.cv].splice(+v, 1); askPerson(a.question); },
  screen: () => { location.href = `../screening/?cv_ids=${turn().picked.join(',')}`; },
  csv: () => { const t = turn(), rows = (t.answer.matches || []), pick = people(t).filter(m => t.picked.includes(m.cv_id)); download(new Blob([csv(['cv_id', 'verdict', 'total_years', 'evidence'], pick.map(p => { const m = rows.find(x => x.cv_id === p.cv_id); return m ? [m.cv_id, m.verdict, m.total_years, (m.evidence || []).map(e => e.quote).join(' | ')] : [p.cv_id, '', p.years, p.quotes.join(' | ')]; }))], { type: 'text/csv' }), 'selected_cvs.csv'); },
  fresh: () => dialog('<h2>Start over?</h2><p>The questions and answers here will be deleted.</p><div class="row"><button class="btn" data-act="close">Keep</button><button class="btn pri" data-act="wipe">Start over</button></div>'),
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
  S.turns = kept.turns.map(t => t.phase === 'done' || t.phase === 'lost' ? t : { ...t, phase: 'lost', error: 'The page was reloaded before the answer finished.' });
}
draw('now'); loadPeople();
const passed = sessionStorage.getItem('qa-question');
if (passed) { sessionStorage.removeItem('qa-question'); ask(passed).catch(fail); }
api.count('indexed').then(n => { S.ready = n; if (!S.turns.length) draw(); }, e => { if (!S.turns.length) toast(problem(e)); });
