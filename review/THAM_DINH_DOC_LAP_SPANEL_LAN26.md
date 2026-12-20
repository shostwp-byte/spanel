# Thẩm định SPanel — Lần 26: tag `v1.5.0`

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** tag `v1.5.0` (annotated) → `5419987` (merge PR #89).
- **Phạm vi:** `28b0088..5419987`, tức từ chỗ lần 25 dừng ở `v1.4.1`. 89 file, +11 620 / −4 247. Hai tag mới:
  - **v1.4.2** (`33f1fa5`, PR #77–#82): sửa các mục của lần 25 (V1–V14, P3), bố cục trang Licensing.
  - **v1.5.0** (PR #83–#89): WordPress Staging + Push-to-Live, kiểm soát bảo mật PHP-FPM theo site (#83); chuyển dữ liệu trực tiếp qua SSH có ghim host key, backup lên Google Drive (#84); cổng CI pip-audit/Semgrep, CI helper chạy thật, +150 test hồi quy (#85); cô lập Job Queue theo chủ, cài PHP bất đồng bộ, đơn vị telemetry (#86); tách thêm 4 module `helper.d` và 6 module khỏi `App.jsx` (#87); chuẩn hoá i18n, +846 bản dịch (#88).
- **Đối chiếu quy tắc sửa (lần 14, mục 0):**
  - Không commit thẳng vào `main`, không force-push: **đạt**. `main` tiến thẳng từ `28b0088`, mọi commit first-parent đều là merge PR.
  - PR + CI xanh trước khi merge, tag cắt sau merge: **đạt**. PR #77–#89 đều xanh (23 pass, 1 skip). CI trên `main` sau merge xanh.
  - **Test gọi mã thật: đạt một phần.** CI mới có job chạy helper thật bằng root (V1, V2, purge FastCGI). Nhưng hai lỗi nặng nhất lần này nằm đúng ở chỗ test mock: test staging mock luôn hàm clone (X1), test PG/Redis vẫn `command_dry_run=True`, và job CI không tạo `/etc/spanel` 0750 như máy thật nên không thấy X2.
  - **Nhịp phát hành, ghi nhận lại:** 13 PR merge trong khoảng 2,5 giờ ngày 18/12; `v1.4.2` → `v1.5.0` cách nhau 1,5 giờ, trong đó có 2 tính năng lớn mới (staging, SSH migration + Drive).
- **Kiểm chứng:**
  - Chia 4 mảng, đọc diff từng mảng: (1) đối chiếu từng mục lần 25; (2) WP staging, bảo mật PHP, tách helper; (3) SSH migration, Google Drive, Job Queue, telemetry, CI; (4) frontend.
  - **Tách helper (#87):** so bằng script từng thân hàm. Trước: 285 hàm trong `spanel-helper.sh` + 129 trong `helper.d`. Sau: 414, mất 0, đổi 0, trùng 0. 231 nhánh `case` của dispatcher giữ nguyên. `bash -n` qua hết. Install, update, snapshot, rollback đều chép `helper.d/*.sh` theo glob.
  - **Tách `App.jsx` (#87):** 82 symbol rời `App.jsx`, đều được export từ module mới và import lại. Tập identifier không định nghĩa trước và sau giống hệt nhau.
  - **Frontend:** chép ra thư mục tạm, `npm install`, `npx vitest run` (19 file, 64/64 xanh), `npm run build` OK. Sinh lại `vi.js` từ `tools/i18n` khớp từng byte (3 950 key). 0 lệch placeholder `{x}`. Thử thêm một key thiếu: test độ phủ i18n báo đỏ đúng.
  - **pytest:** chạy trên Windows với Python 3.12: 948 pass, 7 fail, 10 skip. 7 lỗi đều ở test gọi bash/symlink/tải mạng/SQLite WAL, nhiều khả năng do môi trường Windows, chưa kiểm trên Linux. 157 test mới của PR-21/22/23 xanh hết.
  - Tự đọc lại mã cho X1, X2, X3, X9, X15.
  - **Chưa làm:** chưa chạy e2e, chưa thử trên VPS. X8, X11 và phần Redis 7 của Y7 là suy luận, có ghi rõ.
- **Ngày lập:** 20/12/2026 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

**Hai lỗi P1 của lần 25 đã đóng thật.** V1 bỏ hẳn khối `DO $$`, truyền tên và mật khẩu qua biến psql `-v` + `format(%I/%L)` + `\gexec`, charset mật khẩu loại `$ \ ' "` và khoảng trắng. V2 không còn ghi hay `chown` gì dưới `/home` bằng root. Trong 14 mục P2 của lần 25: 10 đóng, V7/V9/V11 đóng một phần, V13 đóng cho snapshot mới.

**Bản `v1.5.0` có 1 lỗi P1 mới, không phải leo quyền mà là hỏng dữ liệu site thật:**

- **X1:** tạo WordPress Staging theo đường mặc định (thư mục con trong cùng site) dùng lại **chính database của site thật**. Nó đổi `siteurl`/`home` của site thật thành `…/staging`, chạy `search-replace` trên DB thật, và ghi đè trạng thái WP Toolkit của site thật. Một cú bấm "Tạo staging" làm site production chuyển hướng sang `/staging`.

**Khuyến nghị:** chặn tạm nút/route `POST /api/wordpress-manager/instances/{id}/staging` cho đến khi vá X1. Máy nào đã có người bấm tạo staging: kiểm `siteurl`/`home` trong DB và mục `instances` của site trong toolkit state.

Hai fix của lần 25 sinh hồi quy mới: **X2** (Redis socket theo user không khởi động được trên máy cài thật, các site WP/Laravel trỏ vào socket sẽ lỗi 500) và **X3** (mật khẩu PostgreSQL chuyển từ stdin lên argv). Tổng cộng 14 mục P2, trong đó Google Drive backup và SSH migration mới chỉ chạy được một phần (X10–X13), và có một SSRF người dùng thường kích hoạt được (X9).

---

## 1. Đối chiếu lần 25

| Mục | Trạng thái | Ghi chú |
|---|---|---|
| **V1** chèn SQL/`\!` qua mật khẩu PG | **Đóng** | `helper.d/60-pg-redis.sh:10-17,59-92`; `services/pg_redis.py:41,188,254`. Tên DB/user khớp `^[a-z][a-z0-9_]{1,62}$` ở cả hai phía. Không còn đường chèn. Nhưng xem X3. |
| **V2** root ghi/`chown` theo symlink | **Đóng** | `60-pg-redis.sh:156-207`. `~/.redis` tạo bằng `runuser`, kiểm symlink và uid trước và sau. Cấu hình ghi vào `/etc/spanel/redis` bằng mktemp + mv. Nhưng xem X2. |
| **V3** cấp ACL lại đổi mật khẩu | Đóng | `pg_redis.py:334-354`: `rotate=False` trả mật khẩu cũ. |
| **V4** ACL theo người thao tác | Đóng | Cả Laravel và WP lấy user từ `site.owner_id`. |
| **V5** API Redis cho WP lỗi 500 | Đóng | `wordpress_manager.py:310,320`; ruff F821 đã vào CI. |
| **V6** mật khẩu Redis trên argv | Đóng với Redis | `60-pg-redis.sh:123-125` dùng `REDISCLI_AUTH`. Vẫn chưa có `hidepid`. Hồi quy phía PG: X3. |
| **V7** Redis dùng chung, `SCAN` lộ key | **Đóng một phần** | Đã chặn `scan`, `randomkey`. Chưa giới hạn bộ nhớ theo khách. Xem thêm Y7. |
| **V8** purge FastCGI không xoá gì | Đóng | Purge chạy qua helper bằng root, khớp host chính xác. CI có ca âm `shop.example.com.evil.com`. |
| **V9** Brotli/preset/cache mất khi sinh lại vhost | **Đóng một phần** | Cài mới thì giữ được. Lên bản từ cũ thì mất một lần: X14. |
| **V10** cảnh báo SSL không kêu với LE | Đóng | Đọc hạn qua helper `15-ssl.sh:141-162`. |
| **V11** PTY treo API | **Phần lớn đóng** | Non-blocking, hàng đợi có giới hạn, 3 phiên/user. Còn: Y3. |
| **V12** xoá user không dọn PG/Redis | Đóng | `teardown.py:210` → `pg_redis.teardown_owner_resources`. |
| **V13** snapshot thiếu `helper.d` | Đóng cho snapshot mới | Khôi phục snapshot làm trước `v1.4.2` vẫn để module `v1.5.0` cạnh dispatcher cũ (suy luận). |
| **V14** job quét mã độc kẹt "running" | Đóng | Đồng bộ từ kho của scanner. Tác dụng phụ: Y4. |
| P3 #1, #4, #6, #8, #9, #11, #14, #16–#22, mục 6 (Backups raw key) | Đóng | #14 đóng nhưng làm hỏng giao diện: X10. #11: `70-terminal-pty.sh:42-44` là code chết (hai nhánh như nhau). |
| P3 #2, #5, #7, #12 | Phần lớn đóng | #5: còn DNS rebinding giữa resolve và connect, chỉ admin dùng. #7: nhiều worker thì `dismiss_job` chỉ xoá bộ nhớ cục bộ (suy luận). #12: `bob` + `x_shop` trùng `bob_x` + `shop`, chỉ chặn tên, không chiếm được. |
| P3 #3 cảnh báo lặp | Đóng một phần | Mục `sent` bị dọn sau 24 giờ (`alert_webhooks.py:342`), nên scan nhiễm chưa xử lý vẫn báo lại mỗi ngày. |
| P3 #10 PTY xác thực lại / phiên treo | **Đóng một phần** | Xem Y2. |
| P3 #13 khoảng hở khi thay `helper.d` | Đóng một phần | Thư mục không còn biến mất, nhưng module mới vẫn cài trước dispatcher mới (`update.sh:2088-2110`). |
| P3 #15 cổng CI | Đóng một phần | Có F821, pip-audit strict. Bandit vẫn `-lll`, shellcheck vẫn `--severity=error`, `nginx -t` vẫn không thử `nginx.conf` thật. |

---

## 2. Phát hiện P1

### X1 — P1. Tạo staging trong cùng site ghi thẳng vào database và trạng thái của site thật

**Vị trí:** `backend/app/api/wordpress_manager.py:3422-3516` (`create_wordpress_staging`), `backend/app/services/wordpress_live.py:1376-1430, 1590-1640` (`execute_live_clone_or_sync`).

**Đây là đường mặc định.** `WpStagingCard` chỉ gửi `subpath`, nên staging luôn là `public_html/<subpath>` của chính site đó, tức `target_site = site`.

**Diễn biến:**

1. `wordpress_live.py:1376` tìm DB đích bằng `DatabaseAccount.website_id == target_site.id`. Vì đích là chính site, nó trả về **DB của site thật** (cài WP gắn DB với `website_id=site.id`, `wordpress_manager.py:1476`). Nhánh tạo DB mới không bao giờ chạy.
2. DB thật được export rồi import lại vào chính nó. Nếu import hỏng giữa chừng, bảng có thể đã bị drop. `_cleanup_created_clone_db` không làm gì vì `created_new_db_acc=False`.
3. `wp-config.php` của staging được ghi bằng thông tin đăng nhập DB thật.
4. `update_wp_db_option_direct` (dòng 1603, 1606) đặt `siteurl` và `home` của **DB thật** thành `https://domain/staging`.
5. `wp search-replace https://domain https://domain/staging --all-tables` (dòng 1614) chạy trên **DB thật**.
6. Kết quả: trang production chuyển hướng và trỏ link sang `/staging`. Tạo lần nữa thì thành `/staging/staging`.

**Trạng thái toolkit cũng hỏng.** Dòng 1640 `state["instances"][str(site.id)] = cloned_state` thay mục của site thật bằng bản có `subpath="staging"`. Lệnh `inst["staging"] = staging_meta` ở `wordpress_manager.py:3514` sau đó ghi vào dict cũ đã bị tách ra, nên metadata staging không được lưu:

- GET staging báo "không có staging"; Push-to-Live trả 404.
- Mọi thao tác WP Manager sau đó trên site thật đều chạy vào `public_html/staging`.

**Vì sao test không bắt:** `tests/test_pr20_wp_staging_and_php_security.py:125` mock `execute_live_clone_or_sync`. Hành động "clone" cùng site có sẵn từ trước (dòng 3062) cũng dùng chung lỗi DB này, nhưng staging biến nó thành đường mặc định.

**Sửa:**
- Đích cùng site hoặc thư mục con: luôn tạo DB mới cho đích, không dùng lại tài khoản DB của site.
- Không ghi đè `instances[site.id]` khi đích là chính site; lưu tên DB staging trong `staging_meta`.
- Thêm test tích hợp không mock hàm clone.

---

## 3. Phát hiện P2

### X2 — P2. Redis socket theo user không khởi động được trên máy cài thật (hồi quy từ fix V2)

**Vị trí:** `installer/files/spanel-redis@.service:7-9`, `helper.d/60-pg-redis.sh:183-184`; `/etc/spanel` được tạo `0750 root:spanel` ở `spanel-helper.sh:2673,2738,5056,5120`, `15-ssl.sh:38`, `20-dns.sh:148`, `30-mail.sh:971,1727`, `35-panel-snapshot-dr.sh:610`.

**Lỗi:** unit chạy `User=%i` và đọc `/etc/spanel/redis/%i.conf`. User của khách không thuộc nhóm `spanel` nên không đi qua được `/etc/spanel`. Quyền `0755` của `/etc/spanel/redis` và `0640 root:user` của file không giúp gì. `redis-server` thoát với "can't open config file".

**Hỏng im lặng:** `Type=simple`, nên `systemctl enable --now` vẫn trả 0. Helper, API và state đều báo socket đã bật. Redis Object Cache cho WP (mặc định `use_unix_socket=True`) và Laravel (ưu tiên socket) sau đó trỏ vào socket không tồn tại, site trả 500.

**Vì sao CI xanh:** trong job CI `/etc/spanel` chưa có sẵn, nên `install -d … /etc/spanel/redis` tạo thư mục cha với `0755`.

**Lên bản:** user đã bật socket từ `v1.4.x` không có `/etc/spanel/redis/<user>.conf`, `update.sh` không chuyển đổi, nên instance của họ chết ở lần restart kế tiếp.

**Sửa:** để cấu hình ở thư mục root sở hữu mà user đi qua được (ví dụ `/etc/spanel-redis/` 0755), hoặc dùng `LoadCredential=`. Sinh cấu hình cho user cũ trong `update.sh`. Dùng `Type=notify` (đã có `--supervised systemd`) để lỗi khởi động lộ ra. CI tạo sẵn `/etc/spanel` 0750 root:spanel.

### X3 — P2. Mật khẩu PostgreSQL lộ trên argv (hồi quy loại V6)

**Vị trí:** `helper.d/60-pg-redis.sh:71,88`: `runuser -u postgres -- psql … -v "pw=${pw}"`. Ở `v1.4.1` mật khẩu đi qua stdin.

**Hậu quả:** chưa có `hidepid`, nên PHP của bất kỳ khách nào quét `/proc/*/cmdline` đúng lúc khách khác tạo DB hoặc đổi mật khẩu PG sẽ đọc được mật khẩu đó.

**Sửa:** đưa `\set pw '<pw>'` vào stdin của psql trước khối SQL (an toàn vì charset đã loại `'` và `\`), hoặc trên PG ≥ 15 dùng biến môi trường + `\getenv`.

### X4 — P2. Push-to-Live dùng sai URL nguồn, URL staging còn lại trong nội dung site thật

**Vị trí:** `wordpress_live.py:1596-1598`. `src_url` ghép từ `site.domain` (site staging) với `inst['subpath']`, mà push truyền `inst` của site thật, tức subpath của site thật chứ không phải của staging.

- Staging cùng site: `src_url == dst_url`, `search-replace` bị bỏ qua.
- Staging khác site, site thật có subpath như `/blog`: `src_url` thành `stg.domain/blog`, không khớp gì.

Sau push có đồng bộ DB, `siteurl`/`home` được sửa nhưng nội dung bài, GUID và dữ liệu serialize của page builder vẫn trỏ về `/staging` hoặc domain staging. Xoá staging là các link này gãy.

**Sửa:** truyền tường minh URL staging (domain staging + subpath staging) làm URL nguồn.

### X5 — P2. Xoá staging không xoá thư mục staging

**Vị trí:** `wordpress_manager.py:3655-3672`. `delete_wordpress_staging` gọi `site-file-delete`, mà helper này từ chối xoá thư mục ("refusing to delete directory via site-file-delete"). Lời gọi dùng `check=False` và nuốt ngoại lệ bằng `pass`.

**Hậu quả:** giao diện báo thành công, nhưng `public_html/staging` vẫn truy cập công khai được và `wp-config.php` trong đó chứa thông tin DB (là DB thật, do X1). DB staging không bị drop; với staging khác site, mục toolkit của site đích cũng không bị gỡ.

**Sửa:** dùng `wordpress_live.purge_wp_directory` (đường xoá site), kiểm mã trả về, drop DB và `DatabaseAccount` của staging, gỡ mục instance của site đích.

### X6 — P2. Bản sao lưu trước push có thể chỉ có file trong khi DB thật bị ghi đè

**Vị trí:** `wordpress_live.py:1141-1206` (`create_live_snapshot_archive`). Dump DB lỗi chỉ ghi cảnh báo (dòng 1206). Tên DB rỗng hoặc không thuộc quyền thì bỏ qua dump mà không báo. Chỉ lỗi tar mới dừng push.

**Hậu quả:** push với `sync_database=true` có thể ghi đè DB production mà không có bản sao lưu DB, trong khi giao diện vẫn hiện "Auto Pre-Push Recovery Point". Lời gọi push (`wordpress_manager.py:3564`) cũng không truyền `php_ver`, nên `wp db export` chạy với `8.4` mặc định.

**Sửa:** khi `sync_database` bật, bắt buộc dump DB thành công (kích thước > 0), không thì huỷ push.

### X7 — P2. Thư mục staging có thể đè lên thư mục đang có

**Vị trí:** `wordpress_manager.py:3385` (`_STAGING_SUBPATH_RE`).

- Regex chấp nhận `wp-content`, `wp-admin`, `wp-includes` hoặc bất kỳ thư mục đang có nào (`shop`, app khác…). Bản clone giải nén cả cây WP đè lên, ghi đè `index.php`, `.htaccess`, `wp-config.php` của thứ đang ở đó.
- Không kiểm staging đang hoạt động. Tạo lần nữa thì tar của `public_html` chứa luôn `staging/` cũ, staging cũ bị lồng vào bản mới và mồ côi.

**Sửa:** cấm tên lõi WP và tên bắt đầu bằng dấu chấm, bắt buộc thư mục đích chưa tồn tại, từ chối tạo khi đã có staging.

### X8 — P2 (suy luận theo cơ chế PHP-FPM). "Bật lại hàm" theo site không có tác dụng khi bật hardening toàn cục

**Vị trí:** `helper.d/10-php-runtime.sh:175` ghi `disable_functions` toàn cục vào `/etc/php/X/fpm/conf.d/98-spanel-security.ini` (mặc định bật, chế độ strict). Pool ghi `php_admin_value[disable_functions]` ở dòng 920/922.

**Lỗi:** hàm đã bị tắt ở cấp master không bật lại được theo pool; cấp pool chỉ thêm vào danh sách. GET/PUT `/php-security` lại hiện danh sách tuỳ chỉnh như "đang hiệu lực", gây hiểu nhầm cho admin. Chỉ công tắc `open_basedir` và việc *thêm* hàm là có tác dụng.

**Sửa:** ghi rõ giới hạn này, hoặc phát hiện và cảnh báo, hoặc chuyển danh sách toàn cục từ `conf.d` của FPM sang mặc định theo pool.

### X9 — P2. Người dùng thường khiến panel gửi request tới URL tuỳ ý (SSRF) qua `token_uri` của Google Drive

**Vị trí:** `backend/app/services/backup_gdrive.py:100-114, 119-144`; gọi từ `backend/app/api/maintenance.py:1300-1340`.

**Ai kích hoạt được:** `create_sftp_target` không kiểm role, nên role `user` tạo được target `kind=gdrive`. `backup_remote.check()` chạy ngay và POST refresh token hoặc JWT tới `creds["token_uri"]`, lấy từ JSON của chính người dùng.

**Kiểm `https://` không đủ:** `urllib.request.urlopen` mặc định đi theo redirect, kể cả https → http, và đổi POST thành GET với 302/303. Với `token_uri=https://attacker/r` trả 302 về `http://169.254.169.254/…` hoặc dịch vụ nội bộ, panel sẽ gọi tới đó. Với phản hồi không phải 2xx, 250 byte đầu của body được trả lại trong lỗi HTTP 400 (dòng 113-114), nên đọc được một phần.

**Sửa:** bỏ qua `token_uri` trong JSON, cố định `oauth2.googleapis.com` (hoặc allowlist host); dùng opener không đi theo redirect. Endpoint S3 có cùng lỗ hổng nhưng có từ trước bản này.

### X10 — P2. Chuyển dữ liệu nguồn SFTP từ giao diện luôn thất bại (hồi quy từ fix P3 #14)

**Vị trí:** `backend/app/api/migration.py:916,944` truyền `payload.ssh_host_key_fingerprint or ""`; `ssh_migrate.py:126-130` (`connect_pinned_ssh`) báo lỗi khi chưa ghim fingerprint. `frontend/src/pages/Migration.jsx:311-316` không bao giờ gửi fingerprint, và không file frontend nào gọi `/migration/ssh/probe`, `/ssh/discover`, `/ssh/pull`.

**Hậu quả:** mọi lần chuyển SFTP từ giao diện đều lỗi "host_key_fingerprint is required". An toàn vì đóng khi lỗi, nhưng tính năng hỏng; tính năng SSH migration mới cũng không có giao diện.

**Sửa:** thêm bước probe và xác nhận fingerprint vào form Migration, có test cho luồng này.

### X11 — P2 (suy luận từ mã, chưa chạy). SSH migration chỉ nhập được nguồn cPanel

**Vị trí:** `backend/app/services/ssh_migrate.py:283-310`; `migration.py:171-179`.

Không có `remote_backup_dir`, nguồn DirectAdmin, FastPanel, BPanel, SPanel chỉ tạo `spanel-migrate-<acct>.tar.gz`, là tar của `/home/<acct>`: không có dump DB, mail hay metadata panel. `detect_archive_panel_type` rơi về `"cpanel"`, nên `cpanel_import` nhận một tarball home thô. Không có bộ nhập cho fastpanel, bpanel.

**Sửa:** gọi công cụ backup gốc của từng panel, hoặc giới hạn endpoint vào các trường hợp đã hỗ trợ và ghi rõ trong CHANGELOG.

### X12 — P2. Google Drive chỉ dùng được cho backup chạy tay

**Vị trí:**
- Backup theo lịch: `backend/app/services/backup_scheduler.py:67-71` chỉ rẽ nhánh `s3` và FTP. Target `gdrive` rơi vào `backup.upload_to_sftp` với host rỗng, nên mọi backup theo lịch lên Drive đều lỗi.
- Restore: `restore_sources.list_source` (`:332-361`), `fetch` (`:503-511`), `push` (`:421-436`) đều không có nhánh `gdrive`, rơi vào `_target_sftp` với host rỗng.
- Không có giao diện tạo target Drive (không có `gdrive` trong `frontend/src`).

**Sửa:** thêm nhánh `gdrive` ở cả bốn chỗ, kèm test tích hợp.

### X13 — P2. Tải về từ Google Drive nạp cả file vào RAM

**Vị trí:** `backup_gdrive.py:319-324`: `_http_request` gọi `resp.read()` cả body rồi `write_bytes`. `backup_verify` (`backup_verify.py:296,316`) tải bản backup nhiều GB qua đường này có thể làm backend hết bộ nhớ.

**Sửa:** ghi ra file theo từng khối (`shutil.copyfileobj`).

### X14 — P2. Lên bản từ cũ mất Brotli và preset Laravel một lần (V9 còn sót)

**Vị trí:** `backend/alembic/versions/website_perf_stack_columns.py`; `websites.py:369-380`; `nginx.py:1747-1754,1873-1878`.

Migration thêm `brotli_enabled` NOT NULL mặc định `false` và `fastcgi_cache_preset` mặc định `'wordpress'`, không lấy lại từ marker trong vhost. `_rewrite_website_vhost` truyền các giá trị này (False / 'wordpress', không phải None), nên nhánh dự phòng đọc marker trên đĩa (`if brotli_enabled is None`) không bao giờ chạy. Lần sinh lại vhost đầu tiên sau khi lên bản, mọi site đã bật Brotli hoặc bypass Laravel đều mất cấu hình đó. `fastcgi_cache_enabled` cho phép null nên trạng thái bật/tắt cache vẫn giữ được.

**Sửa:** backfill hai cột từ marker trong migration, hoặc cho hai cột nhận null để nhánh dự phòng chạy.

### X15 — P2. Tab Files trong Site Workspace liên tục quay về thư mục gốc (hồi quy trong phạm vi này)

**Vị trí:** `frontend/src/App.jsx:4013-4017` truyền `onSelectWebsiteId={nextId => { setSelectedWebsiteId(nextId); setFileAppId(''); setFileListPath(''); }}`, một hàm mới mỗi lần render. `frontend/src/pages/SiteWorkspace.jsx:70-74` có effect phụ thuộc `[site?.id, onSelectWebsiteId]` nên chạy lại mỗi lần App render. Ở `28b0088` prop này là `setSelectedWebsiteId` ổn định.

**Kịch bản:** mở `/domains/x` → Files → vào `public_html/wp-content`. `listFiles` đặt `fileListPath`, `request()` đổi trạng thái loading, App render lại, effect chạy và `fileListPath` về `''`. Danh sách vẫn hiện `wp-content`, nhưng breadcrumb, nút lên thư mục cha, Tạo thư mục / Tạo file / dán (`Files.jsx:741,749,775`) đều dùng thư mục gốc. Thư mục người dùng tạo "ở đây" rơi vào gốc site.

**Sửa:** bọc handler bằng `useCallback`, hoặc trong `SiteWorkspace` giữ id đã đồng bộ trong ref và chỉ gọi khi `site.id` đổi thật.

---

## 4. Test (quy tắc 3)

- **Tốt lên:** job CI mới chạy helper thật bằng root qua sudo, phủ V1 (ca từ chối + ca đúng), V2 (symlink), ACL NOPERM, purge FastCGI khớp host, loader `helper.d` strict. 32 hàm test trong `test_pr22_regression_suite.py` phần lớn gọi validator thật, chỉ 5 cái là grep mã nguồn. Cổng CI thật sự làm đỏ build: không có `continue-on-error`, Semgrep chạy `--error`.
- **Còn mock hoặc grep đúng chỗ có lỗi:**
  - Staging: test mock `execute_live_clone_or_sync` → bỏ lọt X1, X4, X5.
  - PG/Redis: `test_pg_redis_acl` vẫn `command_dry_run=True`; job CI không dựng `/etc/spanel` như máy thật → bỏ lọt X2.
  - PTY: test là grep chuỗi cộng `_write_pty_nonblocking(fd=-1, b"")`, không bao giờ chạm EAGAIN.
  - PR-21: test mock `_http_request`, không phủ scheduler, restore hay luồng SSH pull + import → bỏ lọt X10–X12.
  - Test FastCGI đơn vị chỉ phủ nhánh dự phòng `cache_dir=`.
- **Test âm trong CI có thể xanh sai lý do:** các ca "phải lỗi" (`ci.yml:633-700`, dạng `if helper …; then FAIL`) qua được nếu helper lỗi vì bất kỳ lý do gì. Nên kiểm thêm thông điệp lỗi.
- **Đề xuất:** mỗi tính năng ghi dữ liệu thật (staging, push, Drive theo lịch, SSH pull) cần ít nhất một test tích hợp không mock hàm chính.

---

## 5. Phát hiện P3

**Backend / helper:**

- **Y1.** Role PG mồ côi: `pg_db_create` (`60-pg-redis.sh:71-76`) — nếu `CREATE ROLE` thành công mà `CREATE DATABASE` lỗi, role ở lại; Python không ghi gì, mọi lần thử lại lỗi "role exists". Sửa: drop role khi lỗi.
- **Y2.** PTY bỏ qua được xác thực lại và idle timeout: `terminal.py:418-447` chỉ kiểm lại ở nhánh `TimeoutError` (30 giây không có tin nào), và `{"type":"ping"}` cũng reset `last_activity`. Client ping < 30 giây một lần không bao giờ bị kiểm lại hay cắt, kể cả khi đã bị khoá tài khoản hoặc thu hồi token. Sửa: kiểm theo thời gian trôi qua mỗi vòng, không tính `ping` là hoạt động.
- **Y3.** PTY đóng phiên chặn event loop tới ~3 giây: `_reap_pty_process` gọi `proc.wait(2)` rồi `wait(1)` đồng bộ (`terminal.py:96-114`). Sửa: `run_in_executor`.
- **Y4.** Job mã độc bị dismiss lại hiện ra: `api/malware.py:113` đồng bộ `jobs[:5]` mỗi lần gọi `/malware/jobs`, `sync_external_job` tạo lại mục `mlw-*` đã dismiss; mỗi lần đồng bộ scan nhiễm lại gọi `evaluate_proactive_thresholds`. Sửa: chỉ đồng bộ job còn chạy, nhớ các job đã dismiss, giữ tập scan_id đã cảnh báo lâu dài.
- **Y5.** Job kẹt "running" sau khi restart backend: `job_queue.py:331-337`; job `submit_job`/`track_job` đang chạy lúc restart ở lại "running" 24 giờ và `dismiss_job` từ chối vì chỉ `mlw-`, `bkp-`, `ext-` được coi là quá hạn. Sửa: đánh dấu lỗi khi khởi động.
- **Y6.** Cài PHP bất đồng bộ chưa được dùng: `maintenance.py:1660-1679` thêm `async_mode` nhưng frontend không gửi.
- **Y7.** (suy luận, Redis 7) ACL Redis dùng chung vẫn cho `FUNCTION FLUSH/DELETE/LOAD REPLACE` và `SCRIPT FLUSH` (không thuộc `@dangerous`/`@admin`). Một khách xoá hoặc thay thư viện function của khách khác; mã bị thay chạy với quyền key của nạn nhân khi họ `FCALL`. Sửa: thêm `-function -script|flush`.
- **Y8.** Telemetry theo user cũ đọc thành 0: `telemetry_history.py:305` ép `ram` = 0 và đọc cột `ram_mb` mới, bằng 0 với dòng cũ — tới 30 ngày lịch sử RAM theo user hiện 0 sau lên bản. Sửa: dùng `ram_sum` khi `ram_mb_sum` = 0.
- **Y9.** Upload Drive có thể báo thành công khi chưa xong: `backup_gdrive.py:278-311` bỏ qua header `Range` của 308; PUT cuối trả 308 thì vẫn trả `remote_file=name`. Không thử lại khi 5xx.
- **Y10.** Liệt kê Drive thiếu phân trang (`list_files`, `:204-239`, `pageSize=200`), retention bỏ sót file sau 200. `_ensure_subfolder` tạo thư mục ngay khi liệt kê. Query chỉ thoát `'`, không thoát `\` (chỉ ảnh hưởng Drive của chính người dùng).
- **Y11.** (suy luận) Chế độ service account xin scope `drive.file`: service account không có quota My Drive và `drive.file` không thấy thư mục người khác tạo rồi share. Upload có thể lỗi ngoài Shared Drive. Nên ghi rõ.
- **Y12.** SSH pull có thể lấy nhầm archive: `ssh_migrate.py:277` glob `*{acct}*`, kéo `ann` có thể lấy archive mới nhất của `joann`. Sửa: neo theo mẫu tên (`cpmove-{acct}.tar.gz`, `user.*.{acct}.tar*`).
- **Y13.** Đường tạm đoán trước trên máy nguồn: `ssh_migrate.py:284` dùng `/tmp/spanel-migrate-<acct>.tar.gz`; user cục bộ trên máy nguồn đặt sẵn symlink thì `tar -czf` bằng root đi theo. Hai lần kéo cùng account đè nhau. Sửa: `mktemp -d`. Cũng chưa kiểm dung lượng trước khi kéo và ghi đè archive trùng tên không báo.
- **Y14.** CI bỏ qua advisory `PYSEC-2026-2858` của paramiko 3.4.0 (`ci.yml:582`) trong khi paramiko giờ nói chuyện với máy nguồn không tin cậy. Cần xem lại advisory trước khi chấp nhận rủi ro.
- **Y15.** Rule Semgrep tự viết hẹp: chỉ khớp dạng đầy đủ, bỏ lọt `from subprocess import run` + `shell=True`, `asyncio.create_subprocess_shell`, `yaml.load(x, Loader=…)`.

**Staging / PHP:**

- **Y16.** File bảo mật pool đặt tên theo `pool_name` có kèm phiên bản PHP (`spanel-helper.sh:4919`, `10-php-runtime.sh:894`): đổi phiên bản PHP thì chính sách âm thầm về mặc định trong khi DB vẫn hiện giá trị tuỳ chỉnh. Xoá site không dọn `/etc/spanel/php-pool-security/*.env`; tạo lại site cùng user, cùng root, cùng phiên bản sẽ thừa hưởng `open_basedir` đang tắt.
- **Y17.** `enforce_user_database_limit` (`wordpress_manager.py:3464`) chạy trước khi biết có tạo DB không, nên user đã chạm giới hạn DB bị chặn tạo staging.
- **Y18.** Push luôn đặt `blog_public=1` (dòng 3615), ghi đè site thật đang cố ý noindex.
- **Y19.** `last_pushed_at` và `last_pre_push_snapshot` ghi vào dict `inst` đã bị tách (dòng 3622, hệ quả của X1), trả về trong response nhưng không lưu.
- **Y20.** Snapshot trước push của site gốc chứa luôn thư mục staging cùng site, gần gấp đôi dung lượng.
- **Y21.** `update_website_php_security` chỉ nhận `app_type` `wordpress`/`php`, từ chối Laravel và loại PHP khác. `root_path` None bị truyền thành chuỗi `"None"`.

**Frontend / i18n:**

- **Y22.** `Ssl.jsx:23-27,165-167`: chế độ khoá domain hiện `lockedDomain` nhưng mọi thao tác post vào `selectedWebsiteId`. Nếu `lockedDomain` không khớp site nào, nút cấp chứng chỉ nhắm vào site khác. Sửa: dùng `lockedSite.id`, tắt nút khi `lockedSite` null.
- **Y23.** `Modal.jsx:51-67`: effect phụ thuộc `onClose` và `busy`, mà nhiều chỗ truyền `onClose` inline. Modal cha render lại khi ConfirmDialog đang mở bên trên thì cha bị đẩy lên đỉnh stack, Esc đóng cha chứ không đóng confirm. Sửa: chỉ push khi `open` đổi, đọc callback qua ref.
- **Y24.** `WpStagingCard.jsx:56-61`: hộp xác nhận push luôn nói "sẽ tạo snapshot" kể cả khi bỏ chọn, và không cảnh báo Sync Database ghi đè đơn hàng/bình luận phát sinh từ lúc clone.
- **Y25.** "100% i18n" bỏ sót chữ Việt viết cứng ngoài `t()`: `Licensing.jsx` (viết lại trong PR #88) thêm 21 chuỗi Việt cứng (ví dụ dòng 32-38 `formatUptime`, "Đã sao chép"), người dùng tiếng Anh thấy tiếng Việt. Test độ phủ không bắt chuỗi ngoài `t()` và key dạng template literal (4 chỗ cũ: `AppInstaller.jsx:85`, `ProcessMonitor.jsx:41,45`, `ResellerSettings.jsx:94`).
- **Y26.** `gen_vi.py` dùng `merged.update`: `vi_part18.py` ghi đè 3 key trước với giá trị khác ("Not installed", "Endpoint" → "Địa chỉ kết nối", "Delete this backup schedule?" → "Xóa lịch sao lưu"), hai cái sau trái quy tắc giữ thuật ngữ hosting tiếng Anh. Sửa: báo lỗi khi trùng key khác giá trị.
- **Y27.** Dư sau khi tách `App.jsx`: import không dùng (`isChunkLoadError`, `tryReloadOnceForChunkError`, 12 hằng từ `appConstants`, vài hàm `fileHelpers`); `NotificationToast` nằm trong `BrandIcons.jsx`. `eslint.config.js` chỉ khớp `.js` nên ESLint 9 bỏ qua mọi file `.jsx`, vì vậy không cái nào bị phát hiện.

---

## 6. Lỗi cũ còn tồn (không phải hồi quy)

Chạy `no-undef` trên `App.jsx` cho cùng kết quả ở `28b0088`, `66eadce^` và `v1.5.0`:

- `loadMalwareScanStatus` (`App.jsx:1753`): bấm "Start ClamAV daemon" thành công xong ném `ReferenceError`, trạng thái không làm mới.
- `loadMailInfo` (`App.jsx:1957`), `applyMailDnsView` (`App.jsx:1998`): lưu catch-all và relay thành công xong ném lỗi.
- `newPackage` và các biến cùng loại trong `renderPackages` (code chết).
- `Sftp.jsx:146-156` dùng `selectedSftpTargetId`, `loadBackupJobs`, `listBackups` không định nghĩa.

Bật ESLint cho `.jsx` (Y27) sẽ bắt hết nhóm này.

---

## 7. Phần đã soát, không thấy lỗi

- **Tách helper (#87):** mất 0 / đổi 0 / trùng 0 hàm trên 414; dispatcher 231 nhánh giữ nguyên; thứ tự nạp module đúng (ngay sau `BACKUP_ROOT`, `SPANEL_DATA_DIR`); mỗi biến toàn cục chuyển đi chỉ gán một lần; install/update/snapshot/rollback chép đủ module mới.
- **Tách `App.jsx` (#87):** 82 symbol đều được export và import lại; 50 trang lazy đều import và render; 60 key `PAGE_ROUTES` đều được dùng. `ChunkErrorBoundary` không lặp reload vô hạn (một lần tự reload mỗi 15 giây, sau đó hiện màn "Page update available").
- **Phân quyền staging:** mọi endpoint staging đi qua `_get_accessible_website` (bắt buộc `site.owner_id == current_user.id`), kể cả `target_website_id` và đích đã lưu khi push. Không có đường chéo khách. Subpath qua hai regex, chặn `..`. Tham số tới helper là argv, không qua shell.
- **Bảo mật PHP theo site:** PUT chỉ admin; tên hàm đi qua whitelist ở cả Python và `case` bash; cờ chỉ `0|1`; file env ghi bằng mktemp + mv, root 0644, kiểm symlink, `require_managed_path`. Không chèn được dòng mới hay directive pool. Khách không tự đổi được `open_basedir`.
- **Alembic:** `website_php_security_columns` → `website_perf_stack_columns` → `user_ui_preferences`, một head, idempotent.
- **SSH migration:** không còn `AutoAddPolicy`; `_PinnedHostKeyPolicy` kiểm trước khi xác thực và từ chối pin rỗng; không nạp known_hosts, `look_for_keys=False`, `allow_agent=False`, so sánh bằng `hmac.compare_digest`. Dùng paramiko nên không chèn được option SSH; host khớp `^[A-Za-z0-9._:-]+$`; tên account qua regex + `shlex.quote`. `/ssh/probe|discover|pull` chỉ admin. Mật khẩu/khoá SSH chỉ nằm trong closure của job, không vào Redis hay log.
- **Thông tin Drive:** JSON lưu mã hoá Fernet trong `secret_key`; `SftpBackupTargetOut` không lộ `secret_key`/`password`. Người không phải admin chỉ thấy target của mình.
- **Job Queue:** list/get/dismiss đều kiểm chủ (`can_access_job`, index theo chủ lọc lại theo `owner_id`); không có endpoint huỷ; giới hạn theo chủ chỉ đẩy job đã xong. Không thấy đọc, đẩy hay dismiss chéo khách. RBAC telemetry: user chỉ thấy mình, reseller chỉ thấy khách của mình.
- **Frontend khác:** chỉ một `dangerouslySetInnerHTML` (thẻ `<style>` tĩnh ở `ProcessMonitor.jsx:283`); chuỗi locale có `<id>`, `<domain>` render dạng text. 40 selector mới trong `ui.css` đều được dùng. API và payload của `WpStagingCard` khớp backend.

---

## 8. Đề xuất cho bản vá kế tiếp (`v1.5.1`)

1. **Trước hết:** X1 — đích cùng site phải có DB riêng, không ghi đè `instances[site.id]`; thêm test tích hợp không mock. Gộp luôn X4, X5, X6, X7 vì cùng luồng staging.
2. X2 và X3 — hai hồi quy của fix lần 25: chuyển cấu hình Redis ra thư mục user đi qua được + `Type=notify` + chuyển đổi trong `update.sh`; đưa mật khẩu PG về stdin. Sửa job CI để dựng `/etc/spanel` 0750 như máy thật.
3. X9 — cố định host token Google, chặn redirect.
4. X10–X13 — hoặc làm đủ (giao diện fingerprint, nhánh `gdrive` cho lịch và restore, tải stream), hoặc ghi rõ trong CHANGELOG là chưa hỗ trợ.
5. X14 — backfill cột Brotli/preset trước khi nhiều máy lên bản.
6. X15 — `useCallback` cho `onSelectWebsiteId`.
7. Bật ESLint cho `.jsx` (Y27), sẽ lộ luôn nhóm lỗi mục 6.
