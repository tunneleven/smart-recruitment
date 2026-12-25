// Phần chung của các trang HTML: menu, thông báo, nhãn dữ liệu mẫu, tải tệp.
import { ApiError, whenMock } from './api.js';

export const $ = s => document.querySelector(s);
let toastTimer;
export const toast = t => { $('#toast').textContent = t; clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('#toast').textContent = ''; }, 4000); };
export const problem = e => { if (!(e instanceof ApiError)) console.error(e); return e instanceof ApiError ? e.message : 'Không hiển thị được phần này. Hãy tải lại trang.'; };
export const load = t => `<p class="load" role="status">${t}</p>`;
export function dialog(html) { const d = $('#dlg'); d.innerHTML = html; if (!d.open) d.showModal(); }
export function download(blob, name) {
  const u = URL.createObjectURL(blob), a = document.createElement('a');
  a.href = u; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(u), 1000);
}

whenMock(() => { $('#sample').hidden = false; });
// Các trang chưa có bản HTML vẫn là Streamlit, chạy ở cổng 8501 trên cùng máy.
for (const a of document.querySelectorAll('[data-page]')) a.href = `${location.protocol}//${location.hostname}:8501/${a.dataset.page}`;
