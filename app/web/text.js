// Nhãn tiếng Anh và các hàm thuần, không đụng tới DOM hay API.
export const STEPS = ['CV library', 'Job description (JD)', 'Requirements', 'Run screening', 'Results'];
export const CV_STATUS = { uploaded: 'Uploaded, waiting', indexed: 'Indexed', needs_ocr: 'Needs OCR', duplicate: 'Duplicate', failed: 'Processing failed', rejected: 'Rejected' };
export const CV_FLAGS = { anonymization_degraded: 'Rule-only anonymization' };
/** Cờ về cách trích xuất: vẫn lưu trong dữ liệu nhưng không hiện ở kho CV. */
export const QUIET_FLAGS = ['extraction_failed', 'extraction_fallback'];
export const OCR = 'Scanned CV, not read yet. Upload a text PDF or DOCX, or read it with OCR if the server supports it.';
export const TYPES = { skill: 'Skill', experience: 'Experience', education: 'Education', language: 'Language', certification: 'Certification', other: 'Other' };
export const PRI = { must: 'Required', nice: 'Preferred' };
export const EXCLUDED = { age: 'age', gender: 'gender', appearance: 'appearance', marital_status: 'marital status', religion: 'religion', hometown: 'hometown' };
export const LANG = { vi: 'Vietnamese', en: 'English', mixed: 'Bilingual' };
export const STATUS = { missing: ['Missing', 0], partial: ['Partly met', 1], mostly_met: ['Mostly met', 2], met: ['Met', 3] };
export const METHODS = {
  tfidf: ['Word match', 'Compares words in the CV with words in the requirements. Fastest.', 'M-A'],
  dense: ['Meaning match', 'Finds CVs with similar meaning, even when the words differ.', 'M-B'],
  hybrid_ce: ['Combine and re-read', 'Combines the two methods above, then re-reads each CV more closely.', 'M-C'],
  hybrid_ce_llm: ['AI scores each requirement', 'As above, plus a score and quotes for each requirement. Can take many minutes.', 'M-D'],
  all: ['Run all four methods', 'To compare ranks between methods.', 'M-A to M-D'],
};
export const FLAGS = {
  missing_must_have: ['Missing a required item', 'The CV does not meet at least one required item. The score is reduced, but the candidate stays in the list.'],
  unverified_evidence: ['Unverified quote', 'A quote was not found in the CV. It is hidden and does not count toward the score.'],
  extraction_fallback: ['Fallback extraction', 'CV details were extracted by rules because the language model failed.'],
  llm_failed: ['AI could not score', 'The score comes from the re-reading step.'],
  llm_incomplete: ['AI scoring incomplete', 'The AI did not return a score for every requirement.'],
  years_unknown: ['Years unknown', 'Years of experience could not be determined. The CV was kept.'],
};
export const RELATIONS = { child: 'more specific skill', parent: 'broader skill', sibling: 'same skill group', related: 'related' };
export const CONTACT = { name: 'Name', email: 'Email', phone: 'Phone', address: 'Address', url: 'Link' };

export const esc = v => String(v ?? '').replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
export const clip = (v, n) => { const t = String(v ?? '').trim().replace(/\s+/g, ' '); return t.length > n ? `${t.slice(0, n - 1).trimEnd()}…` : t; };
export const fmt = n => typeof n === 'number' ? n.toFixed(2) : '—';
export const num = n => String(n);
export const many = (n, one, more = `${one}s`) => `${n} ${+n === 1 ? one : more}`;
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
export function date(iso) {
  if (typeof iso !== 'string' || !iso) return '—';
  // API trả giờ UTC; chuỗi không có múi giờ cũng là UTC.
  const d = new Date(/(Z|[+-]\d\d:?\d\d)$/.test(iso) ? iso : `${iso}Z`), two = n => String(n).padStart(2, '0');
  return Number.isNaN(+d) ? '—' : `${d.getDate()} ${MONTHS[d.getMonth()]} ${d.getFullYear()}, ${two(d.getHours())}:${two(d.getMinutes())}`;
}
export const listed = (names, max = 4) => names.length > max ? `${names.slice(0, max).join(', ')} and ${names.length - max} more` : names.join(', ');

/** F6.2 — Chỉ trích dẫn đã xác minh được hiển thị (AGENTS §6 điều 7). */
export const quotes = r => (r.evidence || []).filter(e => e.verified === true && e.quote).map(e => e.quote);
export const isScored = r => (r.requirements || []).some(x => typeof x.score === 'number');
export const met = (r, pri) => { const a = r.requirements.filter(x => x.priority === pri); return `${a.filter(x => x.score >= 2).length}/${a.length}`; };

/**
 * F6.5 — Tô sáng trích dẫn trong CV. Offset của API đếm theo ký tự Unicode, nên cắt
 * trên mảng ký tự; đoạn chồng nhau được cắt tại mọi biên để thẻ không lồng sai.
 */
export function highlight(text, spans, rows, current) {
  const chars = Array.from(text), ok = new Set(rows.flatMap(r => quotes(r).map(q => `${r.req_id}\n${q}`)));
  const found = (spans || []).filter(s => Number.isInteger(s.start) && Number.isInteger(s.end) && s.start >= 0 && s.start < s.end && s.end <= chars.length && ok.has(`${s.req_id}\n${chars.slice(s.start, s.end).join('')}`));
  const cuts = [...new Set([0, chars.length, ...found.flatMap(s => [s.start, s.end])])].sort((a, b) => a - b);
  let html = '';
  for (let i = 0; i + 1 < cuts.length; i++) {
    const piece = esc(chars.slice(cuts[i], cuts[i + 1]).join('')), own = [...new Set(found.filter(s => s.start <= cuts[i] && cuts[i + 1] <= s.end).map(s => s.req_id))];
    const title = own.map(id => rows.find(r => r.req_id === id).requirement).join('; ');
    html += own.length ? `<mark data-act="req" data-v="${esc(own.includes(current) ? current : own[0])}" class="${own.includes(current) ? 'cur' : ''}" title="${esc(title)}">${piece}</mark>` : piece;
  }
  return html;
}

/** Tìm trích dẫn nguyên văn, bỏ qua khác biệt khoảng trắng và hoa thường; vị trí đếm theo ký tự Unicode. */
export function locate(text, quote) {
  const words = String(quote || '').trim().split(/\s+/).filter(Boolean); if (!words.length || !text) return null;
  const found = new RegExp(words.map(w => w.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('\\s+'), 'iu').exec(text); if (!found) return null;
  const start = Array.from(text.slice(0, found.index)).length;
  return { start, end: start + Array.from(found[0]).length, quote: found[0] };
}
/** F7.7 — Cùng định dạng với `admin/export.py`: BOM, CRLF, chặn công thức ở đầu ô. */
export const csv = (head, rows) => `\ufeff${[head, ...rows].map(r => r.map(v => { let t = v == null ? '' : String(v); if (typeof v === 'string' && /^[=+\-@\t\r\n]/.test(t)) t = `'${t}`; return /[",\r\n]/.test(t) ? `"${t.replaceAll('"', '""')}"` : t; }).join(',')).join('\r\n')}\r\n`;
/** F10.1 — Tên dễ hiểu của các dịch vụ trong `/health`. */
export const SERVICES = { api: 'API', db: 'Database', ingestion: 'CV intake', llm: 'Language model', embedding: 'Meaning search model', vector_db: 'Search index', reranker: 'Re-reading model' };
