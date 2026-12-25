// UC08 — Trang Hỏi đáp CV: các cuộc chat đã lưu bên trái, luồng chat ở giữa, CV mở bên cạnh.
import { api } from './api.js';
import { $, dialog, download, load, problem as explain, toast } from './shell.js';
import { clip, csv, esc, highlight, locate, many } from './text.js';

const PAGE = 50, FIRST = 5, MAX_CHOSEN = 50, POLL = 3000, PICKED = 'qa-picked';
const EXAMPLES = ['Who has more than 3 years of Python and has used Docker?', 'Which candidates have PostgreSQL experience in fintech?', 'Who has built data pipelines with Airflow?'];
const QUICK = { 'Strengths and weaknesses': 'What are the strengths and weaknesses of this person?', 'Most recent job': 'What was their most recent job?', Education: 'What is their education?' };
/** F7.8 — Thứ tự và tên các nhóm; `also` là người có trong câu trả lời nhưng không có trong danh sách quét. */
const GROUPS = { estimated: 'By years of experience', confirmed: 'Good match', also: 'Possibly related', unchecked: 'Not checked closely', mentioned: 'Only mentioned' };
const ICON = {
  plus: 'M12 5v14M5 12h14', edit: 'M5 19h3L18.5 8.5l-3-3L5 16zM13.5 7.5l3 3', trash: 'M5 7h14M10 7V5h4v2M7 7l1 12h8l1-12', close: 'M6 6l12 12M18 6L6 18', left: 'M14 6l-6 6 6 6', right: 'M10 6l6 6-6 6',
  good: 'M7 11v9H4v-9zM7 11l4-7c1.7 0 2.5 1.1 2.2 2.6L12.5 10H18a2 2 0 0 1 2 2.3l-1 6A2 2 0 0 1 17 20H7', bad: 'M17 13V4h3v9zM17 13l-4 7c-1.7 0-2.5-1.1-2.2-2.6L11.5 14H6a2 2 0 0 1-2-2.3l1-6A2 2 0 0 1 7 4h10',
  redo: 'M19 12a7 7 0 1 1-2.2-5.1M17.5 3v4.5H13', copy: 'M9 9h10v11H9zM15 9V4H5v11h4', check: 'M5 12.5l4.5 4.5L19 7.5',
};
const icon = n => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON[n]}"/></svg>`;
const ib = (id, act, name, label, v = '', off = false) => `<button class="ib" type="button"${id ? ` id="${id}"` : ''} data-act="${act}" data-v="${esc(v)}" aria-label="${esc(label)}" title="${esc(label)}"${off ? ' disabled' : ''}>${icon(name)}</button>`;

/** Một cuộc chat: {id, title, turns, picked, shown}; lượt: {id, key, question, cv, answer, phase, error, t0}. */
const S = { chats: null, find: '', chat: null, cv: null, from: null, about: null, quote: null, people: {}, texts: {}, ready: null };
/** Câu đang chờ trong trang này; đổi cuộc chat không làm mất. */
const LIVE = { ctl: null, chat: null };
const open = new Map();

// Câu báo lỗi chung khuyên đổi phương pháp xếp hạng, không hợp với trang này.
const problem = e => e.code === 'llm_unavailable' ? 'The language model is not ready. Try again in a few minutes.' : explain(e);
/** Câu cố định do máy chủ viết bằng tiếng Việt (core/qa/answer.py, core/qa/guard.py). */
const plain = t => t === 'Không tìm thấy ứng viên phù hợp trong dữ liệu.' ? 'No matching candidates were found.'
  : t.startsWith('Hệ thống không lọc hay so sánh ứng viên theo tuổi') ? 'The system does not filter or compare candidates by age, gender, religion, hometown, marital status or other personal traits.'
    : t.replace(/^Tìm thấy (\d+) người liên quan nhất; trong kho có thể còn người khác\.$/, (_, n) => `Found the ${many(+n, 'most relevant person', 'most relevant people')}; the library may hold others.`);
const upper = t => t.charAt(0).toUpperCase() + t.slice(1);
const newId = () => Array.from(crypto.getRandomValues(new Uint8Array(16)), b => b.toString(16).padStart(2, '0')).join('');
let keys = 0;
const NARROW = matchMedia('(max-width:820px)'); // điện thoại: CV che cả trang, kể cả ô hỏi
const blank = () => ({ id: newId(), title: '', turns: [], picked: [], fresh: true });
const busy = t => t.phase === 'wait' || t.phase === 'scan';
const byKey = k => S.chat.turns.find(t => t.key === +k);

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
/** Đưa một QAAnswer vào lượt; câu hỏi về một người cũng kiểm trích dẫn với CV của người đó. */
async function take(t, a) {
  const raw = a.claims || [], own = t.cv ? raw.map(c => ({ ...c, sources: [{ cv_id: t.cv }] })) : raw, claims = await checked(own);
  t.dropped = raw.length > 0 && !claims.length;
  t.answer = { status: a.status, answer: a.answer, matches: a.matches || [], scanned_cvs: a.scanned_cvs, claims };
}
const PHASE = { running: 'scan', done: 'done', failed: 'lost' };
async function fromServer(row) {
  const t = { key: ++keys, id: row.turn_id, question: row.question, cv: row.cv_id, answer: null, rating: row.rating || null, phase: PHASE[row.status] || 'lost', error: row.status === 'failed' ? 'This answer was not finished.' : '', t0: Date.parse(row.created_at) };
  if (row.answer) await take(t, row.answer); else if (t.phase === 'scan') t.phase = 'wait';
  return t;
}
/** Mỗi người một dòng: gộp danh sách quét với câu kể việc đã làm. */
function people(t) {
  if (t.cv || !t.answer) return [];
  const a = t.answer, claims = new Map(a.claims.map(c => [c.cv_id, c])), list = a.matches.map(m => ({ cv_id: m.cv_id, group: m.verdict || 'unchecked', years: m.total_years, quotes: (m.evidence || []).map(e => e.quote).filter(Boolean) }));
  for (const c of claims.values()) if (!list.some(m => m.cv_id === c.cv_id)) list.push({ cv_id: c.cv_id, group: a.matches.length ? 'also' : 'confirmed', quotes: [] });
  for (const m of list) { const c = claims.get(m.cv_id); if (c) { m.line = c.text; m.quotes = [...new Set([c.quote, ...m.quotes])]; } }
  return Object.keys(GROUPS).flatMap(g => list.filter(m => m.group === g));
}
const role = id => { const p = S.people[id] || {}; return clip(p.headline || ((p.experiences || [])[0] || {}).title, 60); };
const years = (id, own) => { const y = typeof own === 'number' ? own : (S.people[id] || {}).total_years; return typeof y === 'number' ? `about ${many(Math.round(y * 10) / 10, 'year')}` : 'years unknown'; };
const called = id => role(id) || id;
let loading = false;
/** Chức danh của những người đang hiện trên màn hình; thiếu thì dùng mã CV. */
async function loadPeople() {
  if (loading) return;
  const todo = [...new Set([...document.querySelectorAll('[data-who]')].map(e => e.dataset.who))].filter(id => !(id in S.people)); if (!todo.length) return;
  loading = true;
  await Promise.all(Array.from({ length: 6 }, async () => {
    for (let id = todo.shift(); id; id = todo.shift()) try { S.people[id] = (await api.extracted(id)).data || {}; } catch { S.people[id] = {}; }
  }));
  loading = false; draw(); if (S.cv) paintHead();
}
function rememberPicked() {
  // Chỉ mã CV đang chọn, trong tab này: quay lại từ trang Sàng lọc vẫn còn.
  try { sessionStorage.setItem(PICKED, JSON.stringify({ chat: S.chat.id, ids: S.chat.picked })); } catch { /* hết chỗ hoặc bị chặn */ }
}

// ---------- danh sách cuộc chat ----------
function day(iso) {
  const at = new Date(iso), now = new Date(), days = Math.round((new Date(now.getFullYear(), now.getMonth(), now.getDate()) - new Date(at.getFullYear(), at.getMonth(), at.getDate())) / 864e5);
  return days <= 0 ? 'Today' : days === 1 ? 'Yesterday' : days <= 7 ? 'Last 7 days' : 'Older';
}
function chatRows(where) {
  if (!S.chats) return '';
  const want = S.find.trim().toLowerCase(), rows = S.chats.filter(c => c.title.toLowerCase().includes(want));
  let last = '';
  return rows.map(c => {
    const d = day(c.updated_at), cur = S.chat && c.session_id === S.chat.id, id = esc(c.session_id), head = d === last ? '' : `<p class="grp">${d}</p>`; last = d;
    return `${head}<div class="ci-r${cur ? ' cur' : ''}"><button id="${where}-${id}" data-act="chat" data-v="${id}" title="${esc(c.title)}"${cur ? ' aria-current="true"' : ''}>${esc(c.title)}</button>${ib('', 'rename', 'edit', `Rename “${clip(c.title, 40)}”`, c.session_id)}${ib('', 'remove', 'trash', `Delete “${clip(c.title, 40)}”`, c.session_id)}</div>`;
  }).join('') || `<p class="small mute" style="padding:8px 10px">${S.chats.length ? 'No chat has that name.' : 'Your chats are saved here.'}</p>`;
}
function paintChats() {
  if (!$('#chatlist')) $('#chats').innerHTML = `<button class="btn new" id="fresh" data-act="fresh">${icon('plus')}New chat</button><input id="find" type="search" aria-label="Search chats" placeholder="Search chats" autocomplete="off"><div class="chatlist" id="chatlist"></div>`;
  $('#find').hidden = !S.chats || S.chats.length < 8;
  const had = document.activeElement && document.activeElement.id;
  $('#chatlist').innerHTML = chatRows('c');
  if ($('#dlglist')) $('#dlglist').innerHTML = chatRows('d');
  const e = had && document.getElementById(had); if (e && e !== document.activeElement) e.focus({ preventScroll: true });
}
async function loadChats() { try { S.chats = await api.chats(); paintChats(); } catch (e) { S.chats ||= []; paintChats(); toast(problem(e)); } }

// ---------- luồng chat ----------
const wait = t => Math.max(0, Math.round((Date.now() - t.t0) / 1000));
const dots = '<span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>';
function group(t, g, all) {
  const rows = all.filter(m => m.group === g); if (!rows.length) return '';
  const picked = S.chat.picked, shown = t.shown ||= {}, closed = g === 'mentioned' && !shown[g], max = shown[g] || FIRST, on = rows.filter(m => picked.includes(m.cv_id)).length;
  const name = g === 'unchecked' && busy(t) ? 'Checking closely' : GROUPS[g], more = (label, id) => `<button class="link" id="${id}-${g}-${t.key}" data-act="more" data-v="${t.key}" data-g="${g}">${label}</button>`;
  const head = `<div class="row between"><h3>${name} (${rows.length})</h3>${closed ? more(`Show ${many(rows.length, 'person', 'people')}`, 'show') : rows.length > 1 ? `<label class="small"><input type="checkbox" id="all-${g}-${t.key}" data-all="${g}" data-t="${t.key}"${on === rows.length ? ' checked' : ''}> Select all ${rows.length}</label>` : ''}</div>${g === 'mentioned' ? '<p class="mute small">They mention it but do not seem to answer the question.</p>' : ''}`;
  if (closed) return `<section>${head}</section>`;
  const line = m => { const id = esc(m.cv_id), r = role(m.cv_id); return `<li data-act="open" data-v="${id}" data-t="${t.key}" data-who="${id}"${S.cv === m.cv_id ? ' class="cur"' : ''}><input type="checkbox" id="p-${t.key}-${id}" data-pick="${id}" aria-label="Select ${esc(called(m.cv_id))}"${picked.includes(m.cv_id) ? ' checked' : ''}><div><button class="link" id="o-${t.key}-${id}" data-act="open" data-v="${id}" data-t="${t.key}">${esc(r || m.cv_id)}</button> <span class="mute small">${r ? `${id}, ` : ''}${years(m.cv_id, m.years)}</span><p>${m.line ? esc(m.line) : m.quotes.slice(0, 2).map(q => `<q>${esc(q)}</q>`).join(' ') || '<span class="mute">The CV gives no dates.</span>'}</p></div><button class="btn" id="a-${t.key}-${id}" data-act="askAbout" data-v="${id}" data-t="${t.key}" aria-label="Ask about ${esc(called(m.cv_id))}">Ask</button></li>`; };
  return `<section>${head}<ul class="ppl">${rows.slice(0, max).map(line).join('')}</ul>${rows.length > max ? `<p class="small">${more(`Show ${Math.min(PAGE, rows.length - max)} more`, 'more')} <span class="mute">${max} of ${rows.length} shown</span></p>` : ''}</section>`;
}
function prose(t) {
  // Dòng kết thúc bằng ":" là tiêu đề phần, dòng "- " là gạch đầu dòng.
  let html = '', items = [];
  const flush = () => { if (items.length) html += `<ul class="dash">${items.map(x => `<li>${esc(x)}</li>`).join('')}</ul>`; items = []; };
  for (const l of String(t || '').split('\n').map(x => x.trim()).filter(Boolean)) if (l.startsWith('- ')) items.push(l.slice(2)); else { flush(); html += l.endsWith(':') ? `<h4>${esc(l.slice(0, -1))}</h4>` : `<p>${esc(l)}</p>`; }
  flush(); return html;
}
/** F7.12 — Dãy nút dưới câu trả lời: đánh giá, hỏi lại, sao chép. */
function actions(t, extra = '') {
  const rate = (v, label) => `<button class="ib" type="button" id="${v}-${t.key}" data-act="rate" data-t="${t.key}" data-v="${v}" aria-pressed="${t.rating === v}" aria-label="${label}" title="${label}">${icon(v)}</button>`;
  return `<div class="acts">${t.id ? rate('good', 'Good answer') + rate('bad', 'Bad answer') : ''}${ib(`redo-${t.key}`, 'redo', 'redo', 'Ask again', t.key)}${ib(`copy-${t.key}`, 'copy', t.copied ? 'check' : 'copy', t.copied ? 'Copied' : 'Copy answer', t.key)}${extra}</div>`;
}
function reply(t) {
  const a = t.answer, where = t.cv ? 'Reading the CV…' : t.phase === 'scan' ? 'Checking each person closely…' : 'Searching the CV library…';
  const status = busy(t) ? `<p class="mute" role="status">${dots}${where} <span data-sec="${t.key}">${wait(t)}</span> s${t.phase === 'scan' && !t.cv ? '. You can open CVs now.' : ''}</p>` : '';
  const trouble = t.phase === 'lost' ? `<p class="note">${esc(t.error || 'Stopped.')} ${a && !t.cv ? 'Not everyone below was checked closely.' : ''} <button class="link" id="again-${t.key}" data-act="again" data-v="${t.key}">Ask again</button></p>` : '';
  if (!a) return status + trouble;
  const acts = extra => t.phase === 'done' ? actions(t, extra) : '';
  if (a.status === 'refused') return `<div class="note"><b>This question cannot be answered.</b> ${esc(plain(a.answer))}</div>${acts()}`;
  if (t.cv) return t.dropped ? hiddenAnswer : `${prose(plain(a.answer))}${a.claims.length ? `<details id="d-${t.key}"${t.wide ? ' open' : ''}><summary data-more="${t.key}">See in the CV</summary>${[...new Set(a.claims.map(c => c.quote))].map((q, i) => `<button class="qt" id="q-${t.key}-${i}" data-act="quote" data-t="${t.key}" data-v="${i}"><q>${esc(q)}</q></button>`).join('')}</details>` : ''}${acts()}`;
  const all = people(t);
  return `${t.dropped && !all.length ? hiddenAnswer : `<p class="lead">${esc(plain(a.answer))}</p>`}${status}${trouble}${Object.keys(GROUPS).map(g => group(t, g, all)).join('')}${acts(typeof a.scanned_cvs === 'number' ? `<span class="mute small">Searched ${many(a.scanned_cvs, 'CV')}</span>` : '')}`;
}
const hiddenAnswer = '<p class="note">The quotes could not be matched with the source CVs, so the answer is hidden. Please ask again.</p>';
function bubble(t) {
  return `<article class="t" id="t-${t.key}"><div class="me">${t.cv ? `<button class="link" id="w-${t.key}" data-act="open" data-v="${esc(t.cv)}" data-who="${esc(t.cv)}">About ${esc(called(t.cv))}</button>` : ''}${esc(t.question)}</div><div class="ans">${reply(t)}</div></article>`;
}
function hello() {
  return `<div class="hello"><div><h2>Who are you looking for?</h2><p class="mute">Ask about skills or experience. Open any CV to ask about that person, or send the people you select to Screening.</p></div>${S.ready === 0 ? '<p class="note">No CVs are ready. <a class="link" href="../screening/">Upload CVs on the Screening page</a></p>' : ''}<div class="sug">${EXAMPLES.map((q, i) => `<button id="ex${i}" data-act="example" data-v="${i}">${esc(q)}</button>`).join('')}</div></div>`;
}
function draw(to) {
  const m = $('#content'), had = document.activeElement && m.contains(document.activeElement) && document.activeElement.id, y = m.scrollTop;
  try { m.innerHTML = S.chat.loading ? load('Opening the chat…') : S.chat.error ? `<p class="note err" role="alert">${esc(S.chat.error)}</p>` : S.chat.turns.length ? S.chat.turns.map(bubble).join('') : hello(); } catch (e) { m.innerHTML = `<p class="note err" role="alert">${esc(problem(e))}</p>`; }
  m.scrollTop = y; strip(); composer(); loadPeople();
  const e = had && document.getElementById(had); if (e) e.focus({ preventScroll: true });
  if (to === 'last' && S.chat.turns.length) m.lastElementChild.scrollIntoView({ block: 'start' });
}
function strip() {
  const n = S.chat.picked.length, over = n > MAX_CHOSEN;
  $('#picked').innerHTML = n ? `<div class="picked"><p><b>${many(n, 'CV')} selected</b>${over ? ` <span class="small">Each screening takes at most ${MAX_CHOSEN} CVs.</span>` : ''}</p><div class="row"><button class="link" id="unpick" data-act="unpick">Clear</button><button class="btn" id="csv" data-act="csv">Download CSV</button><button class="btn pri" id="screen" data-act="screen"${over ? ' disabled' : ''}>Screen these CVs</button></div></div>` : '';
}
function composer() {
  const here = LIVE.ctl && LIVE.chat === S.chat;
  $('#send').hidden = !!here; $('#stop').hidden = !here; $('#send').disabled = !!LIVE.ctl || S.chat.loading;
  $('#send').title = LIVE.ctl && !here ? 'Waiting for the answer in another chat' : '';
  $('#q').placeholder = S.about ? 'Ask about this person' : S.chat.turns.length ? 'Ask a follow-up, or something new' : 'Ask about candidates’ skills or experience';
  $('#about').innerHTML = S.about ? `<div class="about"><span class="chip2" data-who="${esc(S.about)}">About ${esc(called(S.about))}${ib('unabout', 'unabout', 'close', 'Ask about all CVs instead')}</span>${Object.keys(QUICK).map(k => `<button type="button" class="quick" data-act="quick" data-v="${k}"${LIVE.ctl ? ' disabled' : ''}>${k}</button>`).join('')}</div>` : '';
}
setInterval(() => document.querySelectorAll('[data-sec]').forEach(e => { const t = byKey(e.dataset.sec); if (t) e.textContent = wait(t); }), 1000);

// ---------- CV bên cạnh ----------
/** Mọi trích dẫn về người này trong cuộc chat; câu đang xem đứng đầu. */
function evidence() {
  const t = S.texts[S.cv] && S.texts[S.cv].text, quotes = S.chat.turns.flatMap(x => x.cv === S.cv ? (x.answer ? x.answer.claims.map(c => c.quote) : []) : people(x).filter(m => m.cv_id === S.cv).flatMap(m => m.quotes));
  if (!t) return [];
  const rows = new Map(); for (const q of quotes) { const at = locate(t, q); if (at && !rows.has(at.quote)) rows.set(at.quote, at); }
  return [...rows.values()].sort((a, b) => a.start - b.start);
}
function neighbours() { const t = S.from && byKey(S.from), all = t ? people(t).filter(m => m.group !== 'mentioned' || (t.shown || {}).mentioned || m.cv_id === S.cv) : [], i = all.findIndex(m => m.cv_id === S.cv); return [all[i - 1], all[i + 1], all[i]]; }
function paintHead() {
  const [prev, next, m] = neighbours(), r = role(S.cv), on = S.chat.picked.includes(S.cv), rows = evidence(), i = rows.findIndex(q => q.quote === S.quote), had = document.activeElement && document.activeElement.id;
  $('#vhead').innerHTML = `<div><div><h2>${esc(r || S.cv)}</h2><p class="small mute">${r ? `${esc(S.cv)}, ` : ''}${years(S.cv, m && m.years)}. Anonymized CV</p></div>${ib('shut', 'shut', 'close', 'Close the CV')}</div><div class="row"><button class="btn ${on ? 'on' : ''}" id="pick1" data-act="pick" aria-pressed="${on}">${on ? 'Selected' : 'Select'}</button><button class="btn" id="save1" data-act="saveCv">Download</button><button class="btn narrow-only" id="ask1" data-act="askHere">Ask about this person</button>${rows.length ? `<span class="step">${ib('qprev', 'quoteStep', 'left', 'Previous highlight', -1, rows.length < 2)}Highlight ${i + 1} of ${rows.length}${ib('qnext', 'quoteStep', 'right', 'Next highlight', 1, rows.length < 2)}</span>` : ''}${prev || next ? `<span class="step nav">${ib('prev', 'nav', 'left', 'Previous person', prev ? prev.cv_id : '', !prev)}Person${ib('next', 'nav', 'right', 'Next person', next ? next.cv_id : '', !next)}</span>` : ''}</div>`;
  const e = had && document.getElementById(had); if (e && !e.disabled) e.focus({ preventScroll: true });
}
function paintCv(jump) {
  if (!S.cv) return;
  const rows = evidence(), t = S.texts[S.cv];
  if (!rows.some(r => r.quote === S.quote)) S.quote = rows.length ? rows[0].quote : null;
  paintHead();
  const y = $('#cv').scrollTop, id = q => `e${rows.findIndex(r => r.quote === q)}`;
  $('#cv').innerHTML = !t ? load('Loading the CV…') : t.fail ? `<p class="note err" style="margin:0 24px" role="alert">${esc(t.fail)}</p>` : !t.text ? '<p class="pad">This CV has no anonymized text to show.</p>'
    : `<div class="cv">${highlight(t.text, rows.map(r => ({ ...r, req_id: id(r.quote) })), rows.map(r => ({ req_id: id(r.quote), requirement: r.quote, evidence: [{ quote: r.quote, verified: true }] })), id(S.quote))}</div>`;
  const cur = jump && $('.cv mark.cur'); if (cur) cur.scrollIntoView({ block: 'center' }); else $('#cv').scrollTop = jump ? 0 : y;
}
async function openCv(id, from, quote) {
  const v = $('#viewer'); Object.assign(S, { cv: id, about: id, from: from ? +from : null, quote: quote || null });
  if (v.hidden) { v.innerHTML = '<div class="vh1" id="vhead"></div><div id="cv" tabindex="0"></div>'; v.hidden = false; }
  draw(); paintCv(true);
  if (!(id in S.people)) { try { S.people[id] = (await api.extracted(id)).data || {}; } catch { S.people[id] = {}; } if (S.cv === id) { paintHead(); draw(); } }
  if (S.texts[id] && !S.texts[id].fail) return;
  await text(id); if (S.cv === id) paintCv(true);
}
function shut() {
  const id = S.cv, from = S.from; Object.assign(S, { cv: null, about: null, from: null, quote: null }); $('#viewer').hidden = true; $('#viewer').innerHTML = ''; draw();
  const e = id && document.getElementById(`o-${from}-${id}`); if (e) e.focus({ preventScroll: true });
}

// ---------- hỏi ----------
/** Cuộc chat vừa có thêm câu hỏi lên đầu danh sách. */
function bump(c) {
  const row = (S.chats ||= []).find(x => x.session_id === c.id) || { session_id: c.id, title: c.title };
  row.updated_at = new Date().toISOString(); S.chats = [row, ...S.chats.filter(x => x !== row)]; paintChats();
}
async function ask(question, cv = null) {
  question = question.trim(); const c = S.chat; if (!question || LIVE.ctl || c.loading) return;
  const t = { key: ++keys, id: null, question, cv, answer: null, phase: 'wait', error: '', t0: Date.now() }, ctl = new AbortController();
  c.turns = c.turns.filter(x => !(x.phase === 'lost' && x.question === question && x.cv === cv)); c.turns.push(t); c.title ||= question.slice(0, 120);
  if (c.fresh) { c.fresh = false; open.set(c.id, c); history.replaceState(null, '', `#${c.id}`); }
  Object.assign(LIVE, { ctl, chat: c }); bump(c); draw('last');
  const update = () => {
    if (S.chat !== c) return;
    // Người dùng đang ở cuối thì đưa đầu câu trả lời mới vào tầm nhìn; đã cuộn đi thì giữ nguyên.
    const m = $('#content'), end = m.scrollTop + m.clientHeight >= m.scrollHeight - 8;
    draw(end ? 'last' : ''); if (S.cv) paintCv();
  };
  try {
    if (cv) { const a = await api.askPerson(cv, question, c.id); await take(t, a); }
    else for await (const { answer, turn_id } of api.askSteps(question, c.id, ctl.signal)) {
      if (turn_id) t.id = turn_id;
      const next = { cv: null }; await take(next, answer); if (ctl.signal.aborted) break;
      t.answer = next.answer; t.dropped = next.dropped; t.phase = 'scan'; update();
    }
    t.phase = t.answer && (cv || !ctl.signal.aborted) ? 'done' : 'lost';
  } catch (e) { t.phase = 'lost'; t.error = ctl.signal.aborted ? '' : problem(e); }
  // Câu hỏi về một người trả thẳng câu trả lời, nên lấy mã lượt từ cuộc chat đã lưu để đánh giá được.
  if (t.phase === 'done' && !t.id) try { t.id = (await api.chat(c.id)).turns.findLast(x => x.question === question && x.cv_id === cv).turn_id; } catch { /* lượt không lưu được: không có nút đánh giá */ }
  if (LIVE.ctl === ctl) Object.assign(LIVE, { ctl: null, chat: null });
  if (S.chat === c) update(); else { composer(); if (open.has(c.id)) toast(`The answer in “${clip(c.title, 40)}” is ready.`); }
}
async function openChat(id) {
  shut(); $('#dlg').close();
  let c = open.get(id); const known = !!c;
  if (!known) { c = { id, title: '', turns: [], picked: [], loading: true }; open.set(id, c); }
  S.chat = c; history.replaceState(null, '', `#${id}`); paintChats(); draw('last');
  if (!known) await refresh(c);
  if (S.chat === c) { $('#content').scrollTop = 0; draw('last'); }
}
/** Đọc lại từ máy chủ; giữ những gì người dùng đang mở và đang chọn. */
async function refresh(c) {
  try {
    const body = await api.chat(c.id), rows = await Promise.all(body.turns.map(fromServer));
    c.turns = rows.map(t => { const old = c.turns.find(x => x.id === t.id); return old ? { ...t, key: old.key, shown: old.shown, wide: old.wide } : t; }); c.title = body.title; c.error = '';
  } catch (e) { if (c.loading) { c.error = problem(e); open.delete(c.id); } }
  c.loading = false;
}
// Câu đang chạy trên máy chủ nhưng không phải do trang này chờ: hỏi lại tới khi xong.
setInterval(async () => {
  const c = S.chat; if (!c || c.loading || c.polling || LIVE.chat === c || !c.turns.some(busy)) return;
  c.polling = true; await refresh(c); c.polling = false; if (S.chat === c) { draw(); if (S.cv) paintCv(); }
}, POLL);
function fresh() {
  shut(); $('#dlg').close(); S.chat = blank(); history.replaceState(null, '', location.pathname); paintChats(); draw(); $('#q').focus();
}
const toggle = (ids, on) => { const c = S.chat, rest = c.picked.filter(x => !ids.includes(x)); c.picked = on ? [...rest, ...ids] : rest; rememberPicked(); };
/** Dòng của một người trong câu trả lời gần nhất có người đó. */
const latest = id => { for (const t of [...S.chat.turns].reverse()) { const m = people(t).find(x => x.cv_id === id); if (m) return { m, row: t.answer.matches.find(x => x.cv_id === id) }; } return {}; };
const nameDialog = (id, title) => dialog(`<h2>Rename chat</h2><form id="rename" data-v="${esc(id)}"><label class="f" style="margin-top:12px">Name<input id="name" maxlength="120" required value="${esc(title)}"></label><div class="row"><button class="btn" type="button" data-act="close">Cancel</button><button class="btn pri">Save</button></div></form>`);
const ACT = {
  example: v => ask(EXAMPLES[+v]), quick: v => ask(QUICK[v], S.about),
  again: async v => {
    // Máy chủ có thể vẫn đang làm hoặc đã xong câu này: xem lại trước khi hỏi lần nữa.
    const t = byKey(v), c = S.chat; await refresh(c); if (S.chat !== c) return undefined;
    const kept = c.turns.findLast(x => t.id ? x.id === t.id : x.question === t.question && x.cv === t.cv);
    if (kept && kept !== t && kept.phase !== 'lost') return draw();
    return ask(t.question, t.cv);
  },
  // Máy chủ vẫn trả lời nốt và lưu lại; mở lại cuộc chat sẽ thấy.
  stop: () => { LIVE.ctl.abort(); const t = LIVE.chat.turns.at(-1); if (t.cv) { t.phase = 'lost'; Object.assign(LIVE, { ctl: null, chat: null }); draw(); } $('#q').focus(); },
  more: (v, b) => { const t = byKey(v), g = b.dataset.g; t.shown[g] = g === 'mentioned' && !t.shown[g] ? FIRST : (t.shown[g] || FIRST) + PAGE; draw(); },
  open: (v, b) => openCv(v, b.dataset.t), nav: v => openCv(v, S.from),
  askAbout: async (v, b) => {
    if (NARROW.matches) { S.about = v; draw(); $('#q').focus(); return; }
    const done = openCv(v, b.dataset.t); $('#q').focus(); await done;
  },
  askHere: () => { const id = S.cv; shut(); S.about = id; composer(); $('#q').focus(); },
  unabout: () => { S.about = null; composer(); $('#q').focus(); }, shut,
  pick: () => { toggle([S.cv], !S.chat.picked.includes(S.cv)); draw(); paintHead(); },
  unpick: () => { S.chat.picked = []; rememberPicked(); draw(); if (S.cv) paintHead(); },
  quote: (v, b) => { const t = byKey(b.dataset.t), q = [...new Set(t.answer.claims.map(c => c.quote))][+v]; if (S.cv === t.cv) { S.quote = q; paintCv(true); return undefined; } return openCv(t.cv, null, q); },
  quoteStep: v => { const rows = evidence(), i = rows.findIndex(r => r.quote === S.quote); S.quote = rows[(i + +v + rows.length) % rows.length].quote; paintCv(true); },
  req: v => { S.quote = evidence()[+v.slice(1)].quote; paintCv(); },
  saveCv: async () => { const id = S.cv, t = await text(id); if (t) download(new Blob([t], { type: 'text/plain' }), `${id}.txt`); else toast('This CV could not be downloaded.'); },
  rate: async (v, b) => {
    const t = byKey(b.dataset.t), c = S.chat, old = t.rating; t.rating = old === v ? null : v; draw();
    try { await api.rateTurn(c.id, t.id, t.rating); } catch (e) { t.rating = old; if (S.chat === c) draw(); throw e; }
  },
  // Câu trả lời cũ được giữ; câu mới nằm ở cuối cuộc chat.
  redo: v => { if (LIVE.ctl) { toast('Wait for the current answer to finish.'); return undefined; } const t = byKey(v); return ask(t.question, t.cv); },
  copy: async v => {
    const t = byKey(v), lines = people(t).filter(m => m.group !== 'mentioned').map(m => `- ${called(m.cv_id)} (${m.cv_id}): ${m.line || m.quotes[0] || ''}`);
    try { await navigator.clipboard.writeText([plain(t.answer.answer), ...lines].join('\n')); t.copied = true; draw(); setTimeout(() => { t.copied = false; draw(); }, 1500); } catch { toast('The browser did not allow copying.'); }
  },
  screen: () => { location.href = `../screening/?cv_ids=${S.chat.picked.join(',')}`; },
  csv: () => download(new Blob([csv(['cv_id', 'verdict', 'total_years', 'evidence'], S.chat.picked.map(id => { const { m, row } = latest(id); return row ? [id, row.verdict, row.total_years, (row.evidence || []).map(e => e.quote).join(' | ')] : [id, '', m ? m.years : (S.people[id] || {}).total_years, m ? m.quotes.join(' | ') : '']; }))], { type: 'text/csv' }), 'selected_cvs.csv'),
  fresh, chat: openChat, close: () => $('#dlg').close(),
  history: () => { dialog(`<div class="row between" style="margin:0"><h2>Chats</h2>${ib('', 'close', 'close', 'Close')}</div><div class="chatlist" id="dlglist"></div>`); paintChats(); },
  rename: v => nameDialog(v, S.chats.find(c => c.session_id === v).title),
  remove: v => dialog(`<h2>Delete this chat?</h2><p>“${esc(S.chats.find(c => c.session_id === v).title)}” and its answers will be deleted. CVs are kept.</p><div class="row"><button class="btn" data-act="close">Keep</button><button class="btn pri" id="wipe" data-act="wipe" data-v="${esc(v)}">Delete</button></div>`),
  wipe: async v => {
    $('#dlg').close(); try { await api.removeChat(v); } catch (e) { if (e.code !== 'qa_session_not_found') throw e; }
    if (LIVE.chat && LIVE.chat.id === v) { LIVE.ctl.abort(); Object.assign(LIVE, { ctl: null, chat: null }); }
    open.delete(v); S.chats = S.chats.filter(c => c.session_id !== v); if (S.chat.id === v) fresh(); else paintChats();
  },
};
const fail = e => { toast(problem(e)); };
document.addEventListener('click', e => {
  const s = e.target.closest('summary[data-more]'); if (s) { byKey(s.dataset.more).wide = !s.parentElement.open; return; }
  if (e.target.closest('label,input,textarea,summary')) return;
  const b = e.target.closest('[data-act]'); if (!b || b.disabled) return;
  $('#toast').textContent = ''; Promise.resolve().then(() => ACT[b.dataset.act](b.dataset.v, b)).catch(fail);
});
document.addEventListener('change', e => {
  const t = e.target;
  if (t.dataset.pick) toggle([t.dataset.pick], t.checked);
  else if (t.dataset.all) toggle(people(byKey(t.dataset.t)).filter(m => m.group === t.dataset.all).map(m => m.cv_id), t.checked);
  else return;
  setTimeout(() => { draw(); if (S.cv) paintHead(); });
});
document.addEventListener('input', e => { if (e.target.id === 'find') { S.find = e.target.value; paintChats(); } });
document.addEventListener('submit', e => {
  e.preventDefault();
  if (e.target.id === 'rename') {
    const id = e.target.dataset.v, title = $('#name').value.trim().replace(/\s+/g, ' '); if (!title) return;
    $('#dlg').close(); api.renameChat(id, title).then(() => { S.chats.find(c => c.session_id === id).title = title; if (open.has(id)) open.get(id).title = title; paintChats(); }).catch(fail);
  } else if (e.target.id === 'ask' && !LIVE.ctl && !S.chat.loading && $('#q').value.trim()) { const q = $('#q').value; $('#q').value = ''; ask(q, S.about).catch(fail); }
});
// Enter để gửi, Shift+Enter xuống dòng; bỏ qua khi bộ gõ tiếng Việt đang ghép chữ.
$('#q').addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); if (!LIVE.ctl) $('#ask').requestSubmit(); } });
document.addEventListener('keydown', e => { if (e.key === 'Escape' && S.cv && !$('#dlg').open) shut(); });

// ---------- khởi động ----------
const fromHash = () => /^#[\w-]{1,100}$/.test(location.hash) ? location.hash.slice(1) : '';
S.chat = blank(); paintChats();
const passed = sessionStorage.getItem('qa-question');
if (passed) { sessionStorage.removeItem('qa-question'); draw(); ask(passed).catch(fail); }
else if (fromHash()) {
  const id = fromHash();
  openChat(id).then(() => {
    let kept = {}; try { kept = JSON.parse(sessionStorage.getItem(PICKED)) || {}; } catch { /* dữ liệu cũ hỏng */ }
    if (S.chat.id === id && kept.chat === id && Array.isArray(kept.ids)) { S.chat.picked = kept.ids.filter(x => latest(x).m || S.chat.turns.some(t => t.cv === x)); draw(); }
  }).catch(fail);
} else draw();
window.addEventListener('hashchange', () => { const id = fromHash(); if (id && id !== S.chat.id) openChat(id).catch(fail); });
loadChats();
api.count('indexed').then(n => { S.ready = n; if (!S.chat.turns.length) draw(); }, () => { /* loadChats đã báo lỗi kết nối */ });
