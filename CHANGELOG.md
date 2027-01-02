# Changelog — SPanel

Mọi thay đổi, bản vá bảo mật, tối ưu hiệu năng và tính năng mới của **SPanel** ([https://github.com/shostwp-byte/spanel](https://github.com/shostwp-byte/spanel)) được ghi nhận tại tài liệu này.

---

## [v1.6.2] — 2027-01-02

Bản vá bảo mật, độ ổn định và trải nghiệm 3 tầng (**Admin · Reseller · End User**) khắc phục triệt để 100% các phát hiện **P0**, **P1** và các lỗi **P2** liên quan từ đợt kiểm toán toàn diện `v1.6.1` ([PR #115](https://github.com/shostwp-byte/spanel/pull/115), [PR #116](https://github.com/shostwp-byte/spanel/pull/116), [PR #117](https://github.com/shostwp-byte/spanel/pull/117), [PR #118](https://github.com/shostwp-byte/spanel/pull/118)):

### 🛡️ Bảo mật & Cô lập Đặc quyền (`PR #115`, `PR #116`)
- **Chặn leo thang `root` qua Docker Compose (`spanel-helper.sh`, `compose.py`):**
  - Viết lại `ensure_compose_bind_dirs` (`ensure_compose_bind_dir_safe` + `verify_compose_bind_mounts`) dùng Python `O_RDONLY | O_DIRECTORY | O_NOFOLLOW` duyệt từng phân đoạn từ `/home/<user>/apps/<app>` và `os.fchown`/`os.fchmod` trên fd mở; gắn `ExecStartPre` gọi `site-app-verify-binds` trước mỗi lần `docker compose up`.
  - Bắt buộc ép `entry["user"] = f"{uid}:{gid}"` cho mọi service có bind-mount; với service không bind-mount chỉ chấp nhận `uid[:gid]` nguyên dương (`uid > 0`, `gid > 0`), chặn tuyệt đối `root:root`, `root:0`, `00`, `:0`, `1000:0`.
- **Chống TOCTOU, Zip-Bomb & cô lập `wp-site` (`spanel-helper.sh`):** Chuyển `site-file-write`, `site-file-install`, `harden_site_dir_path` và bước khôi phục archive trong `site-archive-extract` sang `O_NOFOLLOW | O_CREAT | O_EXCL` + tên tạm ngẫu nhiên; đếm byte thực theo chunk chống Zip-Bomb; bọc `wp-site` trong `run_in_tenant_home_jail`; bảo toàn `stdin` qua `fd 3` cho `site-app-upload-zip`.
- **Khóa chặt RBAC 3 tầng & Migration (`migration.py`, `da_import.py`, `packages.py`, `pg_redis.py`, `resellers.py`):**
  - Giới hạn toàn bộ `/api/migration/*` chỉ cho `Role.admin`, cấm xóa tài khoản `admin`/`reseller` trong `_delete_existing_user`, bỏ lưu mật khẩu rõ và bỏ fallback `/tmp/spanel-migration-jobs.json`.
  - Áp đủ kiểm tra giới hạn pool & Cgroups v2 cho Reseller trong `POST /api/packages/import`; kiểm tra cờ `package.redis_access` & giới hạn RAM socket Redis; chặn non-admin chiếm `panel_domain` chính trong white-label.
- **2FA Impersonation, Passkey Step-Up, SSRF & Terminal WebSocket (`users.py`, `auth.py`, `deps.py`, `net_safety.py`, `terminal.py`):**
  - Bắt buộc TOTP step-up trên `POST /api/users/{id}/impersonate`, lưu `imp_by`/`imp_tv` vào SSO token và yêu cầu đồng thời `imp` + `imp_by` tại `deps.py`; bổ sung step-up auth + tăng `token_version` khi xóa Passkey (`Security.jsx`).
  - Triển khai `services/net_safety.py` chặn SSRF (loopback, RFC1918, metadata, IPv4-mapped IPv6, redirect 302) cho S3/FTP/SFTP targets, remote package fetch và migration URL (thay `wget`).
  - Fail-closed `_origin_allowed()` và kiểm tra định kỳ `exp` + `website.owner_id` cho cả PTY và line-mode trong `terminal.py`.

### ⚙️ Ổn định Backend, Event-Loop, Quota, Nginx & Backup (`PR #117`)
- **Giải phóng Event-Loop FastAPI (`api/mcp.py`, `services/mcp.py`, `api/site_apps.py`):** Đưa `mcp.handle_payload` và `git_auto_deploy` sang `run_in_threadpool`, giới hạn MCP batch ≤ 10 mục, bổ sung `enforce_rate_limit` và từ chối Git webhook khi chủ tài khoản bị khóa.
- **Sửa lỗi chức năng cốt lõi (`storage_quota.py`, `nodejs_manager.py`, `custombuild.py`, `site_apps.py`):** Sửa `cached_storage_used_bytes()` dùng đồng nhất `time.monotonic()`; sửa typo `"applications"` → `addons.APPLICATION` cho Node.js Git webhook; sửa CustomBuild `docker_status()`/`installed_node_majors()` và kiểu trả về `str`; truyền xuyên suốt `enforce_registry=not is_admin` cho container Private Registry của Admin.
- **An toàn Nginx, Backup & Quota (`nginx.py`, `backup.py`, `core/database.py`, `databases.py`, `wordpress_manager.py`):** Bọc ghi/reload Nginx bằng `RLock` + `ContextVar` + ghi tệp atomic; giải mã backup mã hóa vào `TemporaryDirectory` (`0700`) dọn sạch trong `finally:` (không ghi đè bản mã hóa gốc); gỡ `UPDATE users` tự ghi đè tùy chỉnh per-user lúc startup; cộng gộp MySQL + PostgreSQL vào `database_limit`; bổ sung kiểm tra disk quota cho WordPress install/staging.

### 🎨 Nâng cấp UX/UI 3 Tầng (`PR #118`)
- **Xả cache Cross-Tenant khi Impersonate (`tenantSessionCache.js`, `App.jsx`, `NodejsManager.jsx`, `WordPressManager.jsx`):** Xóa sạch cache Node.js, WordPress và state `databases`/`websites`/`siteApps` khi đăng xuất, Impersonate hoặc đổi tài khoản.
- **Sửa specificity hover, Dark Mode & luồng tương tác (`brand.css`, `ui.css`, `ui-kit.css`, `theme.css`, `ServerTls.jsx`, `Ssl.jsx`, `Backups.jsx`, `BruteForceMonitor.jsx`, `NameServers.jsx`, `SideHealthPanel.jsx`, `PgRedisSection.jsx`, `Websites.jsx`, `TaskDrawer.jsx`, `Applications.jsx`):** Hạ specificity `:where(button):hover:not(:disabled)`, hoàn thiện token Dark Mode & `ServerTls.jsx` (bỏ 3 nút stub/giả), sửa trùng lặp layout `Ssl.jsx` trong `SiteWorkspace`, sửa polling `Backups.jsx`, đối số `BruteForceMonitor.jsx`, toast Passkey & `PgRedisSection`, bỏ nút chết `NameServers.jsx` và poll 5s vô hạn trên `Websites.jsx`.

---

## [v1.6.1] — 2027-01-01

Bản vá sửa lỗi **Tối ưu hóa cơ sở dữ liệu WordPress (`optimize_db`)** báo `PHP Warning: is_readable(): open_basedir restriction in effect. File(/home)` ([PR #113](https://github.com/shostwp-byte/spanel/pull/113)):

- **Tối ưu hóa DB WordPress trực tiếp qua MariaDB/MySQL Backend (`wordpress_manager.py`, `mariadb.py`):** `execute_wp_tool(action="optimize_db")` xác minh chủ sở hữu DB qua `resolve_owned_wp_database()` rồi chạy `db_backends.backend_for(db_acc).optimize(db_acc.db_name)` (tối đa 200 bảng/lần, hỗ trợ cả local và remote DB, không phụ thuộc `mysqlcheck` / `proc_open` dưới `open_basedir`).
- **Tắt spam PHP Warning trên `stderr` cho `wp-site` mà vẫn giữ chặt `open_basedir` (`spanel-helper.sh`):** Chuyển `wp-site` sang `-d display_errors=0 -d log_errors=0` (giữ nguyên `-d open_basedir="$wp_site_basedir"` cô lập tuyệt đối tài khoản) và lọc bỏ các dòng `PHP Warning:` trong `_require_wp_cli_ok()` để luôn hiển thị đúng dòng `Error:` thực sự nếu WP-CLI thất bại.

---

## [v1.6.0] — 2026-12-31

Bản nâng cấp **Docker & Compose 1-Click Deployment UX** giải quyết dứt điểm 2 điểm ma sát cuối cùng cho End User trên trang **Docker / Applications** ([PR #110](https://github.com/shostwp-byte/spanel/pull/110)):

### 📦 Tải lên & Giải nén gói mã nguồn `.zip` trực tiếp trên thẻ ứng dụng
- **Helper bảo mật đa lớp (`site-app-upload-zip` trong `spanel-helper.sh`):** Đọc stream `.zip` từ `stdin` vào tệp tạm unlinked, chống **Zip-Slip** (`..`, đường dẫn tuyệt đối `/...`, `\`, null byte), chống **Zip-Bomb** (giới hạn 200 MB nén / 1 GB sau giải nén / 25.000 tệp / tỷ lệ nén ≤ 100x), chặn tuyệt đối symlink/FIFO/device/socket, giải nén qua `O_NOFOLLOW` chuẩn chủ sở hữu `<user>:spanel-sites` (`0600` cho `.env`, `0755` cho `.sh` thực thi, `0644` cho tệp thường) và hỗ trợ tự bỏ thư mục bọc ngoài (`strip-top-dir`).
- **API & Gợi ý bước tiếp theo thông minh (`POST /api/site-apps/{app_id}/upload-zip`):** Streaming `UploadFile`, kiểm tra quyền sở hữu và disk quota (`storage_quota.enforce_user_storage_quota`), tự nhận diện thiếu `node_modules`, có tệp `init.sql` hoặc `.env` còn placeholder để hiển thị banner hành động 1-Click (**Install Backend Deps**, **Import SQL**, **Deploy**) ngay trên thẻ ứng dụng.

### 🚀 Gắn Tên miền ngay lúc tạo App & Nút 1-Click Cài Backend Deps (`npm ci`)
- **Gắn Domain nguyên tử khi tạo ứng dụng (`SiteAppCreate.website_id`):** Cho phép chọn tên miền/subdomain ngay trong form tạo app (**Bind to domain (optional)**), xác minh quyền sở hữu (chặn cross-tenant 403), tự động ghi Nginx Reverse Proxy (`app_type="application"`) và rollback sạch nếu cấu hình vhost lỗi.
- **Cài đặt thư viện Node.js production cho Compose (`site-app-compose-deps` & `POST /api/site-apps/{app_id}/install-deps`):** Xác minh thư mục con hợp lệ (`backend`, `.`, `server`, `api`...) bằng `O_NOFOLLOW` + owner UID, chạy `npm ci --omit=dev` (hoặc `npm install --omit=dev`) bên trong `run_in_tenant_home_jail` có CPU cap & timeout 900s kèm nút **Install Deps** trực tiếp trên thẻ ứng dụng.

---

## [v1.5.7] — 2026-12-30

Bản vá khắc phục dứt điểm lỗi trạng thái Compose, lỗi tạo nhầm thư mục bind-mount file (`./nginx.conf`), lỗi nhảy tab Runtime mặc định và lỗi nền hover tên miền trên trang Domains ([PR #108](https://github.com/shostwp-byte/spanel/pull/108)):

### 🐳 Ổn định Docker Compose & Tự tạo khung tệp chuẩn Hosting
- **Hết báo `Failed (systemd reports 'activating')` oan khi deploy Compose (`site_apps.py`):** `settled_state()` chờ qua pha chuyển tiếp `activating` / `reloading` / `deactivating` (tối đa 18 giây cho Compose) trước khi kiểm tra độ ổn định, đồng thời `_reconcile_live_status()` tự đồng bộ trạng thái `running` và xóa `last_error` cũ ngay khi stack thực sự đã chạy khỏe.
- **Chặn lỗi biến file bind-mount (`./nginx.conf`) thành thư mục & Auto-Scaffold (`spanel-helper.sh`):** Sửa `ensure_compose_bind_dirs()` phân biệt rõ tệp cấu hình với thư mục, tự dọn thư mục rỗng lỡ tạo từ bản cũ và dùng Python `O_NOFOLLOW | O_CREAT | O_EXCL` tự tạo sẵn tệp `nginx.conf` chuẩn cổng `8080` cùng `public_html/index.html` mẫu thuộc `user:spanel-sites`.
- **Giữ đúng tab `Docker Compose` & tối ưu mẫu `Full-Stack AI` (`Applications.jsx`, `dockerTemplates.js`, `DockerToolsPanels.jsx`):** Sửa race condition khiến trang Docker tự nhảy về `Node.js` trước khi API `/site-runtimes/status` trả về; cập nhật mẫu `Full-Stack AI` chạy `node --env-file=.env` + `BACKUP_STORAGE_DIR: /app/backups` và làm rõ hướng dẫn mở nút **Files** trên thẻ ứng dụng.

### 🎨 Sửa giao diện Domains
- **Loại bỏ background xanh khi hover tên miền (`ui-kit.css`):** Nâng độ ưu tiên `.sp-ui-ws-domain-trigger` để giữ nền trong suốt, không nhảy chiều cao/đổ bóng, chỉ hiện gạch chân nhẹ tên miền khi di chuột.

---

## [v1.5.6] — 2026-12-30

Bản nâng cấp toàn diện **Trải nghiệm triển khai Docker & Docker Compose** trên giao diện Người dùng (End User) giúp triển khai ứng dụng Full-Stack nhiều dịch vụ nhanh gọn, trực quan và an toàn ngay trong SPanel ([PR #106](https://github.com/shostwp-byte/spanel/pull/106)):

### 🐳 Nâng cấp Docker / Compose Deployment Wizard (`Applications.jsx`, `DockerToolsPanels.jsx`, `dockerTemplates.js`)
- **Mặc định đúng ngữ cảnh & Bộ chọn Runtime trực quan:** Khi mở menu **Docker** (`docker_manager`), hệ thống tự động chọn sẵn runtime **Docker Compose** kèm thanh chuyển chế độ dạng thẻ (`Docker Compose`, `Container`, `Node.js`, `Python`) và thanh hướng dẫn 3 bước hiển thị đường dẫn upload đích `/home/<user>/apps/<name>` có nút **Sao chép đường dẫn 1-Click**.
- **Thư viện Mẫu triển khai 1-Click (Starter Templates):** Tích hợp sẵn các mẫu tương thích 100% với sandbox SPanel (không `build:`, không host path, dùng `nginx-unprivileged` cổng 8080 cho router bind-mount): **Full-Stack AI (Node.js + pgvector + Redis 7 + Nginx SPA)**, **Node.js API + PostgreSQL + Redis**, **n8n Automation**, **Uptime Kuma**.
- **Nhập file trực tiếp từ máy tính (`Import docker-compose.yml` & `Import .env`):** Cho phép chọn file `docker-compose.yml` và `.env` từ máy người dùng, tự động kiểm tra hợp lệ (`Validate Compose`) và hiển thị cảnh báo rõ ràng ngay trước khi cài đặt.
- **Gắn tên miền 1-Click (`Bind / Unbind Domain`):** Thêm API `POST /api/site-apps/{app_id}/bind-domain` và `DELETE /api/site-apps/{app_id}/bind-domain/{website_id}` gắn trực tiếp trên từng thẻ ứng dụng đã cài, tự động cấu hình Nginx Reverse Proxy và hiển thị danh sách tên miền đang trỏ kèm trạng thái SSL.
- **Giám sát trạng thái Container Compose trực tiếp:** Thêm `GET /api/site-apps/{app_id}/services` hiển thị trạng thái từng service (`running`, `restarting`, `OOMKilled`) ngay trên thẻ ứng dụng.
- **Chạy lệnh một lần an toàn trong Container (`Run Command / Exec`):** Thêm `POST /api/site-apps/{app_id}/exec` đi qua cổng kiểm duyệt `spanel-helper site-app-exec` (duyệt đường dẫn tệp stdin bằng `O_NOFOLLOW` trong phạm vi `$app_dir`, xác minh chủ sở hữu UID, giới hạn 25 MB, timeout 120s) kèm preset nhanh như **Nạp tệp SQL (`psql`)** cho `infra/postgres/init.sql` và bảng kiểm tra toàn vẹn đầu ra.
- **Kiểm thử & Bản địa hóa:** Bổ sung bộ unit test backend (`tests/test_docker_ux_and_exec.py`) và frontend (`frontend/src/pages/__tests__/dockerUx.test.jsx`) cùng đầy đủ bản dịch tiếng Việt (`tools/i18n/vi_part21.py`, `frontend/src/locales/vi.js`).

---

## [v1.5.5] — 2026-12-28

Bản vá khắc phục triệt để toàn bộ các phát hiện trong **Bản Thẩm định Độc lập Lần 27** (`THAM_DINH_DOC_LAP_SPANEL_LAN27.md`: **1 lỗi P1 Z1**, **7 lỗi P2 Z2–Z8**, **12 mục P3 P3-1–P3-12** và **job CI thực chiến `wp-staging-live-integration` với `command_dry_run=False`**) theo đúng thứ tự mục 6 qua 4 PR tuần tự ([PR #101](https://github.com/shostwp-byte/spanel/pull/101) – [PR #104](https://github.com/shostwp-byte/spanel/pull/104)):

### 🔒 Cô lập Redis Cache WordPress khi Clone / Staging / Sync ([PR #101](https://github.com/shostwp-byte/spanel/pull/101))
- **Z1 (P1 — Chống va chạm khóa Redis giữa các site cùng user):** Tạo hàm `wordpress_live.wp_redis_prefix_for()` sinh tiền tố duy nhất theo `<domain>:s<id>:` cho cả `WP_REDIS_PREFIX` lẫn `WP_CACHE_KEY_SALT`. Khi **Clone / Create Staging**, tự động gỡ toàn bộ khối `BEGIN SPANEL REDIS OBJECT CACHE`, các hằng số `WP_REDIS_*` / `WP_CACHE_KEY_SALT` / `WP_CACHE` và xóa `wp-content/object-cache.php`. Khi **Sync / Push-to-Live**, bảo toàn nguyên trạng cấu hình Redis & drop-in của site đích và tự động `wp cache flush` sau khi đẩy DB.

### 🧪 WordPress Staging 1-Click, Nginx Subpath Routing & Live Staging CI ([PR #102](https://github.com/shostwp-byte/spanel/pull/102))
- **Z2 (P2 — Tạo thư mục đích trước giải nén & rollback sạch):** `execute_live_clone_or_sync` chạy `mkdir -p <rel_dst_wp>` trước `tar -xzf -C <rel_dst_wp>` và tự động xóa thư mục staging + DB mới tạo nếu bước tiếp theo thất bại (tránh kẹt lỗi 409 khi thử lại).
- **Z3 (P2 — Bảo vệ DB Live khi Push-to-Live):** `resolve_owned_wp_database` ưu tiên khớp `DB_NAME` trong `wp-config.php` (đã xác minh quyền sở hữu) trước khi fallback theo `website_id`; Push-to-Live chỉ đồng bộ files (`sync_database=False`) giữ nguyên hoàn toàn `DB_NAME`/`DB_USER`/`DB_PASSWORD`/`$table_prefix` của bản Live; khi `sync_database=True` mà DB không hợp lệ sẽ trả lỗi HTTP 400 thay vì âm thầm bỏ qua.
- **Z7 (P2 — Permalink cho Staging Subpath trên Nginx):** Bổ sung khối quản lý `# SPANEL WP STAGING SUBPATHS BEGIN/END` (`location /<subpath>/ { try_files $uri $uri/ /<subpath>/index.php?$query_string; }` kèm chặn `wp-config.php`/`xmlrpc.php`), tự động bảo toàn qua các lần ghi lại vhost, tự dọn khi xóa staging và kiểm chứng bằng `nginx -t` thật.
- **P3-1, P3-6, P3-7, P3-8:** Chuyển loại trừ `tar` sang `--anchored --exclude ./<subpath>` để không xóa nhầm thư mục con `wp-content/plugins/*/staging/`; `drop_staging_database` giữ lại `DatabaseAccount` nếu `mariadb.drop_database` thất bại; Cross-site staging từ chối ghi đè site đích không rỗng (409) và dọn file sạch khi xóa; Các thao tác staging dùng `_update_toolkit_state_atomic` chống ghi đè trạng thái đồng thời.
- **Live Staging CI (`wp-staging-live-integration`):** Bổ sung job CI chạy thực chiến `command_dry_run=False` với `spanel-helper`, MariaDB, GNU `tar` và `nginx -t` thật trên toàn bộ vòng đời Create → Push-to-Live (files-only & full) → Delete Staging.

### ⚙️ Vòng đời Per-User Redis Socket & Gia cố `update.sh` / Helper ([PR #103](https://github.com/shostwp-byte/spanel/pull/103))
- **Z4 (P2 — Ngăn làm sập WordPress khi tắt Redis Socket / Redis đã tắt):** `DELETE /api/pg-redis/redis/socket` kiểm tra các site WordPress đang dùng socket và từ chối với HTTP 409 liệt kê domain bị ảnh hưởng trừ khi có `disable_sites=true` (tự động tắt an toàn trước khi dừng socket). `disable_wp_redis_object_cache_safe()` trực tiếp xác minh và xóa `wp-content/object-cache.php` ngay cả khi Redis đã dừng, và không xóa `wp-config.php` nếu drop-in chưa gỡ được.
- **Z5 (P2 — Loại bỏ TOCTOU symlink trong `installer/update.sh`):** Tuyệt đối không đọc/copy `/home/<user>/.redis/redis.conf` dưới quyền `root`; tái tạo `/etc/spanel-redis/<user>.conf` hoàn toàn từ `limits.conf` do `root` sở hữu và template tin cậy.
- **P3-2, P3-3, P3-12:** Sửa `60-pg-redis.sh` truyền danh sách pool qua stdin vào `reload_php_pool_owners`; bảo toàn `memory_mb` khi WP 1-Click gọi `provision_user_redis_socket` và tự khởi động lại `spanel-redis@<user>` khi giới hạn RAM thay đổi (kiểm chứng live `INFO memory` & `MemoryMax` trên CI); tự động di chuyển file chính sách `php-pool-security` cũ sang tên độc lập phiên bản PHP trong `update.sh`.

### 🛠️ Sửa Job Polling PHP, Google Drive Integrity & Hoàn thiện P3 ([PR #104](https://github.com/shostwp-byte/spanel/pull/104))
- **Z6 (P2 — Sửa kẹt 10 phút khi cài phiên bản PHP):** Tách helper dùng chung `frontend/src/utils/jobPolling.js` khớp đúng trạng thái backend `job_queue.py` (`succeeded`, `failed`, `cancelled`) cho cả `CustomBuild.jsx` và `PhpConfig.jsx`, hiển thị thông báo rõ ràng thay vì báo thành công giả khi quá hạn chờ.
- **Z8 (P2) & P3-5 (`backup_gdrive.py`):** `download()` đối chiếu tổng byte nhận được với HTTP `Content-Length`, metadata `size` và `md5Checksum` của Google Drive trước khi đổi tên `.part` (xóa file hỏng nếu cắt giữa chừng); `upload()` không tăng `offset` khi HTTP `308` thiếu header `Range`.
- **P3-4, P3-9, P3-10, P3-11:** Kích hoạt cảnh báo `evaluate_proactive_thresholds` trực tiếp khi malware scan hoàn tất (`_update_malware_job`); Terminal PTY cập nhật `last_activity` theo output của tiến trình mà không ảnh hưởng lịch kiểm tra lại phiên/thu hồi quyền; hiển thị `PhpSecurityCard` cho cả ứng dụng `laravel` trong `SiteWorkspace.jsx`; mặc định tạo bản `pkgacct` mới khi cPanel SSH Pull trừ khi admin chủ động chọn dùng thư mục backup có sẵn.

---

## [v1.5.4] — 2026-12-21

Bản vá nóng sửa lỗi `Error: 'redis' is not a registered wp command` khi bật/tắt **WordPress Redis Object Cache (1-Click)** ([PR #99](https://github.com/shostwp-byte/spanel/pull/99)):

- **Hỗ trợ lệnh WP-CLI do plugin đăng ký (`wordpress_live.py`, `wordpress_manager.py`):** Thêm tham số `skip_plugins=True` cho `run_wp_cli()` và truyền `skip_plugins=False` khi chạy `wp redis enable` / `wp redis disable` để plugin `redis-cache` được nạp và đăng ký subcommand `wp redis`, trong khi vẫn giữ nguyên `--skip-plugins --skip-themes` mặc định cho mọi lệnh WP-CLI thông thường.

---

## [v1.5.3] — 2026-12-21

Bản vá nóng sửa lỗi `mkdir: cannot create directory '/home/<user>/.redis': Permission denied` khi bật **Per-User Redis Unix Socket** trên máy chủ thực tế ([PR #97](https://github.com/shostwp-byte/spanel/pull/97)):

- **Hỗ trợ `/home/<user>` chế độ SFTP Chroot (`root:<user> 0751`) trong `60-pg-redis.sh`:** Khi thư mục home thuộc `root` không cho user ghi trực tiếp, `redis_socket_enable` tạo/xác minh `/home/<user>/.redis` bằng `os.mkdir` + `os.open(..., O_RDONLY | O_DIRECTORY | O_NOFOLLOW)` + `os.fchown`/`os.fchmod(0700)` (an toàn tuyệt đối trước symlink/TOCTOU), đồng thời giữ nguyên nhánh `runuser` cho home thuộc user thường.
- **Live CI parity (`.github/workflows/ci.yml`):** Mô phỏng chính xác `/home/citestuser` ở chế độ `root:citestuser 0751` trước khi kiểm thử `redis-socket-enable` (bao gồm cả bật lại idempotent) và `redis-cli PING`.

---

## [v1.5.2] — 2026-12-21

Bản nâng cấp trải nghiệm **Redis Object Cache cho WordPress** qua **Per-User Redis Unix Socket cô lập** ([PR #95](https://github.com/shostwp-byte/spanel/pull/95)), giải quyết triệt để lỗi `NOAUTH Authentication required. (127.0.0.1:6379)` khi dùng plugin cache WordPress mà vẫn giữ nguyên cơ chế khóa cứng Redis hệ thống (`user default off`):

- **PHP-FPM `open_basedir` hỗ trợ thư mục `.redis` riêng của từng user (`10-php-runtime.sh`, `60-pg-redis.sh`):** Bổ sung `/home/<user>/.redis` vào `open_basedir` cho mọi pool PHP-FPM mới và tự động cập nhật + reload pool hiện hữu khi bật `redis-socket-enable`, giúp các plugin cache WordPress (*Redis Object Cache*, *LiteSpeed Cache*, *W3 Total Cache*, *Object Cache Pro*) kiểm tra và kết nối mượt vào `/home/<user>/.redis/redis.sock`.
- **WordPress Redis Object Cache 1-Click trong Site Workspace (`WpRedisCacheCard`, `GET/POST /api/wordpress-manager/{id}/redis-object-cache`):** Bổ sung thẻ bật/tắt **WordPress Redis Object Cache (1-Click)** trực tiếp tại **Site Workspace → Overview** cho website WordPress (tự động khởi tạo Unix socket riêng của user, ghi block cấu hình `wp-config.php`, kích hoạt `redis-cache` và kiểm tra mã thoát `wp redis enable`).
- **Quản lý Per-User Redis Unix Socket trên trang Databases (`PgRedisSection.jsx`):** Bổ sung thẻ **Per-User Redis Unix Socket (Khuyên dùng cho WordPress)** song song với Per-User Redis ACL (chọn mức RAM 64–512 MB, nút bật/tắt, nút sao chép đường dẫn socket `/home/<user>/.redis/redis.sock` và hướng dẫn nhanh `Host` + `Port: 0` cho LiteSpeed Cache / W3 Total Cache).

---

## [v1.5.1] — 2026-12-21

Bản vá khắc phục triệt để toàn bộ các phát hiện trong **Bản Thẩm định Độc lập Lần 26** (`THAM_DINH_DOC_LAP_SPANEL_LAN26.md`: toàn bộ **4 lỗi P1 X1/X2/X3/X9**, **11 lỗi P2 X4–X8 & X10–X15**, **27 mục P3 Y1–Y27** và nhóm lỗi cũ `no-undef` mục 6) theo đúng lộ trình 4 PR tuần tự ([PR #90](https://github.com/shostwp-byte/spanel/pull/90) – [PR #93](https://github.com/shostwp-byte/spanel/pull/93)):

### 🛡️ WordPress Staging 1-Click & Bảo mật PHP-FPM theo Website ([PR #90](https://github.com/shostwp-byte/spanel/pull/90))
- **X1 (P1 — Tách DB độc lập cho staging cùng site):** `wordpress_live.execute_live_clone_or_sync` luôn tạo database riêng khi clone staging cùng site (`force_new_db=True`), từ chối đồng bộ khi DB nguồn và đích trùng nhau, không ghi đè bản ghi `instances[site.id]` của site gốc (`update_target_instance=False`), và lưu trực tiếp `staging_meta` (gồm `db_name`, `db_user`, `last_pushed_at`, `last_pre_push_snapshot` — **Y19**) vào instance chính.
- **X4, X5, X6, X7 (P2) & Y17, Y18, Y20, Y24:** Push-to-Live truyền tường minh URL staging và DB live (`wp search-replace` staging → live) đồng thời giữ nguyên trạng thái `blog_public` của bản chính (**Y18**); Xóa staging gọi `purge_wp_directory` (`rm-site`) và dọn sạch DB staging (`drop_staging_database` có kiểm tra khác DB live); Snapshot trước khi đẩy bắt buộc dump SQL thành công (`require_db_dump=True`, hủy push nếu rỗng/lỗi) và loại trừ thư mục staging con (**Y20**); Chặn các thư mục hệ thống WordPress (`wp-admin`, `wp-content`, `wp-includes`, `cgi-bin`), đường dẫn trùng/đã tồn tại (409), và bỏ kiểm tra `enforce_user_database_limit` sai thời điểm (**Y17**); Hộp xác nhận Push cảnh báo rõ tác động ghi đè đơn hàng/bình luận khi bật Sync Database và hiển thị chính xác trạng thái snapshot (**Y24**).
- **X8 (P2) & Y16, Y21:** Đổi tên file cấu hình bảo mật pool sang khóa độc lập với phiên bản PHP `/etc/spanel/php-pool-security/spanel-<user>-<root_hash>.env` (có fallback đọc file cũ & tự dọn khi xóa site — **Y16**); Cho phép `laravel` và kiểm tra `root_path` rỗng (**Y21**); Hiển thị rõ tập hàm `global_disabled_functions` / `effective_disabled_functions` đang bị khóa bởi PHP-FPM Hardening toàn cục trên API và `PhpSecurityCard`.

### 🔒 Hồi quy Redis/PostgreSQL Helper, PTY, Job Queue, Telemetry & CI Parity ([PR #91](https://github.com/shostwp-byte/spanel/pull/91))
- **X2 (P1 — Per-user Redis trên production):** Chuyển thư mục cấu hình Redis riêng theo user từ `/etc/spanel/redis/` (bị chặn bởi `/etc/spanel` `0750 root:spanel`) sang `/etc/spanel-redis/` (`0755 root:root`, file `0640 root:<user>`), chuyển `spanel-redis@.service` sang `Type=notify`, và bổ sung bước tự động di chuyển cấu hình cũ trong `installer/update.sh`.
- **X3 (P1 — Mật khẩu PostgreSQL qua stdin) & Y1 (Rollback role mồ côi):** Bỏ hoàn toàn `-v "pw=..."` khỏi dòng lệnh `psql` trong `60-pg-redis.sh` (truyền `\set pw` qua stdin heredoc để không lộ qua `/proc/<pid>/cmdline`), tự động `DROP ROLE IF EXISTS` khi `CREATE DATABASE` thất bại.
- **Y7:** Bổ sung `-function -script|flush` vào Redis `ACL SETUSER` cho Redis 7 dùng chung.
- **Y2, Y3:** PTY terminal kiểm tra lại idle timeout và trạng thái thu hồi token/khóa tài khoản theo đồng hồ thực ở mọi vòng lặp (không tính `ping` là hoạt động), và đưa `_reap_pty_process` sang `run_in_executor`.
- **Y4, Y5, Y8:** Thêm tombstone chống hồi sinh job mã độc đã dismiss (`_dismissed_jobs` + Redis TTL 7 ngày, giữ dedupe cảnh báo mã độc 30 ngày), đánh dấu lỗi các job `running`/`queued` mồ côi khi backend khởi động lại (`reconcile_orphaned_jobs_on_startup`), và fallback đọc cột `ram_sum`/`net_rx_sum`/`net_tx_sum` cho lịch sử telemetry user cũ trước v1.5.0.
- **Y14, Y15 & CI Parity:** Mở rộng bộ luật Semgrep bắt `$FUNC(..., shell=True)`, `create_subprocess_shell`, `AutoAddPolicy`, `yaml.load(..., Loader=...)`; rà soát và ghi nhận rủi ro `PYSEC-2026-2858` (`CVE-2026-44405`, CVSS 3.4); dựng sẵn `/etc/spanel` `0750 root:spanel` trong live helper CI và kiểm tra chính xác chuỗi lỗi trên mọi ca test âm.

### ☁️ Google Drive SSRF / Streaming / Full Wiring & SSH Migration UI ([PR #92](https://github.com/shostwp-byte/spanel/pull/92))
- **X9 (P1 — Chống SSRF Google Drive):** Cố định cứng `GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"` (bỏ qua hoàn toàn `token_uri` người dùng nhập), áp dụng danh sách máy chủ cho phép (`oauth2.googleapis.com`, `www.googleapis.com`) cho mọi yêu cầu kể cả `Location` upload resumable, cài `_NoRedirectHandler` chặn mọi redirect 3xx và lọc sạch thân phản hồi lỗi HTTP.
- **X12, X13 (P2) & Y9, Y10, Y11:** `backup_gdrive.download()` ghi stream từng khối 1 MB trực tiếp ra đĩa (không đệm toàn bộ file vào RAM); `upload()` xử lý đúng header `Range` của HTTP 308, retry lỗi 5xx và báo lỗi nếu không kết thúc bằng HTTP 200/201 có file ID; `list_files()` phân trang `nextPageToken`, không tự tạo thư mục khi liệt kê và thoát dấu `\` trước `'`; Nối đầy đủ nhánh `gdrive` vào `backup_scheduler.py`, `restore_sources.py` (`list_source`/`push`/`fetch`/`fetch_chain`) và giao diện `Backups.jsx`. *(Lưu ý Y11: chế độ Service Account dùng scope `drive.file` yêu cầu Google Workspace Shared Drive; tài khoản My Drive cá nhân dùng OAuth2 Refresh Token JSON.)*
- **X10, X11 (P2) & Y12, Y13, Y14:** Bổ sung nút **Probe Host Key** (`/api/migration/ssh/probe`), **Discover via SSH** và **Pull Selected via SSH** trên `Migration.jsx`, tự động reset fingerprint khi đổi host/port; siết `pull_remote_account_archive` chỉ hỗ trợ định dạng sao lưu gốc có thể import (cPanel `pkgacct`, thư mục backup DirectAdmin/SPanel) và từ chối tường minh panel chưa hỗ trợ đóng gói tự động (`fastpanel`, `bpanel`) thay vì nén `/home` thô; neo chính xác mẫu tên archive (Y12), dùng `mktemp -d` trên máy nguồn + kiểm tra dung lượng đĩa và không ghi đè archive trùng tên (Y13); tắt thuật toán `ssh-rsa` SHA-1 trên các client Paramiko (Y14).
- **Y6:** Nối `async_mode=true` kèm theo dõi tiến trình Job Queue khi cài đặt phiên bản PHP tại `PhpConfig.jsx` và `CustomBuild.jsx`.

### 🔧 Backfill Brotli/FastCGI, Ổn định Frontend & Bật ESLint 9 cho `.jsx` ([PR #93](https://github.com/shostwp-byte/spanel/pull/93))
- **X14 (P2 — Alembic backfill):** Bổ sung migration `backfill_website_perf_stack` cho phép cột `brotli_enabled` / `fastcgi_cache_preset` nhận `NULL` và đọc lại marker `# SPANEL BROTLI BEGIN` / `# SPANEL LARAVEL CACHE BYPASS BEGIN` từ `/etc/nginx/conf.d/*.conf` khi nâng cấp để không xóa mất cấu hình Brotli/Laravel của các máy chủ nâng từ bản trước v1.4.2.
- **X15 (P2), Y22, Y23:** Dùng `useCallback` + `lastSyncedSiteIdRef` để điều hướng thư mục trong tab Files của `SiteWorkspace` không bị reset `fileListPath`; sửa chế độ khóa domain trong `Ssl.jsx` luôn nhắm đúng `lockedSite.id` và tắt nút khi chưa phân giải được site; giữ ổn định thứ tự LIFO của `Modal.jsx` qua ref khi modal cha re-render.
- **Y25, Y26, Y27 & Mục 6:** Chuyển toàn bộ chuỗi tiếng Việt hardcode trong `Licensing.jsx` sang khóa tiếng Anh `t(...)` kèm kiểm thử chặn tái diễn; gỡ 5 khóa trùng khác nghĩa ở `vi_part11/14/18.py` và nâng cấp `tools/i18n/gen_vi.py` báo lỗi ngay nếu trùng khóa khác giá trị; bật ESLint 9 cho toàn bộ `**/*.{js,jsx}` kèm cổng CI `npm run lint` (0 lỗi) và xử lý dứt điểm toàn bộ lỗi `no-undef` tồn đọng ở `App.jsx` (`startClamavDaemon`, dọn code chết `renderPackages`/`saveCatchAll`/`saveDomainRelay`) và `Sftp.jsx` (`createSftpBackup`).

---

## [v1.5.0] — 2026-12-18

Bản phát hành hoàn tất toàn bộ **Giai đoạn 5 (Parity, Modularity & Enterprise Depth)** ([PR #83](https://github.com/shostwp-byte/spanel/pull/83) – [PR #88](https://github.com/shostwp-byte/spanel/pull/88)), xử lý triệt để toàn bộ các điểm mất cân đối còn tồn tại về tính năng hosting, di chuyển dữ liệu, cổng CI bảo mật, kiến trúc module và độ phủ ngôn ngữ 100%:

### 🚀 WordPress Staging 1-Click & Kiểm soát Bảo mật PHP-FPM theo Website ([PR #83](https://github.com/shostwp-byte/spanel/pull/83))
- **WordPress Staging & Push-to-Live 1-Click:** Bổ sung trọn bộ vòng đời quản trị staging (`GET/POST/DELETE /api/wordpress-manager/instances/{id}/staging`, `POST .../push-to-live`) kèm tự động tạo snapshot khôi phục trước khi đẩy lên bản chính, tùy chọn đồng bộ Files / Database, bật `noindex` chống lập chỉ mục và tự động purge FastCGI Cache sau khi đẩy lên Live (`WpStagingCard.jsx` trong Site Workspace).
- **Per-site PHP-FPM `open_basedir` & `disable_functions`:** Thêm cột `php_open_basedir_enabled`, `php_disabled_functions` (Alembic migration `website_php_security_columns`), root helper `php-pool-security-set` với danh sách cho phép nghiêm ngặt 18 hàm hệ thống lưu tại `/etc/spanel/php-pool-security/<pool>.env`, và API `GET/PUT /api/websites/{id}/php-security` (chỉ Admin được phép sửa).

### ☁️ Di chuyển trực tiếp qua SSH (Host-Key Pinning) & Sao lưu Google Drive ([PR #84](https://github.com/shostwp-byte/spanel/pull/84))
- **SSH Direct Migration (`ssh_migrate.py`, `api/migration.py`):** Loại bỏ hoàn toàn `paramiko.AutoAddPolicy()` (khép kín R25 P3 #14); áp dụng ghim khóa máy chủ SHA-256 bắt buộc (`_PinnedHostKeyPolicy`), hỗ trợ dò nguồn (`POST /api/migration/ssh/probe`), tự động nhận diện panel nguồn (DirectAdmin / cPanel / FastPanel / BPanel / SPanel), liệt kê tài khoản (`POST /api/migration/ssh/discover`) và kéo bản sao lưu nền qua `job_queue.submit_job()` (`POST /api/migration/ssh/pull`).
- **Google Drive Backup Target (`backup_gdrive.py`, `backup_remote.py`):** Tích hợp đích sao lưu Google Drive API v3 không kéo thêm SDK nặng (hỗ trợ cả OAuth2 Refresh Token và Service Account RS256 JWT mã hóa Fernet, upload resumable theo từng khối 8MB, tích hợp đầy đủ list/upload/download/delete/check).

### 🛡️ Siết chặt Cổng CI Bảo mật & Mở rộng +150 Bài Kiểm thử Hồi quy ([PR #85](https://github.com/shostwp-byte/spanel/pull/85))
- **Strict CVE & SAST Gates:** Nâng `pymysql==1.1.0` → `1.1.1` (vá `PYSEC-2026-502`), chuyển `pip-audit` sang chế độ **blocking gate** (gỡ bỏ `|| echo "::warning::"`) và bổ sung bộ quy tắc **Semgrep SAST** offline (`.github/semgrep-rules.yml`) cấm tuyệt đối `AutoAddPolicy`, `shell=True`, `eval`/`exec`, `yaml.load` không an toàn, `pickle.load(s)`, `os.system`/`os.popen`.
- **Live Helper Integration CI mở rộng:** Kiểm thử thực thi trực tiếp biên root của `/usr/local/lib/spanel-helper.d` (từ chối file group-writable `0664`, sai chủ sở hữu non-root, và symlink), kiểm thử `fastcgi-cache-purge-domain` thật trên file cache `0600 www-data` và xác thực input `php-pool-security-set`.
- **+150 Regression Tests (`test_pr22_regression_suite.py`):** Nâng tổng số bài kiểm thử backend lên **961+ pytest cases** cùng **64 Vitest unit tests**.

### ⚙️ Cô lập Job Queue theo Chủ sở hữu & Tách Bạch Đơn vị Telemetry ([PR #86](https://github.com/shostwp-byte/spanel/pull/86))
- **Per-Owner Job Queue Index (`job_queue.py` — R25 P3 #7):** Duy trì chỉ mục sorted-set riêng cho từng chủ sở hữu (`spanel:jobs:index:user:<owner_id>`) song song chỉ mục toàn cục để lượng tác vụ lớn của một người dùng không bao giờ đẩy mất lịch sử tác vụ của người dùng khác; bổ sung tùy chọn `async_mode=true` cho endpoint cài đặt phiên bản PHP.
- **Telemetry Units Separation (`telemetry_history.py`, `resource_monitor.py`, `TelemetryChart.jsx` — R25 P3 #6):** Bổ sung cột tường minh `ram_mb_sum`, `io_read_sum`, `io_write_sum` (tự động `ALTER TABLE` nâng cấp SQLite hiện hữu không mất dữ liệu) và metadata `units` tách biệt hoàn toàn phạm vi `server` (`%`, `net_rx/net_tx`) với `user:<id>` (`MB`, `io_read/io_write`).

### 🧩 Modular hóa `spanel-helper.sh` (-2.965 dòng) & `App.jsx` (-462 dòng) ([PR #87](https://github.com/shostwp-byte/spanel/pull/87))
- Tách **4 module domain độc lập** khỏi `spanel-helper.sh` vào `installer/files/helper.d/` (`10-php-runtime.sh`, `15-ssl.sh`, `35-panel-snapshot-dr.sh`, `55-quota-mariadb.sh`), đưa `spanel-helper.sh` từ **10.213 → 7.248 dòng (-29%)** và nâng `helper.d/` lên **11 module trong allowlist** với bảo toàn 100% (284/284 hàm).
- Tách **6 module giao diện/tiện ích** khỏi `frontend/src/App.jsx` (`ChunkErrorBoundary.jsx`, `lazyPages.js`, `appConstants.js`, `BrandIcons.jsx`, `CodeEditor.jsx`, `fileHelpers.js`), đưa `App.jsx` từ **4.848 → 4.386 dòng**.

### 🌐 Độ phủ i18n 100,0% & Chuẩn hóa Toàn bộ Khóa Tiếng Anh ([PR #88](https://github.com/shostwp-byte/spanel/pull/88))
- Chuẩn hóa **toàn bộ 68 khóa tiếng Việt hardcode** trong `t(...)` (`Updates.jsx`, `CustomBuild.jsx`, `App.jsx`) sang khóa tiếng Anh chuẩn để giao diện EN hiển thị hoàn toàn tự nhiên.
- Bổ sung **+846 bản dịch tiếng Việt** (`tools/i18n/vi_part19.py`, `vi_part20.py`), tái tạo `frontend/src/locales/vi.js` đạt **3.877 mục dịch + 73 thuật ngữ `keptInEnglish` (100,0% độ phủ toàn bộ `frontend/src/**/*.jsx`, 0 khóa thiếu, 0 khóa tiếng Việt)** và khóa cứng bằng CI guard `i18nCoverage.test.js`.

---

## [v1.4.2] — 2026-12-18

Bản vá bảo mật & hoàn thiện vận hành theo **Bản Thẩm định Độc lập Lần 25** (vá triệt để 2 lỗi **P1 V1–V2**, toàn bộ 12 mục **P2 V3–V14**, các mục P3 trọng yếu, i18n Backups và nâng cấp giao diện trang **Licensing**) ([PR #77](https://github.com/shostwp-byte/spanel/pull/77) – [PR #81](https://github.com/shostwp-byte/spanel/pull/81)):

### 🛡️ Vá khẩn 2 lỗi P1 & Gia cố PostgreSQL / Redis ([PR #78](https://github.com/shostwp-byte/spanel/pull/78))
- **V1 (P1 — Chống chèn SQL / `\!` trong `pg_db_create`):** Loại bỏ hoàn toàn khối `DO $$ ... $$` và phép nội suy mật khẩu trong `60-pg-redis.sh`; truyền tham số qua biến `psql -X -v` vào heredoc nháy đơn + `\gexec`, siết chặt tập ký tự mật khẩu ở cả Python lẫn Bash (`^[A-Za-z0-9._~!@#%^&*()+=-]{12,128}$`), và dùng `CREATE ROLE` nguyên tử để tránh race condition.
- **V2 (P1 — Chống leo quyền symlink trong `redis_socket_enable`):** Chặn toàn bộ symlink tại `/home/<user>`, `~/.redis`, `redis.conf`, `redis.sock`; tạo `~/.redis` dưới quyền user thường (`runuser`); dời cấu hình Redis ra ngoài home tại `/etc/spanel/redis/<user>.conf` (`0640 root:<user>`) và cập nhật `spanel-redis@.service`.
- **V3, V4, V5, V6, V7, V12 (P2):**
  - Mã hóa mật khẩu Redis ACL bằng Fernet trong state và tái sử dụng ổn định khi cài ứng dụng thứ 2 trở đi (chỉ đổi mật khẩu khi bấm Rotate).
  - Khóa quyền chủ sở hữu Redis theo `site.owner` thay vì `current_user`, tránh lộ chéo keyspace khi Admin/Reseller cài hộ khách.
  - Sửa endpoint `POST /api/wordpress-manager/{id}/redis-object-cache` dùng đúng `_get_accessible_website` & `_resolve_site_paths` (trước đó gây `NameError` ở `v1.4.0`–`v1.4.1`), và ghi cấu hình Redis vào `wp-config.php` qua `stdin` thay vì truyền mật khẩu trên dòng lệnh `wp-cli`.
  - Truyền `ACL SETUSER` qua `stdin` vào `redis-cli` và chặn thêm `-scan -randomkey`.
  - Dọn sạch PostgreSQL DB, Redis ACL và `spanel-redis@<user>` khi xóa người dùng (`teardown.purge_owned_resources`), đồng thời kiểm khớp `owner_username`, cộng gộp hạn mức MySQL + PostgreSQL, chống trùng prefix cho username dài >16 ký tự và không nuốt lỗi Redis khi cài Laravel.
- **CI Kiểm thử Live & Tĩnh (24 checks):** Bổ sung `ruff check --select F821` phát hiện biến/hàm chưa định nghĩa trên toàn bộ `backend/app` và job **Helper integration (PostgreSQL & Redis live security)** chạy trực tiếp PostgreSQL, Redis, systemd và các kịch bản tấn công V1/V2/V6/V7 trên runner thật.

### ⚡ Sửa triệt để Nginx FastCGI Cache, Cảnh báo SSL & Backend P3 ([PR #79](https://github.com/shostwp-byte/spanel/pull/79))
- **V8 (P2 — Purge FastCGI Cache hoạt động thật):** Sửa đường dẫn chuẩn `/var/cache/nginx/spanel-fastcgi` và bổ sung lệnh helper quyền root `fastcgi-cache-purge-domain` khớp chính xác tên miền + alias (không xóa nhầm `shop.com.vn` khi xóa `shop.com`).
- **V9 (P2 — Lưu bền vững cấu hình Hiệu năng vào DB):** Bổ sung cột `brotli_enabled`, `fastcgi_cache_enabled`, `fastcgi_cache_preset` trên bảng `websites` (migration `website_perf_stack_columns`) và áp dụng trực tiếp trong `render_vhost` / `rewrite_vhost` để không bị mất sau mỗi lần cấp SSL, đổi PHP hoặc lưu Permissions-Policy.
- **V10 (P2 — Cảnh báo SSL Let's Encrypt thật):** Đọc hạn chứng chỉ qua helper quyền root `ssl.cert_info()` trong `_collect_expiring_ssl_domains()` thay vì đọc trực tiếp `/etc/letsencrypt/live` dưới user `spanel`.
- **P3 #1–#5:** Bỏ qua FastCGI cache khi có header `Authorization`; không ghim thừa các khóa `opcache.*` / `realpath*` khớp `95-spanel-tune.ini` vào `99-spanel.ini`; thêm `fcntl.flock` khi ghi `alert-webhooks.json`; chặn redirect và IP nội bộ/loopback trong webhook cảnh báo; dedupe cảnh báo malware theo `scan_id`.

### 🖥️ Gia cố Interactive PTY, Snapshot `helper.d` & Malware Jobs ([PR #80](https://github.com/shostwp-byte/spanel/pull/80))
- **V11 & P3 #10/#11 (PTY non-blocking):** Đặt `O_NONBLOCK` trên PTY master fd, dùng `loop.add_reader` / `loop.add_writer` có giới hạn dung lượng nhập (`4096B`), giới hạn 3 phiên PTY/user, idle timeout 15 phút, kiểm tra lại quyền định kỳ, `wait()` thu dọn tiến trình con chống zombie; chặn user hệ thống/UID < 1000 và thêm tiền tố `-` cho `InaccessiblePaths` trong `70-terminal-pty.sh`.
- **V13 & P3 #13 (Snapshot & cập nhật `helper.d` không gián đoạn):** Đưa `/usr/local/lib/spanel-helper.d` vào `panel-snapshot-create/restore` và đổi sang cơ chế cập nhật từng tệp bằng atomic rename trong cả snapshot restore lẫn `update.sh`.
- **V14 & P3 #8 (Đồng bộ Job Malware & `is_admin_role`):** Tự động đồng bộ trạng thái hoàn tất của các job `mlw-*` từ bộ quét mã độc vào Task Drawer, kích hoạt cảnh báo `malware_detected` khi có file nhiễm, cho phép xóa job ngoài quá TTL, và dùng `is_admin_role()` trong `api/jobs.py`.

### 🎨 Hoàn thiện Giao diện Licensing, Site Workspace & i18n Backups ([PR #77](https://github.com/shostwp-byte/spanel/pull/77), [PR #81](https://github.com/shostwp-byte/spanel/pull/81))
- **Trang Licensing ([PR #77](https://github.com/shostwp-byte/spanel/pull/77)):** Chuyển lưới tính năng Enterprise sang chuẩn 4×2 / 2×4 / 1 cột sử dụng design tokens thực của `theme.css`, cập nhật lệnh cài đặt nhanh từ `1.0.7` lỗi thời sang nhánh `main` kèm tab ghim đúng tag phiên bản hiện tại.
- **Site Workspace, Modal, PG Rotate & Backups i18n ([PR #81](https://github.com/shostwp-byte/spanel/pull/81)):** Reset ngữ cảnh File Manager khi mở tab Files; khóa bộ chọn tên miền trên tab SSL trong Workspace; reset và báo lỗi trạng thái hiệu năng khi đổi domain; ẩn nút WordPress Manager với role không được phép; thêm hộp thoại xác nhận khi đổi mật khẩu PostgreSQL; dùng LIFO modal stack + `stopImmediatePropagation()` cho phím Escape; dịch `Success` và thay toàn bộ 26 khóa i18n thô trên trang Backups.

---

## [v1.4.1] — 2026-12-18

Bản vá giao diện cho trang **Custom HTTPD Configurations** ([PR #75](https://github.com/shostwp-byte/spanel/pull/75)):

- **Gỡ bỏ nút chết `DA BUILD REWRITE_CONFS` (`CustomHttpd.jsx`):** Xóa nút thừa còn sót từ giao diện DirectAdmin (không gắn hành động; SPanel tự kiểm tra `nginx -t` và reload ngay khi bấm **Save**) cùng các nút trang trí không có sự kiện (`Columns`, `Refresh`, `HelpCircle`).
- **Kích hoạt bộ lọc chế độ tìm kiếm tên miền:** Nối hoạt động thật cho dropdown `Starts With / Contains / Ends With` trên danh sách cấu hình Nginx tùy chỉnh.

---

## [v1.4.0] — 2026-12-18

Bản phát hành hoàn tất toàn bộ **Giai đoạn 4 (Hardening & Production Completeness)** ([PR #69](https://github.com/shostwp-byte/spanel/pull/69) – [PR #73](https://github.com/shostwp-byte/spanel/pull/73)), đóng dứt điểm 5 lỗ hổng kỹ thuật & pháp lý cốt lõi cho vận hành thương mại:

### 🔐 Khóa cứng Redis Production & Cô lập Per-User Redis Unix Socket ([PR #69](https://github.com/shostwp-byte/spanel/pull/69))
- **Khóa Redis hệ thống (`installer/install.sh` & `installer/update.sh`):** Vô hiệu hóa hoàn toàn user `default` không mật khẩu (`user default off`), bật `aclfile /etc/redis/users.acl`, tạo mật khẩu ngẫu nhiên tại `/etc/spanel/redis.pass` (`0640 root:spanel`) cho tài khoản `spanel_panel` và tự động nâng cấp `REDIS_URL` trên các VPS đang chạy.
- **Per-User Redis Unix Socket trong Cgroup Slice (`spanel-redis@.service`, `60-pg-redis.sh`, `pg_redis.py`):** Cấp tiến trình Redis riêng chạy dưới UID khách hàng trên Unix Socket `/home/<user>/.redis/redis.sock`, gắn trực tiếp vào `user-<uid>.slice` với `MemoryMax` + `MemorySwapMax=0` (giữ tương thích ngược với Redis ACL).
- **Tích hợp tự động vào Laravel & WordPress (`laravel_manager.py`, `wordpress_manager.py`):** Loại bỏ hoàn toàn mẫu `.env` `REDIS_PASSWORD=null` trên `127.0.0.1:6379`; tự điền socket/ACL cô lập riêng cho Laravel và bổ sung API bật/tắt **Redis Object Cache** cho WordPress *(đính chính: endpoint WordPress bị lỗi `NameError` trên `v1.4.0`–`v1.4.1`, đã sửa và kiểm thử thực tế tại `v1.4.2`)*.

### 🧹 Dọn sạch 100% tính năng giả lập ("Credibility Cleanup", [PR #70](https://github.com/shostwp-byte/spanel/pull/70))
- Gỡ bỏ hoàn toàn endpoint giả lập `backend/app/api/ai.py` (`/api/ai/chat`) và component `AIAssistant.jsx` (SPanel đã có **MCP / AI Assistants** thật).
- Đổi tên `ApacheHandlers.jsx` → `NginxHandlers.jsx` cùng route chuẩn `/nginx-handlers` (giữ alias tương thích ngược `/apache-handlers`), khớp 100% kiến trúc Nginx.

### ⚡ Nối "mạch máu" thật cho Unified Job Queue & 5 Proactive Alerts ([PR #71](https://github.com/shostwp-byte/spanel/pull/71))
- Bổ sung `sync_external_job()` & `track_job()` trong `job_queue.py`, phản chiếu trực tiếp toàn bộ tiến độ & log của **Backup / Restore / SFTP Backup, Cấp SSL, Cài PHP, Quét Malware** vào **Live Task Drawer**.
- Nối đầy đủ cả 5 cảnh báo chủ động (`disk_usage_high`, `ssl_expiring_soon`, `malware_detected`, `brute_force_spike`, `backup_failed`) tới các bộ thu thập trên máy chủ *(đính chính: đọc hạn chứng chỉ Let's Encrypt dưới `/etc/letsencrypt/live/` và đồng bộ hoàn tất job `mlw-*` được khắc phục hoàn chỉnh qua root helper tại `v1.4.2`)*.

### 🖥️ Interactive PTY Web Terminal (Mount Namespace) & Security CI Gates ([PR #72](https://github.com/shostwp-byte/spanel/pull/72))
- **Interactive PTY Shell thật (`70-terminal-pty.sh`, `terminal.py`, `Terminal.jsx`):** Khởi chạy phiên bash tương tác song công bằng `systemd-run --pty` trong `user-<uid>.slice` với `PrivateTmp=yes`, `ProtectProc=invisible`, `TemporaryFileSystem=/home:ro` + `BindPaths=/home/<user>` (ẩn hoàn toàn `/home` và tiến trình khách khác) và hỗ trợ `TIOCSWINSZ` resize, pipe `|`, wildcard `*.php`, `>`, `nano`/`vim`.
- **Nâng cấp GitHub Actions CI (22 checks):** Bổ sung job **Live `nginx -t`** kiểm chứng cú pháp thực tế cho cả 4 mẫu vhost (`WordPress + SSL + FastCGI Cache`, `Laravel + Cache Bypass`, `Static`, `Node.js Proxy`) và job **Security Static Analysis** chạy `shellcheck`, `bandit` (0 lỗi High sau khi bổ sung `usedforsecurity=False` & kiểm duyệt `# nosec`) và `pip-audit`.

### 📜 Chuẩn hóa Pháp lý `AGPL-3.0` ([PR #73](https://github.com/shostwp-byte/spanel/pull/73))
- Bổ sung tệp [NOTICE](NOTICE) và cập nhật mục bản quyền trong [README.md](README.md) tuân thủ đầy đủ Điều 4, 5 & 13 giấy phép **GNU AGPL-3.0** (ghi nhận nguồn gốc `BNIX-VN/bpanel` và nhật ký mở rộng của SPanel).

---

## [v1.3.0] — 2026-12-18

Bản phát hành hoàn tất toàn bộ **Giai đoạn 3 (Tính năng Thương mại & Cạnh tranh: Telemetry 30 ngày, Cảnh báo chủ động, Nginx HTTP/3 + Brotli + 1-Click Page Cache, PostgreSQL & Per-User Redis ACL)** ([PR #64](https://github.com/shostwp-byte/spanel/pull/64) – [PR #67](https://github.com/shostwp-byte/spanel/pull/67)):

### 📊 Lịch sử Tài nguyên 7–30 ngày ([PR #64](https://github.com/shostwp-byte/spanel/pull/64))
- **Kho lưu trữ SQLite WAL Rollup độc lập (`telemetry_history.py`):** Lưu mẫu rollup siêu nhẹ ở 3 mức độ phân giải (`1m` cho 24 giờ, `15m` cho 7 ngày, `1h` cho 30 ngày) kèm tự động dọn dữ liệu quá hạn, tách hoàn toàn khỏi cơ sở dữ liệu vận hành chính `spanel.db`.
- **API & Biểu đồ chọn khoảng thời gian (`GET /api/resources/telemetry/history`, `TelemetryChart.jsx`):** Khóa chặt quyền RBAC theo Admin/Reseller/User và bổ sung thanh chọn nhanh `Live · 1h · 24h · 7d · 30d` ngay trên biểu đồ Tổng quan.

### 🔔 Cảnh báo chủ động theo ngưỡng & Lịch sử gửi ([PR #65](https://github.com/shostwp-byte/spanel/pull/65))
- **5 sự kiện cảnh báo vận hành thiết yếu (`alert_webhooks.py`):** Bổ sung `disk_usage_high` (ngưỡng cảnh báo / nguy kịch), `ssl_expiring_soon` (số ngày báo trước), `malware_detected`, `brute_force_spike` (lượt chặn/giờ) và `backup_failed` kèm cơ chế cooldown chống spam và đánh giá tự động trong `resource_monitor.py`.
- **Lịch sử 50 cảnh báo gần nhất & Giao diện cấu hình (`GET /api/services/alert-webhook/history`, `AlertWebhookCard.jsx`):** Tùy chỉnh trực tiếp ngưỡng cảnh báo, xem lịch sử gửi và phản hồi trạng thái HTTP khi bấm **Send test**.

### ⚡ Nginx Modern Performance Stack: HTTP/3, Brotli & 1-Click Page Cache ([PR #66](https://github.com/shostwp-byte/spanel/pull/66))
- **Tối ưu tầng Nginx an toàn (`nginx.py` + `GET/PUT /api/websites/{id}/performance` + `POST .../purge-cache`):** Tự động nhận diện module `ngx_brotli` và HTTP/3 QUIC, bật/tắt Brotli theo từng tên miền, bật nhanh **1-Click FastCGI Page Cache** hỗ trợ 2 preset bỏ qua cache chuẩn cho **WordPress / WooCommerce** và **Laravel (Session / CSRF / Livewire)**, kèm kiểm tra `nginx -t` + rollback tự động và xóa cache tách biệt theo tên miền ngay trong **Site Workspace** *(đính chính: lệnh xóa cache thực tế trên `/var/cache/nginx/spanel-fastcgi` và lưu bền vững cấu hình vào DB được sửa hoàn chỉnh tại `v1.4.2`)*.

### 🐘 PostgreSQL & Per-User Redis ACL cách ly ([PR #67](https://github.com/shostwp-byte/spanel/pull/67))
- **Helper module mới (`installer/files/helper.d/60-pg-redis.sh`):** Bổ sung các tác vụ quản lý PostgreSQL (`pg-db-create/password/drop`) và Redis 6+ ACL (`redis-acl-set/del`) truyền mật khẩu an toàn qua `stdin` (không lộ qua argv/`ps`).
- **Tách biệt hoàn toàn theo Tenant (`pg_redis.py`, `api/pg_redis.py`, `PgRedisSection.jsx`):** Quản lý cơ sở dữ liệu PostgreSQL (áp dụng hạn mức gói) và cấp tài khoản **Per-User Redis ACL** khóa cứng tiền tố khóa `user:<username>:*` cùng vô hiệu hóa toàn bộ lệnh nguy hiểm/quản trị (`-@dangerous -@admin -@blocking`), tích hợp trực tiếp trong trang **Databases**.

---

## [v1.2.0] — 2026-12-18

Bản phát hành hoàn tất toàn bộ **Giai đoạn 2 (Tái cấu trúc Hệ thống, Kiến trúc Helper Module hóa, Hàng đợi tác vụ nền thống nhất & Cổng kiểm thử Playwright E2E CI)** ([PR #58](https://github.com/shostwp-byte/spanel/pull/58) – [PR #62](https://github.com/shostwp-byte/spanel/pull/62)):

### 🧩 Tách Module `spanel-helper.sh` an toàn tuyệt đối ([PR #58](https://github.com/shostwp-byte/spanel/pull/58) & [PR #59](https://github.com/shostwp-byte/spanel/pull/59))
- **Bộ nạp allowlist bảo mật cao (`HELPER_ALLOWED_MODULES` + `load_helper_modules()`):** Khóa chặt quyền sở hữu `UID 0`, cấm symlink và cấm quyền ghi nhóm/mọi người (`mode & 022 == 0`) trên toàn bộ `/usr/local/lib/spanel-helper.d`, đồng thời cập nhật `installer/install.sh` và `installer/update.sh` nạp hoán đổi nguyên tử (atomic stage & swap) cùng kiểm tra `bash -n` trong CI.
- **Giảm hơn 4.267 dòng khỏi file đơn khối `spanel-helper.sh` (14.315 → 10.048 dòng):** Tách 4 phân hệ độc lập vào `installer/files/helper.d/`: `20-dns.sh` (DNS), `30-mail.sh` (Mail/Exim/Rspamd/Dovecot), `40-firewall.sh` (Firewall/iptables/CSF), và `50-maldet.sh` (Malware Scanner), giữ 100% tương thích hành vi và toàn bộ bộ test hồi quy.

### 🏗️ Tái cấu trúc App Managers (`WordPress` · `Laravel` · `Node.js`, [PR #60](https://github.com/shostwp-byte/spanel/pull/60))
- **Backend Schemas:** Tách 26 Pydantic schema khỏi 3 file API lớn sang `backend/app/schemas/{wordpress_manager,laravel_manager,nodejs_manager}.py` (re-export đầy đủ để đảm bảo tương thích ngược 100%).
- **Frontend Helpers:** Tách toàn bộ preset & helper sang `frontend/src/pages/managers/{wpHelpers.js,laravelHelpers.jsx,nodejsHelpers.jsx}` kèm bộ unit test `managerHelpers.test.js`.

### ⚡ Hàng đợi Tác vụ chạy nền thống nhất & Live Task Drawer ([PR #61](https://github.com/shostwp-byte/spanel/pull/61))
- **Unified Job Queue (`backend/app/services/job_queue.py` + `backend/app/api/jobs.py`):** Hỗ trợ lưu trạng thái trên Redis có fallback tự động sang bộ nhớ trong, `ThreadPoolExecutor(max_workers=4)`, cập nhật tiến độ & log theo thời gian thực (`JobReporter`), kèm kiểm soát truy cập RBAC chặt chẽ theo chủ sở hữu / quản trị viên qua 3 endpoint `GET /api/jobs`, `GET /api/jobs/{job_id}`, `DELETE /api/jobs/{job_id}`.
- **Live Task Drawer (`TaskDrawer.jsx` + `TopHeader.jsx`):** Nút **Tác vụ chạy nền** kèm huy hiệu số lượng đang chạy trên thanh tiêu đề, ngăn trượt hiển thị thanh tiến độ, trạng thái, log chi tiết và cơ chế polling thông minh (chỉ chạy khi mở drawer hoặc có tác vụ đang hoạt động).

### ✅ Cổng kiểm thử Frontend Quality Gate & Playwright E2E trên CI ([PR #62](https://github.com/shostwp-byte/spanel/pull/62))
- **Vitest 11 file / 44 tests:** Mở rộng kiểm thử cho `helpers.js`, `uiGuards.js`, `TopHeader`, `navMeta.js`, `TaskDrawer`, `SiteWorkspace`, UI Kit, và các chốt chặn CSS/Native Dialog.
- **Playwright E2E & Responsive Smoke (`frontend/e2e/smoke.mjs` + job `frontend-e2e` trong CI):** Tự động chạy Chromium headless kiểm tra toàn bộ luồng Đăng nhập, Tổng quan, Tên miền, Site Workspace, SSL, SFTP, Live Task Drawer và Dark Mode trên 3 kích thước màn hình (`1440×900`, `768×1024`, `390×844`) đảm bảo 0 lỗi console, 0 exception và 0 tràn ngang (`scrollWidth <= clientWidth`).

---

## [v1.1.0] — 2026-12-18

Bản phát hành hoàn tất toàn bộ **Giai đoạn 1 (Chuẩn hóa UX/UI & Kiến trúc Frontend)** ([PR #52](https://github.com/shostwp-byte/spanel/pull/52) – [PR #56](https://github.com/shostwp-byte/spanel/pull/56)) cùng mở rộng **PHP Settings tùy chỉnh toàn diện** ([PR #51](https://github.com/shostwp-byte/spanel/pull/51)):

### 🎨 UI Primitives Kit, Xóa sạch hộp thoại trình duyệt & Chuẩn hóa CSS
- **Bộ UI Primitives Kit scoped (`.sp-ui-*`, [PR #52](https://github.com/shostwp-byte/spanel/pull/52)):** Bổ sung bộ thành phần chuẩn (`Modal`, `ConfirmDialog`/`ConfirmProvider`/`useConfirm`, `PageHeader`, `SectionCard`, `Tabs`, `DataTable`, `StatusBadge`, `FormSection`) hỗ trợ đầy đủ Light/Dark mode, phím ESC, khóa scroll an toàn và xác nhận `requireText` cho thao tác nguy hiểm.
- **Thay sạch 131 hộp thoại `confirm()` / `alert()` / `prompt()` trên 38 file ([PR #53](https://github.com/shostwp-byte/spanel/pull/53)):** Toàn bộ hộp thoại trình duyệt thô được thay bằng `ConfirmDialog` có nhận diện ngữ nghĩa (`danger` / `warning` / `info`), nâng cấp ô nhập mật khẩu/passphrase sang chế độ ẩn (`inputType: 'password'`), kèm chốt chặn tự động (`noNativeDialogs.test.js` + ESLint `no-restricted-globals`).
- **Dọn 105 block CSS trùng lặp & chuẩn hóa trang cốt lõi ([PR #54](https://github.com/shostwp-byte/spanel/pull/54)):** Loại bỏ 753 dòng CSS thừa bị ghi đè hoàn toàn trong `style.css`, đưa toàn bộ modal rời rạc của `Sftp.jsx` và `Databases.jsx` về `<Modal>` thống nhất, xóa sạch inline `style={{}}` tĩnh trên `Ssl`, `Sftp`, `Databases`, `PhpConfig` kèm test `cssIntegrity.test.js`.

### 🧭 Tách `App.jsx`, Deep-Link URL Routing & End-User Site-Centric Workspace
- **Tách 4 module chuyên trách khỏi `App.jsx` (-765 dòng, [PR #55](https://github.com/shostwp-byte/spanel/pull/55)):** Tách `panelRouter.js`, `useTheme.jsx`, `appFormatters.js` (đồng thời sửa lỗi hiển thị quyền POSIX `permissionSymbols` từ `rwer-er-e` thành `rwxr-xr-x`), và `DonateModal.jsx`; bổ sung hỗ trợ URL deep-link `/domains/:domain/:tab` và `?site=<id>` đồng bộ chuẩn `pushState`/`popstate`.
- **End-User Site-Centric Workspace ([PR #56](https://github.com/shostwp-byte/spanel/pull/56)):** Bấm vào tên miền ở trang **Domains** mở thẳng không gian quản trị thống nhất `/domains/:domain/:tab` với 7 tab (`Overview · Files · SSL · Databases · Backups · Security · Logs`), bộ chuyển nhanh giữa các tên miền và khóa chặt quyền sở hữu theo tenant.

### ⚙️ Cấu hình PHP & OPcache tùy chỉnh trong PHP Settings ([PR #51](https://github.com/shostwp-byte/spanel/pull/51))
- Bổ sung trực tiếp các thông số tùy chỉnh vào **Server Manager → PHP Settings**: `max_file_uploads`, `opcache.memory_consumption` (`16`–`4096` MB), `opcache.interned_strings_buffer`, `opcache.max_accelerated_files`, `opcache.revalidate_freq`, `opcache.validate_timestamps`, `realpath_cache_size`, `realpath_cache_ttl`, `expose_php`, và `date.timezone`, đồng bộ allowlist trong `spanel-helper.sh` và hài hòa thứ tự nạp với Auto tune PHP (`php.ini` → `95-spanel-tune.ini` → `99-spanel.ini`).

---

## [v1.0.19] — 2026-12-14

Bản phát hành áp dụng tổng thể chính sách bảo mật trình duyệt **HTTP `Permissions-Policy`** cho mọi loại hình ứng dụng (**WordPress, Laravel, Node.js, Docker**) ([PR #50](https://github.com/shostwp-byte/spanel/pull/50), cắt tag chuẩn trên `main` sau khi merge):

### 🛡️ Đồng bộ `Permissions-Policy` toàn hệ thống (WordPress · Laravel · Node.js · Docker)
- **Tầng Nginx upstream-aware cho cả FastCGI & Proxy (`wordpress.conf.j2`, `php.conf.j2`, `nginx.py`, `installer/update.sh`):** Mở rộng cơ chế tự động gộp `$spanel_pp_camera, $spanel_pp_microphone, $spanel_pp_geolocation, ...` sang toàn bộ website **WordPress** và **Laravel/PHP** (tương đương Node.js/Docker), tự động gộp header ứng dụng/plugin trả về mà không sinh 2 header xung đột, và tự nâng cấp các vhost FastCGI hiện có khi chạy `update.sh`.
- **Bảo toàn qua Backup Restore & API (`backup.py`, `wordpress_manager.py`, `laravel_manager.py`):** Giữ nguyên `permissions_policy` khi khôi phục sao lưu và trả đầy đủ cấu hình trên API của WordPress Manager / Laravel Manager.
- **Giao diện quản trị dùng chung (`PermissionsPolicyPanel.jsx`):** Tích hợp trực tiếp bảng cấu hình quyền trình duyệt (`Camera`, `Microphone`, `Geolocation`, `Payment`, `Display Capture`, `Fullscreen`, cùng nhóm mở rộng `Autoplay`, `USB`, `Bluetooth` + xem trước header thực tế) vào **WordPress Manager**, **Laravel Manager**, **Node.js Manager** và **Docker / Applications**.

---

## [v1.0.18] — 2026-12-14

Bản phát hành tái cấu trúc toàn diện trang **SSL Certificates** theo chuẩn giao diện phẳng của trang **Domains** ([PR #49](https://github.com/shostwp-byte/spanel/pull/49), cắt tag chuẩn trên `main` sau khi merge):

### 🎨 Giao diện SSL Certificates đồng bộ trang Domains
- **Gỡ hoàn toàn khung lồng nhau (`Ssl.jsx`, `ui.css`):** Thay 2 thẻ `.section` chồng nhau và hộp `.table` lồng viền bằng bố cục 3 phần chuẩn của trang `Domains`: thanh Breadcrumb + pill chọn tên miền trên cùng (`.ssl-top-bar`), tiêu đề + nút `Install / Renew SSL` đặt trực tiếp trên canvas (`.ssl-page-header`), và một thẻ thống nhất duy nhất (`.ssl-unified-card`).
- **Thanh tìm kiếm, chế độ SSL phẳng & bảng HTML gọn nhẹ:** Gộp thông tin tên miền đang chọn + tỷ lệ bảo mật + tìm kiếm/làm mới vào một toolbar đầu thẻ, giữ underline tab bar cho 4 chế độ (`Let's Encrypt`, `Manual`, `Wildcard (Cloudflare)`, `Use existing`), và hiển thị danh sách website bằng bảng HTML phẳng (`.ssl-domains-table`) phân tách bằng đường kẻ mảnh.

---

## [v1.0.17] — 2026-12-14

Bản phát hành xử lý toàn bộ 5 phát hiện của **Thẩm định Độc lập Lần 24 (N1–N5)** cùng đợt tinh chỉnh bố cục **Laravel Manager** và **SSL Certificates** ([PR #48](https://github.com/shostwp-byte/spanel/pull/48), cắt tag chuẩn trên `main` sau khi merge):

### 🌐 Đa ngôn ngữ, Kiểm thử & Chất lượng (Audit Round 24: N1–N5)
- **Khôi phục trọn bộ bản dịch tiếng Việt (`N1`):** Đưa lại 13 khoá bị sót ở đầu file `vi.js` (bao gồm `Add Domain`, `Domain settings`, `Search domain, alias, or path`, `File path`, `Path:`, `Root`, `Shortcut`...) vào `tools/i18n/vi_part17.py`, bổ sung 8 khoá còn thiếu ở nhóm UI Redesign/SSL vào `vi_part18.py`, và sửa `tools/i18n/gen_vi.py` sắp xếp các part theo thứ tự số.
- **Unit Test thực thi bằng Vitest & kiểm tra độ phủ i18n (`N2`):** Tách logic thuần sang `frontend/src/utils/uiGuards.js` và `otpSlots.js`, bổ sung Vitest (`npm test`) chạy tự động trên GitHub Actions CI (8/8 test gọi mã thực + kiểm tra 100% độ phủ `t()` cho Redesign/Login/SFTP/SSL & 11 khoá N1), gỡ toàn bộ test grep chuỗi trong `tests/test_release_round23_regressions.py`.
- **Hỗ trợ tự điền mã 2FA OTP (`N5`):** Gỡ `maxLength={1}` trên 6 ô OTP ở `LoginView.jsx` để bàn phím iOS (`one-time-code`) và trình quản lý mật khẩu tự điền đủ 6 chữ số mà vẫn sửa từng ô giữa chính xác.
- **Đồng nhất chân hộp thoại (`N4`) & cập nhật tài liệu (`N3`):** Gỡ luật `.modal-card > .modal-actions` xung đột độ ưu tiên trong `brand.css`, chuyển các modal ở `Mail.jsx`, `Backups.jsx`, `Databases.jsx` sang `.modal-footer`, và bổ sung đầy đủ PR #46/#47 cùng ngày phát hành thực tế cho mục `v1.0.16`.

### 🎨 Tinh chỉnh Giao diện Laravel Manager & SSL Certificates
- **Laravel Manager (`LaravelManager.jsx`, `ui.css`):** Sửa lỗi toàn cục `input[type="checkbox"]` thiếu `width: auto` làm checkbox trôi giữa dòng; thiết kế lại tab **Bảo mật & Gia cố Laravel** thành danh sách thống nhất (`.lv-sec-list` / `.lv-sec-row`) với checkbox `16×16` sát lề trái, tiêu đề/mô tả trải rộng rõ ràng; làm gọn sub-tab dạng underline và lưới tổng quan 2 cột responsive.
- **SSL Certificates (`Ssl.jsx`, `ui.css`):** Gỡ hoàn toàn các đường viền lồng nhau bằng cách gộp tiêu đề + dropdown chọn website (`.ssl-manage-head`), chuyển hộp trạng thái thành dải ngang không viền (`.ssl-status-strip`), chuyển thanh chế độ SSL sang underline tab bar phẳng, và chuyển bảng `All websites` sang danh sách phân tách bằng đường kẻ mảnh.

---

## [v1.0.16] — 2026-12-09

Bản vá tổng thể xử lý 100% các phát hiện của **Thẩm định Độc lập Lần 23** cùng các tinh chỉnh giao diện Đăng nhập & SFTP ([PR #45](https://github.com/shostwp-byte/spanel/pull/45), [PR #46](https://github.com/shostwp-byte/spanel/pull/46), [PR #47](https://github.com/shostwp-byte/spanel/pull/47), cắt tag chuẩn trên `main` sau khi merge):

### 🛠️ Sửa lỗi P2 & Ổn định Nghiệp vụ
- **Lọc tài khoản tạm ngưng (`F1`):** Sửa bộ lọc `Suspended Only` / `/suspend` và `Active Only` trong `Users.jsx` kiểm tra đúng trường `u.is_active` (`false`/`true`) khớp schema `UserOut`.
- **Chống chuyển hướng sớm khi reload trang Ứng dụng (`F2`):** Bổ sung cờ `siteApps.loaded` vào `AppContext` để End User reload `/nodejs-manager`, `/docker-manager`, `/applications` không bị đẩy về Dashboard trước khi `loadSiteApps()` tải xong.

### 🔒 Sửa lỗi P3 Backend & Giao diện
- **Tối ưu đồng bộ SFTP khi cập nhật (`U1`):** `reconcile_site_owned_records` so sánh `sftp_acc.chroot_path` với `sftp_accounts.chroot_path_for(sftp_acc.linux_user)` thay vì `site.root_path`, loại bỏ việc gọi thừa `sftp-account-ensure` và `systemctl daemon-reload` trên các tài khoản SFTP khoẻ mạnh; đồng bộ fake test Round 22 theo đường dẫn chroot thực tế.
- **Tách bạch & ghi audit `PATCH /websites/{id}` đổi chủ (`U2`):** Từ chối yêu cầu `PATCH` trộn `owner_id` với trường khác (HTTP 400 trước khi mutate) và bật `emit_audit=True` để ghi nhận đầy đủ `transfer_website_owner` kèm `new_owner=<username>`.
- **Cô lập tuỳ chọn khi Impersonate & bảo toàn lựa chọn ở trang đăng nhập (`F3`):** Bỏ `GET/PATCH /users/me/preferences` khi `currentUser.impersonated` là `true`; giữ nguyên `theme`/`lang` người dùng vừa đổi trên `LoginView` khi đăng nhập.
- **Drawer di động bỏ qua trạng thái thu gọn Desktop (`F4`):** `SidebarShell` bỏ qua `sidebarCollapsed` khi `drawerOpen` đang bật, đảm bảo nhóm menu xổ bình thường và không ghi đè tuỳ chọn thu gọn Desktop.
- **Hoàn thiện 2FA OTP, Toast đăng nhập, Bàn phím Ghim, i18n & Menu Reseller (`F5`–`F9`):** Ô OTP 2FA dùng mảng cố định 6 vị trí `otpSlots`; tắt error toast trùng lặp trên `LoginView`; sửa `onKeyDown` thẻ chức năng bỏ qua nút Ghim con; đưa toàn bộ chuỗi tiếng Việt thêm tay vào `tools/i18n/vi_part17.py` + `vi_part18.py` và tái sinh `frontend/src/locales/vi.js` qua `gen_vi.py`; khôi phục lối vào `Suspend / Unsuspend` cho Reseller.
- **Tối giản Trang Đăng nhập ([PR #46](https://github.com/shostwp-byte/spanel/pull/46)):** Gỡ bỏ nhãn `hostname:port • TLS / HTTPS`, chuỗi `hostname:port` góc dưới trái cột Brand, nhãn `SSL Encrypted Connection` và thanh footer trùng lặp dưới cột Form.
- **Hoàn thiện hộp thoại đặt mật khẩu SFTP ([PR #47](https://github.com/shostwp-byte/spanel/pull/47)):** Chuẩn hóa modal `Set SFTP password` / `Reset SFTP password` sang `.modal-card.modal-sm`, `.modal-footer`, nút đóng `.icon-button`, hỗ trợ bật/tắt ẩn mật khẩu cho `Current password` & đóng nhanh bằng `Escape`, đồng thời mở rộng quy tắc `.modal-actions` / `.modal-header h3` toàn cục trong `ui.css`.

---

## [v1.0.15] — 2026-12-06

Bản cập nhật tinh chỉnh UX & tối ưu kiến trúc điều hướng `v1.0.15` (cắt từ nhánh `release/1.0.14`, [PR #44](https://github.com/shostwp-byte/spanel/pull/44)):

### 📈 Biểu đồ Real-time CPU & RAM Telemetry mượt 60fps
- Thay `preserveAspectRatio="none"` bằng đo kích thước thực tế qua `ResizeObserver` (`viewBox="0 0 W H"`) giúp chữ trục và nét vẽ sắc nét, không bị kéo giãn.
- Áp dụng **Monotone Cubic Hermite Spline (Fritsch-Carlson)** kết hợp nội suy **60fps (`requestAnimationFrame`, ease-out 620ms)** cho cả đường dữ liệu lẫn trần trục Y (hysteresis `40/60/80/100%`), nâng lên 20 điểm mẫu với nhịp 3 giây (`silent: true`) và điểm live phát sáng tại `0s`.

### 🧭 Sidebar chuẩn Concept & Tinh gọn Hệ thống Menu (Gói 1 + Gói 2)
- **Trang Đăng nhập thế hệ mới (`LoginView.jsx`):** Thiết kế chia đôi màn hình trên Desktop (Brand Mesh Panel tối hỗ trợ ảnh nền Whitelabel, hiển thị hostname/port/TLS thực, 2 thẻ tính năng bảo mật & giám sát) và thẻ nổi tối giản kèm thanh Brand gọn trên Tablet/Mobile; hỗ trợ Hiện/Ẩn mật khẩu, cảnh báo Caps Lock, hộp lỗi nội tuyến, màn hình **2FA 6 ô OTP** tự nhảy ô/dán clipboard, Passkey WebAuthn và Demo Accounts.
- **Sidebar sát mẫu concept:** Ô lọc bo mềm không viền gắt, nút `Tổng quan` bo pill mềm, 6 tiêu đề nhóm **VIẾT HOA căn sát lề trái** kèm mũi tên chevron (thu gọn mặc định dạng accordion, `line-height: 1.55` tránh cắt dấu tiếng Việt), nút Heart viền mảnh và tự đẩy phiên bản `v1.0.15` sang dòng phụ khi tên thương hiệu dài (`> 9` ký tự).
- **Khắc phục 7 điểm nghẽn điều phối:** Đồng bộ `mailTab` giữa `App.jsx` và `Mail.jsx` (Admin vào thẳng `Queue`, User `Spam Filters` vào thẳng `Domains`/Spam); cuộn về đầu trang trên `.sp2-content-scroll` khi chuyển trang; bổ sung guard `nodejs_manager` và ẩn mục addon chưa cài ở Admin (`dns`, `mail`, `malware`); nâng cấp `Ctrl+K` tìm kiếm theo cả nhãn gốc tiếng Anh + mô tả + thêm lối tắt 2FA; sửa nút `Đã ghim` trên Mobile Bottom Nav cuộn mượt tới `#pinned-section`; thêm bộ lọc trạng thái `Đang tạm ngưng` trực tiếp trong `Users.jsx`.
- **Cân bằng 6 nhóm menu Admin & tương thích ngược 100% route cũ:** Gom sub-tab `Tất cả / Của tôi / Reseller / Quản trị viên` vào `Users.jsx` và `Gói Người dùng / Gói Đại lý` vào `Packages.jsx`; sắp xếp lại 2 nhóm `Bảo mật & Tường lửa` và `Giám sát & Nhật ký`; chuẩn hóa tên gọi chính xác (`Tường lửa Hệ thống`, `Quét Mã độc`, `Di chuyển & Nhập dữ liệu`, `Thống kê Tài khoản`) và tự ẩn nhóm `Hỗ trợ` trống ở Reseller/User khi chưa cấu hình `ticket_url`.

---

## [v1.0.14] — 2026-12-06

Phiên bản `v1.0.14` triển khai trọn bộ **UI/UX Redesign Đa Thiết Bị (Zero-Regression)** qua 5 giai đoạn (`PR #40`, `PR #41`, `PR #42`, `PR #43`), bảo toàn 100% logic của 51 trang chức năng hiện hữu, bổ sung đồng bộ tùy chọn giao diện qua Backend và đạt 10/10 tiêu chí nghiệm thu trên 5 độ phân giải (`360px`–`1440px`):

### ✨ Giao diện Đa Thiết Bị & Điều hướng Responsive (Giai đoạn 1–2)
- **Self-hosted Typography & Design Tokens (`theme.css`, `redesign-shell.css`):** Tự lưu trữ cục bộ 5 file variable `.woff2` (`Inter` Latin/Latin-Ext/Vietnamese + `JetBrains Mono` Latin/Vietnamese) tuân thủ chặt CSP `font-src 'self' data:`, bổ sung hệ token `--sp2-*` cho Light/Dark kế thừa biến `var(--primary)` (bảo toàn 100% Customize Skin / Whitelabel) và CSS đặt namespace `.sp2-*` tách biệt hoàn toàn khỏi 51 trang con (0 dependency npm mới).
- **App Shell Responsive (`SidebarShell`, `TopHeader`, `MobileBottomNav`, `ShellBanners`, `CommandPaletteModal`):**
  - Sidebar cố định `256px` hỗ trợ thu gọn `80px` trên Desktop, chuyển sang Slide-over Drawer + Backdrop mờ trên Tablet/Mobile (`< 1024px`), tích hợp ô lọc nhanh menu, thu gọn từng nhóm và tách rõ nút lọc **Đã ghim (`<Star>`)** với nút **Donate VietQR (`<Heart>`)**.
  - Top Header `56px` tối giản theo 3 breakpoint; Role Switcher kiểm soát quyền `canSwitchToAdmin`/`canSwitchToReseller` tự tách dải riêng dưới Header trên Mobile (`< 640px`), vùng chạm ≥ `36px`; nút đổi ngôn ngữ `VI/EN` nằm gọn trong Profile Popover trên Mobile; bảo toàn cả 2 dải **Full-Tenant Impersonation** và **UI Preview Mode** (thuần tiếng Việt).
  - Thanh điều hướng đáy **Mobile Bottom Navigation** (`Tổng quan`, `Tìm nhanh`, `Đã ghim`, `Danh mục`) và **Command Palette (`Ctrl+K`)** giữ nguyên tìm kiếm thực thể thật (Menu, Website, File, Database, App, User).

### 📊 Redesign Trang Tổng quan & Power-User UX (Giai đoạn 3)
- **4 thẻ KPI đồng bộ 3 vai trò (`KpiStatsGrid`):** Vòng tròn SVG Progress Ring trên Desktop (4 cột) / Tablet (2 cột) và tự chuyển sang thanh tiến độ ngang trên Mobile (`< 640px`, 2 cột).
- **Biểu đồ Telemetry SVG thời gian thực & Cột Trạng thái (`TelemetryChart`, `SideHealthPanel`):** Biểu đồ đường/vùng SVG thuần React tự đổi màu trục/lưới tức thì theo Light/Dark, Admin đọc ring-buffer 12 mẫu từ `/api/services/resource-usage` mỗi 5 giây; Reseller & User tuyệt đối không gọi API máy chủ gốc (tuân thủ chặt RBAC).
- **Lối tắt đã ghim & Lưới chức năng lọc nhóm (`PinnedShortcutsStrip`, `FeatureGroupsGrid`):** Thanh ghim lối tắt lọc theo vai trò, bộ lọc nhóm dạng Pill và lưới 5 / 3 / 2 cột điều hướng trực tiếp tới 51 trang thật.

### 🔄 Đồng bộ Tùy chọn Đa Thiết Bị & Bảo vệ Responsive 51 trang con (Giai đoạn 5)
- **API `GET/PATCH /api/users/me/preferences` + Alembic Migration `user_ui_preferences`:** Thêm cột nullable `users.ui_preferences` (1 Alembic head duy nhất), xác thực bắt buộc qua `Depends(get_current_user)`, kiểm định chặt `pinned`, `theme`, `lang`, `sidebar_collapsed`, đồng bộ 2 chiều với `localStorage` (tự bỏ qua ghi trong Demo Mode).
- **Bảo vệ chống tràn ngang & tầng `z-index`:** Cô lập cuộn ngang bảng dữ liệu trong `.sp2-content-scroll` và chuẩn hóa tầng modal/toast trên toàn bộ 51 trang con; bổ sung 154 bản dịch tiếng Việt đồng nhất trong `frontend/src/locales/vi.js`.

---

## [v1.0.13] — 2026-12-04

Bản vá bảo mật & toàn vẹn dữ liệu `v1.0.13` xử lý triệt để toàn bộ 3 phát hiện (`T1` P1, `T2` P3, `T3`) của Thẩm định Độc lập Lần 22 (`PR #38`):

### 🔒 Bảo mật Toàn vẹn Dữ liệu Đa Người thuê (`T1` — P1)
- **Hợp nhất hai đường đổi chủ Website (`PATCH /websites/{id}` & `POST /websites/{id}/transfer-owner`):** Đường gán tên miền cho người dùng qua `PATCH` (`owner_id`) giờ ủy quyền trực tiếp cho luồng chuẩn `_transfer_website_owner_locked`, chuyển đồng bộ toàn bộ `DatabaseAccount`, `SftpAccount` (kèm cập nhật `chroot_path`), `NodejsInstance`, `SiteApp`, `DnsZone`, `MailDomain`, `MailAccount` (kèm di chuyển maildir & đồng bộ mail server) và kiểm tra đầy đủ hạn mức database/SFTP/mailbox/storage của chủ mới. Chấm dứt hoàn toàn nguy cơ xóa tài khoản chủ cũ làm `DROP DATABASE` hoặc xóa mail domain của website đã chuyển sang chủ mới.
- **Tự động sửa dữ liệu bị lệch chủ khi nâng cấp (`migrate_reconcile_site_owned_records`):** Bổ sung `teardown.reconcile_site_owned_records` và bước di trú chạy tự động, idempotent trong `installer/update.sh` để rà soát và gán lại các bản ghi DB/SFTP/NodejsInstance/SiteApp/DNS/Mail từng bị lệch chủ trên các máy đang vận hành trước khi ai đó xóa tài khoản chủ cũ.

### 🛠️ Độ tin cậy Rollback & Tài liệu (`T2`, `T3`)
- **Đồng bộ vhost, worker và toàn bộ bản ghi liên quan khi rollback di chuyển ngược thất bại (`T2`):** Khi nhánh rollback đổi chủ/chuyển chủ không thể dời ngược runtime về đường dẫn cũ (hoặc `old_linux_user` rỗng), hệ thống gọi `reconcile_site_owned_records` cho website đó, đảm bảo WAF + Nginx vhost trỏ tới `new_root_path` (nếu vhost mới chưa kịp ghi) và resync worker tại `new_root_path` trước khi `db.commit()`.
- **Làm rõ giới hạn tối thiểu 1 kết nối/host cho MariaDB (`T3`):** Ghi rõ trong docstring `_per_host_connection_limits` hành vi cấp tối thiểu `1` kết nối cho mỗi loopback host khi tổng ngân sách `<= 3`.

---

## [v1.0.12] — 2026-11-26

Bản vá `v1.0.12` đóng toàn bộ các phát hiện P2/P3 qua hai vòng Thẩm định Độc lập Lần 20 (`PR #35`: `N1`–`N7`) và Lần 21 (`PR #36`: `R1`–`R4`), đồng thời chuẩn hóa tài liệu README (`PR #34`):

### 🔒 Bảo mật, Khóa Đồng bộ & Cách ly Tài nguyên (`N1`, `N2`, `N5`, `R2`, `R4`)
- **Khóa theo site xuyên suốt mọi thao tác phá hủy Website & Xóa Tài khoản (`N1`, `R2`):** `_get_site_operation_status` kiểm tra trực tiếp `lock_live` độc lập với file trạng thái hoàn tất trước đó; các thao tác `_rename_single_website`, `delete_website`, `transfer_website_owner`, đổi `owner_id` trong `update_website` và `delete_user` (qua `ExitStack` theo thứ tự `Website.id.asc()`) đều giữ trực tiếp `site_operation_lock` trong suốt quá trình thực thi để triệt tiêu TOCTOU và chặn xóa tài khoản khi bất kỳ site nào còn đang chạy `npm install` / `git-deploy`.
- **Bảo toàn mức hạn chế chống tấn công MariaDB & phân bổ kết nối ưu tiên `localhost` (`N2`, `R4`):** `change_database_password` và `create_database_credentials(allow_existing_user=True)` bảo toàn mức hạn chế chống tấn công từ cả `resource_monitor.cached_user_attack_state` lẫn giới hạn thực tế theo từng host trong `mysql.global_priv` (ngăn xoay mật khẩu DB để thoát chế độ chống tấn công); phân bổ ngân sách `MAX_USER_CONNECTIONS` theo trọng số phù hợp lưu lượng thực tế (`~65%` cho Unix socket `localhost` phục vụ PHP-FPM/WordPress, `~25%` cho `127.0.0.1`, `~10%` cho `::1` — mặc định `25` → `17 / 6 / 2` tổng `25`, chống tấn công `8` → `5 / 2 / 1` tổng `8`), kiểm chứng trực tiếp trên MariaDB 10.11 thật trong CI.
- **Tạo sẵn leaf cgroup scope cho Tenant Jail (`N5`):** Tách `ensure_tenant_cgroup_scope` tạo sẵn lá `user-<uid>.slice/spanel.scope` và áp hạn mức từ `/etc/spanel/limits/<user>.env` trước khi vào `unshare` ở cả `run_in_tenant_home_jail`, `terminal-exec` và `classify_all_tenant_workers`, bỏ nhánh ghi vào slice không phải lá (`EBUSY`) và ghi cảnh báo qua `logger` khi thất bại.

### 🛠️ Độ tin cậy Rollback, Cập nhật & Tài liệu (`N3`, `N4`, `N6`, `N7`, `R1`, `R3`)
- **Đồng bộ bền vững DB khi rollback đổi chủ/chuyển chủ thất bại (`N4`, `R1`):** Chỉ khôi phục `root_path`/`linux_user`, ghi lại vhost và resync worker sau khi di chuyển ngược runtime thành công; nếu di chuyển ngược thất bại (hoặc site cũ thiếu `old_linux_user`), lưu đồng bộ cả `website.owner_id`, `root_path`, `linux_user` và `NodejsInstance.owner_id` xuống DB (`db.commit()`) trước khi trả lỗi nhằm tránh lệch quyền giữa hai tenant và lệch giữa DB với đĩa.
- **Dấu `.applied` tin cậy cho `user-limits-apply --if-changed` & Restart Node.js khi sửa `.bin` (`N6`, `R3`):** Chỉ bỏ qua với `unchanged=1` khi tồn tại stamp `.applied` khớp digest hiện tại (xóa trước khi áp và chỉ ghi sau khi hoàn tất); `prepare_nodejs_app_as_user` báo hiệu khi có sửa/xóa stub `.bin` hỏng để `sync_nodejs_worker_unit` vẫn restart app trong chế độ `if-changed`.
- **Cảnh báo gia hạn Let's Encrypt khi đổi tên miền & Dọn mã mặc định (`N3`, `N7`):** Trả cảnh báo rõ trong `warnings` và `X-SPanel-Warning` khi đổi tên miền kế thừa chứng chỉ Let's Encrypt từ tên miền cũ; dẫn xuất `_DEFAULT_USER_RESOURCE_LIMITS` trực tiếp từ cột mặc định trên model `User`.

---

## [v1.0.11] — 2026-11-20

Bản phát hành `v1.0.11` chính thức kích hoạt **Node.js Manager** mặc định (`NODEJS_MANAGER_ENABLED=true`) sau khi hoàn tất toàn bộ hạng mục nhóm P2 của Thẩm định Lần 17 (`PR #31`) và khép kín 15/15 phát hiện bảo mật, độ tin cậy, cách ly đa người thuê, vận hành không gián đoạn và kiểm thử tích hợp MariaDB thật của Thẩm định Độc lập Lần 18 (`PR #32`):

### 🔒 Gia cố & Khép kín Toàn bộ Phát hiện Thẩm định Lần 18 (`V1..V6`, `M1..M8`)
- **MariaDB Loopback `ACCOUNT LOCK` nguyên tử, triệt tiêu `ERROR 1141` & CI MariaDB thật (`V1`, `P1-3`):** Đưa `ACCOUNT LOCK` trực tiếp vào `CREATE USER IF NOT EXISTS` và trước mọi `GRANT`/`REVOKE`; chèn `GRANT` trước `REVOKE ALL PRIVILEGES ON db.*` để các host loopback mới sinh (`127.0.0.1`, `::1`) trên máy nâng cấp từ `1.0.9` không bị lỗi `ERROR 1141`; chia trần `MAX_USER_CONNECTIONS` hợp lý trên 3 host loopback (`10`/host thay vì `25`/host); bổ sung job CI `MariaDB live integration` chạy SQL thật với `skip-name-resolve=1`.
- **Bảo toàn khóa ghi, tạm ngưng và giới hạn truy vấn khi Restore Backup (`V5`):** Luồng khôi phục cơ sở dữ liệu trong `backup.py` chỉ mở quyền tạm thời trong bước nạp dump SQL và luôn khôi phục lại `write_locked`, `ACCOUNT LOCK` và `hourly_limits` trong khối `finally` (kể cả khi import thất bại).
- **Khóa đồng bộ toàn diện Node.js Manager, chống hồi sinh dòng đã xóa & Polling Backoff (`M1`, `M5`, `M6`, `M7`):** Mọi endpoint ghi của Node.js Manager (`install`, `process`, `npm`, `env`, `security`, `permissions-policy`, `git-deploy`, `webhook`, `logs`, `detach`, `remove`) cùng các thao tác xóa/đổi tên/chuyển chủ website đều kiểm tra khóa theo site trước mọi thao tác ghi (kể cả trước ghi `.env`); `_update_instance_state` mặc định không tự tạo lại dòng đã bị gỡ; thu hồi khóa mồ côi nguyên tử qua `.reclaim` mutex; giải phóng khóa khi có ngoại lệ trước khi bàn giao `BackgroundTasks`; giao diện `NodejsManager.jsx` khóa toàn bộ nút ghi khi `active_operation.active` và tự động retry polling theo backoff luỹ tiến khi đứt mạng thoáng qua.
- **Kiểm trần tài nguyên Reseller khi tạo khách & thu hẹp phạm vi kiểm tra khi sửa lẻ (`M2`, `M3`):** Áp dụng `_enforce_reseller_resource_ceilings` (bao gồm cả 3 trường `mysql_max_*_per_hour`) trước bước tạo Linux user ở `users.py:create_user` và WHMCS `provisioning.py` (`create_account` / `change_package`), kể cả với gói chung của Admin; khi Reseller chỉ cập nhật thông tin lẻ trên khách cũ không đổi gói thì chỉ kiểm tra các trường trần có trong payload.
- **Đưa `site-app-install-deps` / `site-app-python-deps` / `site-app-git-pull` vào `/home` Jail + Cgroup Slice & tự sửa stub `.bin` hỏng (`V2`, `V6`):** Hợp nhất cơ chế `unshare` + `tmpfs /home` + `timeout --kill-after=10` + gán cgroup `user-<uid>.slice` (khi cgroup v2 sẵn sàng) vào hàm dùng chung `run_in_tenant_home_jail` trong `spanel-helper.sh`; phát hiện stub `node_modules/.bin/*` bị đứt đích từ tệp `.zip` thiếu gói để tự động chạy `npm install`.
- **Cập nhật Zero-Downtime trong `update.sh` (`V3`):** Bổ sung chế độ `if-changed` (`cmp -s`) cho `nodejs-worker-sync`, `laravel-worker-sync` và `user-limits-apply` để tránh restart hàng loạt ứng dụng và `daemon-reload` thừa khi cấu hình không đổi.
- **Bảo toàn SSL Let's Encrypt qua Helper khi đổi tên & hoàn thiện Rollback đổi chủ (`V4`, `M4`):** Kiểm tra SAN chứng chỉ hiện có cho cả mode `letsencrypt` và tra cứu cert tên miền mới qua `ssl.cert_info` thay vì đọc trực tiếp thư mục root-only `/etc/letsencrypt/live`; bổ sung rollback đầy đủ (dời ngược runtime, khôi phục vhost/WAF, resync worker khi dời ngược thành công) cho nhánh đổi chủ trong `update_website` và hiển thị cảnh báo rollback trong thông điệp lỗi.
- **Đồng bộ tài liệu cờ `NODEJS_MANAGER_ENABLED=true` mặc định (`M8`):** Cập nhật `README.md` và `CHANGELOG.md` khớp hoàn toàn với mặc định `nodejs_manager_enabled: bool = True` trên cả máy cài mới lẫn máy cập nhật (vẫn giữ 2 lớp cổng: addon `Application` và hạn mức gói `node_apps_limit = 0` mặc định, kèm hướng dẫn tắt khẩn cấp `NODEJS_MANAGER_ENABLED=false`).

### 🚀 Kích hoạt chính thức Node.js Manager & Hoàn thiện Nhóm P2 (`Round 17 P2-1..P2-5`)
- **Mặc định bật `nodejs_manager_enabled = True`:** Sau khi khép kín toàn bộ các hạng mục bảo mật và vận hành P1–P2 của đợt thẩm định Lần 17, tính năng **Node.js Manager** được bật mặc định trên `main` (vẫn giữ cơ chế công tắc ngắt khẩn cấp `NODEJS_MANAGER_ENABLED=false`).
- **Chặn thao tác trên Website chưa khởi tạo hoặc đã gỡ Node.js Manager (`P2-1`):** Toàn bộ nhóm endpoint `/api/nodejs-manager/instances/{website_id}/*` kiểm tra bắt buộc sự tồn tại của bản ghi `NodejsInstance` đang hoạt động (`detached == False`), trả `404` rõ ràng nếu chưa khởi tạo.
- **Chạy nền bất đồng bộ (`202 Accepted`) cho `process` & `git-deploy` kèm theo dõi trạng thái trực tiếp (`P2-2`):** Chuyển các tác vụ `npm install` / `npm run build` / `git-deploy` sang chạy nền với khóa theo site, bổ sung endpoint `GET /api/nodejs-manager/instances/{website_id}/operation-status` và banner tiến độ thời gian thực trên giao diện `NodejsManager.jsx` để tránh lỗi `504 Gateway Timeout`.
- **Khóa triển khai nhận diện PID sống/chết & chuẩn hóa TTL (`P2-4`):** Giảm timeout `nodejs-worker-sync` về `60s`, nâng `_DEPLOY_LOCK_TTL_SECONDS` lên `2400s` khớp trần thực thi mới, và tự động thu hồi khóa mồ côi ngay lập tức nếu tiến trình giữ khóa đã kết thúc (`_pid_is_alive`).
- **Giữ nguyên chứng chỉ SSL hợp lệ khi đổi tên miền & khôi phục WAF an toàn khi rollback (`P2-3`):** Bảo toàn trạng thái HTTPS của website và các alias giữ nguyên khi chứng chỉ Wildcard / Shared / Manual hoặc Let's Encrypt sẵn có bao phủ tên miền mới; tránh xóa nhầm chứng chỉ còn bao phủ alias của chính site trong `release_site_certificates`; đồng bộ lại file WAF của domain cũ trước khi ghi lại vhost cũ và dọn sạch vhost/WAF của domain mới khi rollback.
- **Khóa chặt hạn mức Pool & trần tài nguyên của Reseller trên mọi đường cập nhật (`P2-5`):** Áp dụng thống nhất kiểm tra quyền sở hữu gói (`_package_for_payload`), tổng dung lượng/website/database của Reseller (`_enforce_reseller_quotas`, chặn giá trị `<= 0` không giới hạn khi tắt overselling) và trần cgroup/MySQL (`_enforce_reseller_resource_ceilings`) trên `POST /api/resources/users/{id}/limits`, `PATCH /api/users/{id}` và `POST`/`PATCH /api/packages`.

---

## [v1.0.10] — 2026-11-18

Bản phát hành `v1.0.10` hợp nhất toàn bộ các bản vá bảo mật cách ly đa người thuê, quản lý quyền MariaDB loopback, khôi phục worker khi đổi tên/chuyển chủ website, chuẩn hóa header `Permissions-Policy` theo từng site và hoàn tất đầy đủ 8 hạng mục P1 qua các đợt thẩm định độc lập Lần 15 → Lần 17 (`PR #27`, `PR #28`, `PR #29`):

> **Lưu ý phát hành:** Mã nguồn **Node.js Manager** đã được hợp nhất vào `main` kèm đầy đủ cơ chế cô lập `systemd` và chốt kiểm thử tích hợp CI, nhưng cờ cấu hình `nodejs_manager_enabled` vẫn giữ mặc định **`False`** (tắt trên môi trường sản xuất) cho tới khi hoàn tất các hạng mục hoàn thiện trải nghiệm nhóm P2.

### 🔒 Bảo mật & Cách ly Đa Người thuê (`Round 16` & `Round 17 P1-3..P1-6`)
- **Ẩn hoàn toàn `/home` của khách khác trên mọi systemd unit ứng dụng (`P1-6`):** Thay `ProtectHome=read-only` bằng `ProtectHome=tmpfs` kết hợp `BindReadOnlyPaths=/home/<user>` trên cả 4 trình sinh unit (`sync_laravel_worker_unit`, `sync_nodejs_worker_unit`, `write_node_app_unit`, `write_python_app_unit`), đồng thời tự động nâng cấp các unit cũ khi chạy `update.sh` và kiểm chứng trực tiếp trên Ubuntu runner của CI (`own=true`, `own_write=true`, `other=false`).
- **Chấm dứt chạy `npm install` / `npm run build` ngoài jail trong `spanel-helper` (`P1-5`):** Thu gọn `prepare_nodejs_app_as_user` chỉ sửa stub symlink trong `node_modules/.bin` và bit thực thi dưới quyền user của site; toàn bộ lifecycle/build scripts của khách chỉ chạy qua `terminal-exec` (có mount-namespace jail `/home` và `timeout --kill-after`, bổ sung gán cgroup `user-<uid>.slice` ở vòng 18).
- **Đồng bộ khóa tạm ngưng (`ACCOUNT LOCK`), khóa ghi vượt quota (`write_locked`) và giới hạn truy vấn theo giờ trên cả 3 host MariaDB (`P1-3`):** Cấp phát tài khoản MariaDB cục bộ trên `localhost`, `127.0.0.1` và `::1` cho các kết nối TCP loopback (dưới `skip_name_resolve = 1`), đồng thời cưỡng chế đồng nhất `ACCOUNT LOCK`, bộ quyền chỉ-đọc/dọn-dẹp khi vượt quota và `MAX_*_PER_HOUR` trên cả 3 host kể cả sau khi khởi động lại panel, đổi mật khẩu DB hoặc đăng nhập phpMyAdmin SSO.
- **Chặn tuyệt đối việc lấy mật khẩu từ `.env` của khách để `ALTER USER` MariaDB (`P1-4`):** `_ensure_nodejs_local_db_grants` chỉ đồng bộ các bản ghi `DatabaseAccount` thuộc chính chủ sở hữu website bằng mật khẩu đã lưu trong panel, không bao giờ đụng tới tài khoản MariaDB nằm ngoài sự quản lý của panel.

### 🌐 Website, Đổi Tên miền, Quota & Header `Permissions-Policy` (`P1-2`, `P1-7`, `P1-8`)
- **Đổi tên miền dời thư mục runtime & khôi phục tự động Worker (`42f4559`, `P1-2`, `P1-7`):** Khi đổi tên miền hoặc chuyển chủ sở hữu website, hệ thống dời thư mục site an toàn, cập nhật `NodejsInstance.owner_id`, tự động dựng lại cả systemd unit Node.js và Laravel Queue Worker tại đường dẫn mới (hoặc đường dẫn cũ khi rollback), trả cảnh báo rõ ràng trong HTTP response (`warnings` / `X-SPanel-Warning`) nếu có sự cố, và chỉ đổi tên các subdomain con khi người dùng chủ động bật tùy chọn `rename_children`. Sửa lỗi migration `migrate_repair_nodejs_worker_units` trong `update.sh` để đồng bộ thực sự các unit đang chạy.
- **Quản lý `Permissions-Policy` theo từng Website & chống xung đột Header (`b147eb5`):** Bổ sung cấu hình `Permissions-Policy` bền vững theo từng website (UI + API + Custom Nginx). Với các ứng dụng reverse proxy (`proxy.conf.j2`), Nginx ẩn header gốc (`proxy_hide_header Permissions-Policy`) và tự động hợp nhất chính sách upstream (như `microphone=(self)` từ Next.js) vào một header duy nhất; với các vhost PHP/WordPress (`fastcgi_hide_header Permissions-Policy`), chính sách do SPanel quản lý tại tầng vhost/UI sẽ được ưu tiên áp dụng thay cho header phát sinh từ plugin PHP nhằm tránh trình duyệt nhận 2 header xung đột.
- **Chuẩn hóa hạn mức lưu trữ & nâng `TasksMax` đúng một lần (`42f4559`, `a263c4a`, `P1-8`):** Quy ước thống nhất `storage_limit_mb <= 0` là không giới hạn; chuyển việc nâng mặc định `tasks_max` cũ (`80`/`512` → `2048`) sang migration Alembic chạy một lần `tasks_max_2048_once` và gỡ bỏ mọi vòng lặp ghi đè định kỳ khi khởi động hoặc cập nhật để bảo toàn tuyệt đối cấu hình `tasks_max` do Admin chỉ định.

---

## [v1.0.9] — 2026-11-11

Bản phát hành `v1.0.9` tập trung vào độ ổn định của Kernel Disk Quota sau khi khởi động lại máy chủ, hiệu năng bộ nhớ đệm của WordPress Manager, đồng bộ chủ sở hữu website khi đối chiếu đĩa (`fix-round7-p1`), và quy tắc bảo vệ ranh giới cơ sở dữ liệu / systemd trên CI:

> **Lưu ý phát hành:** Tính năng **Node.js Manager** đang trong quá trình hoàn thiện và thẩm định bảo mật độc lập nên được tách riêng sang nhánh phát triển `feat/nodejs-manager` (mặc định tắt sau cờ cấu hình), không đưa vào bản phát hành `v1.0.9` trên `main`. Tag `v1.0.9` được tạo lại sau khi hợp nhất PR vào `main`.

### 🔒 Bảo mật & Kiểm soát Ranh giới Tự động
- **Chỉ khôi phục bản ghi bị mất trong `_reconcile_websites_from_disk` (`fix-round7-p1`):** Luồng đối chiếu đĩa chỉ thêm lại các website bị mất dòng trong SQLite, tuyệt đối không ghi đè `owner_id`, `linux_user`, `root_path` của các website đã có chủ sở hữu; đồng bộ chủ sở hữu chỉ thực hiện qua hành động quản trị tường minh (`move-owner`).
- **Chặn tạo trùng hoặc chiếm quyền cơ sở dữ liệu trong `mariadb.create_database_credentials`:** Mặc định từ chối cơ sở dữ liệu đã tồn tại trên MariaDB (`database_exists`) trừ luồng khôi phục sao lưu (`allow_existing_user=True` / `allow_existing_db=True`).
- **Quy tắc CI tự động (`Security boundary guard`):** Chặn mọi lệnh gọi trực tiếp `mariadb.drop_database` / `create_database_credentials` trong `backend/app/api/` ngoài `databases.py` và chặn `EnvironmentFile=` trong `installer/` trỏ vào thư mục khách (`/home`, `app_target`, `site_root`).

### 📦 Kernel Disk Quota & Hiệu năng WordPress Manager
- **Tự động kích hoạt lại Kernel Quota sau khi reboot (`8fb6b75` + Mục 4):** Tự động chạy `quotaon` / `quotacheck` qua `systemd-run -p PrivateDevices=no` khi khởi động nếu phân vùng đã gắn tùy chọn quota nhưng trạng thái kernel quota đang tắt; giới hạn việc tự động cài gói `linux-modules-extra-$(uname -r)` tối đa **1 lần trên mỗi phiên bản kernel** (`quota-kmod-attempted-<uname -r>`).
- **Bộ nhớ đệm WordPress Manager (`496bcfd`):** Lưu đệm danh sách WordPress instance theo tài khoản khi chuyển trang trong phiên làm việc và bỏ các lượt quét `wp-cli` lặp lại không cần thiết, giúp mở lại WordPress Manager tức thì trên tài khoản có nhiều website.

---

## [v1.0.8] — 2026-10-31

Bản phát hành hợp nhất các nâng cấp kiến trúc sau `v1.0.7` cùng toàn bộ bản vá bảo mật, hạn mức gói dịch vụ, Webmail, Quota, Nginx và Application Manager qua các đợt thẩm định độc lập Lần 11 → Lần 14:

### ⚠️ Lưu ý khi nâng cấp từ v1.0.7
- **PHP-FPM theo từng tài khoản:** mỗi tài khoản có master PHP-FPM riêng (`spanel-php<ver>-fpm@<user>.service`) chạy trong `user-<uid>.slice`. `update.sh` tự chuyển từng site và chỉ gỡ pool cũ khi Nginx đã trỏ sang socket mới.
- **Giới hạn tài nguyên gói dịch vụ:** các giới hạn trong gói (`CPU`, `RAM`, `Tasks`, `IO`, `Inode`, `MySQL`, cũng như số lượng `Website`, `Subdomain`, `Database`, `SFTP`, `Node/Docker Apps` với quy ước duy nhất `-1 = Không giới hạn`, `0 = Tắt`, `> 0 = Tối đa`) được cưỡng chế thật và chuẩn hóa tự động qua migration `unify_package_quota_limits`.
- **Cụm đa máy chủ (`Multi-Server`):** request giữa các node bắt buộc có chữ ký HMAC + timestamp + nonce; tạo token node mới (scope `cluster:*`) để chuyển tài khoản giữa các node.
- **Billing API:** token cũ `provisioning:read/write` vẫn tương thích ngược; token `sso:admin` bắt buộc phải cấu hình IP Allowlist.

### 🔒 Bảo mật & Phân tách đặc quyền
- **Khôi phục Sandbox `spanel-api` (`P1-1`):** Giữ nguyên `PrivateDevices=true` và `ProtectKernelModules=true` cho tiến trình panel; các tác vụ đĩa/quota (`findmnt --verify`, `quotacheck`, `quotaon`, `modprobe`) được thực thi cô lập qua `systemd-run -p PrivateDevices=no`.
- **Chấm dứt thao tác xóa file trực tiếp từ tiến trình Panel (`P0-1`, `P1-B7`):** Bổ sung động từ helper `site-file-delete` mở đường dẫn bằng `O_NOFOLLOW` và kiểm chứng `st_uid` thuộc đúng Linux user của khách; bổ sung `.env.bak` vào `SITE_SECRET_FILES` để luôn áp quyền `0640`; giữ nguyên `O_NOFOLLOW` + `fstat` khi clone WordPress.
- **Cô lập kênh `x-originating-ip` giữa Webmail và Dovecot (`P2-4`):** Gỡ `127.0.0.1/32 ::1/128` khỏi `login_trusted_networks` chung và chuyển kết nối xác thực IMAP của Webmail sang UNIX socket chuyên biệt `/run/dovecot/imap-webmail` (`0660`, nhóm `spanel-webmail`) để tiến trình PHP/cron/terminal của khách không thể giả mạo IP gốc.
- **Gia cố Webmail & Helper (`P0-A`, `P1-1..P1-3`, `P2-2`, `P3-2`):** Gỡ bỏ `WEBMAIL_REPO` và nhánh fallback `${APP_DIR}` trong `spanel-helper.sh`; rút TTL SSO Master xuống 2 giờ kèm mã thế hệ hộp thư (`gen`); hỗ trợ đăng nhập cổng `:2096` và mật khẩu UTF-8 (`AUTHENTICATE PLAIN`); gộp rate-limit IPv6 theo tiền tố `/64` ở cả ứng dụng và Nginx `map`, kết hợp trì hoãn lũy tiến (`tarpit`) theo địa chỉ email chống botnet dò mật khẩu mà không khóa chủ hộp thư thật; xóa header giả mạo `X-Forwarded-Host` tại Nginx proxy.
- **MariaDB Import & Helper Python (`P1-2`, `P1-3`, `P2-2`):** Luôn nhập SQL dưới thông tin xác thực của tenant (`--defaults-file` tạm, `--binary-mode`), chỉ lọc `DEFINER=` trên các dòng DDL; helper chạy từ `/` kèm `PYTHONSAFEPATH=1`.

### 📦 Hạn mức Gói Dịch vụ (`quota.py`), Cách ly Tài nguyên & Quota Kernel
- **Một nguồn sự thật cho toàn bộ hạn mức đếm (`P2-5`):** Hợp nhất logic kiểm tra vào `backend/app/services/quota.py` (`effective_limit(user, field)` ưu tiên `package` trước `user`, `-1 = ∞`, `0 = Tắt`, `> 0 = Tối đa`) kèm migration Alembic `unify_package_quota_limits`, áp dụng đồng bộ trên tạo/gán/chuyển chủ Website, Subdomain, Database, SFTP (`GET /limits` & `POST`) và toàn bộ nhóm `Application`.
- **Quota đĩa tầng Kernel an toàn (`P1-2`, `P3-1`):** Đối chiếu `SOURCE` `[subpath]` kết hợp `MAJ:MIN` khi phân giải bind-mount `/home` về `/`; cập nhật `/etc/fstab` nguyên tử qua tệp tạm cùng phân vùng + `findmnt --verify`, hạ `mount -fav` xuống mức cảnh báo để không bị chặn bởi các dòng NFS/USB `nofail` ngoại lai.
- **Cách ly PHP-FPM & MySQL Governor:** Mỗi tài khoản chạy master PHP-FPM riêng trong `user-<uid>.slice` với giới hạn IO cgroups v2 và giới hạn truy vấn/kết nối MariaDB theo giờ.

### 🌐 Nginx, Chuyển chủ Website & Giao diện
- **Thứ tự `custom_include_path` & Cache ảnh Uploads thư mục con (`P1-5`, `P2-1`, `P3-5`):** Đặt `include {{ custom_include_path }};` về sau khối `location ~ \.php$` trong `php.conf.j2` và `wordpress.conf.j2` để ngăn chặn lộ mã nguồn `.php` khi khách viết regex tùy chỉnh; giữ luật `location ^~ /<sub>/wp-content/uploads/` kèm `expires 30d; access_log off;` và `location ~* \.php$ { deny all; }`.
- **Chuyển chủ sở hữu Website toàn diện (`P1-5`, `P1-6`, `P3-6`):** Chuyển nguyên tử cả thư mục hộp thư `/home/<cũ>/mail/<domain>` qua `mail-move-domain`, thu hồi phiên Webmail cũ, tự động rollback nếu lỗi và trả cảnh báo rõ ràng nếu đồng bộ Dovecot thất bại.
- **Tự phục hồi Frontend & Hiển thị Menu theo Addon (`P1-4`, `P3-3`, `P3-4`):** Phân biệt chính xác lỗi tải chunk và lỗi render trong `ChunkErrorBoundary`; ẩn `Docker` và `Node.js` khỏi menu End User khi chưa cài addon `Application`; gỡ bỏ đăng ký router `app_installer` dư thừa.

### 🚀 Application Manager (`Laravel Manager` & `WordPress Manager`)
- **Hoàn thiện sản xuất 100% `Laravel Manager` (`P0-1`, `P1-B1..B7`, `P2-B`):**
  - Thực thi thật `composer` (2.8+ PHAR), `git` và `php artisan` bên trong mount-namespace jail `terminal-exec` dưới quyền Linux user của khách, hỗ trợ đầy đủ PHP `8.1` → `8.5` và tự động ánh xạ danh sách phiên bản PHP-FPM thực tế trên máy chủ.
  - Chuẩn hóa `DB_HOST=localhost` trong `.env` tương thích với cấu hình `skip_name_resolve = 1` của MariaDB nội bộ, đồng thời tự động chữa các tệp `.env` cũ (`127.0.0.1` → `localhost`) và xóa cache cấu hình cũ khi thực thi `artisan migrate` / Queue Worker.
  - Quản lý Laravel Queue Worker thật qua unit systemd template `spanel-laravel-worker` chạy dưới `user-<uid>.slice`; bật/tắt chế độ bảo trì thật (`artisan down --secret` / `up` kèm cơ chế cứu hộ khi lỗi autoloader); kiểm tra và gia cố thật 7 tiêu chí bảo mật trên Nginx & filesystem; lưu state nguyên tử mode `0600`.
- **Nâng cấp toàn diện `WordPress Manager`:**
  - Phân tách minh bạch `Detach` (chỉ gỡ khỏi khung quản lý) và `Remove` (xóa sạch mã nguồn qua `rm-site` + xóa Database được liên kết + khôi phục Nginx vhost, chống tái xuất hiện khi `Scan`).
  - Trang **Maintenance Mode** tùy biến đầy đủ nội dung thông báo và tải ảnh nền trực tiếp (tự động miễn trừ cho quản trị viên đang đăng nhập `wp-admin` / `wp-login.php`).
  - Chuẩn hóa và đồng bộ bộ 3 nút biểu tượng chuyển chế độ hiển thị (`Card View`, `Grid View`, `List View`) giữa WordPress Manager và Laravel Manager.

### ✉️ Mail, DNS, Cụm Đa Máy chủ, WHMCS & Vận hành DR
- **Bảo toàn cấu hình Nginx Webmail cổng 2096 (`P2-3`):** Sao lưu `prev_conf` và tự động khôi phục nguyên trạng nếu `nginx -t` thất bại trong quá trình `mail_reconfigure`.
- **Mail & PowerDNS nâng cao:** Autoresponder Sieve thật, xoay khóa DKIM 2 selector, chỉnh DMARC, MTA-STS, TLS-RPT, autoconfig/autodiscover, chứng chỉ SNI riêng cho `mail.<domain>`, quản lý hàng đợi Exim, học spam Rspamd và hỗ trợ bản ghi `TLSA`, `HTTPS`, `SVCB`, `PTR`, `DS`, `SSHFP`, `NAPTR`, import/export BIND, AXFR/NOTIFY, DNSSEC.
- **Multi-Server & Remote MySQL:** Trọn vòng đời Remote MySQL qua TLS có kiểm tra CA & phpMyAdmin SSO; ký HMAC liên node, outbox đồng bộ DNS bền vững và chuyển tài khoản không gián đoạn giữa các node SPanel.
- **WHMCS, Provisioning API & Cập nhật Không treo:** Scope API chi tiết, CIDR allowlist, `Idempotency-Key`, webhook outbox có retry; khắc phục lỗi treo `spanel-update` trên SSH TTY bằng cờ không tương tác `COMPOSER_ALLOW_SUPERUSER=1 COMPOSER_NO_INTERACTION=1 --no-interaction </dev/null`; kích hoạt GitHub Actions CI tự động trên mọi nhánh push; hỗ trợ tự sao lưu DR mã hóa (`spanel dr-restore`) và auto-rollback cả mã nguồn lẫn `spanel.db`.

---

## [v1.0.7] — 2026-10-24

### ⚠️ Lưu ý khi nâng cấp từ v1.0.6
- **Webhook Git Auto-Deploy phải cấu hình lại.** URL webhook đã đổi công thức và mọi lần push phải có chữ ký (`X-Hub-Signature-256` của GitHub hoặc `X-Gitlab-Token` của GitLab) bằng **Webhook Secret** riêng. Webhook cài trước v1.0.7 bị từ chối với thông báo "Legacy pre-v1.0.7 webhook URL". Vào **Applications**, sao chép lại **Webhook URL** và **Webhook Secret** rồi dán vào GitHub/GitLab.
- **Đổi khoá webhook:** đặt `WEBHOOK_SECRET_KEY` trong `.env` để đổi toàn bộ URL và secret webhook mà không đụng tới `SECRET_KEY`.
- **Mã hoá backup theo lịch:** đặt `SPANEL_BACKUP_PASSPHRASE` (tối thiểu 12 ký tự) trong `.env` để mọi bản backup tự động được mã hoá AES-256. Không có giao diện nhập passphrase cho từng lịch.
- **Cron của khách hàng** được chuyển sang `/etc/cron.d/spanel-user-<user>` và chạy trong `spanel-cron-jail`. Bản sao crontab cũ được lưu ở `/var/backups/spanel/cron-spool-backup/<thời điểm>/`; dòng nào không chuyển được sẽ có cảnh báo trong log cập nhật.
- **Process Monitor** chỉ cho kill tiến trình của tài khoản hosting (uid 1000–64999). Dịch vụ hệ thống khởi động lại tại **System Services**.

### 🔒 Bảo mật
- Cron khách hàng: toàn bộ lệnh và chuyển hướng nằm trong một chuỗi `/bin/sh -c '...'` chạy sau `runuser`. Backend và `cron-write` dùng chung một ngữ pháp kiểm tra; dấu `%` chưa escape bị từ chối.
- Bước chuyển đổi cron trong `update.sh` không còn chạy mã của panel bằng root.
- `spanel-api` giữ `ProtectProc=invisible`; Process Monitor đọc tiến trình qua `spanel-helper`.
- Khoá audit riêng `/etc/spanel/audit-hmac.key`, anchor chuỗi audit do root ghi.
- Tắt cấp phát cơ sở dữ liệu trên MySQL từ xa cho tới khi hoàn thiện vòng đời.

### 🛠️ Sửa lỗi
- Backup theo lịch chạy lại được (lỗi `TypeError` ở mọi lần chạy trong bản thử nghiệm).
- Cron giữ đúng thư mục làm việc khi ghi vào `/etc/cron.d`.
- Watchdog timer chạy được; bỏ `apt-mark hold` tự động và gỡ hold cũ.
- `Alt-Svc` chỉ gửi một lần và chỉ khi nginx có HTTP/3; `reuseport` của QUIC được chuyển cho vhost khác (kể cả vhost dùng IP riêng) khi xoá vhost đang giữ nó.
- Giải nén archive: quét đồng bộ có giới hạn, phần vượt giới hạn được đưa vào hàng đợi quét nền.

### 🧪 Kiểm thử
- Khôi phục thư mục `tests/` và thêm CI GitHub Actions (backend, migration, cú pháp shell, build frontend, chặn PR xoá code hàng loạt).

---

## [v1.0.6] — 2026-10-20

### 🛠️ Khắc phục Lỗi Triển khai VPS & Cơ sở Dữ liệu (Deployment & Migration Hotfixes)
- **Khắc phục triệt để lỗi `npm error code ERESOLVE` khi build Frontend trên VPS mới (`frontend/package.json`, `installer/install.sh`, `installer/update.sh`):**
  - Đồng bộ bộ phụ thuộc `devDependencies` trong `frontend/package.json` (`@eslint/js@^9.22.0`, `eslint@^9.22.0`, `eslint-plugin-react@^7.37.5`, `globals@^16.0.0`) để loại bỏ hoàn toàn xung đột peer dependency giữa `@eslint/js@10.x` và `eslint-plugin-react@7.37.5`.
  - Bổ sung cờ `--no-audit --no-fund --legacy-peer-deps` (kèm cơ chế fallback `--force`) vào bước `npm install` trong `installer/install.sh` và `installer/update.sh` để đảm bảo quá trình build giao diện trên VPS mới không bao giờ bị gián đoạn bởi xung đột gói phụ thuộc thượng nguồn.
- **Khắc phục lỗi khởi tạo Database Alembic trên VPS mới (`backend/alembic/versions/f7a7bbef3278_add_missing_foreign_keys_and_cascades.py`, `backend/app/core/database.py`):**
  - Kiểm tra sự tồn tại của bảng tạm `_alembic_tmp_api_tokens` trước khi xoá trong migration `f7a7bbef3278`, ngăn chặn lỗi `sqlite3.OperationalError: no such table: _alembic_tmp_api_tokens` khi chạy `python -m app.seed` trên VPS mới hoàn toàn.
  - Chuẩn hoá tên các khoá ngoại (Foreign Key Constraints) và kiểm tra tồn tại cột/chỉ mục an toàn trong `f7a7bbef3278`, đồng thời bổ sung `Base.metadata.create_all(bind=engine)` trong `run_migrations()` để đảm bảo 100% bảng dữ liệu luôn đồng bộ.
- **Hỗ trợ linh hoạt Tag và Nhánh (`main` / `1.0.6`) trong bộ cài đặt & cập nhật (`install.sh`, `installer/update.sh`, `installer/files/spanel-update`):**
  - Cho phép tải gói cài đặt từ Release Tag (`v1.0.6`) hoặc tự động chuyển sang nhánh `main` / `1.0.6` / `HEAD` trên kho GitHub `https://github.com/shostwp-byte/spanel`.

### ✨ Tính năng Mới & Cải tiến Giao diện (Features & UX/UI Enhancements)
- **Quản lý Tên miền & Subdomain chuẩn DirectAdmin (`frontend/src/pages/Websites.jsx`):**
  - **Domain Setup (`/website`):** Tích hợp thanh chọn tên miền nhanh (`Top Domain Selector Bar`), nút `+ ADD NEW`, `✎ RENAME DOMAIN`, thanh trạng thái hạn mức Quota, thao tác hàng loạt (bật/tắt Force SSL, đổi phiên bản PHP, bật/tắt cô lập `Open_basedir`, xoá tên miền) và tuỳ chỉnh ẩn/hiện cột (`Columns ⌄`).
  - **Subdomain Management (`/subdomains`):** Tách biệt trang quản lý Subdomain độc lập có định tuyến `/subdomains`, hỗ trợ tạo Subdomain tức thì với bộ lọc tiền tố tự động, tuỳ chỉnh đường dẫn `Document Root`, theo dõi băng thông và trạng thái SSL/PHP.
- **Tối ưu hoá Giao diện Đa thiết bị & Header Di động (`frontend/src/App.jsx`, `frontend/src/ui.css`, `frontend/src/pages/Websites.jsx`):**
  - Thiết kế lại thanh Header (`.topbar`) trên thiết bị di động theo bố cục 2 hàng cân đối: Hàng 1 hiển thị cụm `[☰ Menu + Tiêu đề trang]` bên trái và cụm tiện ích `[❤️ Donate + 🔔 Thông báo + Ngôn ngữ + Giao diện + Tài khoản]` bên phải; Hàng 2 hiển thị thanh chuyển đổi vai trò `[ Admin | Reseller | User ]` dàn đều 3 cột toàn chiều rộng, khắc phục triệt để lỗi bị cắt chữ `Reseller` trên màn hình nhỏ.
  - Tự động tinh gọn các cột phụ trên màn hình điện thoại (`<= 640px`) trong bảng Domains và Subdomains.
  - Bổ sung hệ thống Media Queries cho Tablet (`<= 950px`), Mobile (`<= 768px`) và màn hình nhỏ (`<= 480px`), cố định khung chuông thông báo trong khung nhìn di động và hỗ trợ cuộn mượt cho bảng/hộp thoại Modal.
- **Tích hợp Nút Donate & Hộp thoại Mã QR VietQR (`frontend/src/App.jsx`):**
  - Bố trí nút `❤️ Donate` nhỏ gọn, nổi bật ngay trên thanh Header và chân trang Sidebar, tích hợp sẵn mã QR chuẩn VietQR Napas247 (Ngân hàng **MB Bank**, STK **978579798888**, Chủ tài khoản **Tran Quang Quoc Dung**, Nội dung **Donate Spanel**) kèm nút sao chép nhanh từng trường thông tin.
- **Tính năng Import Gói Dịch vụ (User & Reseller Packages) từ DirectAdmin, cPanel/WHM và Plesk (`frontend/src/pages/Packages.jsx`, `backend/app/api/packages.py`):**
  - Hỗ trợ nhập gói dịch vụ cho cả **Manage User Packages** và **Manage Reseller Packages** từ 3 nền tảng Hosting Panel phổ biến nhất: **DirectAdmin** (`.pkg`, API cổng `2222`), **cPanel / WHM** (`/var/cpanel/packages/*`, JSON `listpkgs`, WHM API cổng `2087`) và **Plesk Obsidian** (XML `<service-plan>` / `<reseller-plan>`, REST JSON `/api/v2/serviceplans`, API cổng `8443`).
  - Hỗ trợ 2 phương thức nhập linh hoạt: **Tải lên nhiều tệp / Dán cấu hình trực tiếp (kèm mẫu thử có sẵn)** hoặc **Kết nối trực tiếp API máy chủ Panel từ xa**.
  - **Tự động nhận diện quyền tài khoản DirectAdmin API (`Admin` & `Reseller`) và hỗ trợ cả Basic Auth lẫn Session Login:** Hỗ trợ chuẩn hoá URL tự động, gửi `Referer`/`Origin` chuẩn cho DirectAdmin (`check_referer=1`), ưu tiên gọi `CMD_API_PACKAGES_USER` trước khi tài khoản đăng nhập không phải `admin` (tránh bị chặn ở `CMD_API_PACKAGES_RESELLER` trả về HTTP 401/403), và tự động fallback sang cơ chế đăng nhập phiên (`POST /api/login` & `POST /CMD_LOGIN` kèm Cookie + `CMD_PACKAGES_USER?json=yes`) khi máy chủ DirectAdmin giới hạn HTTP Basic Auth đối với mật khẩu thường.
  - **Cố định khung hiển thị Modal Import Packages qua React Portal (`createPortal(..., document.body)`) & Bố cục Form 2 cột (`frontend/src/pages/Packages.jsx`, `frontend/src/ui.css`):** Đưa hộp thoại Import Packages ra ngoài `.section` (vốn có `backdrop-filter`/`transform` tạo CSS containing block làm cắt cụt khung modal), thiết kế lại biểu mẫu **Connect Remote Panel API** dạng lưới 2 cột rộng rãi (không bị cắt URL dài, có nút Ẩn/Hiện mật khẩu và tuỳ chọn xác thực SSL), đồng thời tự động `systemctl restart spanel-api` khi chạy lại bộ cài đặt hoặc cập nhật.
  - **Đồng bộ chuẩn hoá trường `personal_dns_mode` (`none` / `2_ips` / `3_ips`) (`frontend/src/pages/Packages.jsx`, `backend/app/schemas/schemas.py`, `backend/app/api/packages.py`):** Khắc phục triệt để lỗi xác thực Pydantic (`Input should be 'none', '2_ips' or '3_ips'`) khi tạo hoặc nhập gói dịch vụ Reseller / User.
  - Cung cấp bảng **Preview & Chuyển đổi thông số tự động** (Disk, Bandwidth, Websites, Subdomains, Domain Aliases, MySQL Databases, Email Accounts, Forwarders, FTP/SFTP, Max Users, Dedicated IPs, Overselling, SSH/SSL/DNS/Cron/Git) với tuỳ chọn xử lý trùng tên (`Ghi đè`, `Bỏ qua`, `Tự động đổi tên`) hoặc nạp từng gói vào biểu mẫu chỉnh sửa chi tiết trước khi lưu.
- **Phân loại Thông báo theo Vai trò (`Admin` / `Reseller` / `End User`):**
  - Phân luồng thông báo độc lập cho từng cấp độ người dùng kèm thanh lọc danh mục (`Tất cả`, `Chưa đọc`, `Hệ thống`, `Bảo mật`, `Sao lưu`, `Tài nguyên`).
- **Tự động Đồng bộ Menu End User theo Trạng thái Add-ons:**
  - Tự động ẩn các mục menu liên quan ở giao diện End User khi Admin chưa cài đặt hoặc tắt tiện ích mở rộng tương ứng (Application/Docker, Email Server, PowerDNS, Malware Scanner, MCP AI).
- **Biên soạn lại Toàn bộ Hệ thống Tài liệu (`docs/` & `README.md`):**
  - Làm sạch toàn bộ hình ảnh/thông tin cũ và xuất bản bộ tài liệu kỹ thuật mới của SPanel `v1.0.6` (`docs/README.md`, `docs/FEATURES.md`, `docs/INSTALLATION_AND_UPDATE.md`, `docs/ADMIN_AND_CLI_GUIDE.md`, `docs/API_AND_WHMCS.md`, `docs/index.html`).
