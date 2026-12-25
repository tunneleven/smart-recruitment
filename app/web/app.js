// UC01–UC07, UC15 — Trang Sàng lọc: năm bước từ kho CV tới kết quả.
import { api, ApiError, message, POLL_MS } from './api.js';
import { $, dialog, download, load, problem, toast } from './shell.js';
import { clip, CONTACT, CV_FLAGS, CV_STATUS, date, esc, EXCLUDED, FLAGS, fmt, highlight, isScored, LANG, listed, met, METHODS, num, OCR, PRI, quotes, RELATIONS, STATUS, STEPS, TYPES } from './text.js';

const LLM = 'hybrid_ce_llm', PAGE = 100, MAX_CHOSEN = 50, KEEP = 'sang-loc';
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
const rows = () => S.lists[S.method] || [];
const runId = () => S.run && (S.run.runs ? S.run.runs[S.method] : S.run.run_id);
const key = cv => `${runId()}|${cv}`;
/** Chức danh trong CV; không có thì dùng mã CV để vẫn phân biệt được từng người. */
const role = id => { const p = S.people[id] || {}; return clip(p.headline || ((p.experiences || [])[0] || {}).title, 60); };
const who = id => role(id) || id;
const sub = id => role(id) ? `${id}, ${years(id)}` : years(id);
const years = id => { const p = S.people[id]; return p && typeof p.total_years === 'number' ? `khoảng ${num(Math.round(p.total_years * 10) / 10)} năm` : 'chưa rõ số năm'; };
/** Tên ngắn của một yêu cầu: kỹ năng nếu có gắn, không thì câu yêu cầu. */
function label(r) {
  const q = (S.run.reqs || []).find(x => x.req_id === r.req_id);
  return q && q.skill_id ? [q.skill_id, ...(q.alt_skill_ids || [])].map(skill).join(' hoặc ') : clip(r.requirement, 60);
}
const flagTag = f => { const [t, help] = FLAGS[f] || [f, '']; return `<span class="flag" title="${esc(help)}">${esc(t)}</span>`; };
function reason(r) {
  if (r.flags.includes('llm_failed')) return 'AI không chấm được CV này; điểm lấy từ bước đọc lại.';
  if (!isScored(r)) {
    const have = names(r.matched_skills), lack = names(r.missing_skills);
    return `Có: ${esc(listed(have) || 'chưa thấy kỹ năng nào của JD')}.${lack.length ? ` Chưa thấy: ${esc(listed(lack))}.` : ''}`;
  }
  const lacking = p => r.requirements.filter(x => x.priority === p && x.score === 0).map(label);
  const must = lacking('must'), nice = lacking('nice'), total = r.requirements.filter(x => x.priority === 'must').length;
  return (must.length ? `<span class="flag">${must.length > 1 && must.length === total ? `Thiếu cả ${total} yêu cầu bắt buộc.` : `Thiếu bắt buộc: ${esc(listed(must))}.`}</span>` : 'Không thiếu yêu cầu bắt buộc nào.') + (nice.length ? ` Thiếu ưu tiên: ${esc(listed(nice))}.` : '');
}

// ---------- vẽ ----------
function steps() {
  const j = S.jd, count = S.run ? rows().length || Math.max(0, ...Object.values(S.lists).map(l => l.length)) : 0;
  const done = [indexed() > 0, !!(j && j.draft), !!(j && j.locked), !!S.run, !!S.run];
  const text = [S.ingest ? `Đang lập chỉ mục ${Math.round(S.ingest.p * 100)}%` : S.cvs ? `${indexed()} CV sẵn sàng` : S.cvError ? 'Không tải được' : 'Đang tải', j ? j.title : 'Chưa chọn', j && j.locked ? `Đã chốt lần ${j.locked.version}` : 'Chưa chốt', S.job ? `Đang chạy ${Math.round(S.job.p * 100)}%` : S.run ? 'Đã chạy' : 'Chưa chạy', S.run ? `${count} ứng viên` : 'Chưa có'];
  const had = document.activeElement && document.activeElement.id;
  $('#steps').innerHTML = STEPS.map((t, i) => `<button id="st${i}" data-act="step" data-v="${i}" class="${done[i] ? 'done' : ''}"${i === S.step ? ' aria-current="step"' : ''}><i aria-label="${done[i] ? 'Xong' : `Bước ${i + 1}`}">${done[i] ? '✓' : i + 1}</i><b>${t}</b><span>${esc(text[i])}</span></button>`).join('');
  if (/^st\d$/.test(had)) $(`#${had}`).focus({ preventScroll: true });
}
function draw() {
  steps();
  $('#chosen').innerHTML = S.chosen.length ? `<p><b>Chỉ sàng lọc ${S.chosen.length} CV đã chọn từ Hỏi đáp.</b> <span class="mute small">${esc(listed(S.chosen, 5))}</span></p><button class="link" data-act="unchoose">Bỏ chọn, xếp hạng cả kho CV</button>` : '';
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

const tag = s => `<span class="tag t-${esc(s)}">${esc(CV_STATUS[s] || s || 'Đã xóa')}</span>`;
function vCV() {
  const list = S.cvs || [], shown = list.filter(c => !S.cvFilter || c.status === S.cvFilter), count = s => list.filter(c => c.status === s).length;
  const note = c => [c.status === 'needs_ocr' ? OCR : c.error ? message(c.error) : '', c.duplicate_of ? `Trùng với ${c.duplicate_of}` : '', ...(c.flags || []).map(f => CV_FLAGS[f] || f)].filter(Boolean).join(' ');
  const drop = `<div class="drop" id="drop"><input type="file" id="files" class="vh" multiple accept=".pdf,.docx"${S.uploading || S.ingest ? ' disabled' : ''}><label for="files" class="btn pick">Chọn CV</label><span>${S.uploading ? 'Đang tải lên…' : 'hoặc kéo tệp vào đây'}</span><span class="mute small">PDF có lớp chữ hoặc DOCX, tối đa ${S.limits.mb} MB mỗi tệp, ${S.limits.files} tệp mỗi lần.</span></div>`;
  const upload = S.upload ? `<div><h2>Lượt tải lên gần nhất</h2><p class="mute small">Đánh số theo thứ tự bạn đã chọn; tên tệp gốc không được lưu.</p><div class="tw" style="margin-top:8px"><table><thead><tr><th>Tệp</th><th>Mã CV</th><th>Trạng thái</th><th>Ghi chú</th></tr></thead><tbody>${S.upload.map(u => { const c = list.find(x => x.cv_id === u.cv_id); return `<tr><td>${esc(u.filename)}</td><td>${esc(u.cv_id || '—')}</td><td>${tag(c ? c.status : u.status)}</td><td class="notes">${esc(u.error ? message(u.error) : c ? note(c) : '')}</td></tr>`; }).join('')}</tbody></table></div></div>` : '';
  const stalled = S.ingest && S.ingest.stalled ? `<p class="note">${esc(S.ingest.stalled)} <button class="link" data-act="resume" data-v="ingest">Tiếp tục theo dõi</button></p>` : '';
  const body = S.cvError ? `<p class="note err" role="alert">${esc(S.cvError)} <button class="link" data-act="reloadcvs">Thử lại</button></p>` : !S.cvs ? load('Đang tải kho CV…')
    : `<div class="row between"><h2>Kho CV: ${list.length} CV, ${indexed()} đã lập chỉ mục</h2><label class="row" for="cvf">Trạng thái <select id="cvf" style="width:220px">${opts({ '': 'Tất cả', ...Object.fromEntries(Object.entries(CV_STATUS).filter(([k]) => count(k)).map(([k, t]) => [k, `${t} (${count(k)})`])) }, S.cvFilter)}</select></label></div>
<div class="tw lib"><table><thead><tr><th>Mã CV</th><th>Trạng thái</th><th>Ngôn ngữ</th><th>Ghi chú</th><th>Ngày tải</th><th></th></tr></thead><tbody>${shown.slice(0, S.cvShown).map(c => `<tr><td>${esc(c.cv_id)}</td><td>${tag(c.status)}</td><td>${esc(LANG[c.lang] || c.lang || '—')}</td><td class="notes">${esc(note(c))}</td><td class="num">${date(c.created_at)}</td><td class="r"><button class="link del" data-act="del" data-v="${esc(c.cv_id)}" aria-label="Xóa ${esc(c.cv_id)}">Xóa</button></td></tr>`).join('') || `<tr><td colspan="6">${list.length ? 'Không có CV nào ở trạng thái này.' : 'Kho CV đang trống. Chọn tệp ở trên để bắt đầu.'}</td></tr>`}</tbody></table>${shown.length > S.cvShown ? `<p class="more">Đang hiện ${S.cvShown} trên ${shown.length} CV. <button class="link" id="morecv" data-act="morecv">Hiện thêm</button></p>` : ''}</div>`;
  return [`<div class="stack">${drop}${stalled}${upload}${body}</div>`, `<p>${S.ingest ? 'Đang lập chỉ mục CV. Bạn có thể sang bước khác.' : ''}</p><button class="btn pri" data-act="step" data-v="1">Tiếp: Mô tả công việc</button>`];
}

function vJD() {
  const j = S.jd, find = S.jdFind.trim().toLowerCase(), all = S.jds || [], shown = all.filter(x => !find || `${x.title || ''} ${x.jd_id}`.toLowerCase().includes(find));
  const list = `<div><button class="btn" id="newjd" data-act="new" style="width:100%">Tạo JD mới</button>${all.length > 8 ? `<input id="jdf" type="search" aria-label="Tìm JD theo tên" placeholder="Tìm theo tên" value="${esc(S.jdFind)}" style="margin-top:8px">` : ''}${S.jdError ? `<p class="note err" style="margin-top:8px">${esc(S.jdError)} <button class="link" data-act="reloadjds">Thử lại</button></p>` : !S.jds ? load('Đang tải…') : `<ul class="list">${shown.map(x => `<li><button data-act="jd" data-v="${esc(x.jd_id)}" class="${j && x.jd_id === j.jd_id && !S.creating ? 'on' : ''}" aria-pressed="${!!j && x.jd_id === j.jd_id}"><b>${esc(x.title || 'Chưa đặt tên')}</b><small>${esc(x.jd_id)}</small></button></li>`).join('') || `<li class="mute">${all.length ? 'Không có JD nào khớp.' : 'Chưa có JD nào.'}</li>`}</ul>`}</div>`;
  if (S.creating) {
    const f = S.form, saving = S.busy === 'savejd';
    return [`<div class="jd">${list}<div class="stack"><label class="f">Tên vị trí<input id="nt" maxlength="200" value="${esc(f.title)}"></label><label class="f">Nội dung JD (ít nhất 100 ký tự)<textarea id="nx" rows="13"${f.file ? ' disabled' : ''} placeholder="Dán JD vào đây.">${esc(f.text)}</textarea></label><div class="row"><input type="file" id="nf" class="vh" accept=".pdf,.docx,.txt"><label for="nf" class="btn pick">Hoặc chọn tệp PDF, DOCX, TXT</label>${f.file ? `<span class="chip">${esc(f.file.name)}</span><button class="link" data-act="nofile">Bỏ tệp</button>` : ''}</div></div></div>`,
      `<p>${saving ? 'Đang lưu…' : ''}</p><button class="btn" data-act="cancelnew">Hủy</button><button class="btn pri" id="savejd" data-act="savejd"${saving ? ' disabled' : ''}>Lưu JD</button>`];
  }
  if (!j) return [`<div class="jd">${list}${S.busy === 'jd' ? load('Đang mở JD…') : '<p class="mute">Chọn một JD ở bên trái, hoặc tạo JD mới.</p>'}</div>`, '<button class="btn pri" disabled>Phân tích JD</button>'];
  return [`<div class="jd">${list}<div class="stack"><div><h2>${esc(j.title)}</h2>${j.meta ? `<p class="mute small">Phân tích lúc ${date(j.meta.created_at)}, mô hình ${esc(j.meta.model)}, prompt ${esc(j.meta.prompt_version)}.</p>` : ''}</div><div class="doc">${esc(j.text)}</div></div></div>`,
    S.busy === 'analyze' ? '<p role="status">Đang tách yêu cầu, có thể mất vài phút…</p><button class="btn pri" disabled>Phân tích JD</button>'
      : j.draft ? '<p>Phân tích lại sẽ thay bản nháp yêu cầu hiện tại.</p><button class="btn" data-act="analyze">Phân tích lại</button><button class="btn pri" data-act="step" data-v="2">Tiếp: Yêu cầu</button>' : '<button class="btn pri" id="analyze" data-act="analyze">Phân tích JD</button>'];
}

const bare = list => JSON.stringify(list.map(r => [r.text.trim(), r.type, r.priority, r.weight, r.min_years ?? null, r.skill_id || null, r.excluded_reason || null]).sort());
function vReq() {
  const j = S.jd;
  if (!j || !j.draft) return ['<p class="mute">Chưa có yêu cầu. Hãy chọn JD ở bước 2 rồi bấm “Phân tích JD”.</p>', '<button class="btn pri" data-act="step" data-v="1">Về bước 2</button>'];
  const out = j.draft.filter(r => r.excluded_reason), use = scoring(j.draft), same = j.locked && j.locked.reqs && bare(j.locked.reqs) === bare(j.draft), saving = S.busy === 'save';
  const known = Object.entries(S.skills).sort((a, b) => a[1].localeCompare(b[1], 'vi'));
  const cell = (r, k, html) => `<td>${html.replace(/^<(\w+)/, `<$1 id="${esc(r.req_id)}-${k}" data-r="${esc(r.req_id)}" data-k="${k}"`)}</td>`;
  return [`<div class="stack">
<div class="row between"><h2>${esc(j.title)}</h2><span class="mute">${use.length} yêu cầu dùng để chấm</span></div>
${out.length ? `<p class="note"><b>Không dùng để chấm điểm:</b> ${out.map(r => `“${esc(r.text)}” (liên quan đến ${EXCLUDED[r.excluded_reason] || 'thông tin nhạy cảm'})`).join('; ')}.</p>` : ''}
<div class="tw reqs"><table><thead><tr><th>Yêu cầu</th><th style="width:128px">Loại</th><th style="width:120px">Mức</th><th style="width:104px">Trọng số</th><th style="width:112px">Số năm từ</th><th style="width:160px">Kỹ năng</th><th style="width:56px"></th></tr></thead><tbody>${use.map(r => `<tr>${cell(r, 'text', `<textarea rows="1" aria-label="Nội dung yêu cầu" class="${S.msg && S.msg[0] === 'err' && r.text.trim().length < 3 ? 'bad' : ''}">${esc(r.text)}</textarea>`)}${cell(r, 'type', `<select aria-label="Loại">${opts(TYPES, r.type)}</select>`)}${cell(r, 'priority', `<select aria-label="Mức">${opts(PRI, r.priority)}</select>`)}${cell(r, 'weight', `<select aria-label="Trọng số">${opts({ 1: '1, thấp', 2: '2, vừa', 3: '3, cao' }, r.weight)}</select>`)}${cell(r, 'min_years', `<input type="number" min="0" step="0.5" aria-label="Số năm tối thiểu" value="${r.min_years ?? ''}">`)}${cell(r, 'skill_id', `<select aria-label="Kỹ năng"><option value="">(không gắn)</option>${(r.skill_id && !S.skills[r.skill_id] ? [[r.skill_id, r.skill_id], ...known] : known).map(([k, t]) => `<option value="${esc(k)}"${k === r.skill_id ? ' selected' : ''}>${esc(t)}</option>`).join('')}</select>`)}<td><button class="link del" data-act="rmreq" data-v="${esc(r.req_id)}" aria-label="Xóa yêu cầu">Xóa</button></td></tr>`).join('')}</tbody></table></div>
<div><button class="btn" id="addreq" data-act="addreq">Thêm yêu cầu</button></div></div>`,
  `<p>${saving ? 'Đang lưu…' : j.locked ? same ? `Đã chốt lần ${j.locked.version}, ${date(j.locked.locked_at)}.` : `Bản nháp khác bản đã chốt. Sàng lọc vẫn dùng bản chốt lần ${j.locked.version} cho tới khi bạn chốt lại.` : 'Sàng lọc chỉ dùng yêu cầu đã chốt.'}</p>${same ? '<button class="btn pri" data-act="step" data-v="3">Tiếp: Chạy sàng lọc</button>' : `<button class="btn" id="draft" data-act="draft"${saving ? ' disabled' : ''}>Lưu bản nháp</button><button class="btn pri" id="lock" data-act="lock"${saving ? ' disabled' : ''}>Chốt yêu cầu</button>`}`];
}

const filters = c => ({ min_total_years: c.years === '' ? null : c.years, lang: c.lang || null, skill_ids_any: c.skills });
const describe = f => [f.min_total_years != null && `từ ${num(f.min_total_years)} năm kinh nghiệm`, f.lang && `ngôn ngữ ${LANG[f.lang] || f.lang}`, (f.skill_ids_any || []).length && `kỹ năng ${names(f.skill_ids_any).join(', ')}`].filter(Boolean).join('; ');
function vRun() {
  const c = S.cfg, j = S.jd, picked = S.chosen.length;
  if (S.job) return [`<div class="stack" style="max-width:640px"><h2>Đang sàng lọc: ${esc(METHODS[S.job.meta.method][0])}</h2><progress max="1" value="${S.job.p}" aria-label="Tiến độ"></progress><p class="num"><span id="jobp">${Math.round(S.job.p * 100)}</span>%, đã chạy <span id="jobt">${elapsed()}</span></p><p>Bạn có thể sang bước khác hoặc tải lại trang. Lượt chạy vẫn tiếp tục và tiến độ hiện ở thanh bước phía trên.</p>${S.job.stalled ? `<p class="note">${esc(S.job.stalled)} <button class="link" data-act="resume" data-v="job">Tiếp tục theo dõi</button></p>` : ''}</div>`, '<button class="btn" data-act="dropjob">Ngừng theo dõi</button>'];
  const why = S.cvs && !indexed() ? 'Cần ít nhất một CV đã lập chỉ mục (bước 1).' : !j || !j.locked ? 'Cần chốt yêu cầu của JD (bước 3).' : '', f = describe(filters(c));
  const wanted = [...new Set([...(j && j.draft ? j.draft.flatMap(r => [r.skill_id, ...(r.alt_skill_ids || [])]) : []), ...c.skills])].filter(k => k && S.skills[k]);
  return [`${S.llm ? '' : '<p class="note" style="margin-bottom:16px">Mô hình ngôn ngữ đang không sẵn sàng nên M-D và “Chạy cả bốn cách” tạm tắt. Hãy khởi động Ollama rồi tải lại trang.</p>'}<div class="run"><fieldset class="meth"><legend>Phương pháp xếp hạng</legend>${Object.entries(METHODS).map(([k, m]) => `<label><input type="radio" name="method" id="m-${k}" value="${k}"${k === c.method ? ' checked' : ''}${!S.llm && (k === LLM || k === 'all') ? ' disabled' : ''}><span><b>${m[0]}</b> <span class="mute">${m[2]}</span><small>${m[1]}</small></span></label>`).join('')}</fieldset>
${picked ? `<p class="mute">Mọi CV đã chọn đều được chấm và hiển thị, nên không cần đặt số lượng hay bộ lọc.</p>` : `<div class="stack"><fieldset><legend>Số lượng</legend><div class="two"><label class="f">Số CV đưa vào chấm<input type="number" id="cfg-N" min="10" max="50" step="5" value="${c.N}"></label><label class="f">Số ứng viên hiển thị<input type="number" id="cfg-k" min="5" max="${c.N}" value="${c.k}"></label></div></fieldset>
<fieldset><legend>Bộ lọc (tùy chọn)</legend><div class="stack" style="gap:12px"><div class="two"><label class="f">Số năm tối thiểu<input type="number" id="cfg-years" min="0" max="60" step="0.5" value="${c.years}"></label><label class="f">Ngôn ngữ CV<select id="cfg-lang">${opts({ '': 'Mọi ngôn ngữ', ...LANG }, c.lang)}</select></label></div>
<div><b>Có ít nhất một kỹ năng</b><div class="checks">${wanted.map(k => `<label><input type="checkbox" id="sk-${esc(k)}" data-skill="${esc(k)}"${c.skills.includes(k) ? ' checked' : ''}> ${esc(skill(k))}</label>`).join('')}</div><select id="addskill" aria-label="Thêm kỹ năng khác" style="margin-top:8px"><option value="">Thêm kỹ năng khác…</option>${opts(Object.fromEntries(Object.entries(S.skills).filter(([k]) => !wanted.includes(k)).sort((a, b) => a[1].localeCompare(b[1], 'vi'))), null)}</select></div><p class="mute small">CV không rõ số năm vẫn được giữ lại và gắn cờ.</p></div></fieldset></div>`}</div>`,
  `<p>${why || (S.busy === 'run' ? 'Đang gửi…' : `Sẽ xếp hạng ${picked ? `${picked} CV đã chọn` : f ? 'các CV khớp bộ lọc' : `${indexed()} CV`} cho “${esc(clip(j.title, 60))}”, yêu cầu chốt lần ${j.locked.version}.`)}</p><button class="btn pri" id="run" data-act="run"${why || S.busy === 'run' ? ' disabled' : ''}>Chạy sàng lọc</button>`];
}

function vRes() {
  const run = S.run;
  if (S.busy === 'open') return [load('Đang mở kết quả…'), ''];
  if (!run) return [`<p class="mute">${S.job ? 'Đang chạy. Kết quả sẽ hiện ở đây khi xong.' : 'Chưa có kết quả. Hoàn tất bước 1 đến 3 rồi bấm “Chạy sàng lọc” ở bước 4, hoặc mở lại kết quả đã lưu.'}</p>`, '<button class="btn pri" data-act="step" data-v="3">Về bước 4</button>'];
  if (S.view === 'compare') return vCmp();
  if (S.view === 'detail') return vDet();
  const all = !!run.runs, order = all ? Object.keys(METHODS).filter(k => run.runs[k]).reverse() : [];
  const seg = all ? `<div class="seg" role="group" aria-label="Phương pháp đang xem">${[...order, 'ranks'].map(k => `<button class="btn ${S.method === k ? 'on' : ''}" id="v-${k}" data-act="method" data-v="${k}" aria-pressed="${S.method === k}">${k === 'ranks' ? 'So thứ hạng' : METHODS[k][0]}</button>`).join('')}</div>` : '';
  const head = `<div class="row between"><div><h2>${esc(run.title)}</h2><p class="mute small">${all ? '' : `${esc((METHODS[run.method] || [run.method])[0])}. `}Yêu cầu chốt lần ${run.jd_version}. Chạy lúc ${date(run.at)}.${run.filters ? ` Đã lọc: ${esc(run.filters)}.` : ''}${run.selected ? ` Chỉ xếp hạng ${run.selected} CV được chọn trước.` : ''}</p></div>${seg}</div>`;
  if (S.method === 'ranks') {
    const ms = [...order].reverse(), ids = [...new Set(order.flatMap(m => S.lists[m].map(r => r.cv_id)))];
    return [`<div class="stack">${head}<div class="tw"><table><thead><tr><th>Ứng viên</th>${ms.map(m => `<th>${METHODS[m][0]}</th>`).join('')}</tr></thead><tbody>${ids.map(id => `<tr><td><b>${esc(who(id))}</b><br><span class="mute small">${esc(sub(id))}</span></td>${ms.map(m => { const r = S.lists[m].find(x => x.cv_id === id); return `<td class="num">${r ? `<b>Hạng ${r.rank}</b> <span class="mute">${fmt(r.final_score)}</span>` : '—'}</td>`; }).join('')}</tr>`).join('')}</tbody></table></div><p class="mute small">So thứ hạng, không so điểm: điểm của bốn cách không cùng thang ý nghĩa. Dấu gạch là ứng viên không nằm trong ${run.k} hạng đầu của cách đó.</p></div>`, ''];
  }
  const rs = rows(), llm = rs.some(isScored), [a, b] = rs;
  if (!rs.length) return [`<div class="stack">${head}<p class="mute">Lượt chạy không có ứng viên nào. Hãy kiểm tra kho CV hoặc bộ lọc.</p></div>`, ''];
  let top = '';
  if (llm && b && isScored(a) && isScored(b)) {
    const better = a.requirements.filter(x => { const y = b.requirements.find(z => z.req_id === x.req_id); return y && x.score > y.score; }).map(label);
    top = `<p><b>${esc(a.cv_id)} đứng đầu:</b> đạt ${met(a, 'must')} yêu cầu bắt buộc${better.length ? `, hơn hạng 2 ở ${esc(listed(better, 5))}` : ''}.</p>`;
  }
  const line = r => {
    const id = esc(r.cv_id), fb = S.feedback[key(r.cv_id)], ok = isScored(r), picked = S.cmp.includes(r.cv_id);
    return `<tr data-act="open" data-v="${id}"><td class="rank num">${r.rank}</td><td><button class="link" id="o-${id}" data-act="open" data-v="${id}">${esc(who(r.cv_id))}</button><br><span class="mute small">${esc(sub(r.cv_id))}</span></td>${llm ? ['must', 'nice'].map(p => `<td class="num" data-l="${PRI[p]}">${ok && r.requirements.some(x => x.priority === p) ? `Đạt ${met(r, p)}` : '—'}</td>`).join('') : ''}<td>${reason(r)}${r.flags.filter(f => f !== 'llm_failed' && !(f === 'missing_must_have' && ok)).map(f => `<br>${flagTag(f)}`).join('')}${fb === undefined ? '' : `<br><span class="mute small">Bạn đã ghi: ${fb ? 'đồng ý' : 'không đồng ý'}</span>`}</td><td class="r num" data-l="Điểm">${fmt(r.final_score)}</td><td><label><input type="checkbox" id="c-${id}" data-cmp="${id}"${picked ? ' checked' : S.cmp.length > 2 ? ' disabled' : ''}> Chọn</label></td></tr>`;
  };
  const info = [typeof run.duration_s === 'number' && `Chạy trong ${num(run.duration_s.toFixed(1))} giây.`, run.prompt_version && `Prompt ${run.prompt_version}.`, Object.values(run.models || {}).filter(Boolean).length && `Mô hình: ${Object.values(run.models).filter(Boolean).join(', ')}.`].filter(Boolean).join(' ');
  return [`<div class="stack">${head}${top}<div class="tw res"><table><thead><tr><th>Hạng</th><th>Ứng viên</th>${llm ? '<th>Bắt buộc</th><th>Ưu tiên</th>' : ''}<th style="width:42%">Lý do</th><th class="r">Điểm (0–1)</th><th>So sánh</th></tr></thead><tbody>${rs.map(line).join('')}</tbody></table></div>
<p class="mute small">${llm ? '“Đạt” gồm Đạt và Gần đạt. Thiếu yêu cầu bắt buộc thì điểm bị giảm; ứng viên vẫn nằm trong danh sách.' : 'Cách này không chấm từng yêu cầu, chỉ so kỹ năng có và chưa thấy.'}${info ? `<br>${esc(info)}` : ''}</p></div>`,
  `<p>${S.cmp.length ? `Đã chọn ${S.cmp.length} ứng viên` : 'Chọn 2 hoặc 3 ứng viên để so sánh.'}</p><button class="btn" id="csv" data-act="csv">Xuất CSV</button><button class="btn pri" id="cmp" data-act="compare"${S.cmp.length < 2 ? ' disabled' : ''}>So sánh</button>`];
}

function vDet() {
  const rs = rows(), i = rs.findIndex(r => r.cv_id === S.cv);
  if (i < 0) { S.view = 'list'; return vRes(); }
  const k = key(S.cv), r = { ...rs[i], ...(S.detail[k] && !S.detail[k].fail ? S.detail[k] : {}) }, id = esc(r.cv_id), llm = isScored(r), text = S.texts[r.cv_id], fb = S.feedback[k];
  if (llm && !r.requirements.some(x => x.req_id === S.req)) S.req = (r.requirements.find(x => quotes(x).length) || r.requirements[0]).req_id;
  if (!llm && S.tab === 'req') S.tab = 'skill';
  const item = x => {
    const open = x.req_id === S.req, [t, n] = STATUS[x.status] || ['Chưa chấm', ''], qs = quotes(x), hidden = (x.flags || []).includes('unverified_evidence') || (x.evidence || []).length > qs.length;
    return `<li class="rq ${open ? 'sel' : ''}"><button id="q-${esc(x.req_id)}" data-act="req" data-v="${esc(x.req_id)}" aria-expanded="${open}"><span>${esc(x.requirement)}</span><span><span class="tag t${n}">${t}</span></span></button>${open ? `<div>${qs.map(q => `<p><q>${esc(q)}</q></p>`).join('') || '<p>Không có trích dẫn đã xác minh.</p>'}${hidden ? '<p class="mute small">Đã ẩn trích dẫn không tìm thấy trong CV.</p>' : ''}${x.reason ? `<p class="mute small">Nhận xét của AI: ${esc(x.reason)}</p>` : ''}<p class="mute small">Điểm ${x.score ?? '—'}/3, trọng số ${x.weight}</p></div>` : ''}</li>`;
  };
  const group = p => { const a = r.requirements.filter(x => x.priority === p); return a.length ? `<h3 class="gh">${PRI[p]}, đạt ${met(r, p)}</h3><ul>${a.map(item).join('')}</ul>` : ''; };
  const out = r.excluded_requirements || [], sum = S.summary[k] || (r.summary ? { text: r.summary } : null);
  const body = {
    req: () => `${group('must')}${group('nice')}${out.length ? `<p class="pad small"><b>Không dùng để chấm điểm:</b> ${out.map(x => `“${esc(x.requirement)}” (${EXCLUDED[x.excluded_reason] || 'thông tin nhạy cảm'})`).join('; ')}.</p>` : ''}`,
    skill: () => `<div class="pad stack skills">${llm ? '' : `<p class="note">${r.flags.includes('llm_failed') ? 'AI không chấm được CV này; điểm lấy từ bước đọc lại.' : 'Phương pháp này không chấm từng yêu cầu.'} Xem kỹ năng có và chưa thấy.</p>`}<div><h3>Kỹ năng có trong CV</h3><p>${esc(names(r.matched_skills).join(', ')) || 'Chưa thấy kỹ năng nào của JD.'}</p></div>${(r.related_matches || []).length ? `<div><h3>Kỹ năng liên quan</h3>${r.related_matches.map(m => `<p>${esc(skill(m.found))} cho ${esc(skill(m.required))}${m.relation ? ` (${esc(RELATIONS[m.relation] || m.relation)})` : ''}</p>`).join('')}</div>` : ''}<div><h3>Chưa thấy</h3><p>${esc(names(r.missing_skills).join(', ')) || 'Không thiếu kỹ năng nào.'}</p></div>${llm ? `<div><h3>Tóm tắt</h3>${!sum ? '<p style="margin-top:6px"><button class="btn" id="sum" data-act="sum">Tạo tóm tắt</button></p>' : sum.wait ? '<p role="status">Đang tóm tắt, có thể mất vài phút…</p>' : sum.fail ? `<p>${esc(sum.fail)} <button class="link" id="sum" data-act="sum">Thử lại</button></p>` : `<p>${esc(sum.text)}</p>`}</div>` : ''}</div>`,
    contact: () => `<div class="pad stack"><label><input type="checkbox" id="ck"> Tôi xác nhận cần xem thông tin cá nhân của ứng viên này; thao tác được ghi log.</label><div><button class="btn" id="showc" data-act="contact" disabled>Xem thông tin liên hệ</button></div>${S.contact && S.contact.key === k ? S.contact.fail ? `<p class="note err" role="alert">${esc(S.contact.fail)}</p>` : `<dl class="contact doc">${S.contact.rows.map(([t, v]) => `<dt class="mute">${esc(t)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : ''}<p class="mute small">Thông tin chỉ hiện một lần và tự ẩn khi bạn thao tác tiếp.</p></div>`,
    fb: () => `<div class="pad stack"><p>Bạn có đồng ý với hạng ${r.rank} của ứng viên này không?</p><div class="row"><button class="btn ${fb === true ? 'on' : ''}" id="fy" data-act="fb" data-v="1" aria-pressed="${fb === true}">Đồng ý</button><button class="btn ${fb === false ? 'on' : ''}" id="fn" data-act="fb" data-v="0" aria-pressed="${fb === false}">Không đồng ý</button></div><label class="f">Ghi chú (không ghi thông tin cá nhân)<textarea id="fnote" rows="3" maxlength="2000">${esc(S.notes[k])}</textarea></label><p class="mute small">Chọn Đồng ý hoặc Không đồng ý để lưu cả ghi chú.</p></div>`,
  }[S.tab]();
  const tabs = { ...(llm ? { req: 'Yêu cầu' } : {}), skill: llm ? 'Kỹ năng, tóm tắt' : 'Kỹ năng', contact: 'Liên hệ', fb: 'Phản hồi' }, cur = llm && r.requirements.find(x => x.req_id === S.req);
  const others = r.flags.filter(f => f !== 'missing_must_have' && f !== 'llm_failed'), fail = S.detail[k] && S.detail[k].fail;
  const cv = !text ? load('Đang tải CV…') : text.fail ? `<p class="note err" style="margin:0 24px">${esc(text.fail)}</p>` : !text.text ? '<p class="pad">CV này không có văn bản ẩn danh để hiển thị.</p>' : `<div class="cv">${highlight(text.text, r.highlights, r.requirements, S.req)}</div>`;
  return [`<div class="dh"><div><button class="link" id="back" data-act="list">← Danh sách kết quả</button><h2>Hạng ${r.rank}: ${esc(who(r.cv_id))}, ${years(r.cv_id)}</h2><p class="small"><span class="mute">${id}. Điểm ${fmt(r.final_score)} trên thang 0–1.</span> ${reason(r)} ${others.map(flagTag).join(', ')}</p></div><div class="row"><button class="btn" id="prev" data-act="nav" data-v="${i - 1}"${i ? '' : ' disabled'}>Ứng viên trước</button><button class="btn" id="next" data-act="nav" data-v="${i + 1}"${i < rs.length - 1 ? '' : ' disabled'}>Ứng viên sau</button></div></div>
<div class="panes"><section class="pane" aria-label="Đánh giá"><div class="tabs" role="tablist">${Object.entries(tabs).map(([n, t]) => `<button role="tab" id="t-${n}" data-act="tab" data-v="${n}" aria-selected="${S.tab === n}">${t}</button>`).join('')}</div>${fail ? `<p class="note err" style="margin:12px 24px">${esc(fail)}</p>` : ''}${body}</section>
<section class="pane" aria-label="CV đã ẩn danh"><div class="row between" style="padding:12px 24px"><h3>CV đã ẩn danh</h3>${cur ? `<span class="small mute">${quotes(cur).length ? `Đang tô: ${esc(label(cur))}` : 'Yêu cầu đang chọn không có trích dẫn'}</span>` : ''}</div>${cv}</section></div>`, ''];
}

function vCmp() {
  const t = S.table, head = n => `<div class="row between"><div><button class="link" id="back" data-act="list">← Danh sách kết quả</button><h2>So sánh ${n} ứng viên</h2></div>`;
  if (!t) return [`<div class="stack">${head(S.cmp.length)}</div>${load('Đang tải bảng so sánh…')}</div>`, ''];
  if (t.fail) return [`<div class="stack">${head(S.cmp.length)}</div><p class="note err">${esc(t.fail)}</p></div>`, ''];
  const cs = [...t.candidates].sort((a, b) => a.rank - b.rank), line = (name, f) => `<tr><th scope="row">${name}</th>${cs.map(c => `<td>${f(c)}</td>`).join('')}</tr>`;
  const cellOf = (q, c) => q.cells.find(x => x.cv_id === c.cv_id) || {}, same = q => q.cells.every(x => x.score === q.cells[0].score);
  const list = (t.rows || []).filter(q => !(S.diff && same(q))).map(q => line(`${esc(q.requirement)}<br><span class="mute small">${PRI[q.priority]}, trọng số ${q.weight}</span>`, c => { const x = cellOf(q, c), [s, n] = STATUS[x.status] || []; return s ? `<span class="tag t${n}">${s}</span>${x.quote ? `<br><q>${esc(x.quote)}</q>` : ''}` : 'Chưa chấm'; })).join('');
  return [`<div class="stack">${head(cs.length)}${(t.rows || []).length ? `<label><input type="checkbox" id="diff"${S.diff ? ' checked' : ''}> Chỉ hiện yêu cầu có kết quả khác nhau</label>` : ''}</div>${t.note ? `<p class="note">${esc(t.note)}</p>` : ''}
<div class="tw cmp"><table><thead><tr><th>Tiêu chí</th>${cs.map(c => `<th><button class="link" id="o-${esc(c.cv_id)}" data-act="open" data-v="${esc(c.cv_id)}">${esc(who(c.cv_id))}</button>${role(c.cv_id) ? `<br>${esc(c.cv_id)}` : ''}</th>`).join('')}</tr></thead><tbody>${line('Hạng và điểm', c => `<b>Hạng ${c.rank}</b>, ${fmt(c.final_score)}`)}${line('Kinh nghiệm', c => years(c.cv_id))}${list}${line('Kỹ năng chưa thấy', c => esc(names(c.missing_skills).join(', ')) || 'Không có')}${line('Cờ', c => c.flags.map(f => esc((FLAGS[f] || [f])[0])).join(', ') || 'Không có')}${cs.some(c => c.summary) ? line('Tóm tắt', c => esc(c.summary || '—')) : ''}</tbody></table></div></div>`, ''];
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
    S.jd = { jd_id: id, title: d.title || 'Chưa đặt tên', text: d.text, draft, dirty: false, locked: last ? { version: last, locked_at: d.versions.find(v => v.version === last).locked_at, reqs } : null };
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
    const body = await api.run(meta.run_id, meta.k), parts = body.runs ? await Promise.all(Object.entries(body.runs).map(async ([m, id]) => [m, (await api.run(id, meta.k)).results])) : [[meta.method, body.results]];
    const lists = Object.fromEntries(parts), reqs = await reqsOf(meta.jd_id, meta.jd_version).catch(() => null);
    await loadPeople([...new Set(Object.values(lists).flat().map(r => r.cv_id))]);
    Object.assign(S, { run: { ...meta, runs: body.runs || null, reqs, duration_s: body.duration_s, prompt_version: body.prompt_version, models: body.models, at: body.started_at || meta.at }, lists, method: body.runs ? (lists[LLM] ? LLM : Object.keys(lists)[0]) : meta.method, view: 'list', cv: null, req: null, tab: 'req', cmp: [], table: null });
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
const elapsed = () => { const s = Math.round((Date.now() - S.job.t0) / 1000); return s < 60 ? `${s} giây` : `${Math.floor(s / 60)} phút ${s % 60} giây`; };
async function follow(slot, onDone) {
  const job = S[slot]; job.stalled = '';
  for (let lost = 0; S[slot] === job;) {
    let state;
    try { state = await api.job(job.id); lost = 0; } catch (e) {
      if (S[slot] !== job) return;
      if (e.code === 'job_not_found') { S[slot] = null; remember(); say('err', problem(e)); return refresh(); }
      if (++lost > 3) { job.stalled = `${problem(e)} Đã ngừng theo dõi.`; return refresh(0, 3); }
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
const followIngest = () => follow('ingest', async state => { if (state.status === 'failed') say('err', `Lập chỉ mục CV thất bại. ${message(state.error || 'job_failed')}`); await loadCvs(); });
const followRun = () => follow('job', async (state, job) => {
  if (state.status === 'failed' || !state.result_ref) { say('err', `Sàng lọc thất bại. ${message(state.error || 'job_failed')}`); return refresh(3); }
  const show = S.step === 3 || (S.step === 4 && !S.run);
  await openRun({ ...job.meta, run_id: state.result_ref, at: new Date().toISOString() }, show);
  if (!show) toast('Đã sàng lọc xong. Mở bước 5 để xem kết quả.');
});

/** Giữ chỗ đang làm khi tải lại trang; chỉ lưu mã, không lưu nội dung CV. */
function remember() {
  const { jd, run, job, ingest, step, chosen } = S, meta = run && Object.fromEntries(['run_id', 'jd_id', 'jd_version', 'method', 'k', 'title', 'at', 'filters', 'selected'].map(k => [k, run[k]]));
  try { sessionStorage.setItem(KEEP, JSON.stringify({ step, chosen, jd: jd && jd.jd_id, run: meta, job: job && { id: job.id, t0: job.t0, meta: job.meta }, ingest: ingest && { id: ingest.id } })); } catch { /* trình duyệt chặn lưu */ }
}

// ---------- hành động ----------
async function upload(files) {
  files = [...files]; if (!files.length || S.uploading || S.ingest) return;
  if (files.length > S.limits.files) { say('err', `Mỗi lần chỉ tải tối đa ${S.limits.files} tệp.`); return draw(); }
  S.uploading = true; S.msg = null; draw();
  try { const r = await api.upload(files); S.upload = r.files; S.ingest = { id: r.job_id, p: 0 }; } catch (e) { say('err', problem(e)); }
  S.uploading = false; remember(); await loadCvs();
  if (S.ingest) followIngest();
}
function check() {
  const use = scoring(S.jd.draft), bad = use.find(r => r.text.trim().length < 3);
  S.msg = !use.length ? ['err', 'Cần ít nhất một yêu cầu dùng để chấm điểm.'] : bad ? ['err', 'Có yêu cầu chưa nhập nội dung (cần ít nhất 3 ký tự).'] : null;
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
    toast((lock ? `Đã chốt yêu cầu lần ${j.locked.version}.` : 'Đã lưu bản nháp.') + (moved > 0 ? ` ${moved} yêu cầu nhạy cảm được chuyển ra khỏi phần chấm điểm.` : ''));
  } catch (e) { say('err', `${problem(e)} Thay đổi của bạn chưa được ${lock ? 'chốt' : 'lưu'}.`); }
  S.busy = ''; draw();
}
/** Hỏi trước khi bỏ các thay đổi chưa lưu ở bước 3. */
function leave(act, v) {
  if (!S.jd || !S.jd.dirty) return true;
  dialog(`<h2>Bỏ thay đổi chưa lưu?</h2><p>Các chỉnh sửa yêu cầu của “${esc(S.jd.title)}” chưa được lưu.</p><div class="row"><button class="btn" data-act="close">Ở lại</button><button class="btn" data-act="discard" data-v="${esc(JSON.stringify([act, v ?? null]))}" style="color:var(--bad)">Bỏ thay đổi</button></div>`);
  return false;
}
async function history(method = '', only = false) {
  const jd = only && S.jd ? S.jd.jd_id : null, shell = body => dialog(`<h2>Kết quả đã lưu</h2><div class="two" style="margin:12px 0"><label class="f">Phương pháp<select id="hm">${opts({ '': 'Mọi phương pháp', ...Object.fromEntries(Object.entries(METHODS).map(([k, m]) => [k, m[0]])) }, method)}</select></label>${S.jd ? `<label style="align-self:end;padding-bottom:6px"><input type="checkbox" id="hj"${only ? ' checked' : ''}> Chỉ JD đang chọn</label>` : ''}</div>${body}<div class="row"><button class="btn" data-act="close">Đóng</button></div>`);
  shell(load('Đang tải…'));
  try {
    const page = await api.runs({ method, jd_id: jd }); S.saved = page.items;
    if (!$('#dlg').open) return;
    shell(page.items.length ? `<div class="tw" style="max-height:50vh;overflow:auto"><table><thead><tr><th>Vị trí</th><th>Phương pháp</th><th>Lúc chạy</th><th></th></tr></thead><tbody>${page.items.map((r, i) => `<tr><td>${esc(clip(r.jd_title || r.jd_id, 70))}<br><span class="mute small">Yêu cầu chốt lần ${r.jd_version}${r.method === 'all' ? '' : `, ${r.result_count} CV`}${r.selected_cvs ? `, ${r.selected_cvs} CV chọn trước` : ''}</span></td><td>${esc((METHODS[r.method] || [r.method])[0])}</td><td class="num">${date(r.started_at)}</td><td><button class="link" data-act="openrun" data-v="${i}">Mở</button></td></tr>`).join('')}</tbody></table></div>${page.total > page.items.length ? `<p class="mute small" style="margin-top:8px">Chỉ hiện ${page.items.length} lượt gần nhất trên ${page.total}. Hãy lọc để thu hẹp.</p>` : ''}` : '<p>Chưa có lượt sàng lọc nào được lưu với lựa chọn này.</p>');
  } catch (e) { shell(`<p class="note err" role="alert">${esc(problem(e))}</p>`); }
}
const ACT = {
  step: v => go(+v),
  reloadcvs: () => { S.cvError = ''; draw(); loadCvs(); }, reloadjds: () => { S.jdError = ''; draw(); loadJds(); },
  morecv: () => { S.cvShown += PAGE; draw(); },
  del: v => dialog(`<h2>Xóa ${esc(v)}?</h2><p>Toàn bộ dữ liệu của CV này sẽ bị xóa và không hoàn tác được.</p><div class="row"><button class="btn" data-act="close">Giữ lại</button><button class="btn" data-act="delyes" data-v="${esc(v)}" style="color:var(--bad)">Xóa CV</button></div>`),
  delyes: async (v, b) => {
    b.disabled = true; b.textContent = 'Đang xóa…';
    try {
      await api.removeCv(v); $('#dlg').close();
      S.cvs = S.cvs.filter(c => c.cv_id !== v); S.cmp = S.cmp.filter(x => x !== v); S.chosen = S.chosen.filter(x => x !== v); S.upload = null; S.table = null;
      // Bỏ mọi bản đệm còn dữ liệu của CV đã xóa.
      delete S.people[v]; delete S.texts[v]; sessionStorage.removeItem('hoi-dap');
      for (const store of [S.detail, S.summary, S.notes, S.feedback]) for (const k of Object.keys(store)) if (k.endsWith(`|${v}`)) delete store[k];
      for (const m of Object.keys(S.lists)) S.lists[m] = S.lists[m].filter(r => r.cv_id !== v);
      toast(`Đã xóa ${v}.`);
    } catch (e) { $('#dlg').close(); say('err', problem(e)); }
    remember(); draw();
  },
  close: () => $('#dlg').close(),
  discard: v => { const [act, arg] = JSON.parse(v); S.jd.dirty = false; $('#dlg').close(); ACT[act](arg); },
  resume: v => { if (v === 'job') followRun(); else followIngest(); draw(); },
  dropjob: () => { S.job = null; remember(); draw(); toast('Lượt chạy vẫn tiếp tục trên máy chủ. Xem lại ở “Mở lại kết quả đã lưu”.'); },
  unchoose: () => { S.chosen = []; remember(); draw(); },
  new: () => { S.creating = true; S.msg = null; draw(); $('#nt').focus(); },
  cancelnew: () => { S.creating = false; S.form = { title: '', text: '', file: null }; go(1); },
  nofile: () => { S.form.file = null; draw(); },
  savejd: async () => {
    const f = S.form, text = f.text.trim();
    if (!f.file && text.length < 100) { say('err', `JD cần ít nhất 100 ký tự, hiện có ${text.length}.`); draw(); return $('#nx').focus(); }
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
    try { const r = await api.analyze(j.jd_id); j.draft = r.data.requirements; j.meta = r.meta; if (S.jd === j && S.step === 1 && !S.creating) S.step = 2; } catch (e) { if (S.jd === j) say('err', `${problem(e)} Hãy thử phân tích lại.`); }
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
    } catch (e) { say('err', problem(e) + (e.code === 'no_indexed_cvs' && meta.filters ? ' Cũng có thể không CV nào khớp bộ lọc; hãy nới bộ lọc.' : '')); }
    S.busy = ''; remember(); draw(); if (S.job) followRun();
  },
  saved: () => history(),
  openrun: v => { const r = S.saved[+v]; $('#dlg').close(); openRun(metaOf(r)); },
  method: v => { S.method = v; S.cmp = []; S.msg = null; draw(); },
  open: v => { S.tab = 'req'; S.req = null; openCandidate(v); },
  list: () => { S.view = 'list'; draw(); const e = document.getElementById(`o-${S.cv}`); if (e) e.focus(); },
  nav: v => openCandidate(rows()[+v].cv_id),
  req: v => { S.req = v; S.tab = 'req'; draw(); for (const e of [$('.cv mark.cur'), document.getElementById(`q-${v}`)]) if (e) e.scrollIntoView({ block: 'nearest' }); },
  tab: v => { S.tab = v; draw(); },
  sum: async () => {
    const k = key(S.cv); S.summary[k] = { wait: true }; draw();
    try { const r = await api.summary(runId(), S.cv); S.summary[k] = r.summary ? { text: r.summary } : { fail: 'Chưa tạo được tóm tắt cho ứng viên này.' }; } catch (e) { S.summary[k] = { fail: problem(e) }; }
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
    try { await api.feedback(runId(), { cv_id: S.cv, agree, note: (S.notes[k] || '').trim() || null }); S.feedback[k] = agree; toast('Đã ghi phản hồi.'); } catch (e) { toast(problem(e)); }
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
api.config().then(c => { S.limits = { mb: c.max_file_mb || S.limits.mb, files: c.max_files_per_upload || S.limits.files }; refresh(0); }, () => {});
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
