// F9.1–F9.8 — Trang Đánh giá: đọc báo cáo đã lưu và chạy thí nghiệm (UC13, UC14); không tự tính chỉ số.
import { api, message, POLL_MS } from './api.js';
import { $, actions, failed, grid, load, problem, tabs } from './shell.js';
import { esc, METHODS } from './text.js';

const TABS = { res: 'Kết quả', cost: 'Chi phí', bias: 'Thiên lệch', err: 'Lỗi', run: 'Chạy thí nghiệm' }, KEEP = 'danh-gia', MAIN = 'nDCG@10';
const DATASETS = { resume_jd_fit_en: 'D1, tiếng Anh, công khai', resume_fit_data_en: 'D2, tiếng Anh, công khai', team_vi: 'D4, tiếng Việt, nhãn do LLM chấm' };
const KINDS = { label3_outside_top10: 'Rất phù hợp nhưng ngoài top 10', label0_in_top5: 'Không phù hợp nhưng trong top 5', rank_gap: 'Lệch hạng' };
const S = { tab: 'res', names: null, fail: null, name: '', data: null, configs: null, cfg: '', split: 'val', final: false, busy: false, job: null, msg: null, done: null };
const measured = v => v != null && !/^\s*(—|$)/.test(v);

const comma = t => t.replaceAll('.', ',');
/** Ô `giá trị [thấp, cao]` ghi sẵn trong báo cáo; giữ nguyên chữ số, chỉ đổi dấu thập phân. */
function parse(v) {
  const m = /^\s*(-?[\d.]+)\s*(?:\[\s*([^,\]]+?)\s*,\s*([^\]]+?)\s*\])?\s*$/.exec(v || ''); if (!m) return null;
  const ci = measured(m[2]) && measured(m[3]); return { text: comma(m[1]), value: +m[1], low: ci ? +m[2] : null, high: ci ? +m[3] : null, ci: ci ? comma(`${m[2]} đến ${m[3]}`) : '' };
}
const cell = v => { const p = parse(v); return p ? p.ci ? `<b class="num">${esc(p.text)}</b><br><span class="mute small num ci">${esc(p.ci)}</span>` : `<span class="num">${esc(p.text)}</span>` : esc(measured(v) ? v : '—'); };
/** Báo cáo ghi "M-A TF-IDF"; hiện tên dễ hiểu trước, mã sau. */
function method(v) { const m = Object.values(METHODS).find(x => x[2] === String(v).slice(0, 3)); return m && v !== 'M-D’' && !/^M-D['’]/.test(v) ? `<b>${m[0]}</b><br><span class="mute small">${esc(v)}</span>` : esc(v); }
const byKey = v => v === 'hybrid_ce_llm_api' ? 'AI chấm qua dịch vụ ngoài' : (METHODS[v] || [v])[0];

/** nDCG@10: chấm là giá trị, vạch là khoảng tin cậy; số ghi cạnh nên không cần rê chuột. */
function chart(rows) {
  const pts = rows.map(r => [r['Phương pháp'], parse(r[MAIN])]).filter(([, p]) => p); if (!pts.length) return '';
  const x = v => `${Math.min(100, Math.max(0, v * 100))}%`;
  return `<figure class="plot"><figcaption><b>${MAIN}</b> <span class="mute">1 là xếp hạng tốt nhất. Vạch là khoảng tin cậy 95%.</span></figcaption>${pts.map(([m, p]) => `<div class="pl"><span>${method(m)}</span><span class="track" title="${esc(`${m}: ${p.text}${p.ci ? `, khoảng tin cậy ${p.ci}` : ''}`)}">${p.ci ? `<i style="left:${x(p.low)};width:${(p.high - p.low) * 100}%"></i>` : ''}<b style="left:${x(p.value)}"></b></span><span class="num">${esc(p.text)}</span></div>`).join('')}<div class="pl ax" aria-hidden="true"><span></span><span class="track">${[0, .25, .5, .75, 1].map(v => `<em style="left:${v * 100}%">${comma(String(v))}</em>`).join('')}</span><span></span></div></figure>`;
}
const EXPLAIN = { 'P@5': 'tỷ lệ CV phù hợp trong 5 CV đứng đầu', 'P@10': 'tỷ lệ CV phù hợp trong 10 CV đứng đầu', 'nDCG@10': 'CV phù hợp hơn có đứng cao hơn trong 10 CV đầu không', MRR: 'CV phù hợp đầu tiên đứng cao đến đâu', 'Recall@N': 'bước tìm kiếm giữ lại được bao nhiêu CV phù hợp', Faithfulness: 'tỷ lệ trích dẫn khớp với CV' };
/** Nêu các khác biệt rõ trước; toàn bộ phép so sánh nằm trong phần mở thêm. */
function compared(rows) {
  if (!rows || !rows.length) return '';
  const clear = rows.filter(r => /^p </.test(r['Kết luận']));
  const line = r => { const [a, b] = r['So sánh'].split(/\s*(?:->|→|–)\s*/), d = parse(r['Chênh lệch (B − A)']); return b && d ? `<li><b>${esc(b)}</b> ${d.value > 0 ? 'cao hơn' : 'thấp hơn'} <b>${esc(a)}</b> ở ${esc(r['Chỉ số'])}: ${esc(d.text.replace('-', ''))}</li>` : `<li>${esc(r['So sánh'])}, ${esc(r['Chỉ số'])}</li>`; };
  return `<section class="stack" style="gap:10px"><h2>Khác biệt có đáng tin không</h2><p>${clear.length ? `${clear.length} trên ${rows.length} phép so sánh cho thấy khác biệt rõ:` : `Không phép nào trong ${rows.length} phép so sánh cho thấy khác biệt rõ.`}</p>${clear.length ? `<ul>${clear.map(line).join('')}</ul>` : ''}<details><summary>Xem tất cả phép so sánh</summary>${raw(rows)}</details></section>`;
}
function results(t) {
  const rows = t.comparison, groups = [...new Set(rows.map(r => [r.Dataset, r.Split].filter(Boolean).join(', tập ')))];
  return groups.map(g => {
    const own = rows.filter(r => [r.Dataset, r.Split].filter(Boolean).join(', tập ') === g), cols = Object.keys(own[0]).filter(c => !['Dataset', 'Split', 'Phương pháp', 'Giây/CV', 'Token/CV', 'Chi phí/CV', 'Δrank'].includes(c)), has = cols.filter(c => own.some(r => measured(r[c]))), not = cols.filter(c => !has.includes(c));
    return `<section class="stack"><h2>${esc(g)}${own[0].Dataset === 'D4' ? ': nhãn do LLM chấm' : ''}</h2>${chart(own)}${grid(own, [['Phương pháp', 'Phương pháp', method], ...has.map(c => [c, esc(c), cell])])}<p class="mute small">${has.filter(c => EXPLAIN[c]).map(c => `${esc(c)}: ${EXPLAIN[c]}`).join('. ')}.</p>${not.length ? `<p class="mute small">Chưa đo: ${esc(not.join(', '))}.</p>` : ''}</section>`;
  }).join('') + compared(t.significance) + '<p class="mute small">Dòng nhỏ dưới mỗi số là khoảng tin cậy 95%. Không so số giữa hai bộ dữ liệu vì thang nhãn khác nhau.</p>';
}
const raw = rows => grid(rows, Object.keys(rows[0]).map(c => [c, esc(c), v => c === 'Phương pháp' ? method(v) : cell(v)]));
function cost(t) {
  const cols = ['Giây/CV', 'Token/CV', 'Chi phí/CV'].filter(c => c in t.comparison[0]);
  return `<section><h2>Mỗi CV tốn bao nhiêu</h2>${grid(t.comparison, [['Dataset', 'Bộ dữ liệu'], ['Phương pháp', 'Phương pháp', method], ...cols.map(c => [c, c, cell])])}</section>${t.cost && t.cost.length ? `<section><h2>Theo từng bước</h2>${raw(t.cost)}</section>` : ''}`;
}
const bias = t => `${t.bias && t.bias.length ? `<section><h2>Đổi tên ứng viên thì kết quả đổi thế nào</h2>${raw(t.bias)}</section>` : '<p class="mute">Báo cáo này chưa có phép kiểm tra thiên lệch.</p>'}<p class="mute small">Phép thử chỉ đổi tên, không phủ hết các dạng thiên lệch.</p>`;
const ERR = [['method', 'Phương pháp', byKey], ['jd_id', 'Vị trí'], ['cv_id', 'CV'], ['grade', 'Nhãn'], ['label', 'Nhãn'], ['system_rank', 'Hạng hệ thống'], ['rank', 'Hạng hệ thống'], ['ideal_rank', 'Hạng đúng ra'], ['kind', 'Loại lỗi', v => KINDS[v] || v], ['cause', 'Nguyên nhân']];
const errors = rows => grid(rows, ERR.filter(([k]) => k in rows[0]).map(([k, t, f]) => [k, t, v => esc((f ? f(v) : v) ?? '—')]));
const errs = t => t.errors && t.errors.length ? `<section><h2>Các cặp xếp sai nhiều nhất</h2>${errors(t.errors)}</section>` : '<p class="mute">Báo cáo này chưa có phân tích lỗi.</p>';

function saved() {
  if (S.fail) return failed(S.fail); if (!S.names) return load('Đang tải báo cáo…');
  if (!S.names.length) return '<h2>Chưa có báo cáo nào</h2><p>Chạy thí nghiệm, rồi tạo báo cáo bằng lệnh <code>python -m eval.report</code>. Báo cáo sẽ hiện ở đây.</p>';
  const pick = `<label class="row" for="rep">Báo cáo <select id="rep">${S.names.map(n => `<option${n === S.name ? ' selected' : ''}>${esc(n)}</option>`).join('')}</select></label>`, d = S.data;
  if (!d) return pick + load('Đang mở báo cáo…');
  return `${pick}${d.sample ? '<p class="note err"><b>SỐ LIỆU MẪU:</b> các con số dưới đây là bịa để minh họa giao diện.</p>' : ''}${S.tab === 'res' ? `<p class="note">${esc(d.warning)}</p>` : ''}${{ res: results, cost, bias, err: errs }[S.tab](d.tables)}`;
}
function running() {
  const j = S.job, c = (S.configs || []).find(x => x.file === S.cfg), test = S.split === 'test';
  const note = S.msg ? `<p class="note ${S.msg[0]}" role="${S.msg[0] === 'err' ? 'alert' : 'status'}">${esc(S.msg[1])}</p>` : '';
  if (j) return `${note}<h2>${j.kind === 'bias' ? 'Đang kiểm tra thiên lệch' : 'Đang chạy đánh giá'}: ${esc(j.name)}</h2><progress max="1" value="${j.p}" aria-label="Tiến độ"></progress><p>${Math.round(j.p * 100)}%. Bạn có thể xem phần khác hoặc tải lại trang, lượt chạy vẫn tiếp tục.</p>${j.stalled ? `<p class="note">${esc(j.stalled)} <button class="link" data-act="resume">Tiếp tục theo dõi</button></p>` : ''}`;
  if (S.cfgFail) return failed(S.cfgFail); if (!S.configs) return load('Đang tải cấu hình…');
  if (!S.configs.length) return '<p class="mute">Không có tệp cấu hình nào trong eval/configs.</p>';
  const d = S.done, m = d && d.metrics && (d.metrics.metrics || d.metrics);
  const last = d ? `<section class="stack"><h2>Lượt vừa chạy</h2><p class="mute small">Mã lượt: ${esc(d.run)}</p>${d.fail ? `<p class="note err" role="alert">${esc(d.fail)}</p>` : `${grid(Object.entries(m).filter(([k, v]) => k !== 'run_id' && typeof v !== 'object' && measured(String(v))).map(([k, v]) => ({ k, v: String(v) })), [['k', 'Chỉ số'], ['v', 'Giá trị', cell]])}${d.errors && d.errors.length ? `<h3>Các cặp xếp sai nhiều nhất</h3>${errors(d.errors)}` : ''}`}</section>` : '';
  return `${note}<div class="run"><fieldset class="meth"><legend>Cấu hình</legend>${S.configs.map(x => `<label><input type="radio" name="cfg" id="cfg-${esc(x.file)}" value="${esc(x.file)}"${x.file === S.cfg ? ' checked' : ''}><span><b>${esc(byKey(x.config.method))}</b> <span class="mute">${esc(x.file)}</span><small>${esc(DATASETS[x.config.dataset] || x.config.dataset)}</small></span></label>`).join('')}</fieldset>
<div class="stack"><fieldset><legend>Tập dữ liệu</legend><div class="stack" style="gap:8px"><label><input type="radio" name="split" id="s-val" value="val"${test ? '' : ' checked'}> Kiểm định (val), chạy lại được</label><label><input type="radio" name="split" id="s-test" value="test"${test ? ' checked' : ''}> Kiểm tra cuối (test), chỉ chạy một lần</label></div></fieldset>${test ? `<div class="note"><p>Tập test chỉ chạy một lần với cấu hình đã chốt. Không dùng kết quả để chỉnh tham số.</p><label><input type="checkbox" id="final"${S.final ? ' checked' : ''}> Chạy cuối cùng</label></div>` : ''}<div class="row"><button class="btn pri" id="go" data-act="go" data-v="eval"${S.busy || !c || (test && !S.final) ? ' disabled' : ''}>Chạy đánh giá</button><button class="btn" id="gob" data-act="go" data-v="bias"${S.busy || !c || (test && !S.final) ? ' disabled' : ''}>Kiểm tra thiên lệch</button></div></div></div>${last}`;
}
function draw() {
  const had = document.activeElement && document.activeElement.id, m = $('#content');
  $('#tabs').innerHTML = tabs(TABS, S.tab); m.className = 'wide';
  try { m.innerHTML = `<div class="stack">${S.tab === 'run' ? running() : saved()}</div>`; } catch (e) { m.innerHTML = `<p class="note err" role="alert">${esc(problem(e))}</p>`; }
  const e = had && document.getElementById(had); if (e) e.focus({ preventScroll: true });
}
async function openReport(name) {
  S.name = name; S.data = null; S.fail = null; draw();
  try { const d = await api.report(name); if (S.name !== name) return; S.data = d; } catch (e) { if (S.name !== name) return; S.fail = e; }
  if (S.tab !== 'run') draw();
}
async function loadReports() { S.fail = null; S.names = null; draw(); try { S.names = await api.reports(); } catch (e) { S.fail = e; } if (S.names && S.names.length) return openReport(S.names[0]); if (S.tab !== 'run') draw(); }
async function loadConfigs() { S.cfgFail = null; try { S.configs = await api.configs(); S.cfg ||= (S.configs[0] || {}).file; } catch (e) { S.cfgFail = e; } if (S.tab === 'run') draw(); }
const remember = () => { try { if (S.job) sessionStorage.setItem(KEEP, JSON.stringify({ id: S.job.id, kind: S.job.kind, name: S.job.name })); else sessionStorage.removeItem(KEEP); } catch { /* trình duyệt chặn lưu */ } };
async function follow() {
  const j = S.job; j.stalled = '';
  const show = () => { if (S.tab === 'run') draw(); }, end = (kind, text) => { S.job = null; remember(); S.msg = [kind, text]; };
  for (let lost = 0; S.job === j;) {
    let s = null;
    try { s = await api.job(j.id); lost = 0; } catch (e) { if (e.code === 'job_not_found') { end('err', problem(e)); return show(); } if (++lost > 3) { j.stalled = `${problem(e)} Đã ngừng theo dõi.`; return show(); } }
    if (s) {
      j.p = Math.min(1, Math.max(0, s.progress || 0));
      if (s.status === 'failed') { end('err', `Lượt chạy thất bại. ${message(s.error || 'job_failed')}`); return show(); }
      if (s.status === 'done') {
        end('ok', j.kind === 'bias' ? 'Đã kiểm tra xong. Kết quả nằm trong báo cáo, phần Thiên lệch.' : 'Đã chạy xong.');
        if (j.kind === 'eval') { const run = s.result_ref; S.done = { run }; try { [S.done.metrics, S.done.errors] = await Promise.all([api.metrics(run), api.evalErrors(run)]); } catch (e) { S.done.fail = problem(e); } }
        api.reports().then(n => { S.names = n; if (!S.name && n.length) openReport(n[0]); }, () => {}); return show();
      }
      show();
    }
    await new Promise(r => { setTimeout(r, POLL_MS); });
  }
}
actions({
  tab: v => { S.tab = v; draw(); $('#content').scrollTop = 0; if (v === 'run' && !S.configs) loadConfigs(); },
  reload: () => S.tab === 'run' ? loadConfigs() : S.name ? openReport(S.name) : loadReports(),
  resume: () => { follow(); draw(); },
  go: async kind => {
    const c = S.configs.find(x => x.file === S.cfg), body = { ...c.config, split: S.split, final: S.split === 'test' && S.final };
    S.busy = true; S.msg = null; S.done = null; draw();
    try { const r = await (kind === 'bias' ? api.startBias : api.startEval)(body); S.job = { id: r.job_id, kind, name: byKey(c.config.method), p: 0 }; S.final = false; } catch (e) { S.msg = ['err', problem(e)]; }
    S.busy = false; remember(); draw(); if (S.job) follow();
  },
});
document.addEventListener('change', e => {
  const t = e.target;
  if (t.id === 'rep') return openReport(t.value);
  if (t.name === 'cfg') S.cfg = t.value; else if (t.name === 'split') { S.split = t.value; S.final = false; } else if (t.id === 'final') S.final = t.checked; else return;
  setTimeout(draw);
});
let kept = null; try { kept = JSON.parse(sessionStorage.getItem(KEEP)); } catch { /* dữ liệu cũ hỏng */ }
if (kept && kept.id) { S.job = { ...kept, p: 0 }; S.tab = 'run'; follow(); }
loadReports(); loadConfigs();
