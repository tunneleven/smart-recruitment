# Spec M3 — Từ điển kỹ năng (Skill Taxonomy)

- **Chức năng:** F3.1–F3.4
- **Use case:** UC11
- **Phụ trách:** Hưng
- **Thư mục code:** `core/skills/`; dữ liệu `data/skills/skills.yaml`

## 1. Mục đích

Một nguồn chuẩn duy nhất cho tên kỹ năng, để CV và JD được so trên cùng `skill_id`, và để chấm khớp một phần qua quan hệ (Django thuộc Python).

## 2. Định dạng dữ liệu

```yaml
- skill_id: react            # snake_case, duy nhất, không đổi sau khi tạo
  name: React
  category: framework        # language | framework | library | database | cloud | devops | tool | concept | soft_skill | domain
  aliases: [ReactJS, React.js, React JS]
  parent_id: javascript      # null nếu không có
  related_ids: [vue, angular, nextjs]
  lang_aliases:              # tùy chọn, tên tiếng Việt
    vi: []
```

Ví dụ đầy đủ: `tests/fixtures/skills_seed.yaml`.

## 3. Nguồn xây từ điển

1. Danh sách tay khoảng 150–250 kỹ năng CNTT phổ biến (Hưng soạn).
2. Bổ sung từ trường kỹ năng của VietJobs (tin tuyển dụng tiếng Việt) và từ JD trong bộ dữ liệu tiếng Anh: đếm tần suất, lấy các tên xuất hiện ≥ 20 lần; agent tự gộp tên khớp từ điển (exact, synonym, fuzzy) làm alias, tên không khớp chỉ nằm trong file đề xuất (không có người duyệt, T25). Xem `docs/DATA.md` §3.
3. Thuật ngữ tiếng Việt (ví dụ "học máy" → `machine_learning`, "cơ sở dữ liệu" → `database`, "kiểm thử tự động" → `test_automation`) đưa vào `aliases`.

## 4. Chức năng

### F3.1 — Quản lý kỹ năng (P1)
- **Giao diện:** `add_skill`, `update_skill`, `delete_skill`, `list_skills(category=None)`, nạp/ghi YAML; trang Admin trong UI và endpoint `/skills`.
- **Kiểm tra:** `skill_id` duy nhất, đúng regex `^[a-z0-9_+#.]+$`; `category` thuộc danh sách; `parent_id`, `related_ids` phải tồn tại; không có chu trình cha–con.
- **AC:**
  - AC3.1.1 Thêm `skill_id` trùng → lỗi `duplicate_skill_id`.
  - AC3.1.2 `parent_id` không tồn tại → lỗi `unknown_parent`.
  - AC3.1.3 Tạo chu trình A→B→A → lỗi `cycle_detected`.
  - AC3.1.4 Xóa kỹ năng đang được JDRequirement dùng → lỗi `skill_in_use`, trừ khi truyền `force=true` (khi đó yêu cầu đó về `skill_id=null`).
  - AC3.1.5 Nạp `skills_seed.yaml` rồi ghi lại cho file tương đương (round-trip).

### F3.2 — Quản lý từ đồng nghĩa (P1)
- **Quy tắc:** alias so không phân biệt hoa thường; một alias chỉ thuộc một kỹ năng; alias không được trùng `name` của kỹ năng khác.
- **AC:**
  - AC3.2.1 Thêm alias "React.js" cho `vue` khi đã thuộc `react` → lỗi `alias_conflict`.
  - AC3.2.2 Tra cứu "reactjs" trả `react`.

### F3.3 — Quan hệ kỹ năng (P2)
- **Đầu ra:** đồ thị (networkx hoặc dict) phục vụ: `is_related(a, b) -> "same" | "child" | "parent" | "sibling" | "related" | None`.
- **Dùng ở:** F6.3 (khớp qua quan hệ), gợi ý cho rubric mức 1 (kỹ năng liên quan gần).
- **AC:**
  - AC3.3.1 `is_related("django", "python") == "child"`.
  - AC3.3.2 `is_related("vue", "react") == "related"` khi có trong `related_ids` (quan hệ đối xứng).
  - AC3.3.3 Hai kỹ năng cùng cha → `"sibling"`.

### F3.4 — Gợi ý kỹ năng mới (P3)
- **Đầu vào:** log chuẩn hóa F2.3 (tên không khớp). **Đầu ra:** danh sách `{raw, count, example_cv_ids, suggested_parent}` sắp theo `count`, gom các biến thể gần nhau (rapidfuzz ≥ 90).
- **AC:** AC3.4.1 Log có "Svelte" 5 lần, "SvelteJS" 2 lần → một đề xuất `count=7`.
