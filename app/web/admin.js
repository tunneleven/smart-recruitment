// F3.1–F3.4, F10.1, F10.2 — Trang Quản trị: từ điển kỹ năng, cấu hình, prompt (UC11, UC12).
import { api } from './api.js';
import { $, actions, dialog, failed, grid, load, problem, tabs, toast } from './shell.js';
import { esc, many, SERVICES } from './text.js';

const TABS = { skills: 'Skill dictionary', config: 'Settings', prompts: 'Prompts' };
const GROUPS = { language: 'Programming language', framework: 'Framework', library: 'Library', database: 'Database', cloud: 'Cloud', devops: 'DevOps', tool: 'Tool', concept: 'Concept', soft_skill: 'Soft skill', domain: 'Domain' };
const CONFIG = { llm_mode: 'Language model mode', llm_model: 'Language model', llm_api_model: 'Language model through an API', embed_model: 'Meaning search model', rerank_model: 'Re-reading model', vector_db: 'Search index', max_file_mb: 'Maximum file size (MB)', max_files_per_upload: 'Maximum files per upload', chunk_min_tokens: 'Minimum chunk length (tokens)', chunk_max_tokens: 'Maximum chunk length (tokens)', chunk_overlap: 'Overlap between chunks', retrieve_top_chunks: 'Chunks retrieved per search', rrf_k: 'Rank fusion constant (RRF)', top_n: 'CVs to score', top_k: 'Candidates to show', llm_max_retries: 'Model retries', citation_fuzz_threshold: 'Quote match threshold', must_have_penalty: 'Factor when a required item is missing', llm_api_key: 'Model API key', ocr_engine: 'Scanned CV reader (OCR)' };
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
  $('#skn').textContent = rows.length === S.skills.length ? many(rows.length, 'skill') : `${rows.length} of ${many(S.skills.length, 'skill')}`;
  box.innerHTML = rows.map(s => `<li><button data-act="open" data-v="${esc(s.skill_id)}" id="s-${esc(s.skill_id)}" class="${s.skill_id === S.id ? 'on' : ''}" aria-pressed="${s.skill_id === S.id}"><b>${esc(s.name)}</b><small>${esc(GROUPS[s.category] || s.category)}${(s.aliases || []).length ? `. ${esc(s.aliases.join(', '))}` : ''}</small></button></li>`).join('') || '<li class="mute">No skills match.</li>';
}
const blank = () => ({ skill_id: '', name: '', category: 'language', aliases: '', parent_id: '', related_ids: [], vi: '', en: '', lang: {} });
const toForm = s => ({ skill_id: s.skill_id, name: s.name, category: s.category, aliases: (s.aliases || []).join('\n'), parent_id: s.parent_id || '', related_ids: [...(s.related_ids || [])], vi: ((s.lang_aliases || {}).vi || []).join('\n'), en: ((s.lang_aliases || {}).en || []).join('\n'), lang: s.lang_aliases || {} });
function editor() {
  const f = S.form;
  if (!f) {
    const h = S.hints;
    return `<div class="pad stack"><div><h2>Unknown names found in CVs</h2><p class="mute">These names are not in the dictionary, so they do not count when matching CVs with JDs. Add them, or choose a skill on the left to edit.</p></div>${!h ? load('Loading…') : h.fail ? failed(h.fail, 'hints') : h.length ? grid(h, [['raw', 'Name in the CV'], ['count', 'Count'], ['suggested_parent', 'Close to', v => v ? esc(name(v)) : '—'], ['raw', '', (v, r) => `<button class="link" data-act="hint" data-v="${h.indexOf(r)}" aria-label="Add ${esc(v)}">Add</button>`]]) : '<p>No unknown names.</p>'}</div>`;
  }
  const add = S.id === 'new', others = S.skills.filter(s => s.skill_id !== f.skill_id || add).map(s => [s.skill_id, s.name]).sort((a, b) => a[1].localeCompare(b[1], 'en'));
  return `<form id="sf" class="pad stack"><div class="row between"><h2>${add ? 'New skill' : esc(f.name || f.skill_id)}</h2><button class="link" type="button" id="shut" data-act="shut">Close</button></div>${S.err ? `<p class="note err" role="alert">${esc(S.err)}</p>` : ''}
<div class="two"><label class="f">Name<input id="f-name" data-k="name" value="${esc(f.name)}" autocomplete="off"></label><label class="f">ID${add ? ' (lowercase letters, digits, _ + # .)' : ''}<input id="f-skill_id" data-k="skill_id" value="${esc(f.skill_id)}"${add ? '' : ' disabled'} autocomplete="off"></label></div>
<div class="two"><label class="f">Category<select id="f-category" data-k="category">${opts(Object.entries(GROUPS), f.category)}</select></label><label class="f">Broader skill<select id="f-parent_id" data-k="parent_id"><option value="">None</option>${opts(others, f.parent_id)}</select></label></div>
<label class="f">Other names, one per line<textarea id="f-aliases" data-k="aliases" rows="3">${esc(f.aliases)}</textarea></label>
<div class="two"><label class="f">Vietnamese names<textarea id="f-vi" data-k="vi" rows="2">${esc(f.vi)}</textarea></label><label class="f">English names<textarea id="f-en" data-k="en" rows="2">${esc(f.en)}</textarea></label></div>
<div><b>Related skills</b><div class="row" style="margin:6px 0">${f.related_ids.map(id => `<span class="chip">${esc(name(id))} <button class="link del" type="button" data-act="unrel" data-v="${esc(id)}" aria-label="Remove ${esc(name(id))}">Remove</button></span>`).join('') || '<span class="mute">None yet.</span>'}</div><select id="rel" aria-label="Add a related skill"><option value="">Add a related skill…</option>${opts(others.filter(([v]) => !f.related_ids.includes(v)), null)}</select></div>
<div class="row between"><button class="btn pri" id="save"${S.busy ? ' disabled' : ''}>${S.busy ? 'Saving…' : 'Save skill'}</button>${add ? '' : '<button class="link del" type="button" id="del" data-act="del">Delete skill</button>'}</div></form>`;
}
function paintForm(focus) { const box = $('#edit'); if (!box) return; const y = box.scrollTop; box.innerHTML = editor(); box.scrollTop = y; const e = focus && document.getElementById(focus); if (e) e.focus({ preventScroll: true }); }
const skills = () => S.fail ? `<div class="pad">${failed(S.fail)}</div>` : !S.skills ? `<div class="pad">${load('Loading the dictionary…')}</div>` : `<div class="panes adm"><section class="pane" aria-label="Skill list"><div class="pad stack" style="gap:12px"><div class="row between"><span id="skn" class="mute" role="status"></span><button class="btn" id="add" data-act="add">Add skill</button></div><div class="two"><input id="find" type="search" aria-label="Search by name or other names" placeholder="Search skills" value="${esc(S.find)}"><select id="group" aria-label="Category"><option value="">All categories</option>${opts(Object.entries(GROUPS), S.group)}</select></div><ul class="sk" id="sklist"></ul></div></section><section class="pane" id="edit" aria-label="Skill details"></section></div>`;

// ---------- cấu hình, prompt ----------
const value = (k, v) => k.endsWith('_key') ? v ? 'Set' : 'Not set' : v == null || v === '' ? '—' : String(v);
function config() {
  const h = S.health, c = S.config, wait = load('Loading…');
  return `<div class="stack"><section><h2>Services</h2>${!h ? wait : h.fail ? failed(h.fail) : grid(Object.entries(SERVICES), [['1', 'Service'], ['0', 'Status', k => h[k] === 'ok' ? '<span class="tag t3">Ready</span>' : '<span class="tag t1">Not ready</span>']])}</section><section><h2>Current settings</h2><p class="mute" style="margin-bottom:8px">Read-only. To change them, edit the .env file on the server and restart the API.</p>${!c ? wait : c.fail ? failed(c.fail) : grid(Object.entries(c).filter(([k]) => k !== 'judge_api_key').map(([k, v]) => ({ k, v })), [['k', 'Setting', k => `${esc(CONFIG[k] || k)}${CONFIG[k] ? `<br><span class="mute small">${esc(k)}</span>` : ''}`], ['v', 'Value', (v, r) => esc(value(r.k, v))]])}</section></div>`;
}
const prompts = () => { const p = S.prompts; return !p ? load('Loading…') : p.fail ? failed(p.fail) : p.length ? `<div class="stack"><h2>Prompts in use</h2>${grid(p, [['0', 'Prompt'], ['1', 'Version']])}</div>` : '<p class="mute">No active prompts.</p>'; };
function draw(focus) {
  const m = $('#content'); $('#tabs').innerHTML = tabs(TABS, S.tab); m.className = S.tab === 'skills' ? 'fill' : 'narrow';
  m.innerHTML = { skills, config, prompts }[S.tab]();
  if (S.tab === 'skills' && S.skills) { paintList(); paintForm(); }
  const e = focus && document.getElementById(focus); if (e) e.focus({ preventScroll: true });
}
async function loadSkills() { S.fail = null; try { S.skills = (await api.skills()).sort((a, b) => a.name.localeCompare(b.name, 'en')); } catch (e) { S.fail = e; } if (S.tab === 'skills') draw(); }
async function loadHints() { S.hints = null; try { S.hints = await api.suggestions(); } catch (e) { S.hints = { fail: e }; } if (S.tab === 'skills' && !S.form) paintForm(); }
const get = (k, f) => f().then(v => { S[k] = v; }, e => { S[k] = { fail: e }; }).then(() => { if (S.tab !== 'skills') draw(); });
const loadConfig = () => { S.health = S.config = null; draw(); get('health', api.health); get('config', api.config); };
const loadPrompts = () => { S.prompts = null; draw(); get('prompts', async () => Object.entries((await api.prompts()).active || {})); };

/** Hỏi trước khi bỏ phần đang sửa. */
function leave(next) {
  if (!S.dirty) return next();
  S.next = next; dialog('<h2>Discard unsaved changes?</h2><p>The skill you are editing is not saved.</p><div class="row"><button class="btn" data-act="close">Stay</button><button class="btn" data-act="discard" style="color:var(--bad)">Discard</button></div>');
}
function edit(id, form, focus) { Object.assign(S, { id, form, dirty: false, err: '' }); paintList(); paintForm(focus); $('#edit').scrollTop = 0; if (form && innerWidth <= 820) $('#edit').scrollIntoView(); }
async function save() {
  const f = S.form, add = S.id === 'new', id = f.skill_id.trim(); if (S.busy) return;
  const bad = !f.name.trim() ? ['Enter a skill name.', 'f-name'] : !/^[a-z0-9_+#.]+$/.test(id) ? ['The ID can only contain unaccented lowercase letters, digits and the characters _ + # .', 'f-skill_id'] : null;
  if (bad) { [S.err] = bad; return paintForm(bad[1]); }
  const lang = { ...f.lang }; for (const k of ['vi', 'en']) { delete lang[k]; if (lines(f[k]).length) lang[k] = lines(f[k]); }
  const body = { skill_id: id, name: f.name.trim(), category: f.category, aliases: lines(f.aliases), parent_id: f.parent_id || null, related_ids: f.related_ids, lang_aliases: lang };
  S.busy = true; S.err = ''; paintForm();
  try { await (add ? api.addSkill(body) : api.saveSkill(id, body)); } catch (e) { S.busy = false; S.err = `${problem(e)} Your changes were not saved.`; return paintForm('save'); }
  S.busy = false; S.dirty = false; S.id = id; await loadSkills();
  const now = S.skills.find(s => s.skill_id === id); edit(id, now ? toForm(now) : null, 'save'); toast(`Saved ${body.name}.`); if (add) loadHints();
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
    if (used.length) return dialog(`<h2>${esc(name(S.id))} cannot be deleted yet</h2><p>These skills point to this skill: <b>${esc(used.map(s => s.name).join(', '))}</b>. Remove those links first.</p><div class="row"><button class="btn" data-act="close">Got it</button></div>`);
    dialog(`<h2>Delete ${esc(name(S.id))}?</h2><p>This skill will no longer be recognized in CVs and JDs.</p><div class="row"><button class="btn" data-act="close">Keep</button><button class="btn" data-act="delyes" style="color:var(--bad)">Delete skill</button></div>`);
  },
  delyes: async (v, b) => {
    b.disabled = true; const { id } = S, t = name(id);
    try { await api.removeSkill(id, v === 'force'); } catch (e) {
      if (e.code === 'skill_in_use' && v !== 'force') return dialog(`<h2>${esc(t)} is in use</h2><p>Some JD requirements use this skill. Deleting it removes the skill from those requirements.</p><div class="row"><button class="btn" data-act="close">Keep</button><button class="btn" data-act="delyes" data-v="force" style="color:var(--bad)">Delete anyway</button></div>`);
      $('#dlg').close(); S.err = e.code === 'jd_version_locked' ? 'A locked JD uses this skill, so it cannot be deleted.' : problem(e); return paintForm();
    }
    $('#dlg').close(); Object.assign(S, { id: null, form: null, dirty: false }); await loadSkills(); loadHints(); toast(`Deleted ${t}.`);
  },
  close: () => $('#dlg').close(), discard: () => { S.dirty = false; $('#dlg').close(); S.next(); },
});
document.addEventListener('input', e => { const t = e.target; if (t.id === 'find') { S.find = t.value; paintList(); } else if (t.dataset.k) { S.form[t.dataset.k] = t.value; S.dirty = true; } });
document.addEventListener('change', e => { const t = e.target; if (t.id === 'group') { S.group = t.value; paintList(); } else if (t.id === 'rel' && t.value) { S.form.related_ids.push(t.value); S.dirty = true; setTimeout(() => paintForm('rel')); } });
document.addEventListener('submit', e => { e.preventDefault(); save().catch(x => toast(problem(x))); });
addEventListener('beforeunload', e => { if (S.dirty) e.preventDefault(); });
draw(); loadSkills(); loadHints();
