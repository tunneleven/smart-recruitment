// F3.1–F3.4, F10.1, F10.2 — Trang Quản trị: từ điển kỹ năng, cấu hình, prompt (UC11, UC12).
import { api } from './api.js';
import { $, actions, dialog, failed, grid, load, problem, tabs, toast } from './shell.js';
import { esc, SERVICES } from './text.js';

const TABS = { skills: 'Từ điển kỹ năng', config: 'Cấu hình', prompts: 'Prompt' };
const GROUPS = { language: 'Ngôn ngữ lập trình', framework: 'Framework', library: 'Thư viện', database: 'Cơ sở dữ liệu', cloud: 'Cloud', devops: 'DevOps', tool: 'Công cụ', concept: 'Khái niệm', soft_skill: 'Kỹ năng mềm', domain: 'Lĩnh vực' };
const CONFIG = { llm_mode: 'Chế độ mô hình ngôn ngữ', llm_model: 'Mô hình ngôn ngữ', llm_api_model: 'Mô hình ngôn ngữ qua API', embed_model: 'Mô hình tìm theo ý nghĩa', rerank_model: 'Mô hình đọc lại', vector_db: 'Kho tìm kiếm', max_file_mb: 'Dung lượng tối đa mỗi tệp (MB)', max_files_per_upload: 'Số tệp tối đa mỗi lần tải', chunk_min_tokens: 'Độ dài đoạn tối thiểu (token)', chunk_max_tokens: 'Độ dài đoạn tối đa (token)', chunk_overlap: 'Phần gối giữa hai đoạn', retrieve_top_chunks: 'Số đoạn lấy khi tìm', rrf_k: 'Hằng số gộp thứ hạng (RRF)', top_n: 'Số CV đưa vào chấm', top_k: 'Số ứng viên hiển thị', llm_max_retries: 'Số lần thử lại mô hình', citation_fuzz_threshold: 'Ngưỡng khớp trích dẫn', must_have_penalty: 'Hệ số khi thiếu yêu cầu bắt buộc', llm_api_key: 'Khóa API mô hình', judge_api_key: 'Khóa API giám khảo' };
const S = { tab: 'skills', skills: null, fail: null, find: '', group: '', id: null, form: null, dirty: false, err: '', busy: false, hints: null, health: null, config: null, prompts: null };
const lines = t => [...new Set(t.split('\n').map(x => x.trim()).filter(Boolean))];
const name = id => (S.skills.find(s => s.skill_id === id) || { name: id }).name;
const opts = (rows, on) => rows.map(([v, t]) => `<option value="${esc(v)}"${v === on ? ' selected' : ''}>${esc(t)}</option>`).join('');

// ---------- từ điển ----------
function found() {
  const q = S.find.trim().toLowerCase();
  return S.skills.filter(s => (!S.group || s.category === S.group) && (!q || [s.skill_id, s.name, ...(s.aliases || []), ...Object.values(s.lang_aliases || {}).flat()].some(x => x.toLowerCase().includes(q))));
}
function paintList() {
  const rows = found(), box = $('#sklist'); if (!box) return;
  $('#skn').textContent = rows.length === S.skills.length ? `${rows.length} kỹ năng` : `${rows.length} trên ${S.skills.length} kỹ năng`;
  box.innerHTML = rows.map(s => `<li><button data-act="open" data-v="${esc(s.skill_id)}" id="s-${esc(s.skill_id)}" class="${s.skill_id === S.id ? 'on' : ''}" aria-pressed="${s.skill_id === S.id}"><b>${esc(s.name)}</b><small>${esc(GROUPS[s.category] || s.category)}${(s.aliases || []).length ? `. ${esc(s.aliases.join(', '))}` : ''}</small></button></li>`).join('') || '<li class="mute">Không có kỹ năng nào khớp.</li>';
}
const blank = () => ({ skill_id: '', name: '', category: 'language', aliases: '', parent_id: '', related_ids: [], vi: '', en: '', lang: {} });
const toForm = s => ({ skill_id: s.skill_id, name: s.name, category: s.category, aliases: (s.aliases || []).join('\n'), parent_id: s.parent_id || '', related_ids: [...(s.related_ids || [])], vi: ((s.lang_aliases || {}).vi || []).join('\n'), en: ((s.lang_aliases || {}).en || []).join('\n'), lang: s.lang_aliases || {} });
function editor() {
  const f = S.form;
  if (!f) {
    const h = S.hints;
    return `<div class="pad stack"><div><h2>Tên lạ gặp trong CV</h2><p class="mute">Các tên này chưa có trong từ điển nên chưa được tính khi so CV với JD. Thêm vào, hoặc chọn một kỹ năng bên trái để sửa.</p></div>${!h ? load('Đang tải…') : h.fail ? failed(h.fail, 'hints') : h.length ? grid(h, [['raw', 'Tên trong CV'], ['count', 'Số lần'], ['suggested_parent', 'Gần với', v => v ? esc(name(v)) : '—'], ['raw', '', (v, r) => `<button class="link" data-act="hint" data-v="${h.indexOf(r)}" aria-label="Thêm ${esc(v)}">Thêm</button>`]]) : '<p>Không có tên lạ nào.</p>'}</div>`;
  }
  const add = S.id === 'new', others = S.skills.filter(s => s.skill_id !== f.skill_id || add).map(s => [s.skill_id, s.name]).sort((a, b) => a[1].localeCompare(b[1], 'vi'));
  return `<form id="sf" class="pad stack"><div class="row between"><h2>${add ? 'Kỹ năng mới' : esc(f.name || f.skill_id)}</h2><button class="link" type="button" id="shut" data-act="shut">Đóng</button></div>${S.err ? `<p class="note err" role="alert">${esc(S.err)}</p>` : ''}
<div class="two"><label class="f">Tên<input id="f-name" data-k="name" value="${esc(f.name)}" autocomplete="off"></label><label class="f">Mã${add ? ' (chữ thường, số, _ + # .)' : ''}<input id="f-skill_id" data-k="skill_id" value="${esc(f.skill_id)}"${add ? '' : ' disabled'} autocomplete="off"></label></div>
<div class="two"><label class="f">Nhóm<select id="f-category" data-k="category">${opts(Object.entries(GROUPS), f.category)}</select></label><label class="f">Kỹ năng cha<select id="f-parent_id" data-k="parent_id"><option value="">Không có</option>${opts(others, f.parent_id)}</select></label></div>
<label class="f">Tên gọi khác, mỗi dòng một tên<textarea id="f-aliases" data-k="aliases" rows="3">${esc(f.aliases)}</textarea></label>
<div class="two"><label class="f">Tên tiếng Việt<textarea id="f-vi" data-k="vi" rows="2">${esc(f.vi)}</textarea></label><label class="f">Tên tiếng Anh<textarea id="f-en" data-k="en" rows="2">${esc(f.en)}</textarea></label></div>
<div><b>Kỹ năng liên quan</b><div class="row" style="margin:6px 0">${f.related_ids.map(id => `<span class="chip">${esc(name(id))} <button class="link del" type="button" data-act="unrel" data-v="${esc(id)}" aria-label="Bỏ ${esc(name(id))}">Bỏ</button></span>`).join('') || '<span class="mute">Chưa có.</span>'}</div><select id="rel" aria-label="Thêm kỹ năng liên quan"><option value="">Thêm kỹ năng liên quan…</option>${opts(others.filter(([v]) => !f.related_ids.includes(v)), null)}</select></div>
<div class="row between"><button class="btn pri" id="save"${S.busy ? ' disabled' : ''}>${S.busy ? 'Đang lưu…' : 'Lưu kỹ năng'}</button>${add ? '' : '<button class="link del" type="button" id="del" data-act="del">Xóa kỹ năng</button>'}</div></form>`;
}
function paintForm(focus) { const box = $('#edit'); if (!box) return; const y = box.scrollTop; box.innerHTML = editor(); box.scrollTop = y; const e = focus && document.getElementById(focus); if (e) e.focus({ preventScroll: true }); }
const skills = () => S.fail ? `<div class="pad">${failed(S.fail)}</div>` : !S.skills ? `<div class="pad">${load('Đang tải từ điển…')}</div>` : `<div class="panes adm"><section class="pane" aria-label="Danh sách kỹ năng"><div class="pad stack" style="gap:12px"><div class="row between"><span id="skn" class="mute" role="status"></span><button class="btn" id="add" data-act="add">Thêm kỹ năng</button></div><div class="two"><input id="find" type="search" aria-label="Tìm theo tên hoặc tên gọi khác" placeholder="Tìm kỹ năng" value="${esc(S.find)}"><select id="group" aria-label="Nhóm"><option value="">Mọi nhóm</option>${opts(Object.entries(GROUPS), S.group)}</select></div><ul class="sk" id="sklist"></ul></div></section><section class="pane" id="edit" aria-label="Chi tiết kỹ năng"></section></div>`;

// ---------- cấu hình, prompt ----------
const value = (k, v) => k.endsWith('_key') ? v ? 'Đã đặt' : 'Chưa đặt' : v == null || v === '' ? '—' : String(v);
function config() {
  const h = S.health, c = S.config, wait = load('Đang tải…');
  return `<div class="stack"><section><h2>Dịch vụ</h2>${!h ? wait : h.fail ? failed(h.fail) : grid(Object.entries(SERVICES), [['1', 'Dịch vụ'], ['0', 'Tình trạng', k => h[k] === 'ok' ? '<span class="tag t3">Sẵn sàng</span>' : '<span class="tag t1">Chưa sẵn sàng</span>']])}</section><section><h2>Cấu hình đang dùng</h2><p class="mute" style="margin-bottom:8px">Chỉ xem. Muốn đổi, sửa tệp .env trên máy chủ rồi khởi động lại API.</p>${!c ? wait : c.fail ? failed(c.fail) : grid(Object.entries(c).map(([k, v]) => ({ k, v })), [['k', 'Tham số', k => `${esc(CONFIG[k] || k)}${CONFIG[k] ? `<br><span class="mute small">${esc(k)}</span>` : ''}`], ['v', 'Giá trị', (v, r) => esc(value(r.k, v))]])}</section></div>`;
}
const prompts = () => { const p = S.prompts; return !p ? load('Đang tải…') : p.fail ? failed(p.fail) : p.length ? `<div class="stack"><h2>Prompt đang dùng</h2>${grid(p, [['0', 'Prompt'], ['1', 'Phiên bản']])}</div>` : '<p class="mute">Chưa có prompt nào đang hoạt động.</p>'; };
function draw(focus) {
  const m = $('#content'); $('#tabs').innerHTML = tabs(TABS, S.tab); m.className = S.tab === 'skills' ? 'fill' : 'narrow';
  m.innerHTML = { skills, config, prompts }[S.tab]();
  if (S.tab === 'skills' && S.skills) { paintList(); paintForm(); }
  const e = focus && document.getElementById(focus); if (e) e.focus({ preventScroll: true });
}
async function loadSkills() { S.fail = null; try { S.skills = (await api.skills()).sort((a, b) => a.name.localeCompare(b.name, 'vi')); } catch (e) { S.fail = e; } if (S.tab === 'skills') draw(); }
async function loadHints() { S.hints = null; try { S.hints = await api.suggestions(); } catch (e) { S.hints = { fail: e }; } if (S.tab === 'skills' && !S.form) paintForm(); }
const get = (k, f) => f().then(v => { S[k] = v; }, e => { S[k] = { fail: e }; }).then(() => { if (S.tab !== 'skills') draw(); });
const loadConfig = () => { S.health = S.config = null; draw(); get('health', api.health); get('config', api.config); };
const loadPrompts = () => { S.prompts = null; draw(); get('prompts', async () => Object.entries((await api.prompts()).active || {})); };

/** Hỏi trước khi bỏ phần đang sửa. */
function leave(next) {
  if (!S.dirty) return next();
  S.next = next; dialog('<h2>Bỏ thay đổi chưa lưu?</h2><p>Kỹ năng đang sửa chưa được lưu.</p><div class="row"><button class="btn" data-act="close">Ở lại</button><button class="btn" data-act="discard" style="color:var(--bad)">Bỏ thay đổi</button></div>');
}
function edit(id, form, focus) { Object.assign(S, { id, form, dirty: false, err: '' }); paintList(); paintForm(focus); $('#edit').scrollTop = 0; if (form && innerWidth <= 820) $('#edit').scrollIntoView(); }
async function save() {
  const f = S.form, add = S.id === 'new', id = f.skill_id.trim(); if (S.busy) return;
  const bad = !f.name.trim() ? ['Hãy nhập tên kỹ năng.', 'f-name'] : !/^[a-z0-9_+#.]+$/.test(id) ? ['Mã chỉ gồm chữ thường không dấu, số và các ký tự _ + # .', 'f-skill_id'] : null;
  if (bad) { [S.err] = bad; return paintForm(bad[1]); }
  const lang = { ...f.lang }; for (const k of ['vi', 'en']) { delete lang[k]; if (lines(f[k]).length) lang[k] = lines(f[k]); }
  const body = { skill_id: id, name: f.name.trim(), category: f.category, aliases: lines(f.aliases), parent_id: f.parent_id || null, related_ids: f.related_ids, lang_aliases: lang };
  S.busy = true; S.err = ''; paintForm();
  try { await (add ? api.addSkill(body) : api.saveSkill(id, body)); } catch (e) { S.busy = false; S.err = `${problem(e)} Thay đổi chưa được lưu.`; return paintForm('save'); }
  S.busy = false; S.dirty = false; S.id = id; await loadSkills();
  const now = S.skills.find(s => s.skill_id === id); edit(id, now ? toForm(now) : null, 'save'); toast(`Đã lưu ${body.name}.`); if (add) loadHints();
}
actions({
  tab: v => leave(() => { if (S.tab === 'skills') Object.assign(S, { id: null, form: null, dirty: false, err: '' }); S.tab = v; draw(`t-${v}`); if (v === 'config') loadConfig(); if (v === 'prompts') loadPrompts(); }),
  reload: () => S.tab === 'skills' ? (S.fail = null, draw(), loadSkills()) : S.tab === 'config' ? loadConfig() : loadPrompts(), hints: loadHints,
  open: v => leave(() => edit(v, toForm(S.skills.find(s => s.skill_id === v)))),
  add: () => leave(() => edit('new', blank(), 'f-name')),
  hint: v => { const h = S.hints[+v]; edit('new', { ...blank(), name: h.raw, skill_id: h.raw.toLowerCase().normalize('NFD').replace(/[\u0300-\u036f]/g, '').replaceAll('đ', 'd').replace(/[^a-z0-9+#.]+/g, '_').replace(/^_+|_+$/g, ''), parent_id: h.suggested_parent || '' }, 'f-name'); S.dirty = true; },
  shut: () => leave(() => { const { id } = S; edit(null, null); const e = document.getElementById(`s-${id}`) || $('#add'); e.focus({ preventScroll: true }); }),
  unrel: v => { S.form.related_ids = S.form.related_ids.filter(x => x !== v); S.dirty = true; paintForm('rel'); },
  del: () => {
    const used = S.skills.filter(s => s.skill_id !== S.id && (s.parent_id === S.id || (s.related_ids || []).includes(S.id)));
    if (used.length) return dialog(`<h2>Chưa xóa được ${esc(name(S.id))}</h2><p>Các kỹ năng sau đang trỏ tới kỹ năng này: <b>${esc(used.map(s => s.name).join(', '))}</b>. Hãy gỡ liên kết ở đó trước.</p><div class="row"><button class="btn" data-act="close">Đã hiểu</button></div>`);
    dialog(`<h2>Xóa ${esc(name(S.id))}?</h2><p>Kỹ năng này sẽ không còn được nhận ra trong CV và JD.</p><div class="row"><button class="btn" data-act="close">Giữ lại</button><button class="btn" data-act="delyes" style="color:var(--bad)">Xóa kỹ năng</button></div>`);
  },
  delyes: async (v, b) => {
    b.disabled = true; const { id } = S, t = name(id);
    try { await api.removeSkill(id, v === 'force'); } catch (e) {
      if (e.code === 'skill_in_use' && v !== 'force') return dialog(`<h2>${esc(t)} đang được dùng</h2><p>Có yêu cầu của JD đang dùng kỹ năng này. Xóa sẽ gỡ kỹ năng khỏi các yêu cầu đó.</p><div class="row"><button class="btn" data-act="close">Giữ lại</button><button class="btn" data-act="delyes" data-v="force" style="color:var(--bad)">Vẫn xóa</button></div>`);
      $('#dlg').close(); S.err = e.code === 'jd_version_locked' ? 'Một JD đã chốt đang dùng kỹ năng này nên không xóa được.' : problem(e); return paintForm();
    }
    $('#dlg').close(); Object.assign(S, { id: null, form: null, dirty: false }); await loadSkills(); loadHints(); toast(`Đã xóa ${t}.`);
  },
  close: () => $('#dlg').close(), discard: () => { S.dirty = false; $('#dlg').close(); S.next(); },
});
document.addEventListener('input', e => { const t = e.target; if (t.id === 'find') { S.find = t.value; paintList(); } else if (t.dataset.k) { S.form[t.dataset.k] = t.value; S.dirty = true; } });
document.addEventListener('change', e => { const t = e.target; if (t.id === 'group') { S.group = t.value; paintList(); } else if (t.id === 'rel' && t.value) { S.form.related_ids.push(t.value); S.dirty = true; setTimeout(() => paintForm('rel')); } });
document.addEventListener('submit', e => { e.preventDefault(); save().catch(x => toast(problem(x))); });
addEventListener('beforeunload', e => { if (S.dirty) e.preventDefault(); });
draw(); loadSkills(); loadHints();
