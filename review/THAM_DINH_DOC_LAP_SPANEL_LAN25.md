# Thẩm định SPanel — Lần 25: tag `v1.4.1`

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** tag `v1.4.1` (annotated) → `28b0088` (merge PR #76). Cây mã giống hệt `release/1.4.1` @ `8432685`.
- **Phạm vi:** `506f3dc..28b0088`, tức từ chỗ lần 24 dừng ở `v1.0.16`. Gồm 74 commit (không tính merge PR #76), 170 file, +16 939 / −7 949. Có 8 tag mới: `v1.0.17`, `v1.0.18`, `v1.0.19`, `v1.1.0`, `v1.2.0`, `v1.3.0`, `v1.4.0`, `v1.4.1`. PR #48–#76.
  - **v1.0.17–v1.0.19** (PR #48–#50, 14/12): sửa các mục của lần 24, bố cục SSL/Domains, Permissions-Policy cho mọi site.
  - **v1.1.0** (PR #51–#57): tuỳ chỉnh PHP, bộ UI kit, thay `confirm/alert/prompt` gốc, gộp CSS, router theo URL, Site Workspace.
  - **v1.2.0** (PR #58–#63): tách `spanel-helper.sh` thành các module `helper.d/`, tách App managers, Job Queue drawer, e2e Playwright.
  - **v1.3.0** (PR #64–#68): biểu đồ telemetry, cảnh báo ngưỡng, HTTP/3 + Brotli + FastCGI cache, PostgreSQL, Redis ACL theo user.
  - **v1.4.0–v1.4.1** (PR #69–#76): Redis cho Laravel/WP, bỏ mock AI, đưa Job Queue vào backup/restore/SSL/PHP/malware, terminal PTY, cổng bảo mật trong CI, NOTICE AGPL, bỏ nút DA chết.
- **Đối chiếu quy tắc sửa (lần 14, mục 0):**
  - Nhánh phát hành chỉ nhận mã đã merge: **đạt**.
  - Không commit thẳng vào `main`, không force-push: **đạt**. `main` tiến thẳng từ `506f3dc`.
  - PR + CI xanh trước khi merge, tag cắt sau merge, không dời tag cũ: **đạt**. PR #72, #73 có vài lần đỏ rồi xanh trước khi merge. Tag `v1.0.17`–`v1.4.1` đều nằm trên `main`.
  - **Test gọi mã thật: đạt một phần.** Phần lớn test mới gọi mã thật, có cả vitest. Nhưng mọi test PG/Redis chạy với `command_dry_run=True`, nên không đoạn bash nào của `60-pg-redis.sh` được chạy. Cả hai lỗi P1 nằm đúng ở đó (xem V1, V2, mục 4).
  - **Nhịp phát hành, ghi nhận:** `v1.1.0` → `v1.4.0` cắt trong khoảng 1,5 giờ ngày 18/12. PR #69–#73 merge cách nhau vài giây, mỗi PR chỉ chạy CI trên base riêng. CI trên `main` sau merge vẫn xanh. Nhịp này quá nhanh so với lượng mã mới chạy bằng quyền root (PostgreSQL, Redis, PTY).
- **Kiểm chứng:**
  - Chia 4 mảng, đọc diff từng mảng: (1) PG/Redis, PTY, Job Queue, telemetry/cảnh báo; (2) tách helper, nginx perf, PHP/Permissions-Policy; (3) API backend còn lại, CI, CHANGELOG; (4) frontend.
  - **Tách helper:** so bằng script từng thân hàm giữa `spanel-helper.sh` cũ và `spanel-helper.sh` + `helper.d/*.sh` mới. Đủ 396/396 hàm, không trùng. Chỉ `validate_php_config_file` đổi, và đổi có chủ đích.
  - **Frontend:** chép ra thư mục tạm rồi chạy `npm install`, `npx vitest run` (14 file, 48 test xanh), `npm run build` (OK). Chạy script độ phủ i18n và script tìm class CSS dùng mà không định nghĩa. Sinh lại `vi.js`, khớp bản commit.
  - Tự đọc lại mã cho hai lỗi P1 và các mục P2 V3, V4, V5, V8, V10, V14.
  - **Chưa làm:** chưa chạy pytest, chưa chạy e2e, chưa thử trên VPS. V1 suy từ cách lexer psql xử lý `$$` và `\!`, chưa chạy psql thật. V6, V7, V11 là suy luận, có ghi rõ ở từng mục.
- **Ngày lập:** 18/12/2026 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

**Các mục của lần 24 đã đóng đủ** (N1–N5, cả thứ tự part trong `gen_vi.py`).

**Bản `v1.4.1` có 2 lỗi P1. Cả hai cho người dùng thường (role `user`) leo quyền.** Cả hai nằm trong module mới `helper.d/60-pg-redis.sh` (PR #67, #69):

- **V1:** mật khẩu PostgreSQL bị chèn vào khối `DO $$ … $$`. Người dùng thoát được khối này, chạy SQL bằng quyền superuser và chạy lệnh shell bằng user `postgres`.
- **V2:** `redis-socket-enable` chạy bằng root, ghi rồi `chown` theo symlink trong thư mục home của người dùng. Người dùng chiếm được `/etc/shadow`, tức là lấy được root.

**Khuyến nghị:** không cài `v1.4.1` lên máy có khách thật cho đến khi vá V1, V2. Nếu đã cài, hãy chặn tạm hai route `POST /api/pg-redis/postgres/databases` và `POST /api/pg-redis/redis/socket` (ví dụ trả 403 ở nginx). Kiểm `/var/log` và audit log `enable_redis_socket` / `create_postgres_database` từ lúc lên bản.

Ngoài ra có 12 mục P2. Nặng nhất là V3/V4 (Redis ACL dùng chung giữa các khách và tự đổi mật khẩu) và V8/V9 (FastCGI cache: purge không xoá được gì, cấu hình mất sau mỗi lần sinh lại vhost). CHANGELOG `v1.4.0` ghi ba tính năng (Redis cho WordPress, cảnh báo SSL, purge cache) mà thực tế chưa chạy (V5, V8, V10).

---

## 1. Đối chiếu lần 24

| Mục | Kết luận | Ghi chú |
|---|---|---|
| N1 mất 11 chuỗi `vi.js` | **Đạt** | Đủ 11 chuỗi, có test `round23_and_24.test.js` khẳng định |
| N2 test dò chuỗi | **Đạt phần frontend** | CI chạy `npm test` (`ci.yml:380-382`), test import hàm thật. Test độ phủ i18n có, nhưng chỉ ở chế độ chặt cho 9 file (LoginView, shell, dashboard, Sftp, Ssl). Python vẫn còn test kiểu grep, xem mục 4 |
| N3 CHANGELOG `v1.0.16` | **Đạt** | Đã thêm PR #46, #47, ngày sửa thành 2026-12-09 |
| N4 `.modal-actions` | **Đạt** | Không JSX nào còn dùng, luật trong `brand.css` đã xoá, modal mới dùng `.sp-ui-modal-footer` |
| N5 ô 2FA chặn tự điền | **Đạt** | Bỏ `maxLength`. `utils/otpSlots.js` rải nhiều chữ số từ ô hiện tại sang phải |
| Thứ tự part `gen_vi.py` | **Đạt** | Sắp theo `int(stem)` |
| F2 lần 23 (`siteAppsReady`) | **Giữ nguyên** | Đã chuyển sang `uiGuards.shouldRedirectRestrictedPage`, logic giống bản cũ |

---

## 2. Phát hiện P1

### V1 — P1. Chèn SQL và lệnh `\!` của psql qua mật khẩu PostgreSQL
`installer/files/helper.d/60-pg-redis.sh:42-53` (`pg_db_create`), `backend/app/services/pg_redis.py:143`, `backend/app/api/pg_redis.py:43-60`.

Helper đưa mật khẩu vào thân khối `DO $$ … $$` qua heredoc không trích dẫn, và chỉ đổi `'` thành `''`:

```bash
local esc_pw="${pw//\'/\'\'}"
su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1" <<SQL
DO \$\$
BEGIN
  ... format('CREATE ROLE %I LOGIN PASSWORD %L ...', '${db_user}', '${esc_pw}');
```

Trong chuỗi `$$ … $$`, dấu `'` không có nghĩa gì. Chuỗi `$$` nằm trong mật khẩu sẽ đóng khối ngay. Phía Python chỉ đòi ký tự ASCII in được, dài 12–128, nên cho qua cả `$` và `\`. Route `POST /api/pg-redis/postgres/databases` không kiểm role: mọi tài khoản đăng nhập đều gọi được.

Hai cách khai thác (suy từ cú pháp, chưa chạy thật):
- Mật khẩu `aaaaaaaaaaaa$$ \! id >/tmp/x #`. Sau khi `$$` đóng khối, psql thấy lệnh `\!` nằm ngoài chuỗi và chạy phần còn lại của dòng bằng shell của user hệ thống `postgres`.
- Hoặc chèn SQL thẳng: `…$$; ALTER ROLE <role của mình> SUPERUSER; DO $$ BEGIN…`. Người dùng thành superuser PostgreSQL, đọc được CSDL của mọi khách và chạy lệnh qua `COPY … PROGRAM`.

`pg_db_password` (dòng 70) dùng literal `'…'` thường với `''`, nên không bị.

**Sửa:**
- Không ghép mật khẩu vào văn bản SQL. Truyền qua biến psql (`psql -v pw="$pw"` rồi dùng `:'pw'`, psql tự trích dẫn), ngoài khối `DO`: `SELECT format('CREATE ROLE %I LOGIN PASSWORD %L', :'u', :'pw') \gexec`.
- Phía Python giới hạn mật khẩu do người dùng nhập vào `[A-Za-z0-9._~!@#%^&*()+=-]`, bỏ `$`, `\`, `'`, `"`, khoảng trắng.
- Thêm test chạy thật hàm bash (dùng một `psql` giả ghi lại stdin) với mật khẩu có `$$` và `\!`.

### V2 — P1. `redis-socket-enable` ghi và `chown` theo symlink của người dùng bằng quyền root
`installer/files/helper.d/60-pg-redis.sh:125-146` (`redis_socket_enable`), route `POST /api/pg-redis/redis/socket` (mọi user).

```bash
local rdir="/home/${linux_user}/.redis"
local conf="${rdir}/redis.conf"
install -d -o "$linux_user" -g "$linux_user" -m 0700 "$rdir"
cat > "$conf" <<CONF
...
chown "${linux_user}:${linux_user}" "$conf"
chmod 0600 "$conf"
```

`~/.redis` thuộc người dùng (chính lệnh này tạo ra lần đầu). Người dùng đặt `~/.redis/redis.conf -> /etc/shadow` bằng PHP `symlink()`, SFTP hoặc terminal, rồi bấm bật Redis socket lần nữa. Khi đó root:
1. ghi đè `/etc/shadow` bằng nội dung cấu hình Redis,
2. `chown` (không có `-h`, nên đi theo symlink) `/etc/shadow` về người dùng,
3. `chmod 0600`.

Người dùng giờ sở hữu `/etc/shadow`, ghi hash mật khẩu root vào rồi `su`. Cách tương tự cũng chạy khi `~/.redis` là symlink tới một thư mục của root.

**Sửa:**
- Từ chối nếu `$rdir` hoặc `$conf` là symlink (`[[ -L … ]]`), kiểm cả trước và sau `install -d`.
- Ghi file cấu hình ra ngoài home, chỗ chỉ root ghi được, ví dụ `/etc/spanel/redis/<user>.conf` (0640 root:<user>), rồi trỏ unit `spanel-redis@` vào đó. Chỉ socket nằm trong home.
- Nếu vẫn ghi trong home thì ghi bằng chính user đó (`runuser -u "$linux_user" -- tee`), không ghi bằng root rồi chown.
- Soát cùng mẫu này ở chỗ khác trong helper, mọi chỗ root ghi hoặc chown vào thư mục của khách (`grep -n 'chown "\${linux_user}' helper.d/*.sh`).

---

## 3. Phát hiện P2

### V3 — P2. Mỗi lần cấp Redis ACL lại đổi mật khẩu, làm hỏng các app trước
`backend/app/services/pg_redis.py:258-271, 411`, helper `60-pg-redis.sh:100` (`ACL SETUSER … reset on >pw`).

`resolve_app_redis_config` gọi `provision_user_redis_acl` mỗi khi cài Laravel có Redis mà user chưa bật socket. Hàm này luôn sinh mật khẩu mới, còn `reset` xoá mật khẩu cũ.

Hậu quả: người dùng cài Laravel thứ hai với Redis thì app thứ nhất bị lỗi NOAUTH (trang trả 500 nếu session nằm trong Redis). Thông tin Redis người dùng đã chép từ trang Databases cũng mất hiệu lực.

**Sửa:** nếu ACL đã có thì trả lại mật khẩu đang lưu (state đã mã hoá), chỉ đổi mật khẩu khi người dùng bấm "Rotate". Khi đổi thì dùng `>new` không kèm `reset` trong một khoảng chuyển tiếp, hoặc cập nhật mọi `.env` đã gắn.

### V4 — P2. ACL Redis đặt theo người thao tác thay vì chủ site, lộ chéo giữa các khách
`backend/app/api/laravel_manager.py:2463-2466`, `backend/app/api/wordpress_manager.py:3288`.

```python
resolve_app_redis_config(owner_id=site.owner_id, owner_username=current_user.username, ...)
```

Khi admin hoặc reseller cài Laravel + Redis cho khách A, ACL `user:<admin>:*` và mật khẩu của nó được ghi vào `.env` của A. A đọc được file này. Mọi site khách khác mà admin cài theo cách đó dùng chung keyspace, nên khách A đọc, xoá, đầu độc được cache, queue và session của khách B. Kết hợp với V3, mỗi lần cài còn làm hỏng site trước. Phía WP hiện chưa chạy được (V5), nhưng sẽ dính y hệt ngay khi V5 được sửa.

**Sửa:** lấy username từ `site.owner` (hoặc `linux_user` của site), không lấy `current_user`.

### V5 — P2. API Redis Object Cache cho WordPress luôn lỗi 500
`backend/app/api/wordpress_manager.py:3269-3270`.

Hàm gọi `_get_authorized_website` và `_resolve_wp_paths`. Cả hai không được định nghĩa hay import trong file. Hàm đầu chỉ có ở `websites.py`, hàm sau không tồn tại ở đâu cả. Mọi lời gọi `POST /api/wordpress-manager/{id}/redis-object-cache` đều ném `NameError`. CHANGELOG `v1.4.0` ghi tính năng này đã có.

Test chỉ kiểm route có đăng ký. CI không có lint tên chưa định nghĩa (ruff/pyflakes F821), chỉ có `compileall`.

**Sửa:** dùng `_get_accessible_website` và `_resolve_site_paths` sẵn có trong file. Sửa cùng V4. Thêm ruff `F821` vào CI. Thêm test gọi endpoint bằng TestClient ở chế độ dry-run.

### V6 — P2 (suy luận phần `hidepid`). Mật khẩu Redis lộ trên dòng lệnh
- `60-pg-redis.sh:100`: `redis-cli … ACL SETUSER "$username" … ">${pw}"` chạy bằng root, mật khẩu nằm trong argv.
- `wordpress_manager.py:3299`: mật khẩu ACL truyền cho `wp config set` trên argv.

Installer không mount `/proc` với `hidepid`, nên PHP của khách khác có thể đọc `/proc/*/cmdline` đúng lúc lệnh chạy và lấy được mật khẩu.

**Sửa:** đưa lệnh `ACL SETUSER` qua stdin của `redis-cli`. Ghi hằng WP bằng file PHP sinh riêng, hoặc `wp config set` với giá trị đọc từ stdin/biến môi trường. Cân nhắc `hidepid=invisible` cho `/proc`.

### V7 — P2 (suy luận). Redis hệ thống dùng chung không giới hạn bộ nhớ theo khách, `SCAN` lộ tên key
ACL là `+@all -@dangerous -@admin -@blocking`:
- `SCAN` và `RANDOMKEY` vẫn được phép, mà hai lệnh này không lọc theo `~pattern`. Mọi khách liệt kê được tên key của khách khác (thấy được prefix user và tên miền).
- Một khách có thể đổ đầy Redis dùng chung, làm bị đuổi hoặc OOM các key rate-limit và job của chính panel.

**Sửa:** chặn thêm `-scan -randomkey`. Nên mặc định dùng socket riêng theo user (đã có `MemoryMax`), coi ACL dùng chung là phương án phụ. Tách panel sang DB index hoặc instance riêng.

### V8 — P2. Purge FastCGI cache không xoá được gì
`backend/app/services/nginx.py:2147`:
```python
FASTCGI_CACHE_DIR = Path("/var/cache/nginx/spanel_fastcgi")   # gạch dưới
```
Thư mục thật là `/var/cache/nginx/spanel-fastcgi` (gạch nối) ở `install.sh:519-526`, `update.sh:641`, helper `:7212`. Vì vậy `purge_site_fastcgi_cache` không thấy thư mục và trả `{"purged": true, "files_removed": 0}`. Người dùng tưởng đã xoá cache.

Dù sửa đúng tên, API chạy bằng user `spanel`, còn file cache do `www-data` ghi với mode 0600. `OSError` bị nuốt, nên vẫn không xoá được (suy luận). Test truyền `cache_dir=tmp_path` nên không bắt được lỗi này.

Phụ: điều kiện khớp là tiền tố `KEY: httpsGET{domain}`, nên purge `shop.com` xoá luôn cache của `shop.com.vn` (site khác). Alias của site thì không được purge.

**Sửa:** purge qua helper (root), chỉ xoá file có key khớp chính xác `…{host}{uri}` với host thuộc site hoặc alias. Hoặc dùng `fastcgi_cache_purge` nếu có module.

### V9 — P2. Brotli, preset Laravel và trạng thái tắt page cache mất sau mỗi lần sinh lại vhost
`backend/app/services/nginx.py:1660-1735, 1822-1888, 2140-2329`.

Ba lựa chọn này chỉ được lưu dưới dạng marker trong file vhost, DB không có trường nào. `render_vhost` / `rewrite_vhost` dựng lại từ template, mà template không có khối Brotli. Template WordPress luôn có khối cache. Việc sinh lại vhost xảy ra khi cấp SSL, đổi alias, đổi PHP, thậm chí khi lưu Permissions-Policy (`websites.py:1765`).

Kết quả: Brotli và preset bypass của Laravel tự mất. Site WP đã tắt page cache thì tự bật lại.

**Sửa:** lưu `brotli`, `fastcgi_cache`, `cache_preset` vào bảng `Website` (migration) và đưa vào context của template.

### V10 — P2. Cảnh báo SSL sắp hết hạn không bao giờ kêu với chứng chỉ Let's Encrypt
`backend/app/services/resource_monitor.py:1200-1217`.

Hàm đọc `/etc/letsencrypt/live/<domain>/fullchain.pem` bằng `openssl x509` dưới user `spanel`. Thư mục `live/` và `archive/` của certbot mặc định chỉ root đọc được (chính `websites.py:159` có ghi chú điều này). `_cert_days_remaining` nuốt lỗi và trả `None`, nên site LE không bao giờ có trong danh sách. Chỉ chứng chỉ thủ công nằm ở chỗ đọc được mới được kiểm.

CHANGELOG `v1.4.0` ghi "all 5 proactive alerts wired to real collectors". Test không chạy collector SSL.

**Sửa:** lấy ngày hết hạn qua helper, như `panel_settings.py:308` đang làm cho chứng chỉ panel. Hoặc lưu `ssl_expires_at` vào DB lúc cấp hoặc gia hạn.

### V11 — P2 (suy luận). Terminal PTY có thể làm treo toàn bộ API
`backend/app/api/terminal.py:277, 299`.

- `os.write(master_fd, …)` chạy thẳng trên event loop, fd ở chế độ blocking, không giới hạn kích thước tin nhắn. Nếu shell đang chạy `sleep 999` mà người dùng dán vài KB, hàng đợi nhập của tty đầy thì `write` bị chặn. Event loop uvicorn đứng theo, kéo cả panel của mọi người dùng đứng theo.
- Mỗi phiên giữ một luồng của default executor (`run_in_executor(None, os.read…)`) suốt đời phiên. Máy 2 vCPU có 6 luồng, nên tới phiên thứ 7 không còn nhận output, và các chỗ khác dùng default executor cũng bị nghẽn. Không có giới hạn số phiên theo user.

**Sửa:** đặt `O_NONBLOCK` cho master fd và dùng `loop.add_reader` / `add_writer` (hoặc `asyncio` streams), giới hạn kích thước một tin nhắn input, giới hạn số phiên theo user, thêm idle timeout.

### V12 — P2. Xoá user không dọn PostgreSQL và Redis
Ngoài các file `pg_redis` không có chỗ nào gọi tới module này. Xoá user (`teardown`) vẫn để lại:
- CSDL và role PostgreSQL,
- ACL Redis,
- unit `spanel-redis@<user>` đang bật.

State lưu trong JSON theo `owner_id`. Nếu id bị dùng lại (SQLite không `AUTOINCREMENT` có thể cấp lại id lớn nhất; phần này là suy luận), user mới thừa hưởng CSDL của khách cũ và đổi được mật khẩu của chúng.

**Sửa:** thêm bước dọn PG/Redis vào `teardown` khi xoá user. Lưu kèm `owner_username` và kiểm khớp khi đọc state.

### V13 — P2. Snapshot panel không chứa `helper.d`
`installer/files/spanel-helper.sh:784-795, 1007, 1217-1222`.

`panel_snapshot_create/restore` chỉ chép `/usr/local/sbin/spanel-helper`, còn `PANEL_SNAPSHOT_SYSTEM_GLOBS` không có `/usr/local/lib/spanel-helper.d`. Nếu restore snapshot `1.4.1` sau khi đã lên bản mới hơn, dispatcher cũ sẽ chạy với module mới. Khi danh sách module lệch, mọi lệnh helper trả `exit 2`. Phần thiếu trong snapshot là kiểm từ mã; việc nó gây hỏng thật là suy luận.

**Sửa:** thêm `helper.d` vào snapshot và restore theo cùng kiểu stage rồi swap như `update.sh`.

### V14 — P2. Job quét mã độc kẹt ở "running" mãi trong Task Drawer
`backend/app/api/malware.py:76-94`.

Job chỉ được phản chiếu một lần, ngay khi quét bắt đầu (`status` queued/running, `infected` = 0), và sau đó không có gì cập nhật mục `mlw-*`. Mục này vì vậy:
- nằm mãi ở trạng thái đang chạy và làm tăng `active_count`,
- không xoá được vì DELETE trả 409,
- không bị store trong bộ nhớ dọn đi vì chưa ở trạng thái kết thúc.

Nhánh `infected > 0` gửi cảnh báo ở đây là mã chết.

**Sửa:** cập nhật job khi lần quét kết thúc (callback hoặc poll trạng thái scan), và cho dismiss job ngoài đã quá TTL.

---

## 4. Test (quy tắc 3)

| Nhóm | Gọi mã thật | Chỉ dò chuỗi / chỉ kiểm route |
|---|---|---|
| Frontend (vitest, 14 file) | panelRouter, guards, permissionsPolicy, managerHelpers, siteWorkspace, uiKit, taskDrawer, topHeader, telemetryChart, alertWebhookCard, pgRedisSection, round23_and_24 | `noNativeDialogs`, `cssIntegrity` (dạng lint, chấp nhận được) |
| e2e `smoke.mjs` | Playwright chạy trên `dist/` với API giả, 3 viewport, chạy trong CI | — |
| Python | `test_job_queue`, `test_telemetry_history`, `test_proactive_alerts`, `test_wired_jobs_and_alerts`, `test_php_config_customizable`, `test_permissions_policy`, `test_nginx_perf_stack`, phần env Laravel của `test_redis_hardening`, nửa sau `test_helper_modular_loader` (chạy bash thật) | `test_terminal_pty_and_security_ci` (cả 2 test), `test_no_mock_endpoints`, phần installer của `test_redis_hardening`, phần lớn `test_pg_redis_acl`, test route Redis WP |

Vấn đề chính: **không test nào chạy các hàm bash của `60-pg-redis.sh`, `70-terminal-pty.sh`**, vì Python luôn ở `command_dry_run=True` và test helper chỉ grep. Cả V1, V2 đều lọt qua lỗ này. Loader helper chỉ được test ở chế độ nới lỏng, nhánh kiểm chủ sở hữu root chưa chạy.

**Sửa:** thêm job CI "Helper integration" (đã có cho systemd và Node.js) cho PG/Redis. Cài `postgresql` và `redis-server` trong runner, chạy `pg-db-create` với mật khẩu độc hại, chạy `redis-socket-enable` khi `redis.conf` là symlink, rồi khẳng định helper từ chối.

---

## 5. Phát hiện P3

**Backend / helper:**
1. **Cache trả nhầm cho người khác (suy luận):** cache FastCGI không bỏ qua request có `Authorization`. API PHP/Laravel dùng Bearer hoặc Basic mà không có cookie, không có `Cache-Control: private`, có thể bị cache 10 phút và trả cho khách vô danh.
2. **OPcache bị ghim:** lưu bất kỳ thiết lập PHP nào cũng ghi toàn bộ giá trị `opcache.*` / `realpath*` vào `99-spanel.ini`, đè lên `95-spanel-tune.ini`. Auto-tune từ đó không còn đổi được OPcache.
3. **Cảnh báo brute-force đếm sai số:** `brute_force_spike` đếm IP *đang bị chặn*, trong khi ngưỡng và nội dung cảnh báo ghi "bans per hour". Với bantime dài, cảnh báo kêu lại sau mỗi cooldown. Cảnh báo malware cũng kêu lại mỗi 30 phút cho tới lần quét sạch.
4. **Mất ghi lịch sử cảnh báo:** `alert()` đọc, sửa rồi ghi file JSON mà không khoá, nên có thể mất bản ghi lịch sử và dedupe.
5. **Webhook đi theo redirect:** `_post_json` dùng `urlopen`, đi theo redirect (kể cả về http) và không chặn IP nội bộ. Chỉ admin đặt được URL.
6. **Đơn vị telemetry lẫn lộn:** `ram` là phần trăm ở phạm vi server nhưng là MB ở phạm vi user. Disk I/O lưu vào cột `net_rx` / `net_tx`.
7. **Job Queue chưa thực sự là hàng đợi:** `submit_job` không được dùng. "Queue" thực ra chỉ là `track_job` bọc lời gọi đồng bộ, nên request dài vẫn timeout HTTP. Chỉ mục Redis chung giữ 200 job, nên job của user này đẩy job của user khác ra khỏi danh sách.
8. **Sai so sánh role:** `api/jobs.py:17,26,37` so `role == "admin"`, nên `super_admin` cũ không thấy toàn bộ job. Nên dùng `is_admin_role()`.
9. **Lỗi Redis bị nuốt khi cài Laravel:** `laravel_manager.py:2468` bắt `except Exception: isolated_redis = None`. `.env` vẫn ghi `CACHE_STORE=redis` với `REDIS_HOST` rỗng, nên app cài xong lỗi 500 mà không có thông báo.
10. **Phiên PTY:** không kiểm lại token, `terminal_enabled` hay `is_active` sau khi kết nối, không có timeout. Tiến trình `nohup` sống tiếp sau khi quyền bị thu hồi. Sau `terminate()` không có `wait()`, nên để lại zombie.
11. **`70-terminal-pty.sh:9`:** chỉ kiểm regex và `id`, không có danh sách chặn user hệ thống như các lệnh helper khác. `InaccessiblePaths=/opt/spanel` không có tiền tố `-`, nên PTY hỏng nếu `APP_DIR` khác.
12. **PostgreSQL:**
    - Hạn mức chỉ đếm CSDL PG theo `database_limit`, nên khách được nhân đôi hạn mức (MySQL + PG).
    - Prefix cắt còn 16 ký tự, nên username dài trùng namespace.
    - Kiểm trùng và gọi helper không nguyên tử: hai request song song có thể `ALTER ROLE` đổi mật khẩu CSDL của request đầu.
13. **Thay helper có khe hở:** khi `update.sh` thay `helper.d`, có một khoảnh khắc thư mục không tồn tại, nên lệnh helper lúc đó trả `exit 2`. Module mới cũng được cài trước binary helper mới.
14. **`migration.py:271`:** `AutoAddPolicy()  # nosec B507` che một điểm yếu có sẵn. Migration SFTP gửi mật khẩu tới host key chưa xác minh, nên bị MITM được. `restore_sources` đã có pin host key, nên làm giống vậy.
15. **Cổng CI còn mềm:**
    - `pip-audit … || echo "::warning::"` không chặn merge.
    - Bandit chỉ chạy mức high (`-lll -ii`) và bỏ B105–B107. Shellcheck chỉ chạy `--severity=error`.
    - Chưa có lint F821.
    - `nginx -t` dựng khối `http` riêng nên không kiểm `nginx.conf` thật do installer sinh ra.

**Frontend:**

16. **Tab Files trong Site Workspace mở nhầm đích:** `SiteWorkspace.jsx:66-70` không xoá `fileAppId` / `fileListPath`. Mở thư mục của một app trong File Manager rồi vào workspace site B, tab Files vẫn liệt kê thư mục app cũ.
17. **Tab SSL trong workspace còn ô chọn site riêng** (`Ssl.jsx:165`). Chọn site khác ở đó sẽ cấp chứng chỉ cho site Y trong khi tiêu đề và URL vẫn là `/domains/X/ssl`.
18. **Trạng thái `perf` không reset khi đổi tên miền** (`SiteWorkspace.jsx:72-84`). Nếu tải dữ liệu site B lỗi (lỗi im lặng), bấm lưu sẽ gửi cấu hình của site A cho site B. Mở deep link trước khi danh sách site tải xong thì thoáng hiện "Website not found".
19. **Nút WordPress Manager trong workspace hiện cho admin và reseller,** nhưng trang này chỉ có trong `USER_ALLOWED_PAGES`. Bấm vào thì bị đẩy âm thầm về Dashboard.
20. **Đổi mật khẩu PostgreSQL không hỏi xác nhận** (`PgRedisSection.jsx:52-66`), trong khi Xoá và Thu hồi trong cùng component có hỏi. Đổi mật khẩu làm hỏng app đang dùng mật khẩu cũ.
21. **Escape đóng hai hộp thoại cùng lúc:** `Modal.jsx:50-60` dùng `stopPropagation`, không phải `stopImmediatePropagation`. Khi hai hộp thoại chồng nhau, một lần Escape đóng cả hai. Hiện chưa có chỗ nào chồng như vậy.
22. **Thiếu bản dịch:** `t('Success')` (`AlertWebhookCard.jsx:222`) là khoá mới duy nhất từ `v1.0.16` chưa có trong `vi.js`.

---

## 6. Lỗi cũ còn tồn (không phải hồi quy)

- **Backups hiện tên khoá i18n thô ở cả hai ngôn ngữ (P2, có từ `5f88d82`).** `Backups.jsx` gọi `t('confirmDeleteBackup')`, `t('confirmRestoreOverwrite')`, `t('allUsers')`, `t('selectUser')`, … (26 khoá). Các khoá này không có trong `vi.js`, còn từ điển `en` rỗng. Hộp xác nhận xoá backup vì vậy hiện đúng chữ "confirmDeleteBackup".
  **Sửa:** đổi sang câu tiếng Anh làm khoá như phần còn lại của app, và thêm bản dịch.
- **Độ phủ i18n:** 851/2860 khoá `t()` chưa có bản dịch (bản `v1.0.16` là 876/2782).
  - 68 khoá vốn đã là tiếng Việt, nên người dùng tiếng Anh thấy tiếng Việt, ví dụ toast "Phát hiện {n} bản vá bảo mật PHP…" ở `App.jsx:733`.
  - Nhiều nhất ở Updates (85), CustomBuild (77), ServerStatistics (71), Maintenance (69), ResourceMonitor (69).
  - Nên mở rộng test độ phủ ở chế độ chặt dần theo từng trang.

---

## 7. Phần đã soát, không thấy lỗi

- **Tách helper:** đủ 396/396 hàm, thân hàm giống từng byte (trừ `validate_php_config_file` đổi có chủ đích). Mọi mục `case` đều trỏ tới hàm có thật.
  - Loader chỉ nạp danh sách cố định và kiểm tên theo regex.
  - Loader chặn symlink. Ở chế độ chặt (`/usr/local/sbin/spanel-helper`), loader đòi thư mục và file thuộc uid 0 và không cho group/other ghi.
  - `install.sh` / `update.sh` stage rồi swap cả thư mục (0755/0644 root), nên xoá được module cũ.
- **Schema tách ra file riêng:** 26 model giống từng trường so với kiểm tra inline cũ, kể cả `extra="forbid"` ở Node.js.
- **PHP config:** mọi endpoint đều đòi admin. Có pydantic, `_safe_ini_value` (chặn CR/LF/NUL) và helper whitelist key kèm kiểm giá trị, nên không chèn được `disable_functions` / `open_basedir`.
- **Permissions-Policy:** chặn `' ; $ \ { }` và CR/LF. Giá trị map chỉ nhận ký tự an toàn, có `*_hide_header` chống trùng header. PATCH kiểm chủ site, có test cách ly khách.
- **Phân quyền PG/Redis:** đổi mật khẩu và xoá kiểm chủ sở hữu (trả 404 với người khác), `/status` không trả mật khẩu, file state 0600.
  - Redis hệ thống tắt user `default`, có `aclfile`, chỉ bind localhost.
  - Socket riêng 0700 nằm trong thư mục 0700 của user, unit chạy bằng chính user đó.
- **Xác thực websocket terminal:**
  - Kiểm chữ ký JWT, `token_version`, jti bị thu hồi, `is_active`, từ chối phiên demo, kiểm chủ site và `terminal_enabled`.
  - PTY chạy bằng user của site, có `NoNewPrivileges` và `ProtectProc=invisible`, `/home` bị che trừ home của chính user.
- **Job Queue:** restore, SSL, cài PHP và malware vẫn kiểm quyền như cũ trước khi `track_job`. Xem, liệt kê và xoá job đều lọc theo `owner_id`.
- **Telemetry:** user chỉ thấy phạm vi của mình, reseller chỉ thấy khách của mình. SQL có tham số, có dọn dữ liệu cũ.
- **Webhook cảnh báo:** chỉ nhận https, không cho credential trong URL, URL lưu mã hoá.
- **Frontend:**
  - Bảng route và allowlist theo role giống `v1.0.16` (chỉ thêm `site_workspace`, đổi tên `nginx_handlers` và giữ alias cũ). Deep link và back/forward ra ngoài quyền đều về Dashboard, không lặp chuyển hướng.
  - Đã bỏ 131 lời gọi `confirm/alert/prompt` gốc, thêm 133 lời gọi dialog mới, chỗ nào cũng có `await`. Giữ kiểm gõ lại tên khi xoá zone DNS và mail domain. Ô mật khẩu dùng `inputType: 'password'`.
  - Không có XSS mới. Không lưu thêm gì vào localStorage.
- **Phiên bản:** `1.4.1` khớp ở `VERSION`, `version.py`, `README.md`, hai `install.sh`. CHANGELOG có đủ các mục từ `v1.0.17` đến `v1.4.1`, nhưng ba câu ở `v1.4.0` chưa đúng thực tế (V5, V8, V10).
- **PR #75:** chỉ đổi giao diện, bộ lọc match-mode trong CustomHttpd chạy đúng.

---

## 8. Đề xuất cho bản vá kế tiếp (`v1.4.2`)

1. **Ngay lập tức, V1 và V2:** vá `pg_db_create` (biến psql, giới hạn ký tự mật khẩu) và `redis_socket_enable` (chặn symlink, ghi cấu hình ra ngoài home). Thêm test tích hợp chạy bash thật cho `60-pg-redis.sh`. Nếu chưa kịp vá, tắt hai route trên ở nginx.
2. **Redis:**
   - V3, V4: giữ mật khẩu ACL ổn định, lấy username theo chủ site.
   - V5: sửa endpoint WP.
   - V6: đưa mật khẩu ra khỏi argv.
   - V7: chặn `SCAN` / `RANDOMKEY`.
3. **Nginx cache:**
   - V8: purge qua helper, khớp đúng host.
   - V9: lưu cấu hình hiệu năng vào DB.
4. **Vận hành:**
   - V10: lấy ngày hết hạn chứng chỉ LE qua helper.
   - V11: PTY không chặn event loop.
   - V12: dọn PG/Redis khi xoá user.
   - V13: thêm `helper.d` vào snapshot.
   - V14: cập nhật job malware khi quét xong.
5. **CI:** thêm ruff F821, cho `pip-audit` chặn merge, thêm job tích hợp PG/Redis.
6. **CHANGELOG:** sửa ba câu sai ở `v1.4.0` (V5, V8, V10) trong bản kế tiếp. Không dời tag.
7. **Quy trình:** với mã mới chạy bằng root, nên tách PR nhỏ và để có thời gian review giữa các bản minor, thay vì cắt 4 bản minor trong một buổi.
