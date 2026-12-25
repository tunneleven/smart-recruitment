// F8.2, F8.4, F8.5 — Trang Gán nhãn: chỉ xem nhãn do giám khảo LLM chấm (UC09, UC10).
import { api } from './api.js';
import { $, actions, failed, grid, load, tabs } from './shell.js';
import { clip, date, esc } from './text.js';

const SIZE = 50, TABS = { pairs: 'Nhãn', agree: 'Đồng thuận' };
const GRADES = ['Không phù hợp', 'Phù hợp yếu', 'Phù hợp, cần xem thêm', 'Nên phỏng vấn ngay'];
const JUDGES = { judge_a: 'Giám khảo A', judge_b: 'Giám khảo B', judge_c: 'Giám khảo C', final: 'Nhãn cuối' };
const S = { tab: 'pairs', only: '', jd: '', page: 0, data: null, fail: null, open: -1, jds: {}, agree: null };
const title = id => S.jds[id] || id;
const grade = l => l ? `<span class="tag t${l.grade}" title="${GRADES[l.grade] || ''}">${esc(l.grade)}</span>` : '<span class="mute">—</span>';

function list() {
  const d = S.data, from = S.page * SIZE, jds = Object.entries(S.jds);
  const filters = `<div class="row filters"><label class="f">Cặp<select id="only">${[['', 'Tất cả'], ['true', 'A và B chấm khác nhau'], ['false', 'A và B chấm giống nhau']].map(([v, t]) => `<option value="${v}"${v === S.only ? ' selected' : ''}>${t}</option>`).join('')}</select></label>${jds.length ? `<label class="f">Vị trí<select id="jd"><option value="">Tất cả</option>${jds.map(([v, t]) => `<option value="${esc(v)}"${v === S.jd ? ' selected' : ''}>${esc(clip(t, 80))}</option>`).join('')}</select></label>` : ''}</div>`;
  if (S.fail) return filters + failed(S.fail);
  if (!d) return filters + load('Đang tải nhãn…');
  if (!d.total) return `${filters}<p class="mute">${S.only || S.jd ? 'Không có cặp nào khớp bộ lọc.' : 'Chưa có nhãn nào. Nhãn xuất hiện sau khi chạy giám khảo LLM.'}</p>`;
  const rows = d.items.map((p, i) => { const l = p.labels, why = (l.final || l.judge_c || l.judge_a || {}); return `<tr data-act="open" data-v="${i}"><td><button class="link" id="p${i}" data-act="open" data-v="${i}">${esc(clip(title(p.jd_id), 80))}</button><br><span class="mute small">${esc(p.cv_id)}</span></td>${Object.keys(JUDGES).map(k => `<td data-l="${JUDGES[k]}">${grade(l[k])}</td>`).join('')}<td>${esc(clip(why.reason || why.note || '', 160))}</td></tr>`; }).join('');
  return `${filters}<div class="tw res labels"><table><thead><tr><th>Vị trí và CV</th>${Object.values(JUDGES).map(t => `<th>${t}</th>`).join('')}<th>Lý do của nhãn cuối</th></tr></thead><tbody>${rows}</tbody></table></div>
<div class="row between"><p class="mute small">${GRADES.map((t, i) => `${i}: ${t}`).reverse().join('. ')}. Khi A và B khác nhau, giám khảo C quyết định nhãn cuối.</p><div class="row"><span class="num">${from + 1}–${from + d.items.length} trên ${d.total} cặp</span><button class="btn" id="prevp" data-act="page" data-v="-1"${S.page ? '' : ' disabled'}>Trước</button><button class="btn" id="nextp" data-act="page" data-v="1"${from + d.items.length < d.total ? '' : ' disabled'}>Sau</button></div></div>`;
}
function pair() {
  const p = S.data.items[S.open], n = S.data.items.length;
  const doc = t => t ? `<div class="cv">${esc(t)}</div>` : '<p class="pad">Không có văn bản.</p>';
  return `<div class="dh"><div><button class="link" id="back" data-act="list">← Danh sách nhãn</button><h2>${esc(title(p.jd_id))}</h2><p class="small mute">${esc(p.cv_id)}${p.disagreement ? '. A và B chấm khác nhau' : ''}</p></div><div class="row"><button class="btn" id="prev" data-act="open" data-v="${S.open - 1}"${S.open ? '' : ' disabled'}>Cặp trước</button><button class="btn" id="next" data-act="open" data-v="${S.open + 1}"${S.open < n - 1 ? '' : ' disabled'}>Cặp sau</button></div></div>
<div class="judges"><table><tbody>${Object.entries(JUDGES).map(([k, t]) => { const l = p.labels[k]; return `<tr><th scope="row">${t}</th><td>${l ? `${grade(l)} ${GRADES[l.grade] || ''}` : '<span class="mute">Chưa có</span>'}</td><td>${esc(l ? l.reason || l.note || '' : '')}</td><td class="mute small">${l ? esc([l.model, l.prompt_version, l.judged_at && date(l.judged_at)].filter(Boolean).join(', ')) : ''}</td></tr>`; }).join('')}</tbody></table></div>
<div class="panes"><section class="pane" aria-label="Mô tả công việc"><h3 class="ph">Mô tả công việc</h3>${doc(p.jd_text)}</section><section class="pane" aria-label="CV đã ẩn danh"><h3 class="ph">CV đã ẩn danh</h3>${doc(p.anon_text)}</section></div>`;
}
const kappa = v => typeof v === 'number' ? v.toFixed(2).replace('.', ',') : '—';
function agree() {
  const a = S.agree; if (!a) return load('Đang tải…'); if (a.fail) return failed(a.fail);
  const part = (rows, name) => rows && rows.length ? `<section><h2>${name}</h2>${grid(rows, [['round', 'Vòng'], ['n_pairs', 'Số cặp'], ['kappa_a_b', 'A với B', kappa], ['kappa_a_d1', 'A với D1', kappa], ['kappa_b_d1', 'B với D1', kappa], ['passed', 'Kết luận', v => `<span class="tag ${v ? 't3' : 't1'}">${v ? 'Đạt' : 'Dưới ngưỡng'}</span>`], ['mode', 'Chế độ', v => v === 'fake' ? 'Giả lập' : 'Thật'], ['prompt_version', 'Prompt'], ['created_at', 'Ngày', date]])}</section>` : '';
  const html = part(a.calibration, 'So với nhãn công khai D1') + part(a.agreement, 'Hai giám khảo trên D4');
  return html ? `<div class="stack">${html}<p>Điều kiện ghi nhãn cuối: <b>${a.ready_to_finalize ? 'đủ' : 'chưa đủ'}</b>.</p><p class="mute small">Số đo là kappa có trọng số bậc hai, 1 là trùng nhau hoàn toàn. Ngưỡng đạt: A với B từ 0,60; mỗi giám khảo với D1 từ 0,40.</p></div>` : '<p class="mute">Chưa có lượt chấm nào.</p>';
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
