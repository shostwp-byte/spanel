# Thẩm định SPanel — Lần 27: tag `v1.5.4`

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** tag `v1.5.4` → `e9e6091` (merge PR #100).
- **Phạm vi:** `5419987..e9e6091`, từ chỗ lần 26 dừng ở `v1.5.0`. 64 file, +3 601 / −591. Bốn tag mới, đều cắt ngày 21/12:
  - **v1.5.1** (PR #90–#94): sửa các mục của lần 26.
  - **v1.5.2** (PR #95–#96): thẻ WordPress Redis Object Cache 1-Click, giao diện Redis socket theo user, thêm `~/.redis` vào `open_basedir`.
  - **v1.5.3** (PR #97–#98): Redis socket với home kiểu SFTP chroot (`root:<user> 0751`).
  - **v1.5.4** (PR #99–#100): `wp redis enable/disable` phải nạp plugin.
- **Quy tắc sửa (lần 14, mục 0):**
  - Không commit thẳng, không force-push: **đạt**. `main` tiến thẳng từ `5419987`.
  - PR + CI xanh trước khi merge: **đạt**. PR #90–#100 đều 23 pass, 1 skip.
  - **Test gọi mã thật: đạt một phần.** Job CI chạy helper thật tốt lên rõ rệt. Nhưng test staging ghi là "REAL … without mocking" lại chạy với `command_dry_run=True`, nên bỏ qua toàn bộ bước đóng gói và giải nén. Vì vậy không thấy Z2.
  - **Nhịp phát hành:** v1.5.2 → v1.5.3 → v1.5.4 trong khoảng 4 giờ, hai bản sau là vá nóng cho tính năng của bản đầu.
- **Kiểm chứng:**
  - Đọc toàn bộ diff phần chạy thật (helper, installer, backend, frontend) và phần CI.
  - **PoC tự viết**, gọi hàm và route thật, `shell.privileged` được thay bằng bản mô phỏng ngữ nghĩa của helper: Z1 (phần `wp-config.php` và drop-in), Z2, Z3. Chạy riêng: Z8, P3-1, P3-2, và render vhost cho Z7.
  - **pytest** (Windows, Python 3.12): 963 pass, 9 fail, 10 skip. Một test đỏ qua khi chạy lại riêng. 8 test còn lại hỏng ở chỗ phụ thuộc môi trường Windows (`pwd`, CRLF, quyền file, tải ionCube). CI Linux xanh.
  - **Frontend:** ESLint 0 lỗi, Vitest 71/71, build OK.
  - **Chưa làm:** chưa thử trên VPS, chưa chạy WordPress + Redis thật. Mục nào là suy luận từ mã đều có ghi.
- **Ngày lập:** 28/12/2026 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

**Phần lớn mục của lần 26 đã đóng**, trong đó X2, X3 và X9 đóng chắc, có test CI chạy thật cho X2 và X3.

**Còn 1 lỗi P1 mới và 7 mục P2:**

- **Z1 (P1):** clone hoặc sync một site WordPress đang bật Redis Object Cache sẽ chép nguyên khối cấu hình Redis. Hai site cùng chủ dùng chung socket, chung tiền tố key, nên đọc và ghi cache của nhau. Site thật có thể nhận `siteurl`, nội dung và cài đặt của bản clone. Lỗi này lộ ra vì v1.5.2 đưa Redis 1-Click lên giao diện.
- **Z2 (P2):** nút "Create Staging" không chạy được trên máy thật: luôn lỗi 500 vì không bước nào tạo thư mục đích.

**Lưu ý thứ tự sửa:** Z2 đang vô tình che Z1, Z3 và Z7 trên luồng staging. Nếu chỉ thêm `mkdir` cho Z2 thì ba lỗi kia lộ ra trên site thật. Cần sửa chung một PR.

**Khuyến nghị tạm thời:** không clone/sync site đang bật Redis Object Cache. Site nào đã clone thì đổi `WP_REDIS_PREFIX` của bản clone rồi flush cache cả hai.

### Đính chính lần 26

Lần 26 viết X1 xảy ra ngay trên đường mặc định ("một cú bấm làm site production chuyển hướng"). Điều đó **không đúng với trường hợp thư mục `staging` chưa có**: ở `v1.5.0` bước giải nén cũng hỏng như Z2 và dừng trước khi chạm database. X1 chỉ xảy ra khi thư mục con đã tồn tại sẵn (bản `v1.5.0` không chặn). Lỗi trong mã là thật và nay đã sửa, nhưng mức độ dễ gặp đã bị nói quá.

---

## 1. Đối chiếu lần 26

| Mục | Trạng thái | Ghi chú |
|---|---|---|
| **X1** staging ghi vào DB site thật | **Đóng** | Luôn tạo DB riêng, chặn khi DB nguồn trùng đích, không ghi đè `instances[site.id]`. Còn đường chọn sai DB: Z3. |
| **X2** Redis socket không khởi động | **Đóng** | `/etc/spanel-redis` 0755, `Type=notify`, CI dựng `/etc/spanel` 0750 như máy thật. Bước chuyển cấu hình cũ có lỗi: Z5. |
| **X3** mật khẩu PG trên argv | **Đóng** | `\set pw` qua stdin. Charset đã loại `'` và `\`. |
| **X4** URL nguồn khi push | **Đóng** | Truyền tường minh URL staging. |
| **X5** xoá staging | Đóng với cùng site | Khác site: P3-7. |
| **X6** snapshot thiếu DB | **Đóng** | `require_db_dump` huỷ push khi dump lỗi hoặc rỗng. |
| **X7** đè thư mục có sẵn | Đóng với cùng site | Khác site: P3-7. |
| **X8** hàm PHP bị khoá toàn cục | **Đóng** | API và giao diện hiện danh sách hiệu lực thật. |
| **X9** SSRF qua `token_uri` | **Đóng** | Host cố định, chặn redirect, không trả body lỗi thô. |
| **X10** SFTP từ giao diện | **Đóng** | Có Probe / Discover / Pull. |
| **X11** nguồn SSH không nhập được | **Đóng** | Từ chối rõ FastPanel và BPanel. |
| **X12** Drive chỉ chạy tay | **Đóng** | Đã nối lịch, liệt kê, tải, khôi phục và giao diện. |
| **X13** tải Drive vào RAM | Đóng | Ghi theo khối. Nhưng không kiểm đủ dữ liệu: Z8. |
| **X14** mất Brotli/preset | **Đóng** | Cột nhận NULL + backfill từ vhost. Máy đã sinh lại vhost ở `v1.4.2`–`v1.5.0` thì marker đã mất, phải bật lại tay. |
| **X15** tab Files về gốc | **Đóng** | |
| **Y1, Y2, Y3, Y5, Y7, Y8, Y10–Y15** | Đóng | Y2 có tác dụng phụ: P3-9. |
| **Y4** job mã độc đã dismiss | Đóng | Tác dụng phụ: P3-4. |
| **Y6** cài PHP bất đồng bộ | **Chưa đóng** | Giao diện chờ sai tên trạng thái: Z6. |
| **Y9** upload Drive | Phần lớn đóng | Còn P3-5. |
| **Y16** chính sách pool theo phiên bản PHP | Đóng cho cấu hình mới | File kiểu cũ chưa được chuyển: P3-12. |
| **Y17–Y20, Y22–Y27, mục 6** | Đóng | ESLint đã phủ `.jsx`, 0 lỗi. |
| **Y21** Laravel | Đóng ở API | Giao diện chưa hiện: P3-10. |

---

## 2. Phát hiện P1

### Z1 — P1. Clone/sync site có Redis Object Cache: hai site dùng chung cache

**Vị trí:** `backend/app/services/wordpress_live.py:1658-1664` (dựng `target_cfg`); `backend/app/api/wordpress_manager.py:3438,3455` (`WP_REDIS_PREFIX`).

**Lỗi:** `wp-config.php` của đích lấy từ bản nguồn và chỉ thay `DB_NAME`, `DB_USER`, `DB_PASSWORD`. Khối `BEGIN SPANEL REDIS OBJECT CACHE` giữ nguyên, gồm `WP_REDIS_PATH` và `WP_REDIS_PREFIX = '<domain nguồn>:'`. Drop-in `wp-content/object-cache.php` cũng được chép theo.

**Vì sao trùng key:** plugin `redis-cache` ghép key bằng `{WP_REDIS_PREFIX}{table_prefix}:{group}:{key}` (`build_key`). Clone giữ nguyên cả tiền tố Redis lẫn `table_prefix`, và site cùng chủ dùng chung socket `/home/<user>/.redis/redis.sock`. Mọi key trùng nhau hoàn toàn, kể cả `options:alloptions`.

**Kịch bản:**
1. `shop.com` bật Redis 1-Click.
2. Chủ site clone sang `dev.com` cùng tài khoản.
3. Cache `alloptions` hết hạn hoặc bị xoá (chỉ cần một lần cập nhật option). Site nào được truy cập trước sẽ nạp giá trị từ DB của nó vào key chung.
4. Nếu đó là `dev.com`, thì `shop.com` đọc `siteurl`/`home` của `dev.com` và chuyển hướng sang đó. Bài viết, phiên đăng nhập, giỏ hàng cũng có thể lẫn giữa hai site.

**Đã chạy:** PoC clone sang domain khác và staging cùng site đều cho ra `WP_REDIS_PREFIX = 'shop.example.com:'` ở đích, drop-in có mặt. Phần va chạm key trên Redis suy từ mã plugin, chưa chạy WordPress thật.

**Phạm vi:** clone và sync trong WP Manager dính **ngay bây giờ**. Staging sẽ dính khi Z2 được sửa.

**Sửa:**
- Khi ghi `target_cfg`: bỏ khối Redis của nguồn. Sau đó dựng khối mới với tiền tố riêng cho đích, hoặc xoá drop-in và để tắt cache ở đích.
- Khi sync/push vào site đang có: giữ khối Redis **của đích**.
- Tiền tố nên gồm cả subpath hoặc id cài đặt, không chỉ domain.
- Xử lý luôn `WP_CACHE_KEY_SALT` nếu có trong cấu hình nguồn.
- Test: clone site có khối Redis, khẳng định tiền tố đích khác nguồn.

---

## 3. Phát hiện P2

### Z2 — P2. "Create Staging" luôn lỗi 500 trên máy thật

**Vị trí:** `wordpress_live.py:1600-1622`; `wordpress_manager.py:3597-3613`.

**Lỗi:** bước giải nén chạy `tar -xzf … -C public_html/staging`, nhưng không bước nào trước đó tạo thư mục này. `ensure_site_runtime` chỉ tạo `public_html`, `site-file-install` chỉ tạo thư mục cha của gói tạm ở gốc site, `rm-site` chỉ xoá.

**Đã chạy:** `500 Không thể giải nén mã nguồn tại site đích: tar: could not chdir to 'public_html/staging'`. Tạo sẵn thư mục bằng tay thì bị kiểm tra mới của X7 từ chối với `409 already exists`. Không có đường vòng.

**Vì sao test không bắt:** `tests/test_r26_staging_and_php_security.py` đặt `command_dry_run=True`, bỏ qua cả khối `if sync_files and not settings.command_dry_run`.

**Sửa:** gọi `site-document-root-ensure` (hoặc `mkdir -p` qua `terminal-exec`) cho `target_wp_dir` trước khi giải nén. Nếu bước sau hỏng thì xoá thư mục vừa tạo, không thì lần thử lại sẽ bị 409. **Phải đi cùng Z1, Z3, Z7.**

### Z3 — P2. Push-to-Live chỉ đồng bộ file có thể trỏ site thật sang database khác

**Vị trí:** `wordpress_live.py:287-303` (`resolve_owned_wp_database`); `wordpress_manager.py:3705-3709`.

**Lỗi:** hàm trả về bản ghi `DatabaseAccount` **đầu tiên** gắn với `website_id`, và chỉ xem `DB_NAME` trong `wp-config.php` khi không có bản ghi nào. Kết quả được dùng làm `target_db_name_override`, rồi ghi vào `wp-config.php` của site thật.

**Đã chạy hai trường hợp, đều push với Files bật, Database tắt:**

| Trường hợp | DB trước | DB sau push |
|---|---|---|
| Site gắn 2 database, WordPress dùng cái thứ hai | `wp_real_b` | `wp_live_prod` (cái cũ) |
| DB của site thật chưa đăng ký trong panel | `wp_live_prod` | `wp_new_1` (DB của staging) |

Site thật hiện dữ liệu cũ, hoặc chạy trên DB staging. Ở trường hợp thứ hai, lúc tạo staging bước chép DB cũng bị bỏ qua mà không báo lỗi, nên DB đó rỗng và site thật rơi vào màn hình cài đặt.

**Sửa:**
- Ưu tiên khớp `DB_NAME` trong `wp-config.php`; chỉ dùng `website_id` khi không đọc được cấu hình.
- Khi push, giữ nguyên `DB_*` đang có trong `wp-config.php` của site thật, không ghi lại.
- `sync_database=True` mà DB không được phép chép thì phải báo lỗi, không bỏ qua.

### Z4 — P2. Dừng Redis socket làm sập mọi site WordPress đang dùng nó

**Vị trí:** `backend/app/api/pg_redis.py:181-193`; `PgRedisSection.jsx:147`; `wordpress_manager.py:3410-3424`.

**Lỗi 1 — dừng socket:** hộp xác nhận nói site "will lose object cache". Thực tế `redis-cache` 3.1.2 (bản ổn định hiện tại) không còn chạy tiếp khi mất Redis: `WP_REDIS_GRACEFUL` đã bị vô hiệu, `handle_exception` gọi `show_error_and_die`. Các site đó hiện trang lỗi thay vì chạy chậm hơn.

**Lỗi 2 — tắt cache không gỡ được drop-in khi Redis đã chết:** nhánh tắt bỏ qua mã trả về của `wp redis disable`. Khi Redis không kết nối được, lệnh này cũng hỏng. `plugin deactivate` chạy với `--skip-plugins` nên hook dọn drop-in của plugin không chạy. Khối cấu hình sau đó vẫn bị gỡ, và drop-in quay về `127.0.0.1:6379` không mật khẩu, nơi `user default off`. API trả `enabled: false` trong khi site vẫn lỗi.

Phần này suy từ mã SPanel và mã plugin, chưa chạy thật.

**Sửa:**
- Trước khi dừng socket: liệt kê site đang dùng, tắt cache từng site trước, hoặc từ chối và nêu tên site.
- Nhánh tắt: xoá trực tiếp `wp-content/object-cache.php` nếu đúng là của `redis-cache`, xác nhận file đã mất rồi mới gỡ khối cấu hình.

### Z5 — P2 (suy luận). `update.sh` chép file của khách bằng root, đua symlink được

**Vị trí:** `installer/update.sh:1357-1367`.

**Lỗi:** kiểm `-f` và `! -L` trên `/home/<user>/.redis/redis.conf`, rồi root chạy `install … -g <user> -m 0640` từ chính đường dẫn đó. Thư mục `.redis` thuộc về khách. Khách có thể đổi file thành symlink giữa lúc kiểm và lúc chép (vòng lặp chạy sẵn, chờ lần cập nhật). `install` đi theo symlink, và nội dung file chỉ root đọc được (ví dụ `/etc/shadow`) nằm lại ở `/etc/spanel-redis/<user>.conf` với quyền đọc cho nhóm của khách.

**Điều kiện:** khách có shell hoặc PHP, đã bật socket ở `v1.4.0`–`v1.4.1`, và chưa có cấu hình mới.

**Sửa:** không chép file cũ. Đọc dung lượng từ `limits.conf` (root sở hữu) rồi gọi lại `redis-socket-enable`. Cách này cũng tránh đưa directive do khách sửa vào cấu hình được coi là của root.

### Z6 — P2. Cài PHP từ giao diện: chờ 10 phút dù đã xong

**Vị trí:** `frontend/src/pages/CustomBuild.jsx:198-209`; `PhpConfig.jsx:196-207`.

**Lỗi:** vòng chờ kiểm `done` hoặc `completed`. `job_queue` chỉ trả `succeeded` (`job_queue.py:302`). Job thành công không bao giờ được nhận ra, vòng lặp chạy đủ 240 × 2,5 giây.

**Hậu quả:** trong 10 phút các nút trên trang bị khoá và danh sách PHP không cập nhật. Hết giờ, `CustomBuild` ghi "installed successfully" **kể cả khi job vẫn đang chạy**; `PhpConfig` thì không báo gì. Trạng thái `cancelled` cũng không được xử lý.

**Sửa:** dùng `succeeded`, xử lý `cancelled`, và hết giờ thì báo "vẫn đang chạy". Gộp hai bản sao thành một hàm chung, có test với đúng tên trạng thái của backend.

### Z7 — P2. Trang con của staging do site thật phục vụ

**Vị trí:** vhost `front_controller` trong `backend/app/services/nginx.py`: `try_files $uri $uri/ /index.php?$query_string;`.

**Lỗi:** không có `location` riêng cho thư mục con. `/staging/` chạy đúng, nhưng permalink như `/staging/lien-he/` rơi về `/index.php` ở gốc, tức WordPress **của site thật**. Người dùng thấy 404 hoặc bị site thật chuyển hướng, nên không thử được staging. nginx không đọc `.htaccess` nên không tự khắc phục được. Cài WordPress vào thư mục con bằng WP Manager cũng gặp lỗi này từ trước.

Đã render vhost để xác nhận luật định tuyến, chưa chạy nginx.

**Sửa:** với mỗi thư mục con có WordPress, thêm `location /<subpath>/ { try_files $uri $uri/ /<subpath>/index.php?$query_string; }`, và gỡ khi xoá staging.

### Z8 — P2. File tải từ Google Drive bị thiếu vẫn được coi là thành công

**Vị trí:** `backend/app/services/backup_gdrive.py`, hàm `download()`.

**Lỗi:** vòng `resp.read(1 MB)` dừng khi gặp chuỗi rỗng. `http.client` không báo lỗi nếu kết nối đứt giữa chừng khi đọc theo khối.

**Đã chạy:** máy chủ khai `Content-Length: 5000000` rồi đóng sau 1 500 000 byte. `download()` trả về thành công với file 1,5 MB.

**Hậu quả:** kết nối đứt khi khôi phục cho ra archive cụt, được đổi tên thành file chính thức. Lỗi chỉ lộ ở bước giải nén, hoặc muộn hơn.

**Sửa:** so số byte nhận được với `Content-Length`, và đối chiếu `size`/`md5Checksum` từ Drive API trước khi `replace`.

---

## 4. Phát hiện P3

- **P3-1. `tar --exclude` loại nhầm thư mục lồng.** `wordpress_live.py:1235-1239, 1535-1542` truyền cả `./staging` lẫn `staging`. Mẫu không neo nên khớp ở mọi cấp. Đã thử: `wp-content/plugins/foo/staging/` cũng bị bỏ. Với subpath như `test`, `dev`, `assets`, bản clone **và snapshot trước push** thiếu file mà không báo. Sửa: chỉ giữ `./<subpath>` kèm `--anchored`.
- **P3-2. Pool PHP-FPM không được reload sau khi thêm `~/.redis`.** `60-pg-redis.sh:287-289` truyền danh sách file bằng tham số, nhưng `reload_php_pool_owners` chỉ đọc stdin. Đã chạy: 0 lần reload. Lỗi bị `|| true` che. Pool cũ giữ `open_basedir` cũ tới lần reload sau, nên phần sửa của v1.5.2 chưa có tác dụng ngay với site đang có. Sửa: `printf '%s\n' "${_updated_pools[@]}" | reload_php_pool_owners`.
- **P3-3. Dung lượng Redis bị đặt lại và không áp dụng ngay.** Bật 1-Click gọi `provision_user_redis_socket` không kèm dung lượng, nên user đã chọn 512 MB bị ghi về 128 MB. Ngược lại, `systemctl enable --now` không khởi động lại instance đang chạy, nên `maxmemory` mới chưa có hiệu lực. CI có ca "limit update" nhưng chỉ kiểm `PING`.
- **P3-4. Quét mã độc theo lịch có thể không gửi cảnh báo** (suy luận). Cảnh báo chỉ phát từ `sync_malware_scan_record`. Sau fix Y4, danh sách job bỏ qua lượt quét đã xong mà chưa được theo dõi. Lượt chạy theo lịch, xong khi không ai mở trang, sẽ không được đồng bộ. Sửa: phát cảnh báo từ chỗ kết thúc lượt quét.
- **P3-5. Upload Drive, phản hồi 308 không có `Range`.** Theo giao thức nghĩa là Google chưa nhận byte nào, nhưng mã coi như đã nhận cả khối. Lần PUT sau sẽ bị từ chối, nên hỏng có báo lỗi, không mất dữ liệu ngầm. Sửa: giữ nguyên `offset`.
- **P3-6. Xoá DB staging lỗi vẫn xoá bản ghi.** `drop_staging_database` nuốt ngoại lệ rồi xoá `DatabaseAccount`, để lại DB mồ côi panel không còn thấy.
- **P3-7. Staging sang site khác (chỉ qua API).** `target_website_id` khác site thì không kiểm thư mục đích có dữ liệu, ghi đè luôn. Khi xoá staging, DB bị drop nhưng file ở site đích còn nguyên, site đó báo lỗi kết nối DB.
- **P3-8. Mất cập nhật trạng thái WP Toolkit.** Tạo staging và push nạp toàn bộ state lúc đầu, lưu lại lúc cuối, có thể cách nhau nhiều phút. Thay đổi của khách khác trong khoảng đó bị ghi đè. Đã có sẵn `update_toolkit_state_atomic` nhưng luồng này không dùng.
- **P3-9. Terminal tự ngắt sau 15 phút không gõ phím**, kể cả khi lệnh đang chạy và có output. Trước đây ping giữ phiên. Nên tính output của PTY là hoạt động, vẫn giữ kiểm quyền theo đồng hồ.
- **P3-10. `PhpSecurityCard` chưa hiện cho Laravel.** `SiteWorkspace.jsx:389` vẫn chỉ cho `wordpress` và `php`, dù component và API đã nhận Laravel.
- **P3-11. Kéo SSH từ cPanel có thể lấy bản cũ.** Giao diện gửi `ftp_path` (mặc định `/backup`) làm `remote_backup_dir`. Có archive khớp ở đó thì dùng luôn, không chạy `pkgacct` và không báo ngày của archive.
- **P3-12. File bảo mật pool kiểu cũ chưa được chuyển.** `10-php-runtime.sh:901` chỉ dự phòng theo tên có phiên bản PHP hiện tại. Site đặt chính sách ở `v1.5.0` rồi đổi phiên bản PHP vẫn mất chính sách, đúng như Y16. Sửa: chuyển file một lần trong `update.sh`.

---

## 5. Phần đã soát, không thấy lỗi

- **PostgreSQL:** heredoc có nội suy nhưng mật khẩu đã qua kiểm charset; role mồ côi được dọn, CI kiểm thật.
- **`redis-socket-enable` trên home chroot:** `mkdir` + `O_NOFOLLOW` + `fchown`/`fchmod` theo fd, kiểm chủ sở hữu. Khách không thay được `.redis` vì thư mục cha thuộc root.
- **Google Drive:** URL nào cũng qua allowlist kể cả `Location` của upload; bộ xử lý 308 phân biệt đúng redirect và "Resume Incomplete".
- **SSH migration:** glob neo theo tài khoản, `mktemp -d` trên máy nguồn, kiểm dung lượng đĩa, không ghi đè archive trùng tên.
- **Alembic:** một head; backfill không đọc được vhost thì để NULL và `rewrite_vhost` đọc lại marker trên đĩa. API xử lý NULL đúng.
- **Phân quyền:** `GET/POST …/redis-object-cache` và các route staging đều qua `_get_accessible_website`. Không thấy đường chéo khách.
- **Frontend:** `Modal`, `Ssl`, `SiteWorkspace` sửa đúng nguyên nhân. Code gỡ khỏi `App.jsx` và `Sftp.jsx` là code chết.

---

## 6. Đề xuất cho bản kế tiếp

1. **Z1 trước tiên.** Clone/sync đang lộ lỗi ngay. Sửa riêng được và nên phát hành sớm.
2. **Z2 + Z3 + Z7 + P3-1 trong một PR**, sau hoặc cùng Z1. Không phát hành riêng Z2.
3. Z4 và P3-2, P3-3: hoàn thiện vòng đời Redis (bật, đổi dung lượng, dừng, tắt).
4. Z6 và Z8: sửa nhỏ, nên có test đi kèm.
5. Z5: bỏ hẳn bước chép file từ home của khách.
6. **Test:** thêm job CI tạo staging, push và xoá trên máy ảo runner với helper thật và `command_dry_run=False`. Z2 sẽ đỏ ngay ở lần chạy đầu.
