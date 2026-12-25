// F8.2, F8.4, F8.5 — Trang Gán nhãn: chỉ xem nhãn do giám khảo LLM chấm (UC09, UC10).
import { api } from './api.js';
import { $, actions, failed, grid, load, tabs } from './shell.js';
import { clip, date, esc, many } from './text.js';

const SIZE = 50, TABS = { pairs: 'Labels', agree: 'Agreement' };
const GRADES = ['Not a fit', 'Weak fit', 'Fit, needs a closer look', 'Interview now'];
const JUDGES = { judge_a: 'Judge A', judge_b: 'Judge B', judge_c: 'Judge C', final: 'Final label' };
const S = { tab: 'pairs', only: '', jd: '', page: 0, data: null, fail: null, open: -1, jds: {}, agree: null };
const title = id => S.jds[id] || id;
const grade = l => l ? `<span class="tag t${l.grade}" title="${GRADES[l.grade] || ''}">${esc(l.grade)}</span>` : '<span class="mute">—</span>';

function list() {
  const d = S.data, from = S.page * SIZE, jds = Object.entries(S.jds);
  const filters = `<div class="row filters"><label class="f">Pairs<select id="only">${[['', 'All'], ['true', 'A and B disagree'], ['false', 'A and B agree']].map(([v, t]) => `<option value="${v}"${v === S.only ? ' selected' : ''}>${t}</option>`).join('')}</select></label>${jds.length ? `<label class="f">Position<select id="jd"><option value="">All</option>${jds.map(([v, t]) => `<option value="${esc(v)}"${v === S.jd ? ' selected' : ''}>${esc(clip(t, 80))}</option>`).join('')}</select></label>` : ''}</div>`;
  if (S.fail) return filters + failed(S.fail);
  if (!d) return filters + load('Loading labels…');
  if (!d.total) return `${filters}<p class="mute">${S.only || S.jd ? 'No pairs match the filters.' : 'No labels yet. Labels appear after the LLM judges run.'}</p>`;
  const rows = d.items.map((p, i) => { const l = p.labels, why = (l.final || l.judge_c || l.judge_a || {}); return `<tr data-act="open" data-v="${i}"><td><button class="link" id="p${i}" data-act="open" data-v="${i}">${esc(clip(title(p.jd_id), 80))}</button><br><span class="mute small">${esc(p.cv_id)}</span></td>${Object.keys(JUDGES).map(k => `<td data-l="${JUDGES[k]}">${grade(l[k])}</td>`).join('')}<td>${esc(clip(why.reason || why.note || '', 160))}</td></tr>`; }).join('');
  return `${filters}<div class="tw res labels"><table><thead><tr><th>Position and CV</th>${Object.values(JUDGES).map(t => `<th>${t}</th>`).join('')}<th>Reason for the final label</th></tr></thead><tbody>${rows}</tbody></table></div>
<div class="row between"><p class="mute small">${GRADES.map((t, i) => `${i}: ${t}`).reverse().join('. ')}. When A and B disagree, judge C decides the final label.</p><div class="row"><span class="num">${from + 1}–${from + d.items.length} of ${many(d.total, 'pair')}</span><button class="btn" id="prevp" data-act="page" data-v="-1"${S.page ? '' : ' disabled'}>Previous</button><button class="btn" id="nextp" data-act="page" data-v="1"${from + d.items.length < d.total ? '' : ' disabled'}>Next</button></div></div>`;
}
function pair() {
  const p = S.data.items[S.open], n = S.data.items.length;
  const doc = t => t ? `<div class="cv">${esc(t)}</div>` : '<p class="pad">No text.</p>';
  return `<div class="dh"><div><button class="link" id="back" data-act="list">← Label list</button><h2>${esc(title(p.jd_id))}</h2><p class="small mute">${esc(p.cv_id)}${p.disagreement ? '. A and B disagree' : ''}</p></div><div class="row"><button class="btn" id="prev" data-act="open" data-v="${S.open - 1}"${S.open ? '' : ' disabled'}>Previous pair</button><button class="btn" id="next" data-act="open" data-v="${S.open + 1}"${S.open < n - 1 ? '' : ' disabled'}>Next pair</button></div></div>
<div class="judges"><table><tbody>${Object.entries(JUDGES).map(([k, t]) => { const l = p.labels[k]; return `<tr><th scope="row">${t}</th><td>${l ? `${grade(l)} ${GRADES[l.grade] || ''}` : '<span class="mute">None yet</span>'}</td><td>${esc(l ? l.reason || l.note || '' : '')}</td><td class="mute small">${l ? esc([l.model, l.prompt_version, l.judged_at && date(l.judged_at)].filter(Boolean).join(', ')) : ''}</td></tr>`; }).join('')}</tbody></table></div>
<div class="panes"><section class="pane" aria-label="Job description"><h3 class="ph">Job description</h3>${doc(p.jd_text)}</section><section class="pane" aria-label="Anonymized CV"><h3 class="ph">Anonymized CV</h3>${doc(p.anon_text)}</section></div>`;
}
const kappa = v => typeof v === 'number' ? v.toFixed(2) : '—';
function agree() {
  const a = S.agree; if (!a) return load('Loading…'); if (a.fail) return failed(a.fail);
  const part = (rows, name) => rows && rows.length ? `<section><h2>${name}</h2>${grid(rows, [['round', 'Round'], ['n_pairs', 'Pairs'], ['kappa_a_b', 'A vs B', kappa], ['kappa_a_d1', 'A vs D1', kappa], ['kappa_b_d1', 'B vs D1', kappa], ['passed', 'Result', v => `<span class="tag ${v ? 't3' : 't1'}">${v ? 'Passed' : 'Below threshold'}</span>`], ['mode', 'Mode', v => v === 'fake' ? 'Simulated' : 'Real'], ['prompt_version', 'Prompt'], ['created_at', 'Date', date]])}</section>` : '';
  const html = part(a.calibration, 'Compared with the public D1 labels') + part(a.agreement, 'The two judges on D4');
  return html ? `<div class="stack">${html}<p>Conditions for saving final labels: <b>${a.ready_to_finalize ? 'met' : 'not met'}</b>.</p><p class="mute small">The measure is quadratic weighted kappa; 1 means full agreement. To pass: A vs B at least 0.60, each judge vs D1 at least 0.40.</p></div>` : '<p class="mute">No judging rounds yet.</p>';
}
function draw(focus) {
  const m = $('#content'), detail = S.tab === 'pairs' && S.open >= 0 && S.data;
  $('#tabs').innerHTML = tabs(TABS, S.tab); m.className = detail ? 'fill' : 'wide';
  m.innerHTML = detail ? pair() : S.tab === 'pairs' ? `<div class="stack">${list()}</div>` : agree();
  const e = focus && document.getElementById(focus); if (e && !e.disabled) e.focus({ preventScroll: true });
}
let turn = 0;
async function fetchPairs(focus) {
  const mine = ++turn; S.data = null; S.fail = null; S.open = -1; draw(focus);
  try { const d = await api.pairs({ limit: SIZE, offset: S.page * SIZE, disagreement: S.only, jd_id: S.jd }); if (mine !== turn) return; S.data = d; } catch (e) { if (mine !== turn) return; S.fail = e; }
  draw(focus); $('#content').scrollTop = 0;
}
async function fetchAgree() { S.agree = null; draw(); try { S.agree = await api.agreement(); } catch (e) { S.agree = { fail: e }; } if (S.tab === 'agree') draw(); }
actions({
  tab: v => { S.tab = v; draw(`t-${v}`); if (v === 'agree' && !S.agree) fetchAgree(); },
  reload: () => S.tab === 'pairs' ? fetchPairs() : fetchAgree(),
  open: (v, b) => { S.open = +v; draw(b.id === 'prev' || b.id === 'next' ? b.id : 'back'); },
  list: () => { const i = S.open; S.open = -1; draw(`p${i}`); const e = document.getElementById(`p${i}`); if (e) e.scrollIntoView({ block: 'center' }); },
  page: (v, b) => { S.page += +v; fetchPairs(b.id); },
});
document.addEventListener('change', e => { if (e.target.id === 'only' || e.target.id === 'jd') { S[e.target.id] = e.target.value; S.page = 0; fetchPairs(e.target.id); } });
fetchPairs();
api.jds().then(rows => { S.jds = Object.fromEntries(rows.map(j => [j.jd_id, j.title || j.jd_id])); if (S.tab === 'pairs') draw(document.activeElement && document.activeElement.id); }, () => {});
