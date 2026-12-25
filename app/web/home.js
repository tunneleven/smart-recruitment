// F10.1, T60 — Trang chủ: việc đang dở, kho CV và tình trạng hệ thống.
import { api, message, POLL_MS } from './api.js';
import { $, load, problem } from './shell.js';
import { clip, date, esc, METHODS } from './text.js';

const RECENT = 6, MAX_JDS = 5;
const LOOK = { needs_ocr: 'dạng ảnh, chưa đọc được', failed: 'lỗi xử lý', duplicate: 'trùng lặp', uploaded: 'đang chờ xử lý' };
/** F10.1 — Dịch vụ hỏng thì người dùng không làm được việc gì. */
const DOWN = {
  db: 'Cơ sở dữ liệu: chưa đọc được dữ liệu đã lưu.',
  ingestion: 'Bộ nạp CV: chưa tải thêm CV được.',
  llm: 'Mô hình ngôn ngữ: chưa phân tích JD, hỏi đáp và chấm từng yêu cầu được.',
  embedding: 'Mô hình tìm theo ý nghĩa: cách “Khớp ý nghĩa” và các cách dựa trên nó chưa chạy được.',
  vector_db: 'Kho tìm kiếm: cách “Khớp ý nghĩa” và các cách dựa trên nó có thể chưa chạy được.',
  reranker: 'Mô hình đọc lại: cách “Kết hợp và đọc lại” và “AI chấm từng yêu cầu” chưa chạy được.',
};
const read = k => { try { return JSON.parse(sessionStorage.getItem(k)) || {}; } catch { return {}; } };
const broken = (e, what) => `<h2>${what}</h2><p class="note err" role="alert" style="margin-top:8px">${esc(problem(e))} <button class="link" data-act="retry">Thử lại</button></p>`;

function runs(page) {
  const rows = page.items.slice(0, RECENT);
  if (!rows.length) return `<h2>Bắt đầu</h2><ol class="ex"><li><a class="link" href="../sang-loc/?cvs=">Tải CV</a><br><span class="mute small">PDF có lớp chữ hoặc DOCX.</span></li><li><a class="link" href="../sang-loc/?jd=new">Thêm mô tả công việc</a><br><span class="mute small">Hệ thống tách thành yêu cầu, bạn sửa và chốt.</span></li><li><b>Chạy sàng lọc</b><br><span class="mute small">Kết quả sẽ hiện ở đây để mở lại.</span></li></ol>`;
  return `<h2>Sàng lọc gần đây</h2><div class="tw res recent"><table><thead><tr><th>Vị trí</th><th>Phương pháp</th><th>Lúc chạy</th></tr></thead><tbody>${rows.map(r => `<tr><td><a class="link" href="../sang-loc/?run=${encodeURIComponent(r.run_id)}">${esc(clip(r.jd_title || r.jd_id, 90))}</a>${r.method === 'all' || r.selected_cvs ? '' : `<br><span class="mute small">${r.result_count} ứng viên</span>`}${r.selected_cvs ? `<br><span class="mute small">${r.selected_cvs} CV chọn trước</span>` : ''}</td><td>${esc((METHODS[r.method] || [r.method])[0])}</td><td class="num">${date(r.started_at)}</td></tr>`).join('')}</tbody></table></div>${page.total > rows.length ? '<p style="margin-top:8px"><a class="link" href="../sang-loc/?run=">Xem tất cả kết quả đã lưu</a></p>' : ''}`;
}
/** JD chưa có lượt sàng lọc nào là việc đang dở. */
function waiting(jds, page) {
  const done = new Set(page.items.map(r => r.jd_id)), rows = jds.filter(j => !done.has(j.jd_id));
  // Còn lượt cũ chưa tải về thì không khẳng định được JD nào chưa sàng lọc.
  if (!rows.length || page.total > page.items.length) return '';
  return `<h2>Vị trí chưa sàng lọc${rows.length > MAX_JDS ? ` (${rows.length})` : ''}</h2><ul class="ex">${rows.slice(0, MAX_JDS).map(j => `<li><a class="link" href="../sang-loc/?jd=${encodeURIComponent(j.jd_id)}">${esc(clip(j.title || j.jd_id, 90))}</a></li>`).join('')}</ul>${rows.length > MAX_JDS ? '<p style="margin-top:8px"><a class="link" href="../sang-loc/?jd=">Xem tất cả</a></p>' : ''}`;
}
async function kho() {
  const [ready, ...rest] = await Promise.all(['indexed', ...Object.keys(LOOK)].map(api.count)), bad = Object.keys(LOOK).map((k, i) => [k, rest[i]]).filter(([, n]) => n);
  return `<h2>Kho CV</h2><p class="big num">${ready}</p><p>CV sẵn sàng</p>${bad.length ? `<ul class="ex">${bad.map(([k, n]) => `<li><a class="link" href="../sang-loc/?cvs=${k}"><span class="num">${n}</span> CV ${LOOK[k]}</a></li>`).join('')}</ul>` : ''}<p style="margin-top:12px"><a class="btn" href="../sang-loc/?cvs=">${ready ? 'Mở kho CV' : 'Tải CV'}</a></p>`;
}
function system(h) {
  const down = Object.keys(DOWN).filter(k => h[k] !== 'ok');
  return `<h2>Hệ thống</h2>${down.length ? `<ul class="ex">${down.map(k => { const [a, b] = DOWN[k].split(': '); return `<li><b>${a}</b><br><span class="small">${b[0].toUpperCase()}${b.slice(1)}</span></li>`; }).join('')}</ul>` : '<p class="mute">Mọi dịch vụ đang hoạt động.</p>'}`;
}
/** Lượt đang chạy của tab này, do trang Sàng lọc ghi lại. */
async function job() {
  const { job: j } = read('sang-loc'); if (!j) return;
  for (;;) {
    let s; try { s = await api.job(j.id); } catch { $('#job').innerHTML = ''; return; }
    const title = esc(clip(j.meta.title, 80)), go = '<a class="link" href="../sang-loc/?job=">';
    if (s.status === 'failed') { $('#job').innerHTML = `<p class="note err" role="alert">Sàng lọc “${title}” thất bại. ${esc(message(s.error || 'job_failed'))} ${go}Mở Sàng lọc</a></p>`; return; }
    if (s.status === 'done') { $('#job').innerHTML = `<p class="note ok" role="status">Đã sàng lọc xong “${title}”. ${go}Xem kết quả</a></p>`; return; }
    $('#job').innerHTML = `<p class="note live">Đang sàng lọc “${title}”: <span class="num">${Math.round((s.progress || 0) * 100)}%</span>. ${go}Xem tiến độ</a></p>`;
    await new Promise(r => { setTimeout(r, POLL_MS); });
  }
}
async function part(id, what, f) { try { $(id).innerHTML = await f(); } catch (e) { $(id).innerHTML = broken(e, what); } }
function start() {
  $('#runs').innerHTML = load('Đang tải…'); $('#jds').innerHTML = '';
  const saved = api.runs({});
  part('#runs', 'Sàng lọc gần đây', async () => runs(await saved));
  // Danh sách JD chỉ để nhắc việc; lỗi kết nối đã báo ở phần trên.
  Promise.all([api.jds(), saved]).then(([j, p]) => { $('#jds').innerHTML = waiting(j, p); }, () => {});
  part('#cvs', 'Kho CV', kho);
  part('#sys', 'Hệ thống', async () => system(await api.health()));
}
document.addEventListener('click', e => {
  if (e.target.closest('[data-act=retry]')) return start();
  const row = e.target.closest('.recent tbody tr'); if (row && !e.target.closest('a')) row.querySelector('a').click();
});
// Câu hỏi chuyển qua sessionStorage, không nằm trên địa chỉ trang hay log máy chủ.
$('#ask').addEventListener('submit', e => {
  e.preventDefault(); const q = $('#q').value.trim(); if (!q) return $('#q').focus();
  sessionStorage.setItem('hoi-dap-cau', q); location.href = '../hoi-dap/';
});
start(); job();
