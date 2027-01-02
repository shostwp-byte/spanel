# Thẩm định SPanel — Lần 29: tag `v1.6.1`

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** tag `v1.6.1` → `36eecee` (merge PR #114)
- **Phạm vi:** `a482ea5..36eecee`, từ chỗ lần 28 dừng ở `v1.6.0`. 10 file, +166 / −15.
  - **PR #113:** nút "Optimize & Repair DB" của WordPress chạy thẳng qua MariaDB thay cho WP-CLI; tắt cảnh báo `open_basedir` của `wp-site`.
  - **PR #114:** đổi số phiên bản và changelog.
- **Quy tắc sửa:**
  - `main` tiến thẳng từ `a482ea5`, không force-push: **đạt**.
  - PR + CI xanh: **đạt**. #113 và #114 đều 25 pass, 1 skip.
  - Tag: ra bản vá mới, `v1.6.0` vẫn trỏ `a482ea5`: **đạt** (đúng đề xuất số 6 của lần 28).
  - Test gọi mã thật: **chưa đạt**. Test mới của PR #113 không hề chạy, xem B2.
- **Kiểm chứng:**
  - Đọc toàn bộ diff và các hàm liên quan.
  - **PoC tự viết**, gọi route `execute_wp_tool` và hàm `optimize_database` thật, thay `_run_sql` bằng bản mô phỏng (có tôn trọng `LIMIT` trong câu SQL).
  - Chạy WP-CLI 2.12.0 thật trên PHP 8.3 với `wp-config.php` lỗi cú pháp, so `log_errors=1` với `log_errors=0`.
  - **pytest** (Windows, Python 3.12): 8 test đỏ, đúng 8 test đó cũng đỏ trên `v1.6.0` (gọi helper bash hoặc module `pwd`, phụ thuộc Linux). Khi chia bộ test thành 4 tiến trình song song có thêm 9 test đỏ; chạy lại các file đó trên `v1.6.1` thì cả 9 đều qua.
  - **Chưa làm:** chưa chạy `OPTIMIZE TABLE` trên MariaDB thật, chưa thử trên VPS Linux. Frontend không đổi nên không chạy lại.
- **Ngày lập:** 02/01/2027 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

Không có lỗi P1 mới. Hướng sửa đúng: chạy `OPTIMIZE` qua backend database là hợp lý, `open_basedir` vẫn được giữ, và chỉ đụng tới database thuộc chủ của site.

**Có 2 mục P2:**

- **B1:** nút tối ưu báo thành công cả khi MariaDB lỗi, hoặc khi nó tối ưu nhầm database khác với database site đang dùng.
- **B2:** test đi kèm bị thụt vào trong một hàm khác nên pytest không thấy. Đưa ra đúng chỗ thì test đó lỗi.

**A1 (P1), A2, A3 của lần 28 vẫn còn nguyên.** Các file liên quan không đổi trong bản này. Khuyến nghị của lần 28 giữ nguyên: chưa bật addon Docker/Applications cho khách trên máy dùng chung cho tới khi A1 được sửa.

---

## 1. Đối chiếu lần 28

| Mục | Trạng thái | Ghi chú |
|---|---|---|
| **A1** (P1) output của "Run Command" dồn vào RAM panel | **Còn mở** | `shell.py`, `site_apps.py` không đổi |
| **A2** (P2) Push-to-Live xoá cấu hình Redis viết tay | **Còn mở** | `wordpress_live.py` không đổi |
| **A3** (P2) bind domain đổi site WordPress, gỡ ra thành Static | **Còn mở** | `api/site_apps.py`, frontend không đổi |
| **P3-1 … P3-12** | **Còn mở** | PR #113 không đụng tới các đoạn mã này |
| Không dời tag đã công bố | **Đạt** | |

---

## 2. Phát hiện P2

### B1 — P2. "Optimize DB" báo thành công khi không tối ưu được, hoặc tối ưu nhầm database

**Vị trí:** `backend/app/api/wordpress_manager.py:2934-2956`; `backend/app/services/mariadb.py:663`, `:689-698`; `backend/app/services/wordpress_live.py:508-518`.

**Lỗi:**
- `optimize_database` chạy SQL với `check=False`, bỏ qua mã trả về, rồi trả về **số câu lệnh đã soạn**, không phải số bảng đã tối ưu. Bước lấy danh sách bảng cũng `check=False`: không kết nối được thì coi như database rỗng.
- Vì vậy khối `try/except` mới trong route không bắt được lỗi nào của `mysql` trên máy cục bộ.
- `resolve_owned_wp_database` khi không tìm thấy `DB_NAME` trong danh sách database của chủ site thì **lùi về database cũ nhất gắn với site**. Route không so lại tên. Nhánh WP-CLI phía sau (đọc đúng `wp-config.php`) không được dùng tới.

**Đã chạy, qua route thật:**

| Tình huống | Kết quả trả cho khách |
|---|---|
| Không kết nối được MariaDB | 200: "Đã tối ưu hóa (Optimize) 0 bảng…" |
| Lệnh `OPTIMIZE` trả lỗi (mã thoát 1) | 200: "Đã tối ưu hóa (Optimize) **14** bảng…" |
| `wp-config.php` dùng `external_db` ở máy khác, site còn gắn `ftil286_old` | 200: "Đã tối ưu hóa 14 bảng (`ftil286_old`)". Database thật của site không được đụng tới |

**So với trước:** `v1.6.0` dùng WP-CLI, lỗi thì trả 400 và luôn nhắm đúng database trong `wp-config.php`. Phần `check=False` có từ trước ở nút Optimize của trang Databases, nay lan sang WordPress.

**Hậu quả:** không mất dữ liệu. Khách và người hỗ trợ tin là đã tối ưu trong khi chưa.

**Sửa:**
- `optimize_database`: kiểm mã trả về của cả hai câu SQL và báo lỗi. `OPTIMIZE TABLE` có thể báo lỗi từng bảng trong cột `Msg_type` mà lệnh vẫn thoát 0, nên cần đọc cột này và chỉ đếm bảng thành công.
- Route: chỉ dùng backend trực tiếp khi `db_acc.db_name` trùng `DB_NAME` trong `wp-config.php`. Không trùng thì đi nhánh WP-CLI như cũ.
- Test: `_run_sql` trả mã 1, khẳng định route trả lỗi; `DB_NAME` không thuộc panel, khẳng định không gọi backend.

### B2 — P2. Test mới không chạy, và chạy thì lỗi

**Vị trí:** `tests/test_wordpress_manager.py:894`.

**Lỗi:**
- `test_optimize_db_uses_native_backend_and_filters_open_basedir_warnings(self)` được chèn sau hàm cấp module `test_fast_instance_list_cache_and_no_missing_file_subprocesses()` (dòng 754), thụt 4 dấu cách. Python hiểu nó là **hàm lồng bên trong** hàm đó, không phải phương thức của lớp `WordPressManagerOverhaulTests`. Không ai gọi nó.
- `pytest --collect-only` cho file này liệt kê 13 test, không có test mới.
- Đưa test ra đúng vị trí rồi chạy: **lỗi** `NOT NULL constraint failed: database_accounts.db_password`. Dữ liệu mẫu thiếu `db_password`.

**Hậu quả:** CI xanh không nói lên gì về PR #113. Toàn bộ thay đổi của bản này chưa có test nào phủ.

**Sửa:**
- Chuyển test vào lớp `WordPressManagerOverhaulTests` và thêm `db_password="x"`.
- Trước khi mở PR, chạy riêng test mới theo tên (`pytest -k optimize_db`) và xem nó có được thu thập không.

---

## 3. Phát hiện P3

- **P3-1. "Tối đa 200 bảng" thực tế là 40 (cục bộ) và 30 (remote).** `mariadb.py:695` đổi `[:30]` thành `[:200]`, nhưng danh sách lấy từ `get_database_tables_breakdown`, câu SQL có `LIMIT 40` (`:661`). Đã chạy với 120 bảng: 40 câu `OPTIMIZE`. `remote_mysql.py:568` vẫn `[:30]`. Changelog ghi 200 cho cả hai. Trước đây WP-CLI làm mọi bảng. Các bảng được chọn là bảng lớn nhất nên ảnh hưởng thấp. Sửa: dùng truy vấn riêng lấy tên bảng, không dùng hàm của giao diện thống kê.
- **P3-2. Nút vẫn ghi "Optimize & Repair DB" nhưng không còn sửa bảng.** `WordPressManager.jsx:3104`. Nhánh mới trả về trước khi tới `wp db repair`. Sửa: đổi nhãn, hoặc thêm `REPAIR TABLE` cho bảng MyISAM/Aria.
- **P3-3. `log_errors=0` làm mất luôn lỗi nghiêm trọng của PHP.** `spanel-helper.sh:6490-6491`, áp dụng cho **mọi** lệnh `wp-site`. Đã chạy WP-CLI thật với `wp-config.php` thiếu dấu `;`: `log_errors=1` in `PHP Parse error: syntax error…`; `log_errors=0` in rỗng, mã thoát 255. Panel khi đó chỉ báo "… failed", không có nguyên nhân. Sửa: giữ `log_errors=1`, vì `_require_wp_cli_ok` đã lọc dòng cảnh báo; hoặc đặt `error_reporting` bỏ `E_WARNING`/`E_NOTICE`/`E_DEPRECATED`.
- **P3-4. Bộ lọc bỏ mất lý do thật của WP-CLI.** `wordpress_manager.py:627-644`: có dòng `Error:` thì chỉ giữ dòng đó, và dòng `Warning:` (của WP-CLI, không phải của PHP) cũng bị loại. WP-CLI thường ghi lý do ở `Warning:` rồi mới tới `Error:` chung chung. Đã chạy qua hàm với chuỗi mẫu `Warning: nosuch: Couldn't find 'nosuch'…` + `Error: No plugins installed.`: khách chỉ thấy "Error: No plugins installed.". Hàm này dùng cho cập nhật plugin, theme, core và search-replace. Sửa: chỉ loại `PHP Warning:` / `PHP Notice:` / `PHP Deprecated:`.
- **P3-5. Không ghi nhật ký và không cập nhật dung lượng.** Nút cùng chức năng ở trang Databases (`resources.py:572-574`) gọi `collect_and_enforce_mysql_quotas`, `forget_user_storage` và `log_action`. Đường WordPress bỏ qua cả ba, nên dung lượng hiển thị chưa giảm ngay sau khi tối ưu. Sửa: dùng chung một hàm.

---

## 4. Phần đã soát, không thấy lỗi

- **Phân quyền:** route vẫn qua `_get_accessible_website`. Database được chọn luôn thuộc `site.owner_id`, không phải database hệ thống. Khách sửa `DB_NAME` trong `wp-config.php` thành tên database của người khác không có tác dụng.
- **SQL:** tên database và tên bảng đều qua kiểm ký tự và được bọc dấu.
- **`open_basedir` của `wp-site`:** giữ nguyên ở cả `WP_CLI_PHP_ARGS` lẫn tham số dòng lệnh.
- **Phiên bản:** `VERSION`, `version.py`, `install.sh`, `installer/install.sh`, README đều là 1.6.1.

---

## 5. Đề xuất cho bản kế tiếp

1. **A1 của lần 28 trước tiên.** Đây là lỗi P1 duy nhất đang mở.
2. **B2 rồi B1:** đưa test về đúng chỗ, sau đó sửa phần báo lỗi và chọn database.
3. **P3-3, P3-4:** sửa nhỏ, nên đi cùng B1 vì chung mục đích hiện đúng nguyên nhân lỗi.
4. **A2, A3** của lần 28.
5. **CI:** thêm kiểm tra chặn hàm `test_*` nằm lồng trong hàm khác, để không lặp lại B2.
