# Thẩm định SPanel — Lần 22: `main` = tag `v1.0.12` (PR #36, #37)

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** `origin/main` @ `4a7455c`. Tag `v1.0.12` (annotated) trỏ đúng commit này.
- **Phạm vi:** `db15ef7..4a7455c` (từ chỗ lần 21 dừng). Gồm 7 commit, 16 file, +556 / −107:
  - **PR #36** (`fix/round21`): sửa R1–R4 của lần 21, mỗi mục một commit.
  - **PR #37** (`release/1.0.12`): CHANGELOG, đổi số phiên bản.
- **Đối chiếu quy tắc sửa (lần 14, mục 0):**
  - Mỗi mục một commit, không commit thẳng vào `main`: **đạt**. `git show --stat` từng commit chỉ chạm file liên quan, không xoá lớn ngoài dự kiến.
  - Đi qua PR, CI xanh trước khi merge: **đạt** (run `45829870439`, `45834226194`, sau merge `45830489420`, `45834868710`).
  - Tag mới, không dời tag cũ: **đạt**. `v1.0.11` vẫn ở `08ff668`. Không có force-push: `main` tiến thẳng từ `db15ef7`.
  - Test gọi mã thật: **đạt**. Test R1 đọc lại bằng session mới (`verify_db`), đúng như lần 21 đề nghị. Không có test grep chuỗi.
- **Kiểm chứng:**
  - Đọc toàn bộ diff `websites.py`, `users.py`, `mariadb.py`, `spanel-helper.sh` và test round 21.
  - Lần theo: cả hai đường đổi chủ website (`PATCH /websites/{id}` và `POST /websites/{id}/transfer-owner`), nơi frontend gọi từng đường, `delete_user` → `teardown.purge_owned_resources` / `mail.delete_for_owner`, mọi chỗ gọi `enforce_db_user_resource_limits`.
  - **Chưa chạy pytest** tại máy (thiếu Python/fastapi). **Chưa thử trên VPS.**
- **Ngày lập:** 03/12/2026 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

**`v1.0.12` đóng đủ 4/4 mục của lần 21.** R1 giờ lưu trạng thái xuống DB và test đã kiểm đúng chỗ. R2 lấy khoá mọi site trước khi xoá. R4 dồn ngân sách kết nối về `localhost`.

**Có 1 lỗi P1 cũ, lần này mới phát hiện (T1).** Đường "Gán tên miền cho user" (`PATCH /websites/{id}` với `owner_id`) chỉ chuyển file và dòng `Website`. Database, tài khoản SFTP, mail và DNS của site vẫn thuộc chủ cũ. Hậu quả:

- Chủ cũ vẫn quản lý được DB của site giờ thuộc chủ mới.
- **Xoá account chủ cũ sẽ `DROP DATABASE` của site chủ mới** và xoá luôn mail domain của site đó.

Đây là chuỗi thao tác bình thường của reseller (chuyển site cho khách mới, rồi xoá khách cũ).

**Cần sửa trước bản vá kế tiếp:** T1 (P1). T2 là P3, nên sửa cùng T1 vì cùng một hàm.

---

## 1. Đối chiếu lần 21

| Mục | Kết luận | Ghi chú |
|---|---|---|
| R1 Rollback đổi chủ không lưu DB | **Đạt** | Cả `update_website` và `_transfer_website_owner_locked`: khi chuyển file về thất bại (hoặc `old_linux_user` rỗng), đặt `owner_id`, `root_path`, `linux_user` và `NodejsInstance.owner_id` theo chủ mới rồi `db.commit()`. Lỗi commit được ghi log và đưa vào thông báo. Nhánh chuyển về thành công gọi `db.rollback()`. Test dùng session mới để đọc lại, kiểm cả hai đường. Còn sót ở mức P3: T2 |
| R2 `delete_user` không lấy khoá | **Đạt** | `ExitStack` lấy `site_operation_lock` của mọi site theo `Website.id` tăng dần, **trước** khi kiểm hay xoá gì. Site nào bận thì `_acquire_deploy_lock` ném 409, các khoá đã lấy được trả lại, chưa xoá gì. Khoá giữ đến sau `db.commit()`. `_delete_owned_website` không tự lấy khoá nên không bị tự chặn |
| R3 Dấu `.applied` | **Đạt (ghi chú)** | Có comment nêu rõ phạm vi bảo đảm của dấu, đúng như đề nghị |
| R4 9 kết nối mỗi host | **Đạt** | Chia theo trọng số: 25 ⇒ 17 / 6 / 2, 8 ⇒ 5 / 2 / 1. `preserve_existing` giờ so **theo từng host**. Nâng cấp từ 1.0.11 (đang 9/9/9) không bị kẹt ở 9: `collect_and_enforce_mysql_quotas` áp lại mỗi user một lần sau khi panel khởi động, với `preserve_existing=False`. Ghi chú nhỏ ở T3 |

---

## 2. Phát hiện

### T1 — P1. Đổi chủ qua `PATCH /websites/{id}` bỏ lại DB, SFTP, mail, DNS ở chủ cũ. Xoá chủ cũ thì mất DB của chủ mới
`backend/app/api/websites.py` `update_website`, nhánh `if payload.owner_id is not None` (dòng ≈ 1489–1627). Frontend gọi tại `frontend/src/App.jsx:2474` (nút "Assign domain to user").

Có **hai** đường đổi chủ website, làm việc khác nhau:

| | `POST /transfer-owner` (`Websites.jsx:932`) | `PATCH /websites/{id}` `owner_id` (`App.jsx:2474`) |
|---|---|---|
| Chuyển file sang `/home/<chủ mới>/` | Có | Có |
| `Website.owner_id`, `NodejsInstance.owner_id` | Có | Có |
| `DatabaseAccount.owner_id` | Có | **Không** |
| `SftpAccount` (chủ + `chroot_path`) | Có | **Không** (chroot vẫn trỏ đường dẫn cũ, giờ không còn) |
| `SiteApp`, `DnsZone`, `MailDomain`, `MailAccount` | Có | **Không** |
| Chuyển maildir (`move_domain_maildirs`) | Có | **Không** |
| Kiểm quota mailbox của chủ mới | Có | Không |

**Hậu quả** (site `a.com` của khách A, gán cho khách B qua PATCH):

1. **Mất dữ liệu của tenant khác.** Sau đó reseller xoá account A:
   - `delete_user` → `teardown.purge_owned_resources(db, A.id)` → `purge_owner_databases` lấy mọi `DatabaseAccount` có `owner_id == A`, **kể cả DB của `a.com`**, rồi `drop_database_record`. Site `a.com` của B mất DB.
   - `mail.delete_for_owner(db, A)` xoá các dòng `MailDomain` / `MailAccount` của `a.com` (vẫn mang `owner_id == A`) và gỡ webmail host của domain đó.
   - `purge_owner_sftp_accounts` xoá tài khoản SFTP gắn với site của B.
2. **Lệch quyền.** Trong lúc A còn tồn tại, A vẫn thấy và quản lý DB của `a.com`: đổi mật khẩu, export, phpMyAdmin. A có thể sửa bảng `wp_users` để chèn admin vào site giờ thuộc B. B không quản lý được DB, SFTP hay mail của site mình.
3. **Mail thất lạc.** Maildir vẫn ở `/home/A/mail/a.com`. Xoá A thì `delete_panel_user` xoá luôn cả home, kèm thư của domain B đang dùng.

Lỗi này có từ trước (`update_website` chưa bao giờ chuyển các bản ghi liên quan), không do PR #36 gây ra. Các lần trước chỉ soát nhánh rollback của đường này nên chưa thấy.

**Đề xuất:**
- Tách phần chuyển bản ghi liên quan trong `_transfer_website_owner_locked` (DB, SFTP, SiteApp, DNS, mail, maildir, kiểm quota mailbox) ra một hàm dùng chung, ví dụ `_reassign_site_records(db, website, target_owner, old_linux_user, new_linux_user)`.
- Cách gọn hơn: cho nhánh `owner_id` của `update_website` gọi thẳng `_transfer_website_owner_locked` (đã giữ khoá ở `update_website`), để chỉ còn một đường đổi chủ.
- **Dọn dữ liệu đã lệch trên máy đang chạy:** thêm bước trong `update.sh` (hoặc migration) tìm `DatabaseAccount` / `SftpAccount` / `MailDomain` / `MailAccount` có `website_id` (hoặc domain) thuộc một `Website` mà `owner_id` khác, rồi gán lại theo chủ của website. Cần làm **trước** khi ai đó xoá account chủ cũ.
- **Test:** tạo A, B, site của A có DB + mail; `PATCH owner_id = B`; đọc lại bằng session mới ⇒ `DatabaseAccount.owner_id == B`. Sau đó `DELETE /users/A` ⇒ DB của site vẫn còn (fake `drop_database_record` không được gọi với DB đó).

### T2 — P3. Nhánh "chuyển về thất bại" của R1 chưa đồng bộ hết
`websites.py` `update_website` (≈ 1607) và `_transfer_website_owner_locked` (≈ 2586).

DB và đĩa giờ đã khớp nhau ở `owner_id` / `root_path` / `linux_user`. Nhưng còn hai chỗ chưa theo:

- **`update_website`:** nhánh này không ghi lại vhost và không resync worker. Nếu lỗi xảy ra ở `waf.sync_website_rules` (ngay sau khi chuyển file, trước `_rewrite_website_vhost`), vhost vẫn trỏ `old_root_path` (đã không còn) và pool PHP-FPM của user cũ. Site trả 404/502 cho đến lần ghi vhost sau. Nên gọi `_rewrite_website_vhost(website, root_path=new_root_path, linux_user=new_linux_user, …)` và `_resync_site_workers` (bọc try, lỗi thì thêm vào `rollback_notes`) trước `db.commit()`.
- **`_transfer_website_owner_locked`:** sau `db.rollback()`, nhánh này chỉ đặt lại `Website` và `NodejsInstance`. `DatabaseAccount`, `SftpAccount`, mail, DNS quay về chủ cũ, nên rơi đúng vào tình trạng của T1 (xoá chủ cũ ⇒ mất DB của site). Đường này hiếm (phải lỗi cả lúc chuyển đi lẫn chuyển về). Khi có hàm dùng chung của T1 thì gọi luôn ở đây.

### T3 — Ghi chú. `_per_host_connection_limits` với tổng ≤ 3
`mariadb.py` `_per_host_connection_limits`: khi `total <= 3` thì trả 1 cho mỗi host, tức tổng 3 dù yêu cầu là 1 hoặc 2. Hiện không có chỗ nào gọi với giá trị dưới 8, nên không ảnh hưởng. Có thể ghi rõ trong docstring.

---

## 3. Đề xuất cho bản vá `v1.0.13`

1. **T1:** gộp hai đường đổi chủ về một. Chuyển cả DB, SFTP, SiteApp, DNS, mail, maildir theo chủ mới. Thêm bước dọn dữ liệu đã lệch khi cập nhật. Test xoá chủ cũ không làm mất DB của chủ mới.
2. **T2:** cùng lúc với T1: nhánh chuyển về thất bại ghi lại vhost, resync worker và chuyển bản ghi liên quan.
3. T3: tuỳ chọn.
