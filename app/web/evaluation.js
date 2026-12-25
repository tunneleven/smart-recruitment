// F9.1–F9.8 — Trang Đánh giá: đọc báo cáo đã lưu và chạy thí nghiệm (UC13, UC14); không tự tính chỉ số.
import { api, message, POLL_MS } from './api.js';
import { $, actions, failed, grid, load, problem, tabs } from './shell.js';
import { esc, METHODS } from './text.js';

const TABS = { res: 'Results', cost: 'Cost', bias: 'Bias', err: 'Errors', run: 'Run experiment' }, KEEP = 'evaluation', MAIN = 'nDCG@10';
const DATASETS = { resume_jd_fit_en: 'D1, English, public', resume_fit_data_en: 'D2, English, public', team_vi: 'D4, Vietnamese, labels assigned by LLMs' };
const KINDS = { label3_outside_top10: 'Strong fit but outside the top 10', label0_in_top5: 'Not a fit but in the top 5', rank_gap: 'Rank mismatch' };
const S = { tab: 'res', names: null, fail: null, name: '', data: null, configs: null, cfg: '', split: 'val', final: false, busy: false, job: null, msg: null, done: null };
/** Tên cột và kết luận trong báo cáo CSV ghi bằng tiếng Việt; dữ liệu giữ nguyên, chỉ đổi khi hiện. */
const WORDS = { 'Phương pháp': 'Method', 'Giây/CV': 'Seconds/CV', 'Token/CV': 'Tokens/CV', 'Chi phí/CV': 'Cost/CV', 'So sánh': 'Comparison', 'Chỉ số': 'Metric', 'Số JD': 'JDs', 'Chênh lệch (B − A)': 'Difference (B − A)', 'Kết luận': 'Conclusion', 'không có ý nghĩa thống kê': 'not statistically significant' };
const english = t => WORDS[t] || String(t).replace('riêng bước LLM', 'LLM step only');
const WARNING = 'The D1 ranking labels are existing public labels. The answer key for the Q&amp;A question set was written by an LLM. Because the evaluated system also uses an LLM, the Q&amp;A numbers carry a circularity risk: the model that wrote the answers and the system may share the same bias. The comparison of the four methods on D1 is the main measure; the Q&amp;A numbers are supplementary.';
const measured = v => v != null && !/^\s*(—|$)/.test(v);


/** Ô `giá trị [thấp, cao]` ghi sẵn trong báo cáo; giữ nguyên chữ số, chỉ đổi dấu thập phân. */
function parse(v) {
  const m = /^\s*(-?[\d.]+)\s*(?:\[\s*([^,\]]+?)\s*,\s*([^\]]+?)\s*\])?\s*$/.exec(v || ''); if (!m) return null;
  const ci = measured(m[2]) && measured(m[3]); return { text: m[1], value: +m[1], low: ci ? +m[2] : null, high: ci ? +m[3] : null, ci: ci ? `${m[2]} to ${m[3]}` : '' };
}
const cell = v => { const p = parse(v); return p ? p.ci ? `<b class="num">${esc(p.text)}</b><br><span class="mute small num ci">${esc(p.ci)}</span>` : `<span class="num">${esc(p.text)}</span>` : esc(measured(v) ? english(v) : '—'); };
/** Báo cáo ghi "M-A TF-IDF"; hiện tên dễ hiểu trước, mã sau. */
function method(v) { const m = Object.values(METHODS).find(x => x[2] === String(v).slice(0, 3)); return m && v !== 'M-D’' && !/^M-D['’]/.test(v) ? `<b>${m[0]}</b><br><span class="mute small">${esc(v)}</span>` : esc(v); }
const byKey = v => v === 'hybrid_ce_llm_api' ? 'AI scoring through an external service' : (METHODS[v] || [v])[0];

/** nDCG@10: chấm là giá trị, vạch là khoảng tin cậy; số ghi cạnh nên không cần rê chuột. */
function chart(rows) {
  const pts = rows.map(r => [r['Phương pháp'], parse(r[MAIN])]).filter(([, p]) => p); if (!pts.length) return '';
  const x = v => `${Math.min(100, Math.max(0, v * 100))}%`;
  return `<figure class="plot"><figcaption><b>${MAIN}</b> <span class="mute">1 is a perfect ranking. Lines show the 95% confidence interval.</span></figcaption>${pts.map(([m, p]) => `<div class="pl"><span>${method(m)}</span><span class="track" title="${esc(`${m}: ${p.text}${p.ci ? `, confidence interval ${p.ci}` : ''}`)}">${p.ci ? `<i style="left:${x(p.low)};width:${(p.high - p.low) * 100}%"></i>` : ''}<b style="left:${x(p.value)}"></b></span><span class="num">${esc(p.text)}</span></div>`).join('')}<div class="pl ax" aria-hidden="true"><span></span><span class="track">${[0, .25, .5, .75, 1].map(v => `<em style="left:${v * 100}%">${v}</em>`).join('')}</span><span></span></div></figure>`;
}
const EXPLAIN = { 'P@5': 'share of fitting CVs in the top 5', 'P@10': 'share of fitting CVs in the top 10', 'nDCG@10': 'whether better-fitting CVs rank higher within the top 10', MRR: 'how high the first fitting CV ranks', 'Recall@N': 'how many fitting CVs the search step keeps', Faithfulness: 'share of quotes that match the CV' };
/** Nêu các khác biệt rõ trước; toàn bộ phép so sánh nằm trong phần mở thêm. */
function compared(rows) {
  if (!rows || !rows.length) return '';
  const clear = rows.filter(r => /^p </.test(r['Kết luận']));
  const line = r => { const [a, b] = r['So sánh'].split(/\s*(?:->|→|–)\s*/), d = parse(r['Chênh lệch (B − A)']); return b && d ? `<li><b>${esc(b)}</b> ${d.value > 0 ? 'is higher than' : 'is lower than'} <b>${esc(a)}</b> on ${esc(r['Chỉ số'])}: ${esc(d.text.replace('-', ''))}</li>` : `<li>${esc(r['So sánh'])}, ${esc(r['Chỉ số'])}</li>`; };
  return `<section class="stack" style="gap:10px"><h2>Are the differences reliable?</h2><p>${clear.length ? `${clear.length} of ${rows.length} comparisons show a clear difference:` : `None of the ${rows.length} comparisons show a clear difference.`}</p>${clear.length ? `<ul>${clear.map(line).join('')}</ul>` : ''}<details><summary>See all comparisons</summary>${raw(rows)}</details></section>`;
}
function results(t) {
  const rows = t.comparison, groups = [...new Set(rows.map(r => [r.Dataset, r.Split].filter(Boolean).join(', split ')))];
  return groups.map(g => {
    const own = rows.filter(r => [r.Dataset, r.Split].filter(Boolean).join(', split ') === g), cols = Object.keys(own[0]).filter(c => !['Dataset', 'Split', 'Phương pháp', 'Giây/CV', 'Token/CV', 'Chi phí/CV', 'Δrank'].includes(c)), has = cols.filter(c => own.some(r => measured(r[c]))), not = cols.filter(c => !has.includes(c));
    return `<section class="stack"><h2>${esc(g)}${own[0].Dataset === 'D4' ? ': labels assigned by LLMs' : ''}</h2>${chart(own)}${grid(own, [['Phương pháp', 'Method', method], ...has.map(c => [c, esc(c), cell])])}<p class="mute small">${has.filter(c => EXPLAIN[c]).map(c => `${esc(c)}: ${EXPLAIN[c]}`).join('. ')}.</p>${not.length ? `<p class="mute small">Not measured: ${esc(not.join(', '))}.</p>` : ''}</section>`;
  }).join('') + compared(t.significance) + '<p class="mute small">The small line under each number is the 95% confidence interval.</p>';
}
const raw = rows => grid(rows, Object.keys(rows[0]).map(c => [c, esc(english(c)), v => c === 'Phương pháp' ? method(v) : cell(v)]));
function cost(t) {
  const cols = ['Giây/CV', 'Token/CV', 'Chi phí/CV'].filter(c => c in t.comparison[0]);
  return `<section><h2>Cost per CV</h2>${grid(t.comparison, [['Dataset', 'Dataset'], ['Phương pháp', 'Method', method], ...cols.map(c => [c, english(c), cell])])}</section>${t.cost && t.cost.length ? `<section><h2>By step</h2>${raw(t.cost)}</section>` : ''}`;
}
const bias = t => `${t.bias && t.bias.length ? `<section><h2>How results change when candidate names change</h2>${raw(t.bias)}</section>` : '<p class="mute">This report has no bias check.</p>'}<p class="mute small">The check only swaps names. It does not cover every kind of bias.</p>`;
const ERR = [['method', 'Method', byKey], ['jd_id', 'Position'], ['cv_id', 'CV'], ['grade', 'Label'], ['label', 'Label'], ['system_rank', 'System rank'], ['rank', 'System rank'], ['ideal_rank', 'Ideal rank'], ['kind', 'Error type', v => KINDS[v] || v], ['cause', 'Cause']];
const errors = rows => grid(rows, ERR.filter(([k]) => k in rows[0]).map(([k, t, f]) => [k, t, v => esc((f ? f(v) : v) ?? '—')]));
const errs = t => t.errors && t.errors.length ? `<section><h2>Most misranked pairs</h2>${errors(t.errors)}</section>` : '<p class="mute">This report has no error analysis.</p>';

function saved() {
  if (S.fail) return failed(S.fail); if (!S.names) return load('Loading reports…');
  if (!S.names.length) return '<h2>No reports yet</h2><p>Run an experiment, then create a report with <code>python -m eval.report</code>. It will appear here.</p>';
  const pick = `<label class="row" for="rep">Report <select id="rep">${S.names.map(n => `<option${n === S.name ? ' selected' : ''}>${esc(n)}</option>`).join('')}</select></label>`, d = S.data;
  if (!d) return pick + load('Opening the report…');
  return `${pick}${d.sample ? '<p class="note err"><b>SAMPLE NUMBERS:</b> the numbers below are made up to show the interface.</p>' : ''}${S.tab === 'res' ? `<p class="note">${WARNING}</p>` : ''}${{ res: results, cost, bias, err: errs }[S.tab](d.tables)}`;
}
function running() {
  const j = S.job, c = (S.configs || []).find(x => x.file === S.cfg), test = S.split === 'test';
  const note = S.msg ? `<p class="note ${S.msg[0]}" role="${S.msg[0] === 'err' ? 'alert' : 'status'}">${esc(S.msg[1])}</p>` : '';
  if (j) return `${note}<h2>${j.kind === 'bias' ? 'Checking bias' : 'Running evaluation'}: ${esc(j.name)}</h2><progress max="1" value="${j.p}" aria-label="Progress"></progress><p>${Math.round(j.p * 100)}%. You can open another section or reload the page; the run continues.</p>${j.stalled ? `<p class="note">${esc(j.stalled)} <button class="link" data-act="resume">Keep watching</button></p>` : ''}`;
  if (S.cfgFail) return failed(S.cfgFail); if (!S.configs) return load('Loading configurations…');
  if (!S.configs.length) return '<p class="mute">No configuration files in eval/configs.</p>';
  const d = S.done, m = d && d.metrics && (d.metrics.metrics || d.metrics);
  const last = d ? `<section class="stack"><h2>Latest run</h2><p class="mute small">Run ID: ${esc(d.run)}</p>${d.fail ? `<p class="note err" role="alert">${esc(d.fail)}</p>` : `${grid(Object.entries(m).filter(([k, v]) => k !== 'run_id' && typeof v !== 'object' && measured(String(v))).map(([k, v]) => ({ k, v: String(v) })), [['k', 'Metric'], ['v', 'Value', cell]])}${d.errors && d.errors.length ? `<h3>Most misranked pairs</h3>${errors(d.errors)}` : ''}`}</section>` : '';
  return `${note}<div class="run"><fieldset class="meth"><legend>Configuration</legend>${S.configs.map(x => `<label><input type="radio" name="cfg" id="cfg-${esc(x.file)}" value="${esc(x.file)}"${x.file === S.cfg ? ' checked' : ''}><span><b>${esc(byKey(x.config.method))}</b> <span class="mute">${esc(x.file)}</span><small>${esc(DATASETS[x.config.dataset] || x.config.dataset)}</small></span></label>`).join('')}</fieldset>
<div class="stack"><fieldset><legend>Data split</legend><div class="stack" style="gap:8px"><label><input type="radio" name="split" id="s-val" value="val"${test ? '' : ' checked'}> Validation (val), can be run again</label><label><input type="radio" name="split" id="s-test" value="test"${test ? ' checked' : ''}> Final test (test), can be run only once</label></div></fieldset>${test ? `<div class="note"><p>The test split runs only once, with the final configuration. Do not use its results to tune parameters.</p><label><input type="checkbox" id="final"${S.final ? ' checked' : ''}> Final run</label></div>` : ''}<div class="row"><button class="btn pri" id="go" data-act="go" data-v="eval"${S.busy || !c || (test && !S.final) ? ' disabled' : ''}>Run evaluation</button><button class="btn" id="gob" data-act="go" data-v="bias"${S.busy || !c || (test && !S.final) ? ' disabled' : ''}>Check bias</button></div></div></div>${last}`;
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
    try { s = await api.job(j.id); lost = 0; } catch (e) { if (e.code === 'job_not_found') { end('err', problem(e)); return show(); } if (++lost > 3) { j.stalled = `${problem(e)} Stopped watching.`; return show(); } }
    if (s) {
      j.p = Math.min(1, Math.max(0, s.progress || 0));
      if (s.status === 'failed') { end('err', `The run failed. ${message(s.error || 'job_failed')}`); return show(); }
      if (s.status === 'done') {
        end('ok', j.kind === 'bias' ? 'Check finished. The results are in the report, under Bias.' : 'Run finished.');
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
