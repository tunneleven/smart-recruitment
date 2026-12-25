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
 * F6.5 — Trình bày lại CV: nhiều CV mất xuống dòng khi trích văn bản. Chỉ chia khối để
 * hiển thị, không thêm hay bớt ký tự, nên offset của trích dẫn không đổi.
 */
const HEAD = /^(?:(?:professional|career|executive|technical|work|core|key|computer|additional|other|skill|academic|educational|personal|relevant) )?(?:summary(?: of (?:skills|qualifications))?|profile|overview|objective|focus|background|experience|history|highlights|skills(?: (?:&|and) [a-z]+)?|qualifications|strengths|areas of expertise|expertise|education(?: and (?:training|coursework))?|training|certifications?|certificates|credentials|accomplishments|achievements|projects?|languages|interests|activities|awards)(?=[A-Z0-9[•]|\s*:?\s*$)/i;
const HEAD_VI = /^(?:tóm tắt|giới thiệu|mục tiêu(?: nghề nghiệp)?|kinh nghiệm(?: làm việc)?|học vấn|trình độ học vấn|kỹ năng|ngoại ngữ|chứng chỉ|dự án|hoạt động|sở thích)(?=\s*:?\s*$)/i;
const JOB = /\d{2}\/\d{4}\s?to\s?(?:\d{2}\/\d{4}|current|present)/gi;
const LIST = /skill|highlight|strength|expertise|qualification/i;
// Tên viết liền có chữ hoa ở giữa: không phải hai ý dính nhau.
const JOINED = /(?:Java|Type|Coffee|Action|Post|Power|Quick|Share|Git|Linked|Dev|Data|Map|Big|Cloud|Word|Sales|Mongo|Dynamo|Info|Web|One|You|Net|Open|Team|Auto|Red|Snow|Click|Hub|Quark|Photo|Face|Block|Load|Air|Pay|Work|Peach|Lab|Mat|Visual|People|Great|Light|Front|Back|Success|Service|Test|Smart|Key|Fire|Tensor|Elastic|Active)$/;
const LINKING = /(?:and|using|with|for|the|of|in|to|by|on|as|from|or|at|is|are)$/;

export function layout(text) {
  const blocks = []; let section = '', at = 0;
  const add = (kind, start, end) => { if (end > start) blocks.push({ kind, start, end }); };
  const items = (start, end, title) => {
    const s = text.slice(start, end), many = LIST.test(section); let from = 0;
    for (const m of s.matchAll(/[.;!?)](?=[A-Z][A-Za-z]*[ ,a-z])|[a-z]{3}(?=[A-Z][a-z]+[ ,:/&-])|[a-z]{3}(?=[A-Z][a-z]{2})|(?=[•●▪]|\*[A-Z])/g)) {
      const cut = m.index + m[0].length, before = s.slice(Math.max(0, cut - 14), cut);
      if (cut <= from || (/[a-z]$/.test(before) && (JOINED.test(before) || LINKING.test(before)))) continue;
      if (/\.$/.test(before) && /(?:\b[A-Z]|\b(?:Inc|Co|Ltd|Corp|Mr|Mrs|Ms|Dr|St|Sr|Jr|vs|etc))\.$/.test(before) && !many) continue;
      add('li', start + from, start + cut); from = cut;
    }
    const tail = s.slice(from).trim();
    add(title && tail.length < 80 && /,$/.test(tail) ? 'j' : from || s.trim().length > 200 || many ? 'li' : 'p', start + from, end);
  };
  for (const line of text.split(/(?<=\n)/)) {
    const body = line.replace(/\s+$/, ''), end = at + line.length; let start = at; at = end;
    const head = HEAD.exec(body) || HEAD_VI.exec(body);
    if (head && /^[A-ZĐÀ-Ỹ]/.test(head[0])) { section = head[0]; const whole = !body.slice(head[0].length).replace(/[\s:]/g, ''); add('h', start, whole ? end : start + head[0].length); if (whole) continue; start += head[0].length; }
    if (/^\s*[-•*●▪]\s/.test(text.slice(start, end))) { add('b', start, end); continue; }
    const jobs = [...text.slice(start, end).matchAll(JOB)];
    if (!jobs.length) { if (body.length > 160 || head) items(start, end); else add('p', start, end); continue; }
    if (jobs[0].index) items(start, start + jobs[0].index, true);
    jobs.forEach((m, i) => {
      const from = start + m.index, stop = i + 1 < jobs.length ? start + jobs[i + 1].index : end, rest = text.slice(from + m[0].length, stop);
      const place = /^.{3,140}?,\s?(?:[A-Z]{2}|\[[A-Z:0-9]+\])\s?,/.exec(rest);
      add('d', from, from + m[0].length); const cut = from + m[0].length + (place ? place[0].length : 0);
      add('j', from + m[0].length, cut); items(cut, stop, i + 1 < jobs.length);
    });
  }
  return blocks;
}

/**
 * F6.5 — Tô sáng trích dẫn trong CV. Offset của API đếm theo ký tự Unicode, nên cắt
 * trên mảng ký tự; đoạn chồng nhau được cắt tại mọi biên để thẻ không lồng sai.
 */
export function highlight(text, spans, rows, current) {
  const chars = Array.from(text), ok = new Set(rows.flatMap(r => quotes(r).map(q => `${r.req_id}\n${q}`)));
  const found = (spans || []).filter(s => Number.isInteger(s.start) && Number.isInteger(s.end) && s.start >= 0 && s.start < s.end && s.end <= chars.length && ok.has(`${s.req_id}\n${chars.slice(s.start, s.end).join('')}`));
  const units = []; { let u = 0; chars.forEach((c, i) => { units[u] = i; u += c.length; }); units[u] = chars.length; }
  const inside = (from, to) => {
    const cuts = [...new Set([from, to, ...found.flatMap(s => [s.start, s.end])])].filter(c => c >= from && c <= to).sort((a, b) => a - b);
    let html = '';
    for (let i = 0; i + 1 < cuts.length; i++) {
      const piece = esc(chars.slice(cuts[i], cuts[i + 1]).join('')).replace(/\[[A-Z]+(?::[A-Za-z0-9.-]+)*\]/g, '<span class="pii">$&</span>'), own = [...new Set(found.filter(s => s.start <= cuts[i] && cuts[i + 1] <= s.end).map(s => s.req_id))];
      const title = own.map(id => rows.find(r => r.req_id === id).requirement).join('; ');
      html += own.length ? `<mark data-act="req" data-v="${esc(own.includes(current) ? current : own[0])}" class="${own.includes(current) ? 'cur' : ''}" title="${esc(title)}">${piece}</mark>` : piece;
    }
    return html;
  };
  return layout(text).map(b => `<div class="c-${b.kind}">${b.kind === 'd' ? inside(units[b.start], units[b.end]).replace(/(\d)to(?=\d|[A-Z]|current|present)/i, '$1<span class="to">to</span>') : inside(units[b.start], units[b.end])}</div>`).join('');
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
