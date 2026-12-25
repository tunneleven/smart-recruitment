// UC01–UC07, UC15 — Trang Sàng lọc: năm bước từ kho CV tới kết quả.
import { api, ApiError, message, POLL_MS } from './api.js';
import { $, dialog, download, load, problem, toast } from './shell.js';
import { clip, CONTACT, CV_FLAGS, CV_STATUS, date, esc, EXCLUDED, FLAGS, fmt, highlight, isScored, LANG, listed, many, met, METHODS, num, OCR, PRI, QUIET_FLAGS, quotes, RELATIONS, STATUS, STEPS, TYPES } from './text.js';

const LLM = 'hybrid_ce_llm', PAGE = 100, MAX_CHOSEN = 50, KEEP = 'screening', MAX_RANK = 200;
const S = {
  step: 0, cvs: null, cvError: '', cvFilter: '', cvShown: PAGE, upload: null, uploading: false, ingest: null,
  jds: null, jdError: '', jdFind: '', jd: null, creating: false, form: { title: '', text: '', file: null }, busy: '',
  skills: {}, llm: true, limits: { mb: 5, files: 200 },
  cfg: { method: LLM, N: 20, k: 10, years: '', lang: '', skills: [] }, chosen: [],
  job: null, run: null, lists: {}, method: null, view: 'list', cv: null, req: null, tab: 'req', cmp: [], diff: false, table: null,
  people: {}, detail: {}, texts: {}, feedback: {}, notes: {}, summary: {}, contact: null, msg: null,
};
const opts = (o, v) => Object.entries(o).map(([k, t]) => `<option value="${esc(k)}"${k === String(v ?? '') ? ' selected' : ''}>${esc(t)}</option>`).join('');
const skill = id => S.skills[id] || id;
const names = ids => (ids || []).map(skill);
const indexed = () => (S.cvs || []).filter(c => c.status === 'indexed').length;
const scoring = rows => rows.filter(r => !r.excluded_reason);
const say = (kind, text) => { S.msg = [kind, text]; };

// ---------- lượt đang xem ----------
/** Mọi người phương pháp đã xếp hạng; danh sách chỉ hiện top k, hạng dưới k dùng để so giữa các phương pháp. */
const rows = () => S.lists[S.method] || [];
const top = m => (S.lists[m] || []).slice(0, S.run.k || MAX_RANK);
const runId = () => S.run && (S.run.runs ? S.run.runs[S.method] : S.run.run_id);
const key = cv => `${runId()}|${cv}`;
/** Chức danh trong CV; không có thì dùng mã CV để vẫn phân biệt được từng người. */
const role = id => { const p = S.people[id] || {}; return clip(p.headline || ((p.experiences || [])[0] || {}).title, 60); };
const who = id => role(id) || id;
const sub = id => role(id) ? `${id}, ${years(id)}` : years(id);
const years = id => { const p = S.people[id]; return p && typeof p.total_years === 'number' ? `about ${many(Math.round(p.total_years * 10) / 10, 'year')}` : 'years unknown'; };
/** Tên ngắn của một yêu cầu: kỹ năng nếu có gắn, không thì câu yêu cầu. */
function label(r) {
  const q = (S.run.reqs || []).find(x => x.req_id === r.req_id);
  return q && q.skill_id ? [q.skill_id, ...(q.alt_skill_ids || [])].map(skill).join(' or ') : clip(r.requirement, 60);
}
const flagTag = f => { const [t, help] = FLAGS[f] || [f, '']; return `<span class="flag" title="${esc(help)}">${esc(t)}</span>`; };
function reason(r, max = 4) {
  if (r.flags.includes('llm_failed')) return 'The AI could not score this CV. The score comes from the re-reading step.';
  if (!isScored(r)) {
    const have = names(r.matched_skills), lack = names(r.missing_skills);
    return `Has: ${esc(listed(have, max) || 'no JD skills found')}.${lack.length ? ` Not found: ${esc(listed(lack, max))}.` : ''}`;
  }
  const lacking = p => r.requirements.filter(x => x.priority === p && x.score === 0).map(label);
  const must = lacking('must'), nice = lacking('nice'), total = r.requirements.filter(x => x.priority === 'must').length;
  return (must.length ? `<span class="flag">${must.length > 1 && must.length === total ? `Missing all ${total} required items.` : `Missing required: ${esc(listed(must, max))}.`}</span>` : 'All required items are at least partly met.') + (nice.length ? ` Missing preferred: ${esc(listed(nice, max))}.` : '');
}

// ---------- vẽ ----------
function steps() {
  const j = S.jd, count = S.run ? top(S.method).length || Math.max(0, ...Object.keys(S.lists).map(m => top(m).length)) : 0;
  const done = [indexed() > 0, !!(j && j.draft), !!(j && j.locked), !!S.run, !!S.run];
  const text = [S.ingest ? `Indexing ${Math.round(S.ingest.p * 100)}%` : S.cvs ? `${many(indexed(), 'CV')} ready` : S.cvError ? 'Could not load' : 'Loading', j ? j.title : 'Not selected', j && j.locked ? `Locked, version ${j.locked.version}` : 'Not locked', S.job ? `Running ${Math.round(S.job.p * 100)}%` : S.run ? 'Finished' : 'Not run', S.run ? many(count, 'candidate') : 'None yet'];
  const had = document.activeElement && document.activeElement.id;
  $('#steps').innerHTML = STEPS.map((t, i) => `<button id="st${i}" data-act="step" data-v="${i}" class="${done[i] ? 'done' : ''}"${i === S.step ? ' aria-current="step"' : ''}><i aria-label="${done[i] ? 'Done' : `Step ${i + 1}`}">${done[i] ? '✓' : i + 1}</i><b>${t}</b><span>${esc(text[i])}</span></button>`).join('');
  if (/^st\d$/.test(had)) $(`#${had}`).focus({ preventScroll: true });
}
function draw() {
  steps();
  $('#chosen').innerHTML = S.chosen.length ? `<p><b>Screening only ${many(S.chosen.length, 'CV')} selected in Q&amp;A.</b> <span class="mute small">${esc(listed(S.chosen, 5))}</span></p><button class="link" data-act="unchoose">Clear selection and rank the whole library</button>` : '';
  const a = document.activeElement, id = a && a.id, caret = a && /^(TEXTAREA|INPUT)$/.test(a.tagName) ? a.selectionStart : null;
  const m = $('#content'), scrolled = () => [m, ...document.querySelectorAll('.pane')], keep = scrolled().map(e => e.scrollTop), now = [S.step, S.view, S.cv, S.tab, S.method].join();
  let html, bar;
  try { [html, bar] = [vCV, vJD, vReq, vRun, vRes][S.step](); } catch (e) { html = `<p class="note err">${esc(problem(e))}</p>`; bar = ''; }
  m.className = S.step === 4 && S.view === 'detail' && S.run ? 'fill' : '';
  m.innerHTML = (S.msg ? `<p class="note ${S.msg[0]}" role="${S.msg[0] === 'err' ? 'alert' : 'status'}" style="margin-bottom:12px">${esc(S.msg[1])}</p>` : '') + html;
  $('#bar').innerHTML = bar || '';
  if (draw.last === now) scrolled().forEach((e, i) => { e.scrollTop = keep[i] || 0; });
  else { m.scrollTop = 0; const n = $('#steps'); n.scrollLeft = $(`#st${S.step}`).offsetLeft - n.offsetLeft - 16; }
  draw.last = now;
  const e = id && document.getElementById(id);
  if (e && e !== document.activeElement) { e.focus({ preventScroll: true }); if (caret != null) try { e.setSelectionRange(caret, caret); } catch { /* ô không có con trỏ */ } }
}
/** Vẽ lại do việc chạy nền: không đụng vào ô người dùng đang gõ. */
function refresh(...views) {
  const a = document.activeElement, typing = a && $('#content').contains(a) && /^(TEXTAREA|INPUT|SELECT)$/.test(a.tagName) && !/^(checkbox|radio|file)$/.test(a.type);
  if (typing || (views.length && !views.includes(S.step))) steps(); else draw();
}
function go(step) { S.step = step; S.msg = null; remember(); draw(); }

const tag = s => `<span class="tag t-${esc(s)}">${esc(CV_STATUS[s] || s || 'Deleted')}</span>`;
function vCV() {
  const list = S.cvs || [], shown = list.filter(c => !S.cvFilter || c.status === S.cvFilter), count = s => list.filter(c => c.status === s).length;
  const note = c => [c.error ? message(c.error) : c.status === 'needs_ocr' ? OCR : '', c.ocr ? 'Read from a scan by OCR.' : '', c.duplicate_of ? `Duplicate of ${c.duplicate_of}` : '', ...(c.flags || []).filter(f => !QUIET_FLAGS.includes(f)).map(f => CV_FLAGS[f] || f)].filter(Boolean).join(' ');
  const drop = `<div class="drop" id="drop"><input type="file" id="files" class="vh" multiple accept=".pdf,.docx"${S.uploading || S.ingest ? ' disabled' : ''}><label for="files" class="btn pick">Choose CVs</label><span>${S.uploading ? 'Uploading…' : 'or drop files here'}</span><span class="mute small">PDF or DOCX, up to ${S.limits.mb} MB per file, ${S.limits.files} files at a time.</span></div>`;
  const upload = S.upload ? `<div><h2>Latest upload</h2><p class="mute small">Numbered in the order you chose them. Original file names are not stored.</p><div class="tw" style="margin-top:8px"><table><thead><tr><th>File</th><th>CV ID</th><th>Status</th><th>Notes</th></tr></thead><tbody>${S.upload.map(u => { const c = list.find(x => x.cv_id === u.cv_id); return `<tr><td>${esc(u.filename)}</td><td>${esc(u.cv_id || '—')}</td><td>${tag(c ? c.status : u.status)}</td><td class="notes">${esc(u.error ? message(u.error) : c ? note(c) : '')}</td></tr>`; }).join('')}</tbody></table></div></div>` : '';
  const stalled = S.ingest && S.ingest.stalled ? `<p class="note">${esc(S.ingest.stalled)} <button class="link" data-act="resume" data-v="ingest">Keep watching</button></p>` : '';
  const waiting = list.filter(c => c.status === 'needs_ocr').length;
  const scans = S.ocr && waiting && !S.ingest && !S.uploading ? `<p class="note">${many(waiting, 'scanned CV')} not read yet. <button class="link" id="readscans" data-act="readscans">Read with OCR</button></p>` : '';
  const body = S.cvError ? `<p class="note err" role="alert">${esc(S.cvError)} <button class="link" data-act="reloadcvs">Try again</button></p>` : !S.cvs ? load('Loading the CV library…')
    : `<div class="row between"><h2>CV library: ${many(list.length, 'CV')}, ${indexed()} indexed</h2><label class="row" for="cvf">Status <select id="cvf" style="width:220px">${opts({ '': 'All', ...Object.fromEntries(Object.entries(CV_STATUS).filter(([k]) => count(k)).map(([k, t]) => [k, `${t} (${count(k)})`])) }, S.cvFilter)}</select></label></div>
<div class="tw lib"><table><thead><tr><th>CV ID</th><th>Status</th><th>Language</th><th>Notes</th><th>Uploaded</th><th></th></tr></thead><tbody>${shown.slice(0, S.cvShown).map(c => `<tr><td>${esc(c.cv_id)}</td><td>${tag(c.status)}</td><td>${esc(LANG[c.lang] || c.lang || '—')}</td><td class="notes">${esc(note(c))}</td><td class="num">${date(c.created_at)}</td><td class="r"><button class="link del" data-act="del" data-v="${esc(c.cv_id)}" aria-label="Delete ${esc(c.cv_id)}">Delete</button></td></tr>`).join('') || `<tr><td colspan="6">${list.length ? 'No CVs have this status.' : 'The CV library is empty. Choose files above to start.'}</td></tr>`}</tbody></table>${shown.length > S.cvShown ? `<p class="more">Showing ${S.cvShown} of ${shown.length} CVs. <button class="link" id="morecv" data-act="morecv">Show more</button></p>` : ''}</div>`;
  return [`<div class="stack">${drop}${stalled}${upload}${scans}${body}</div>`, `<p>${S.ingest ? 'Indexing CVs. You can go to another step.' : ''}</p><button class="btn pri" data-act="step" data-v="1">Next: Job description</button>`];
}

function vJD() {
  const j = S.jd, find = S.jdFind.trim().toLowerCase(), all = S.jds || [], shown = all.filter(x => !find || `${x.title || ''} ${x.jd_id}`.toLowerCase().includes(find));
  const list = `<div><button class="btn" id="newjd" data-act="new" style="width:100%">New JD</button>${all.length > 8 ? `<input id="jdf" type="search" aria-label="Search JDs by name" placeholder="Search by name" value="${esc(S.jdFind)}" style="margin-top:8px">` : ''}${S.jdError ? `<p class="note err" style="margin-top:8px">${esc(S.jdError)} <button class="link" data-act="reloadjds">Try again</button></p>` : !S.jds ? load('Loading…') : `<ul class="list">${shown.map(x => `<li><button data-act="jd" data-v="${esc(x.jd_id)}" class="${j && x.jd_id === j.jd_id && !S.creating ? 'on' : ''}" aria-pressed="${!!j && x.jd_id === j.jd_id}"><b>${esc(x.title || 'Untitled')}</b><small>${esc(x.jd_id)}</small></button></li>`).join('') || `<li class="mute">${all.length ? 'No JDs match.' : 'No JDs yet.'}</li>`}</ul>`}</div>`;
  if (S.creating) {
    const f = S.form, saving = S.busy === 'savejd';
    return [`<div class="jd">${list}<div class="stack"><label class="f">Position name<input id="nt" maxlength="200" value="${esc(f.title)}"></label><label class="f">JD text (at least 100 characters)<textarea id="nx" rows="13"${f.file ? ' disabled' : ''} placeholder="Paste the JD here.">${esc(f.text)}</textarea></label><div class="row"><input type="file" id="nf" class="vh" accept=".pdf,.docx,.txt"><label for="nf" class="btn pick">Or choose a PDF, DOCX or TXT file</label>${f.file ? `<span class="chip">${esc(f.file.name)}</span><button class="link" data-act="nofile">Remove file</button>` : ''}</div></div></div>`,
      `<p>${saving ? 'Saving…' : ''}</p><button class="btn" data-act="cancelnew">Cancel</button><button class="btn pri" id="savejd" data-act="savejd"${saving ? ' disabled' : ''}>Save JD</button>`];
  }
  if (!j) return [`<div class="jd">${list}${S.busy === 'jd' ? load('Opening the JD…') : '<p class="mute">Choose a JD on the left, or create a new one.</p>'}</div>`, '<button class="btn pri" disabled>Analyze JD</button>'];
  return [`<div class="jd">${list}<div class="stack"><div><h2>${esc(j.title)}</h2>${j.meta ? `<p class="mute small">Analyzed ${date(j.meta.created_at)}, model ${esc(j.meta.model)}, prompt ${esc(j.meta.prompt_version)}.</p>` : ''}</div><div class="doc">${esc(j.text)}</div></div></div>`,
    S.busy === 'analyze' ? '<p role="status">Extracting requirements, this can take a few minutes…</p><button class="btn pri" disabled>Analyze JD</button>'
      : j.draft ? '<p>Analyzing again replaces the current draft requirements.</p><button class="btn" data-act="analyze">Analyze again</button><button class="btn pri" data-act="step" data-v="2">Next: Requirements</button>' : '<button class="btn pri" id="analyze" data-act="analyze">Analyze JD</button>'];
}

const bare = list => JSON.stringify(list.map(r => [r.text.trim(), r.type, r.priority, r.weight, r.min_years ?? null, r.skill_id || null, r.excluded_reason || null]).sort());
function vReq() {
  const j = S.jd;
  if (!j || !j.draft) return ['<p class="mute">No requirements yet. Choose a JD in step 2, then click “Analyze JD”.</p>', '<button class="btn pri" data-act="step" data-v="1">Back to step 2</button>'];
  const out = j.draft.filter(r => r.excluded_reason), use = scoring(j.draft), same = j.locked && j.locked.reqs && bare(j.locked.reqs) === bare(j.draft), saving = S.busy === 'save';
  const known = Object.entries(S.skills).sort((a, b) => a[1].localeCompare(b[1], 'en'));
  const cell = (r, k, html) => `<td>${html.replace(/^<(\w+)/, `<$1 id="${esc(r.req_id)}-${k}" data-r="${esc(r.req_id)}" data-k="${k}"`)}</td>`;
  return [`<div class="stack">
<div class="row between"><h2>${esc(j.title)}</h2><span class="mute">${many(use.length, 'requirement')} used for scoring</span></div>
${out.length ? `<p class="note"><b>Not used for scoring:</b> ${out.map(r => `“${esc(r.text)}” (related to ${EXCLUDED[r.excluded_reason] || 'sensitive information'})`).join('; ')}.</p>` : ''}
<div class="tw reqs"><table><thead><tr><th>Requirement</th><th style="width:128px">Type</th><th style="width:120px">Level</th><th style="width:104px">Weight</th><th style="width:112px">Min. years</th><th style="width:160px">Skill</th><th style="width:56px"></th></tr></thead><tbody>${use.map(r => `<tr>${cell(r, 'text', `<textarea rows="1" aria-label="Requirement text" class="${S.msg && S.msg[0] === 'err' && r.text.trim().length < 3 ? 'bad' : ''}">${esc(r.text)}</textarea>`)}${cell(r, 'type', `<select aria-label="Type">${opts(TYPES, r.type)}</select>`)}${cell(r, 'priority', `<select aria-label="Level">${opts(PRI, r.priority)}</select>`)}${cell(r, 'weight', `<select aria-label="Weight">${opts({ 1: '1, low', 2: '2, medium', 3: '3, high' }, r.weight)}</select>`)}${cell(r, 'min_years', `<input type="number" min="0" step="0.5" aria-label="Minimum years" value="${r.min_years ?? ''}">`)}${cell(r, 'skill_id', `<select aria-label="Skill"><option value="">(none)</option>${(r.skill_id && !S.skills[r.skill_id] ? [[r.skill_id, r.skill_id], ...known] : known).map(([k, t]) => `<option value="${esc(k)}"${k === r.skill_id ? ' selected' : ''}>${esc(t)}</option>`).join('')}</select>`)}<td><button class="link del" data-act="rmreq" data-v="${esc(r.req_id)}" aria-label="Delete requirement">Delete</button></td></tr>`).join('')}</tbody></table></div>
<div><button class="btn" id="addreq" data-act="addreq">Add requirement</button></div></div>`,
  `<p>${saving ? 'Saving…' : j.locked ? same ? `Locked, version ${j.locked.version}, ${date(j.locked.locked_at)}.` : `The draft differs from the locked version. Screening keeps using version ${j.locked.version} until you lock again.` : 'Screening only uses locked requirements.'}</p>${same ? '<button class="btn pri" data-act="step" data-v="3">Next: Run screening</button>' : `<button class="btn" id="draft" data-act="draft"${saving ? ' disabled' : ''}>Save draft</button><button class="btn pri" id="lock" data-act="lock"${saving ? ' disabled' : ''}>Lock requirements</button>`}`];
}

const filters = c => ({ min_total_years: c.years === '' ? null : c.years, lang: c.lang || null, skill_ids_any: c.skills });
const describe = f => [f.min_total_years != null && `at least ${many(num(f.min_total_years), 'year')} of experience`, f.lang && `language ${LANG[f.lang] || f.lang}`, (f.skill_ids_any || []).length && `skills ${names(f.skill_ids_any).join(', ')}`].filter(Boolean).join('; ');
function vRun() {
  const c = S.cfg, j = S.jd, picked = S.chosen.length;
  if (S.job) return [`<div class="stack" style="max-width:640px"><h2>Screening: ${esc(METHODS[S.job.meta.method][0])}</h2><progress max="1" value="${S.job.p}" aria-label="Progress"></progress><p class="num"><span id="jobp">${Math.round(S.job.p * 100)}</span>%, running for <span id="jobt">${elapsed()}</span></p><p>You can go to another step or reload the page. The run continues, and its progress shows in the steps above.</p>${S.job.stalled ? `<p class="note">${esc(S.job.stalled)} <button class="link" data-act="resume" data-v="job">Keep watching</button></p>` : ''}</div>`, '<button class="btn" data-act="dropjob">Stop watching</button>'];
  const why = S.cvs && !indexed() ? 'At least one indexed CV is needed (step 1).' : !j || !j.locked ? 'The JD requirements must be locked (step 3).' : '', f = describe(filters(c));
  const wanted = [...new Set([...(j && j.draft ? j.draft.flatMap(r => [r.skill_id, ...(r.alt_skill_ids || [])]) : []), ...c.skills])].filter(k => k && S.skills[k]);
  return [`${S.llm ? '' : '<p class="note" style="margin-bottom:16px">The language model is not available, so M-D and “Run all four methods” are off. Start Ollama, then reload the page.</p>'}<div class="run"><fieldset class="meth"><legend>Ranking method</legend>${Object.entries(METHODS).map(([k, m]) => `<label><input type="radio" name="method" id="m-${k}" value="${k}"${k === c.method ? ' checked' : ''}${!S.llm && (k === LLM || k === 'all') ? ' disabled' : ''}><span><b>${m[0]}</b> <span class="mute">${m[2]}</span><small>${m[1]}</small></span></label>`).join('')}</fieldset>
${picked ? `<p class="mute">Every selected CV is scored and shown, so no numbers or filters are needed.</p>` : `<div class="stack"><fieldset><legend>Numbers</legend><div class="two"><label class="f">CVs to score<input type="number" id="cfg-N" min="10" max="50" step="5" value="${c.N}"></label><label class="f">Candidates to show<input type="number" id="cfg-k" min="5" max="${c.N}" value="${c.k}"></label></div></fieldset>
<fieldset><legend>Filters (optional)</legend><div class="stack" style="gap:12px"><div class="two"><label class="f">Minimum years<input type="number" id="cfg-years" min="0" max="60" step="0.5" value="${c.years}"></label><label class="f">CV language<select id="cfg-lang">${opts({ '': 'Any language', ...LANG }, c.lang)}</select></label></div>
<div><b>Has at least one of these skills</b><div class="checks">${wanted.map(k => `<label><input type="checkbox" id="sk-${esc(k)}" data-skill="${esc(k)}"${c.skills.includes(k) ? ' checked' : ''}> ${esc(skill(k))}</label>`).join('')}</div><select id="addskill" aria-label="Add another skill" style="margin-top:8px"><option value="">Add another skill…</option>${opts(Object.fromEntries(Object.entries(S.skills).filter(([k]) => !wanted.includes(k)).sort((a, b) => a[1].localeCompare(b[1], 'en'))), null)}</select></div><p class="mute small">CVs with unknown years are kept and flagged.</p></div></fieldset></div>`}</div>`,
  `<p>${why || (S.busy === 'run' ? 'Sending…' : `Will rank ${picked ? many(picked, 'selected CV') : f ? 'the CVs that match the filters' : many(indexed(), 'CV')} for “${esc(clip(j.title, 60))}”, requirements version ${j.locked.version}.`)}</p><button class="btn pri" id="run" data-act="run"${why || S.busy === 'run' ? ' disabled' : ''}>Run screening</button>`];
}

function vRes() {
  const run = S.run;
  if (S.busy === 'open') return [load('Opening results…'), ''];
  if (!run) return [`<p class="mute">${S.job ? 'Running. Results will appear here when it finishes.' : 'No results yet. Finish steps 1 to 3, then click “Run screening” in step 4, or open saved results.'}</p>`, '<button class="btn pri" data-act="step" data-v="3">Back to step 4</button>'];
  if (S.view === 'compare') return vCmp();
  if (S.view === 'detail') return vDet();
  const all = !!run.runs, seg = all ? `<div class="seg" role="group" aria-label="Method shown">${['ranks', ...methods()].map(k => `<button class="btn ${S.method === k ? 'on' : ''}" id="v-${k}" data-act="method" data-v="${k}" aria-pressed="${S.method === k}">${k === 'ranks' ? 'All methods' : METHODS[k][0]}</button>`).join('')}</div>` : '';
  const head = `<div class="row between"><div><h2>${esc(run.title)}</h2><p class="mute small">${all ? '' : `${esc((METHODS[run.method] || [run.method])[0])}. `}Requirements version ${run.jd_version}. Run ${date(run.at)}.${run.filters ? ` Filtered: ${esc(run.filters)}.` : ''}${run.selected ? ` Ranked only ${many(run.selected, 'preselected CV')}.` : ''}</p></div>${seg}</div>`;
  if (S.method === 'ranks') return [`<div class="stack">${head}${vRanks()}</div>`, ''];
  const rs = top(S.method), llm = rs.some(isScored), [a, b] = rs;
  if (!rs.length) return [`<div class="stack">${head}<p class="mute">This run has no candidates. Check the CV library or the filters.</p></div>`, ''];
  let lead = '';
  if (llm && b && isScored(a) && isScored(b)) {
    const better = a.requirements.filter(x => { const y = b.requirements.find(z => z.req_id === x.req_id); return y && x.score > y.score; }).map(label);
    lead = `<p><b>${esc(a.cv_id)} ranks first:</b> meets ${met(a, 'must')} required items${better.length ? `, ahead of rank 2 on ${esc(listed(better, 2))}` : ''}.</p>`;
  }
  const order = llm ? reqOrder(rs) : [], best = topScore(rs);
  const line = r => {
    const id = esc(r.cv_id), fb = S.feedback[key(r.cv_id)], ok = isScored(r), picked = S.cmp.includes(r.cv_id), notes = r.flags.filter(f => f !== 'llm_failed' && !(f === 'missing_must_have' && ok)).map(flagTag);
    return `<tr data-act="open" data-v="${id}"><td>${rankChip(r.rank)}</td><td><button class="link" id="o-${id}" data-act="open" data-v="${id}">${esc(who(r.cv_id))}</button><br><span class="mute small">${esc(sub(r.cv_id))}</span></td><td class="sc">${scoreBar(r, best)}</td>${llm ? `<td>${ok ? strip(r, order) : '<span class="mute">Not scored</span>'}</td>` : ''}<td class="why">${gaps(r)}${notes.length ? `<br>${notes.join(', ')}` : ''}${fb === undefined ? '' : `<br><span class="mute small">Your feedback: ${fb ? 'agree' : 'disagree'}</span>`}</td><td><label class="pickc"><input type="checkbox" id="c-${id}" aria-label="Select ${id} to compare" data-cmp="${id}"${picked ? ' checked' : S.cmp.length > 2 ? ' disabled' : ''}> <span>Compare</span></label></td></tr>`;
  };
  const info = [typeof run.duration_s === 'number' && `Took ${run.duration_s.toFixed(1)} s.`, run.prompt_version && `Prompt ${run.prompt_version}.`, Object.values(run.models || {}).filter(Boolean).length && `Models: ${Object.values(run.models).filter(Boolean).join(', ')}.`].filter(Boolean).join(' ');
  return [`<div class="stack">${head}${lead}<div class="tw res"><table><thead><tr><th>Rank</th><th>Candidate</th><th>Score</th>${llm ? '<th>Requirements met</th>' : ''}<th>${llm ? 'Missing required' : 'Skills'}</th><th>Compare</th></tr></thead><tbody>${rs.map(line).join('')}</tbody></table></div>
${llm ? `<p class="key small mute">${Object.values(STATUS).reverse().map(([t, n]) => `<span><i class="q q${n}"></i>${t}</span>`).join('')}<span>Each mark is one requirement, in the same order on every row.</span></p>` : ''}<p class="mute small">Score bars are relative to rank 1 in this method; the number is the actual score (0–1). ${llm ? 'Counts include Met and Mostly met. Missing a required item lowers the score; the candidate stays in the list.' : 'This method does not score each requirement. It only compares skills found and not found.'}${info ? `<br>${esc(info)}` : ''}</p></div>`,
  `<p>${S.cmp.length ? `${many(S.cmp.length, 'candidate')} selected` : 'Select 2 or 3 candidates to compare.'}</p><button class="btn" id="csv" data-act="csv">Export CSV</button><button class="btn pri" id="cmp" data-act="compare"${S.cmp.length < 2 ? ' disabled' : ''}>Compare</button>`];
}

// ---------- tổng quan ----------
/** Bản ngắn của reason() cho danh sách; phần còn lại xem ở dải yêu cầu và trang chi tiết. */
function gaps(r) {
  if (!isScored(r)) return reason(r, 3);
  const must = r.requirements.filter(x => x.priority === 'must' && x.score === 0).map(label);
  return must.length ? `<span class="flag">${esc(must[0])}</span>${must.length > 1 ? ` <span class="mute">and ${must.length - 1} more</span>` : ''}` : '<span class="mute">None</span>';
}
const methods = () => Object.keys(METHODS).filter(m => S.run.runs && S.run.runs[m]);
const topScore = rs => Math.max(0, ...rs.map(r => r.final_score));
const rankChip = n => `<span class="rank num${n === 1 ? ' r1' : n < 4 ? ' r3' : ''}"><span class="sr">Rank </span>${n}</span>`;
/** Thanh dài theo người đứng đầu của chính phương pháp đó: thang điểm mỗi phương pháp khác nhau. */
const scoreBar = (r, best) => `<span class="sbar"><i style="width:${best > 0 ? Math.max(0, Math.min(100, r.final_score / best * 100)) : 0}%"></i></span> <span class="num">${fmt(r.final_score)}</span>`;
/** Thứ tự yêu cầu chung cho mọi hàng: bắt buộc trước, rồi ưu tiên. */
function reqOrder(rs) {
  const seen = new Map(rs.flatMap(r => r.requirements).map(x => [x.req_id, x]));
  return ['must', 'nice'].map(p => [p, [...seen.values()].filter(x => x.priority === p).map(x => x.req_id)]).filter(([, ids]) => ids.length);
}
const strip = (r, order) => `<span class="reqline">${order.map(([p, ids]) => `<span><span class="marks" aria-hidden="true">${ids.map(id => { const x = r.requirements.find(y => y.req_id === id), [t, n] = (x && STATUS[x.status]) || ['Not scored', 'x']; return `<i class="q q${n}" title="${esc(x ? `${label(x)}: ${t}` : t)}"></i>`; }).join('')}</span><span class="small num">${met(r, p)} ${PRI[p].toLowerCase()}</span></span>`).join('')}</span>`;
/** F5.9 — Mỗi hàng một người, mỗi cột một phương pháp: thấy ngay một CV được xếp khác nhau ra sao. */
function vRanks() {
  const ms = methods(), at = (m, id) => S.lists[m].find(r => r.cv_id === id), by = ms.includes(S.sort) ? S.sort : ms[ms.length - 1], best = Object.fromEntries(ms.map(m => [m, topScore(S.lists[m])]));
  const place = (m, id) => (at(m, id) || { rank: Infinity }).rank, high = id => Math.min(...ms.map(m => place(m, id)));
  const ids = [...new Set(ms.flatMap(m => top(m).map(r => r.cv_id)))].sort((x, y) => { const p = place(by, x), q = place(by, y); return p === q ? high(x) - high(y) : p - q; });
  if (!ids.length) return '<p class="mute">This run has no candidates. Check the CV library or the filters.</p>';
  const spread = id => { const rs = ms.map(m => place(m, id)).filter(Number.isFinite), lo = Math.min(...rs), hi = Math.max(...rs); return rs.length < 2 ? 'Ranked once' : lo === hi ? `Always ${lo}` : `${lo} to ${hi}`; };
  const row = id => `<tr><td><button class="link" id="o-${esc(id)}" data-act="pick" data-v="${esc(id)}" data-m="${at(by, id) ? by : ms.find(m => at(m, id))}">${esc(who(id))}</button><br><span class="mute small">${esc(sub(id))}</span></td>${ms.map(m => { const r = at(m, id); return `<td class="${m === by ? 'by' : ''}" data-l="${METHODS[m][0]}">${r ? `<button class="mcell" data-act="pick" data-v="${esc(id)}" data-m="${m}" title="Open this candidate in ${METHODS[m][0]}">${rankChip(r.rank)}<span>${scoreBar(r, best[m])}</span></button>` : `<span class="mute small">${absent(m)}</span>`}</td>`; }).join('')}<td class="num" data-l="Rank range">${spread(id)}</td></tr>`;
  return `<div class="tw all"><table><thead><tr><th>Candidate</th>${ms.map(m => `<th class="${m === by ? 'by' : ''}" aria-sort="${m === by ? 'ascending' : 'none'}"><button id="s-${m}" data-act="sort" data-v="${m}">${METHODS[m][0]}<span aria-hidden="true">${m === by ? ' ↓' : ''}</span></button></th>`).join('')}<th>Rank range</th></tr></thead><tbody>${ids.map(row).join('')}</tbody></table></div>
<p class="mute small">Read across to see how the four methods rank one candidate. Click a method name to sort by it, or a cell to open the candidate in that method.<br>Compare ranks across columns, not scores: each method has its own scale, so bars are relative to rank 1 in the same column. The list holds everyone in the top ${S.run.k} of at least one method.${ms.some(m => ids.some(id => !at(m, id))) ? ' “Not ranked” means the method did not pick that CV for scoring.' : ''}</p>`;
}
const absent = m => S.lists[m].length < MAX_RANK ? 'Not ranked' : `Below ${MAX_RANK}`;
/** Hạng của người đang xem ở mọi phương pháp; bấm để đổi phương pháp mà không rời CV. */
const inAll = id => methods().length < 2 ? '' : `<div class="row small inall" role="group" aria-label="Rank in each method">${methods().map(m => { const r = S.lists[m].find(x => x.cv_id === id), on = m === S.method; return `<button class="btn${on ? ' on' : ''}" id="d-${m}" data-act="pick" data-v="${esc(id)}" data-m="${m}" aria-pressed="${on}"${r ? '' : ' disabled'}>${METHODS[m][0]}: <b>${r ? `rank ${r.rank}` : absent(m).toLowerCase()}</b></button>`; }).join('')}</div>`;

function vDet() {
  const rs = rows(), i = rs.findIndex(r => r.cv_id === S.cv);
  if (i < 0) { S.view = 'list'; return vRes(); }
  const k = key(S.cv), r = { ...rs[i], ...(S.detail[k] && !S.detail[k].fail ? S.detail[k] : {}) }, id = esc(r.cv_id), llm = isScored(r), text = S.texts[r.cv_id], fb = S.feedback[k];
  if (llm && !r.requirements.some(x => x.req_id === S.req)) S.req = (r.requirements.find(x => quotes(x).length) || r.requirements[0]).req_id;
  if (!llm && S.tab === 'req') S.tab = 'skill';
  const item = x => {
    const open = x.req_id === S.req, [t, n] = STATUS[x.status] || ['Not scored', ''], qs = quotes(x), hidden = (x.flags || []).includes('unverified_evidence') || (x.evidence || []).length > qs.length;
    return `<li class="rq ${open ? 'sel' : ''}"><button id="q-${esc(x.req_id)}" data-act="req" data-v="${esc(x.req_id)}" aria-expanded="${open}"><span>${esc(x.requirement)}</span><span><span class="tag t${n}">${t}</span></span></button>${open ? `<div>${qs.map(q => `<p><q>${esc(q)}</q></p>`).join('') || '<p>No verified quotes.</p>'}${hidden ? '<p class="mute small">A quote not found in the CV is hidden.</p>' : ''}${x.reason ? `<p class="mute small">AI comment: ${esc(x.reason)}</p>` : ''}<p class="mute small">Score ${x.score ?? '—'}/3, weight ${x.weight}</p></div>` : ''}</li>`;
  };
  const group = p => { const a = r.requirements.filter(x => x.priority === p); return a.length ? `<h3 class="gh">${PRI[p]}, ${met(r, p)} met</h3><ul>${a.map(item).join('')}</ul>` : ''; };
  const out = r.excluded_requirements || [], sum = S.summary[k] || (r.summary ? { text: r.summary } : null);
  const body = {
    req: () => `${group('must')}${group('nice')}${out.length ? `<p class="pad small"><b>Not used for scoring:</b> ${out.map(x => `“${esc(x.requirement)}” (${EXCLUDED[x.excluded_reason] || 'sensitive information'})`).join('; ')}.</p>` : ''}`,
    skill: () => `<div class="pad stack skills">${llm ? '' : `<p class="note">${r.flags.includes('llm_failed') ? 'The AI could not score this CV. The score comes from the re-reading step.' : 'This method does not score each requirement.'} See the skills found and not found.</p>`}<div><h3>Skills in the CV</h3><p>${esc(names(r.matched_skills).join(', ')) || 'No JD skills found.'}</p></div>${(r.related_matches || []).length ? `<div><h3>Related skills</h3>${r.related_matches.map(m => `<p>${esc(skill(m.found))} for ${esc(skill(m.required))}${m.relation ? ` (${esc(RELATIONS[m.relation] || m.relation)})` : ''}</p>`).join('')}</div>` : ''}<div><h3>Not found</h3><p>${esc(names(r.missing_skills).join(', ')) || 'No skills missing.'}</p></div>${llm ? `<div><h3>Summary</h3>${!sum ? '<p style="margin-top:6px"><button class="btn" id="sum" data-act="sum">Create summary</button></p>' : sum.wait ? '<p role="status">Summarizing, this can take a few minutes…</p>' : sum.fail ? `<p>${esc(sum.fail)} <button class="link" id="sum" data-act="sum">Try again</button></p>` : `<p>${esc(sum.text)}</p>`}</div>` : ''}</div>`,
    contact: () => `<div class="pad stack"><label><input type="checkbox" id="ck"> I confirm I need to see this candidate's personal information. This action is logged.</label><div><button class="btn" id="showc" data-act="contact" disabled>Show contact details</button></div>${S.contact && S.contact.key === k ? S.contact.fail ? `<p class="note err" role="alert">${esc(S.contact.fail)}</p>` : `<dl class="contact doc">${S.contact.rows.map(([t, v]) => `<dt class="mute">${esc(t)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : ''}<p class="mute small">The details show once and hide after your next action.</p></div>`,
    fb: () => `<div class="pad stack"><p>Do you agree with rank ${r.rank} for this candidate?</p><div class="row"><button class="btn ${fb === true ? 'on' : ''}" id="fy" data-act="fb" data-v="1" aria-pressed="${fb === true}">Agree</button><button class="btn ${fb === false ? 'on' : ''}" id="fn" data-act="fb" data-v="0" aria-pressed="${fb === false}">Disagree</button></div><label class="f">Note (no personal information)<textarea id="fnote" rows="3" maxlength="2000">${esc(S.notes[k])}</textarea></label><p class="mute small">Choose Agree or Disagree to save the note too.</p></div>`,
  }[S.tab]();
  const tabs = { ...(llm ? { req: 'Requirements' } : {}), skill: llm ? 'Skills, summary' : 'Skills', contact: 'Contact', fb: 'Feedback' }, cur = llm && r.requirements.find(x => x.req_id === S.req);
  const others = r.flags.filter(f => !QUIET_FLAGS.includes(f) && f !== 'missing_must_have' && f !== 'llm_failed'), fail = S.detail[k] && S.detail[k].fail;
  const cv = !text ? load('Loading the CV…') : text.fail ? `<p class="note err" style="margin:0 24px">${esc(text.fail)}</p>` : !text.text ? '<p class="pad">This CV has no anonymized text to show.</p>' : `<div class="cv">${highlight(text.text, r.highlights, r.requirements, S.req)}</div>`;
  return [`<div class="dh"><div><button class="link" id="back" data-act="list">← Results list</button><h2>Rank ${r.rank}: ${esc(who(r.cv_id))}, ${years(r.cv_id)}</h2><p class="small"><span class="mute">${id}. Score ${fmt(r.final_score)} on a 0–1 scale.</span> ${reason(r)} ${others.map(flagTag).join(', ')}</p>${inAll(r.cv_id)}</div><div class="row"><button class="btn" id="prev" data-act="nav" data-v="${i - 1}"${i ? '' : ' disabled'}>Previous candidate</button><button class="btn" id="next" data-act="nav" data-v="${i + 1}"${i < top(S.method).length - 1 ? '' : ' disabled'}>Next candidate</button></div></div>
<div class="panes"><section class="pane" aria-label="Assessment"><div class="tabs" role="tablist">${Object.entries(tabs).map(([n, t]) => `<button role="tab" id="t-${n}" data-act="tab" data-v="${n}" aria-selected="${S.tab === n}">${t}</button>`).join('')}</div>${fail ? `<p class="note err" style="margin:12px 24px">${esc(fail)}</p>` : ''}${body}</section>
<section class="pane" aria-label="Anonymized CV"><div class="row between" style="padding:12px 24px"><h3>Anonymized CV</h3>${cur ? `<span class="small mute">${quotes(cur).length ? `Highlighted: ${esc(label(cur))}` : 'The selected requirement has no quotes'}</span>` : ''}</div>${cv}</section></div>`, ''];
}

function vCmp() {
  const t = S.table, head = n => `<div class="row between"><div><button class="link" id="back" data-act="list">← Results list</button><h2>Compare ${n} candidates</h2></div>`;
  if (!t) return [`<div class="stack">${head(S.cmp.length)}</div>${load('Loading the comparison…')}</div>`, ''];
  if (t.fail) return [`<div class="stack">${head(S.cmp.length)}</div><p class="note err">${esc(t.fail)}</p></div>`, ''];
  const cs = [...t.candidates].sort((a, b) => a.rank - b.rank), line = (name, f) => `<tr><th scope="row">${name}</th>${cs.map(c => `<td>${f(c)}</td>`).join('')}</tr>`;
  const cellOf = (q, c) => q.cells.find(x => x.cv_id === c.cv_id) || {}, same = q => q.cells.every(x => x.score === q.cells[0].score);
  const list = (t.rows || []).filter(q => !(S.diff && same(q))).map(q => line(`${esc(q.requirement)}<br><span class="mute small">${PRI[q.priority]}, weight ${q.weight}</span>`, c => { const x = cellOf(q, c), [s, n] = STATUS[x.status] || []; return s ? `<span class="tag t${n}">${s}</span>${x.quote ? `<br><q>${esc(x.quote)}</q>` : ''}` : 'Not scored'; })).join('');
  return [`<div class="stack">${head(cs.length)}${(t.rows || []).length ? `<label><input type="checkbox" id="diff"${S.diff ? ' checked' : ''}> Show only requirements with different results</label>` : ''}</div>${t.note ? `<p class="note">${esc(t.note)}</p>` : ''}
<div class="tw cmp"><table><thead><tr><th>Criterion</th>${cs.map(c => `<th><button class="link" id="o-${esc(c.cv_id)}" data-act="open" data-v="${esc(c.cv_id)}">${esc(who(c.cv_id))}</button>${role(c.cv_id) ? `<br>${esc(c.cv_id)}` : ''}</th>`).join('')}</tr></thead><tbody>${line('Rank and score', c => `<b>Rank ${c.rank}</b>, ${fmt(c.final_score)}`)}${line('Experience', c => years(c.cv_id))}${list}${line('Skills not found', c => esc(names(c.missing_skills).join(', ')) || 'None')}${line('Flags', c => c.flags.filter(f => !QUIET_FLAGS.includes(f)).map(f => esc((FLAGS[f] || [f])[0])).join(', ') || 'None')}${cs.some(c => c.summary) ? line('Summary', c => esc(c.summary || '—')) : ''}</tbody></table></div></div>`, ''];
}

// ---------- tải dữ liệu ----------
async function loadCvs() {
  try { S.cvs = (await api.cvs()).reverse(); S.cvError = ''; } catch (e) { if (!S.cvs) S.cvError = problem(e); else toast(problem(e)); }
  refresh(0, 3);
}
async function loadJds() {
  try { S.jds = await api.jds(); S.jdError = ''; } catch (e) { S.jdError = problem(e); }
  refresh(1);
}
async function reqsOf(id, version) {
  try { return (await api.jdVersion(id, version)).requirements; } catch (e) { if (e.code === 'no_requirements') return null; throw e; }
}
async function openJd(id) {
  S.jd = null; S.creating = false; S.busy = 'jd'; S.wantJd = id; draw();
  try {
    const d = await api.jd(id), last = Math.max(0, ...d.versions.map(v => v.version)), [draft, reqs] = await Promise.all([reqsOf(id, 0), last ? reqsOf(id, last) : null]);
    if (S.wantJd !== id) return;
    S.jd = { jd_id: id, title: d.title || 'Untitled', text: d.text, draft, dirty: false, locked: last ? { version: last, locked_at: d.versions.find(v => v.version === last).locked_at, reqs } : null };
    S.msg = null;
  } catch (e) { if (S.wantJd !== id) return; if (e.code === 'jd_not_found') S.wantJd = null; say('err', problem(e)); }
  S.busy = ''; remember(); refresh(1, 2, 3);
}
/** Chức danh và số năm lấy từ bản trích xuất của CV đã ẩn danh; thiếu thì vẫn xem được kết quả. */
async function loadPeople(ids) {
  const todo = ids.filter(id => !(id in S.people));
  await Promise.all(Array.from({ length: 6 }, async () => {
    for (let id = todo.shift(); id; id = todo.shift()) try { S.people[id] = (await api.extracted(id)).data || {}; } catch (e) { if (e.code === 'extraction_not_found' || e.code === 'cv_not_found') S.people[id] = {}; }
  }));
}
async function openRun(meta, show = true) {
  if (show) { S.step = 4; S.busy = 'open'; S.msg = null; draw(); }
  try {
    const body = await api.run(meta.run_id, meta.k), parts = body.runs ? await Promise.all(Object.entries(body.runs).map(async ([m, id]) => [m, (await api.run(id, MAX_RANK)).results])) : [[meta.method, body.results]];
    const lists = Object.fromEntries(parts), reqs = await reqsOf(meta.jd_id, meta.jd_version).catch(() => null);
    await loadPeople([...new Set(Object.values(lists).flatMap(l => l.slice(0, meta.k || MAX_RANK)).map(r => r.cv_id))]);
    Object.assign(S, { run: { ...meta, runs: body.runs || null, reqs, duration_s: body.duration_s, prompt_version: body.prompt_version, models: body.models, at: body.started_at || meta.at }, lists, method: body.runs ? 'ranks' : meta.method, back: null, sort: null, view: 'list', cv: null, req: null, tab: 'req', cmp: [], table: null });
  } catch (e) { if (show) say('err', problem(e)); else toast(problem(e)); }
  if (S.busy === 'open') S.busy = '';
  remember(); refresh(3, 4);
}
async function openCandidate(id) {
  Object.assign(S, { cv: id, view: 'detail', msg: null }); draw();
  const k = key(id), run = runId();
  await Promise.all([
    S.detail[k] && !S.detail[k].fail ? 0 : api.candidate(run, id).then(d => { S.detail[k] = d; }, e => { S.detail[k] = { fail: problem(e) }; }),
    S.texts[id] && !S.texts[id].fail ? 0 : api.cv(id).then(d => { S.texts[id] = { text: d.anon_text }; }, e => { S.texts[id] = { fail: problem(e) }; }),
  ]);
  if (S.step === 4 && S.view === 'detail' && S.cv === id) refresh(4);
}

// ---------- việc chạy nền: hỏi mỗi 2 giây ----------
const elapsed = () => { const s = Math.round((Date.now() - S.job.t0) / 1000); return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`; };
async function follow(slot, onDone) {
  const job = S[slot]; job.stalled = '';
  for (let lost = 0; S[slot] === job;) {
    let state;
    try { state = await api.job(job.id); lost = 0; } catch (e) {
      if (S[slot] !== job) return;
      if (e.code === 'job_not_found') { S[slot] = null; remember(); say('err', problem(e)); return refresh(); }
      if (++lost > 3) { job.stalled = `${problem(e)} Stopped watching.`; return refresh(0, 3); }
    }
    if (S[slot] !== job) return;
    if (state) {
      job.p = Math.min(1, Math.max(0, state.progress || 0));
      if (state.status === 'done' || state.status === 'failed') { S[slot] = null; remember(); return onDone(state, job); }
      tick();
    }
    await new Promise(r => { setTimeout(r, POLL_MS); });
  }
}
function tick() {
  steps();
  if (S.job && $('#jobp')) { $('#jobp').textContent = Math.round(S.job.p * 100); $('#jobt').textContent = elapsed(); $('#content progress').value = S.job.p; }
}
setInterval(() => { if (S.job && $('#jobt')) $('#jobt').textContent = elapsed(); }, 1000);
const followIngest = () => follow('ingest', async state => { if (state.status === 'failed') say('err', `Indexing the CVs failed. ${message(state.error || 'job_failed')}`); await loadCvs(); });
const followRun = () => follow('job', async (state, job) => {
  if (state.status === 'failed' || !state.result_ref) { say('err', `Screening failed. ${message(state.error || 'job_failed')}`); return refresh(3); }
  const show = S.step === 3 || (S.step === 4 && !S.run);
  await openRun({ ...job.meta, run_id: state.result_ref, at: new Date().toISOString() }, show);
  if (!show) toast('Screening finished. Open step 5 to see the results.');
});

/** Giữ chỗ đang làm khi tải lại trang; chỉ lưu mã, không lưu nội dung CV. */
function remember() {
  const { jd, run, job, ingest, step, chosen } = S, meta = run && Object.fromEntries(['run_id', 'jd_id', 'jd_version', 'method', 'k', 'title', 'at', 'filters', 'selected'].map(k => [k, run[k]]));
  try { sessionStorage.setItem(KEEP, JSON.stringify({ step, chosen, jd: jd && jd.jd_id, run: meta, job: job && { id: job.id, t0: job.t0, meta: job.meta }, ingest: ingest && { id: ingest.id } })); } catch { /* trình duyệt chặn lưu */ }
}

// ---------- hành động ----------
async function upload(files) {
  files = [...files]; if (!files.length || S.uploading || S.ingest) return;
  if (files.length > S.limits.files) { say('err', `You can upload at most ${S.limits.files} files at a time.`); return draw(); }
  S.uploading = true; S.msg = null; draw();
  try { const r = await api.upload(files); S.upload = r.files; S.ingest = { id: r.job_id, p: 0 }; } catch (e) { say('err', problem(e)); }
  S.uploading = false; remember(); await loadCvs();
  if (S.ingest) followIngest();
}
function check() {
  const use = scoring(S.jd.draft), bad = use.find(r => r.text.trim().length < 3);
  S.msg = !use.length ? ['err', 'At least one requirement must be used for scoring.'] : bad ? ['err', 'A requirement has no text (at least 3 characters are needed).'] : null;
  if (S.msg) { draw(); if (bad) document.getElementById(`${bad.req_id}-text`).focus(); }
  return !S.msg;
}
async function save(lock) {
  if (S.busy || !check()) return;
  const j = S.jd; S.busy = 'save'; draw();
  try {
    const before = scoring(j.draft).length, saved = await api.saveReqs(j.jd_id, j.draft.map(r => ({ ...r, text: r.text.trim() })));
    j.draft = saved.requirements; j.dirty = false;
    const moved = before - scoring(j.draft).length;
    if (lock) { const v = await api.lock(j.jd_id); j.locked = { version: v.version, locked_at: v.locked_at, reqs: structuredClone(j.draft) }; }
    toast((lock ? `Requirements locked, version ${j.locked.version}.` : 'Draft saved.') + (moved > 0 ? ` ${many(moved, 'sensitive requirement')} moved out of scoring.` : ''));
  } catch (e) { say('err', `${problem(e)} Your changes were not ${lock ? 'locked' : 'saved'}.`); }
  S.busy = ''; draw();
}
/** Hỏi trước khi bỏ các thay đổi chưa lưu ở bước 3. */
function leave(act, v) {
  if (!S.jd || !S.jd.dirty) return true;
  dialog(`<h2>Discard unsaved changes?</h2><p>Your edits to the requirements of “${esc(S.jd.title)}” are not saved.</p><div class="row"><button class="btn" data-act="close">Stay</button><button class="btn" data-act="discard" data-v="${esc(JSON.stringify([act, v ?? null]))}" style="color:var(--bad)">Discard</button></div>`);
  return false;
}
async function history(method = '', only = false) {
  const jd = only && S.jd ? S.jd.jd_id : null, shell = body => dialog(`<h2>Saved results</h2><div class="two" style="margin:12px 0"><label class="f">Method<select id="hm">${opts({ '': 'All methods', ...Object.fromEntries(Object.entries(METHODS).map(([k, m]) => [k, m[0]])) }, method)}</select></label>${S.jd ? `<label style="align-self:end;padding-bottom:6px"><input type="checkbox" id="hj"${only ? ' checked' : ''}> Only the selected JD</label>` : ''}</div>${body}<div class="row"><button class="btn" data-act="close">Close</button></div>`);
  shell(load('Loading…'));
  try {
    const page = await api.runs({ method, jd_id: jd }); S.saved = page.items;
    if (!$('#dlg').open) return;
    shell(page.items.length ? `<div class="tw" style="max-height:50vh;overflow:auto"><table><thead><tr><th>Position</th><th>Method</th><th>Run at</th><th></th></tr></thead><tbody>${page.items.map((r, i) => `<tr><td>${esc(clip(r.jd_title || r.jd_id, 70))}<br><span class="mute small">Requirements version ${r.jd_version}${r.method === 'all' ? '' : `, ${many(r.result_count, 'CV')}`}${r.selected_cvs ? `, ${many(r.selected_cvs, 'preselected CV')}` : ''}</span></td><td>${esc((METHODS[r.method] || [r.method])[0])}</td><td class="num">${date(r.started_at)}</td><td><button class="link" data-act="openrun" data-v="${i}">Open</button></td></tr>`).join('')}</tbody></table></div>${page.total > page.items.length ? `<p class="mute small" style="margin-top:8px">Showing only the latest ${page.items.length} of ${page.total} runs. Use the filters to narrow down.</p>` : ''}` : '<p>No saved screenings match this selection.</p>');
  } catch (e) { shell(`<p class="note err" role="alert">${esc(problem(e))}</p>`); }
}
const ACT = {
  step: v => go(+v),
  reloadcvs: () => { S.cvError = ''; draw(); loadCvs(); }, reloadjds: () => { S.jdError = ''; draw(); loadJds(); },
  readscans: async () => {
    S.msg = null;
    try { const r = await api.readScans(); S.ingest = { id: r.job_id, p: 0 }; } catch (e) { say('err', problem(e)); }
    remember(); draw(); if (S.ingest) followIngest();
  },
  morecv: () => { S.cvShown += PAGE; draw(); },
  del: v => dialog(`<h2>Delete ${esc(v)}?</h2><p>All data of this CV will be deleted. This cannot be undone.</p><div class="row"><button class="btn" data-act="close">Keep</button><button class="btn" data-act="delyes" data-v="${esc(v)}" style="color:var(--bad)">Delete CV</button></div>`),
  delyes: async (v, b) => {
    b.disabled = true; b.textContent = 'Deleting…';
    try {
      await api.removeCv(v); $('#dlg').close();
      S.cvs = S.cvs.filter(c => c.cv_id !== v); S.cmp = S.cmp.filter(x => x !== v); S.chosen = S.chosen.filter(x => x !== v); S.upload = null; S.table = null;
      // Bỏ mọi bản đệm còn dữ liệu của CV đã xóa.
      delete S.people[v]; delete S.texts[v];
      for (const store of [S.detail, S.summary, S.notes, S.feedback]) for (const k of Object.keys(store)) if (k.endsWith(`|${v}`)) delete store[k];
      for (const m of Object.keys(S.lists)) S.lists[m] = S.lists[m].filter(r => r.cv_id !== v);
      toast(`Deleted ${v}.`);
    } catch (e) { $('#dlg').close(); say('err', problem(e)); }
    remember(); draw();
  },
  close: () => $('#dlg').close(),
  discard: v => { const [act, arg] = JSON.parse(v); S.jd.dirty = false; $('#dlg').close(); ACT[act](arg); },
  resume: v => { if (v === 'job') followRun(); else followIngest(); draw(); },
  dropjob: () => { S.job = null; remember(); draw(); toast('The run continues on the server. Find it later under “Open saved results”.'); },
  unchoose: () => { S.chosen = []; remember(); draw(); },
  new: () => { S.creating = true; S.msg = null; draw(); $('#nt').focus(); },
  cancelnew: () => { S.creating = false; S.form = { title: '', text: '', file: null }; go(1); },
  nofile: () => { S.form.file = null; draw(); },
  savejd: async () => {
    const f = S.form, text = f.text.trim();
    if (!f.file && text.length < 100) { say('err', `The JD needs at least 100 characters; it has ${text.length}.`); draw(); return $('#nx').focus(); }
    if (!leave('savejd')) return;
    S.busy = 'savejd'; S.msg = null; draw();
    try {
      const r = f.file ? await api.createJdFile(f.title.trim(), f.file) : await api.createJd(f.title.trim() || null, text);
      S.form = { title: '', text: '', file: null }; S.busy = ''; await Promise.all([loadJds(), openJd(r.jd_id)]);
    } catch (e) { S.busy = ''; say('err', problem(e)); draw(); }
  },
  jd: v => { if (S.jd && S.jd.jd_id === v) { S.creating = false; return go(1); } if (leave('jd', v)) openJd(v); },
  analyze: async () => {
    if (S.busy || !leave('analyze')) return;
    const j = S.jd; S.busy = 'analyze'; S.msg = null; draw();
    try { const r = await api.analyze(j.jd_id); j.draft = r.data.requirements; j.meta = r.meta; if (S.jd === j && S.step === 1 && !S.creating) S.step = 2; } catch (e) { if (S.jd === j) say('err', `${problem(e)} Please try the analysis again.`); }
    S.busy = ''; remember(); refresh(1, 2);
  },
  addreq: () => {
    const j = S.jd, id = `r${Math.max(0, ...j.draft.map(r => +r.req_id.slice(1) || 0)) + 1}`; j.dirty = true;
    j.draft.push({ req_id: id, type: 'skill', text: '', source_quote: '', skill_id: null, alt_skill_ids: [], min_years: null, priority: 'nice', weight: 1, excluded_reason: null }); draw(); document.getElementById(`${id}-text`).focus();
  },
  rmreq: v => { S.jd.dirty = true; S.jd.draft = S.jd.draft.filter(r => r.req_id !== v); draw(); },
  draft: () => save(false), lock: () => save(true),
  run: async () => {
    const c = S.cfg, j = S.jd, f = filters(c), picked = S.chosen.length; if (S.busy || S.job) return;
    const meta = { jd_id: j.jd_id, jd_version: j.locked.version, method: c.method, k: picked || c.k, title: j.title, filters: picked ? '' : describe(f), selected: picked || null };
    S.busy = 'run'; S.msg = null; draw();
    try {
      const r = await api.screen({ jd_id: meta.jd_id, jd_version: meta.jd_version, method: meta.method, N: picked || c.N, k: meta.k, filters: picked ? null : f, ...(picked ? { cv_ids: S.chosen } : {}) });
      S.job = { id: r.job_id, p: 0, t0: Date.now(), meta };
    } catch (e) { say('err', problem(e) + (e.code === 'no_indexed_cvs' && meta.filters ? ' It may also be that no CV matches the filters; try loosening them.' : '')); }
    S.busy = ''; remember(); draw(); if (S.job) followRun();
  },
  saved: () => history(),
  openrun: v => { const r = S.saved[+v]; $('#dlg').close(); openRun(metaOf(r)); },
  sort: v => { S.sort = v; draw(); },
  pick: (v, b) => { if (S.view === 'list') S.back = S.method; if (S.method !== b.dataset.m) S.cmp = []; S.method = b.dataset.m; const { tab } = S; if (tab === 'req' || S.view === 'list') S.tab = 'req'; if (S.view === 'list') S.req = null; openCandidate(v); },
  method: v => { S.method = v; S.back = null; S.cmp = []; S.msg = null; draw(); },
  open: v => { S.tab = 'req'; S.req = null; openCandidate(v); },
  list: () => { S.view = 'list'; if (S.back) S.method = S.back; S.back = null; draw(); const e = document.getElementById(`o-${S.cv}`); if (e) e.focus(); },
  nav: v => openCandidate(rows()[+v].cv_id),
  req: v => { S.req = v; S.tab = 'req'; draw(); for (const e of [$('.cv mark.cur'), document.getElementById(`q-${v}`)]) if (e) e.scrollIntoView({ block: 'nearest' }); },
  tab: v => { S.tab = v; draw(); },
  sum: async () => {
    const k = key(S.cv); S.summary[k] = { wait: true }; draw();
    try { const r = await api.summary(runId(), S.cv); S.summary[k] = r.summary ? { text: r.summary } : { fail: 'A summary could not be created for this candidate.' }; } catch (e) { S.summary[k] = { fail: problem(e) }; }
    refresh(4);
  },
  contact: async () => {
    const k = key(S.cv), turn = contactTurn; let c;
    try { const { contact } = await api.contact(S.cv); c = { key: k, rows: Object.entries(contact).flatMap(([t, vs]) => vs.map(v => [CONTACT[t] || t, v])) }; } catch (e) { c = { key: k, fail: problem(e) }; }
    // Người dùng đã thao tác khác trong lúc chờ thì không hiện nữa.
    if (turn === contactTurn) { S.contact = c; draw(); }
  },
  fb: async v => {
    const k = key(S.cv), agree = v === '1';
    try { await api.feedback(runId(), { cv_id: S.cv, agree, note: (S.notes[k] || '').trim() || null }); S.feedback[k] = agree; toast('Feedback saved.'); } catch (e) { toast(problem(e)); }
    refresh(4);
  },
  compare: async () => {
    S.view = 'compare'; S.table = null; S.msg = null; draw(); const pick = [...S.cmp];
    let t; try { t = await api.compare(runId(), pick); } catch (e) { t = { fail: problem(e) }; }
    if (S.view === 'compare' && pick.join() === S.cmp.join()) { S.table = t; refresh(4); }
  },
  csv: async () => {
    try { download(await api.csv(runId()), `${runId()}.csv`); } catch (e) { toast(problem(e)); }
  },
};
const metaOf = r => ({ run_id: r.run_id, jd_id: r.jd_id, jd_version: r.jd_version, method: r.method, k: r.k, title: r.jd_title || r.jd_id, at: r.started_at, filters: describe(r.filters || {}), selected: r.selected_cvs });
let contactTurn = 0;
const hideContact = () => { contactTurn++; if (S.contact) { S.contact = null; return true; } return false; };

document.addEventListener('click', e => {
  if (e.target.closest('label,input,select,textarea')) return;
  const b = e.target.closest('[data-act]'); if (!b || b.disabled) return;
  $('#toast').textContent = '';
  if (hideContact() && b.dataset.act !== 'contact') draw();
  Promise.resolve(ACT[b.dataset.act](b.dataset.v, b)).catch(x => { S.busy = ''; say('err', problem(x)); draw(); });
});
document.addEventListener('input', e => {
  const t = e.target;
  if (t.id === 'nt') S.form.title = t.value;
  else if (t.id === 'nx') S.form.text = t.value;
  else if (t.id === 'fnote') S.notes[key(S.cv)] = t.value;
  else if (t.id === 'jdf' && !e.isComposing) { S.jdFind = t.value; draw(); }
  else if (t.dataset.k === 'text') { S.jd.draft.find(r => r.req_id === t.dataset.r).text = t.value; S.jd.dirty = true; }
});
document.addEventListener('compositionend', e => { if (e.target.id === 'jdf') { S.jdFind = e.target.value; draw(); } });
document.addEventListener('change', e => {
  const t = e.target, c = S.cfg, clamp = (v, lo, hi, or) => Math.min(hi, Math.max(lo, Math.round(+v) || or));
  if (t.id === 'files') return upload(t.files);
  if (t.id === 'nf') { S.form.file = t.files[0] || null; return draw(); }
  if (t.id === 'cvf') { S.cvFilter = t.value; S.cvShown = PAGE; return draw(); }
  if (t.id === 'ck') { $('#showc').disabled = !t.checked; return; }
  if (t.id === 'diff') { S.diff = t.checked; return draw(); }
  if (t.id === 'hm' || t.id === 'hj') return history($('#hm').value, !!($('#hj') && $('#hj').checked));
  if (t.dataset.cmp) { S.cmp = t.checked ? [...S.cmp, t.dataset.cmp].slice(0, 3) : S.cmp.filter(x => x !== t.dataset.cmp); return draw(); }
  if (t.dataset.r) {
    const r = S.jd.draft.find(x => x.req_id === t.dataset.r), k = t.dataset.k, v = t.value; S.jd.dirty = true;
    r[k] = k === 'weight' ? +v : k === 'min_years' ? (v === '' ? null : Math.max(0, +v)) : k === 'skill_id' ? v || null : v;
    // Kỹ năng thay thế chỉ có nghĩa với kỹ năng gốc.
    if (k === 'skill_id') r.alt_skill_ids = [];
  } else if (t.name === 'method') c.method = t.value;
  else if (t.dataset.skill) c.skills = t.checked ? [...c.skills, t.dataset.skill] : c.skills.filter(s => s !== t.dataset.skill);
  else if (t.id === 'addskill') { if (t.value) c.skills = [...c.skills, t.value]; }
  else if (t.id === 'cfg-N') { c.N = clamp(t.value, 10, 50, 20); c.k = Math.min(c.k, c.N); }
  else if (t.id === 'cfg-k') c.k = clamp(t.value, 5, c.N, 10);
  else if (t.id === 'cfg-years') c.years = t.value === '' ? '' : Math.min(60, Math.max(0, +t.value));
  else if (t.id === 'cfg-lang') c.lang = t.value;
  else return;
  // Chờ cú bấm hay phím Tab đang diễn ra xong rồi mới vẽ lại.
  setTimeout(draw);
});
document.addEventListener('keydown', e => {
  if (!/^Arrow(Up|Down)$/.test(e.key) || !e.target.id.startsWith('q-')) return;
  e.preventDefault();
  const all = [...document.querySelectorAll('.rq>button')], n = all[all.indexOf(e.target) + (e.key === 'ArrowDown' ? 1 : -1)];
  if (n) { const { id } = n; ACT.req(n.dataset.v); document.getElementById(id).focus(); }
});
for (const n of ['dragover', 'dragleave', 'drop']) document.addEventListener(n, e => { e.preventDefault(); const d = e.target.closest && e.target.closest('#drop'); if (d) d.classList.toggle('over', n === 'dragover'); if (d && n === 'drop') upload(e.dataTransfer.files); });
addEventListener('beforeunload', e => { if (S.jd && S.jd.dirty) e.preventDefault(); });

// ---------- khởi động ----------
let kept = {}; try { kept = JSON.parse(sessionStorage.getItem(KEEP)) || {}; } catch { /* dữ liệu cũ hỏng */ }
const from = new URLSearchParams(location.search), asked = from.get('cv_ids'), wantRun = from.get('run'), wantJd = from.get('jd');
S.chosen = (asked ? [...new Set(asked.split(',').filter(Boolean))].slice(0, MAX_CHOSEN) : kept.chosen) || [];
S.step = asked || wantJd !== null ? 1 : from.has('cvs') ? 0 : wantRun ? 4 : from.has('job') ? (kept.job ? 3 : 4) : kept.step || 0;
if (from.has('cvs')) S.cvFilter = CV_STATUS[from.get('cvs')] ? from.get('cvs') : '';
if (wantJd === 'new') S.creating = true;
if (wantRun) S.busy = 'open';
draw();
api.skills().then(list => { S.skills = Object.fromEntries(list.map(s => [s.skill_id, s.name])); refresh(2, 3, 4); }, () => {});
api.health().then(h => { S.llm = h.llm !== 'unavailable'; if (!S.llm && (S.cfg.method === LLM || S.cfg.method === 'all')) S.cfg.method = 'tfidf'; refresh(3); }, () => {});
api.config().then(c => { S.ocr = !!c.ocr_engine && c.ocr_engine !== 'none'; S.limits = { mb: c.max_file_mb || S.limits.mb, files: c.max_files_per_upload || S.limits.files }; refresh(0); }, () => {});
loadCvs(); loadJds();
if (wantJd && wantJd !== 'new') openJd(wantJd); else if (kept.jd && wantJd !== 'new') openJd(kept.jd);
if (kept.ingest) { S.ingest = { ...kept.ingest, p: 0 }; followIngest(); }
if (kept.job) { S.job = { ...kept.job, p: 0 }; followRun(); }
if (wantRun) {
  api.runs({}).then(p => { const r = p.items.find(x => x.run_id === wantRun); if (r) return openRun(metaOf(r)); throw new ApiError('screening_not_found'); }).catch(e => { S.busy = ''; say('err', problem(e)); draw(); });
} else if (kept.run) openRun(kept.run, S.step === 4);
if (wantRun === '') history();
// Bỏ tham số để tải lại trang không làm lại việc người dùng đã rời đi.
if (from.size) { window.history.replaceState(null, '', location.pathname); remember(); }
