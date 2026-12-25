// Phần chung của các trang HTML: menu, thông báo, nhãn dữ liệu mẫu, tải tệp.
import { ApiError, whenMock } from './api.js';
import { esc } from './text.js';

export const $ = s => document.querySelector(s);
let toastTimer;
export const toast = t => { $('#toast').textContent = t; clearTimeout(toastTimer); toastTimer = setTimeout(() => { $('#toast').textContent = ''; }, 4000); };
export const problem = e => { if (!(e instanceof ApiError)) console.error(e); return e instanceof ApiError ? e.message : 'This section could not be shown. Please reload the page.'; };
export const load = t => `<p class="load" role="status">${t}</p>`;
export function dialog(html) { const d = $('#dlg'); d.innerHTML = html; if (!d.open) d.showModal(); }
export function download(blob, name) {
  const u = URL.createObjectURL(blob), a = document.createElement('a');
  a.href = u; a.download = name; a.click(); setTimeout(() => URL.revokeObjectURL(u), 1000);
}

const here = $('nav [aria-current]'); here.parentElement.scrollLeft = here.offsetLeft - 60; // điện thoại: menu cuộn ngang
whenMock(() => { $('#sample').hidden = false; });

/** Bảng chữ thuần từ các hàng `{cột: giá trị}`; `cols` là [khóa, tiêu đề, cách vẽ]. */
export const grid = (rows, cols, cls = '') => `<div class="tw ${cls}"><table><thead><tr>${cols.map(([, t]) => `<th>${t}</th>`).join('')}</tr></thead><tbody>${rows.map(r => `<tr>${cols.map(([k, , f]) => `<td>${f ? f(r[k], r) : esc(r[k] ?? '—')}</td>`).join('')}</tr>`).join('')}</tbody></table></div>`;
export const tabs = (list, on) => Object.entries(list).map(([k, t]) => `<button role="tab" id="t-${k}" data-act="tab" data-v="${k}" aria-selected="${k === on}">${t}</button>`).join('');
export const failed = (e, act = 'reload') => `<p class="note err" role="alert">${esc(problem(e))} <button class="link" data-act="${act}">Try again</button></p>`;
/** Mọi nút dùng `data-act`; lỗi bất ngờ thành thông báo, không làm hỏng trang. */
export function actions(ACT) {
  document.addEventListener('click', e => {
    if (e.target.closest('label,input,select,textarea')) return;
    const b = e.target.closest('[data-act]'); if (!b || b.disabled) return;
    $('#toast').textContent = ''; Promise.resolve(ACT[b.dataset.act](b.dataset.v, b)).catch(x => toast(problem(x)));
  });
}
