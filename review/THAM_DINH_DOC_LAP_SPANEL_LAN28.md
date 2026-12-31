# Thẩm định SPanel — Lần 28: tag `v1.6.0`

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** tag `v1.6.0` → `a482ea5` (merge PR #112). Tag này đã bị dời một lần, xem mục "Tag `v1.6.0` bị dời" bên dưới.
- **Phạm vi:** `e9e6091..a482ea5`, từ chỗ lần 27 dừng ở `v1.5.4`. 44 file, +6 444 / −314. Bốn tag mới:
  - **v1.5.5** (28/12, PR #101–#105): sửa các mục của lần 27.
  - **v1.5.6** (30/12, PR #106–#107): trang Docker & Compose mới: mẫu dựng sẵn, nhập file compose/.env, gắn domain, xem trạng thái service, chạy lệnh trong container.
  - **v1.5.7** (30/12, PR #108–#109): sửa trạng thái Compose, tự tạo file bind-mount (`nginx.conf`, `index.html`).
  - **v1.6.0** (31/12, PR #110–#112): tải lên và giải nén `.zip`, gắn domain lúc tạo app, nút cài `npm ci`, giao diện thẻ ứng dụng dạng tab.
- **Quy tắc sửa (lần 14, mục 0):**
  - Không commit thẳng, không force-push `main`: **đạt**. `main` tiến thẳng từ `e9e6091`, mọi thay đổi qua PR #101–#112.
  - PR + CI xanh trước khi merge: **đạt**. #101: 23 pass, 1 skip. #102–#112: 25 pass, 1 skip.
  - **Test gọi mã thật: đạt với phần sửa lần 27, chưa đạt với phần Docker.**
    - Có job CI mới `wp-staging-live-integration` chạy tạo staging, push, xoá với helper thật, MariaDB, `tar`, `nginx -t` và `command_dry_run=False`. Đây đúng là đề xuất số 6 của lần 27.
    - Ba lệnh helper mới chạy bằng root (`site-app-upload-zip`, `site-app-exec`, `site-app-compose-deps`) và phần tự tạo file bind-mount **không có job CI nào chạy**. Test chỉ kiểm chuỗi có mặt trong file helper (`assert "os.O_NOFOLLOW" in helper_sh`). Bộ giải nén `.zip` có hai bản: bản trong helper chạy trên máy thật, bản `extract_validated_zip_local` chỉ dùng cho test. Test phủ bản thứ hai.
  - **Nhịp phát hành:** v1.5.6 → v1.5.7 cách nhau 54 phút, bản sau vá tính năng của bản trước. Tag `v1.6.0` cắt lại sau 30 phút.
- **Kiểm chứng:**
  - Đọc toàn bộ diff phần chạy thật (helper, installer, backend, frontend) và phần CI.
  - **PoC tự viết**, gọi route và hàm thật, `shell.privileged` thay bằng bản mô phỏng ngữ nghĩa helper (như lần 27), `tar` là GNU tar 1.35:
    - Chạy lại các ca của lần 27: Z1, Z2, Z3 (hai trường hợp), P3-1.
    - Ca mới: A2 (hai trường hợp), A3, P3-2, P3-3, P3-4, và phần gom output của A1.
  - **pytest** (Windows, Python 3.12) tại `86ce69e`: 989 pass, 8 fail, 11 skip. Cả 8 test đỏ đều gọi helper bash hoặc module `pwd`, phụ thuộc môi trường Linux (ionCube, `open_basedir`, snapshot WAL). Không test nào thuộc file mới. PR #112 không đụng backend nên kết quả giữ nguyên cho `a482ea5`. CI Linux xanh.
  - **Frontend** tại `a482ea5`: ESLint 0 lỗi, Vitest 78/78, build OK.
  - **Chưa làm:** máy thẩm định không có Docker và không có Linux, nên **chưa chạy** phần Python nhúng trong helper (giải nén `.zip`, exec, scaffold), chưa chạy container thật, chưa thử trên VPS. Mục nào là suy luận từ mã đều có ghi.
- **Ngày lập:** 31/12/2026 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

**Các mục của lần 27 đã đóng.** Z1, Z2, Z3 và P3-1 chạy lại PoC đều cho kết quả đúng. Z2 có job CI chạy thật.

**Có 1 lỗi P1 và 2 lỗi P2 mới:**

- **A1 (P1):** lệnh "Run Command" trong container không giới hạn output. Toàn bộ output dồn vào RAM của tiến trình panel. Một khách có container đang chạy gửi một request là đủ làm panel bị OOM hoặc máy chủ cạn RAM.
- **A2 (P2):** Push-to-Live xoá cấu hình Redis viết tay và `WP_CACHE` trong `wp-config.php` của site thật nhưng giữ lại drop-in. Đây là tác dụng phụ của bản sửa Z1.
- **A3 (P2):** "Bind domain" đổi ngay một site WordPress đang chạy sang proxy mà không hỏi lại. Gỡ ra thì site thành Static và trả 403, không về kiểu cũ.

**Khuyến nghị tạm thời:**

- Chưa bật addon Docker/Applications cho khách trên máy dùng chung cho tới khi A1 được sửa.
- Không Push-to-Live vào site có cấu hình Redis tự viết trong `wp-config.php` (không qua nút 1-Click).

### Tag `v1.6.0` bị dời

- Lần fetch đầu của phiên thẩm định này nhận `v1.6.0` → `86ce69e` (PR #111, 15:07 ngày 31/12).
- Fetch lại sau đó nhận tag có chú thích trỏ tới `a482ea5` (PR #112, người gắn tag ghi 15:37 cùng ngày).
- Khác biệt giữa hai bản: PR #112, 6 file giao diện, +687 / −169. Backend không đổi.
- `install.sh` tải `archive/refs/tags/v1.6.0.tar.gz`. Máy nào cài hoặc cập nhật trong 30 phút đó có giao diện khác, nhưng cả hai đều báo phiên bản 1.6.0.
- Git cũng báo `v1.0.6`, `v1.0.7`, `v1.0.9` trên remote khác bản đã fetch trước đây (`would clobber existing tag`).
- Báo cáo này thẩm định bản `a482ea5`. Đề nghị: tag đã công bố thì ra bản vá (`v1.6.1`) thay vì dời.

---

## 1. Đối chiếu lần 27

| Mục | Trạng thái | Ghi chú |
|---|---|---|
| **Z1** clone/sync dùng chung cache Redis | **Đóng** | PoC: bản clone không còn dòng `WP_REDIS_*`, drop-in bị xoá. Tiền tố mới `<domain>:s<id>:`. Push giữ được khối Redis 1-Click của site thật. Tác dụng phụ: A2, P3-3. Site đã clone trước v1.5.5 vẫn trùng tiền tố, phải sửa tay. |
| **Z2** Create Staging lỗi 500 | **Đóng** | PoC: 200. Có `mkdir -p` trước khi giải nén. CI chạy thật. Phần dọn khi lỗi chưa đủ: P3-10. |
| **Z3** push chỉ file trỏ sang DB khác | **Đóng** | PoC cả hai trường hợp của lần 27: `DB_NAME` của site thật giữ nguyên. Còn ca mật khẩu có dấu nháy: P3-2. |
| **Z4** dừng Redis socket làm sập site | **Đóng** (đọc mã) | API trả 409 kèm tên site, hoặc tắt cache từng site trước. Nhánh tắt xoá drop-in và kiểm lại rồi mới gỡ cấu hình. |
| **Z5** `update.sh` chép file của khách | **Đóng** (đọc mã) | Không đọc file trong home nữa. Cấu hình sinh lại từ `limits.conf`, khớp mẫu của helper. |
| **Z6** cài PHP chờ 10 phút | **Đóng** | Hàm chung `jobPolling.js` nhận `succeeded`, xử lý `cancelled`, hết giờ thì báo "vẫn đang chạy". Có test. |
| **Z7** trang con staging do site thật phục vụ | Đóng với staging cùng site | Vhost có `location /<subpath>/`, giữ qua các lần ghi lại vhost. Còn thiếu: P3-4. |
| **Z8** file Drive thiếu vẫn thành công | **Đóng** (đọc mã) | So `Content-Length`, `size`, `md5Checksum` trước khi đổi tên. |
| **P3-1** `tar --exclude` loại nhầm | **Đóng** | PoC: `wp-content/plugins/foo/staging/` còn nguyên trong bản staging. |
| **P3-2, P3-3** reload pool, dung lượng Redis | **Đóng** | CI kiểm `maxmemory` và `MemoryMax` sau khi đổi dung lượng. |
| **P3-4** cảnh báo quét mã độc | Đóng (đọc mã) | Phát cảnh báo ngay khi lượt quét kết thúc. |
| **P3-5, P3-6, P3-8, P3-9, P3-10, P3-11** | Đóng (đọc mã) | |
| **P3-7** staging sang site khác | Đóng | Tạo: từ chối site đích có dữ liệu (409). Xoá: dọn file ở site đích. |
| **P3-12** file bảo mật pool kiểu cũ | Đóng | Có bước chuyển trong `update.sh`. Ghi chú nhỏ: P3-11. |

---

## 2. Phát hiện P1

### A1 — P1. "Run Command" trong container: output không giới hạn, dồn hết vào RAM của panel

**Vị trí:** `backend/app/services/shell.py:150` (`capture_output=True`); `backend/app/services/site_apps.py:1144-1183`; `backend/app/api/site_apps.py:859`; `installer/files/spanel-helper.sh:7282-7354`.

**Lỗi:**
- Khách nhập lệnh tuỳ ý, helper chạy `docker exec … sh -c "<lệnh>"` trong tối đa 120 giây.
- `shell.privileged` dùng `subprocess.run(capture_output=True, text=True)`: toàn bộ stdout và stderr được gom vào bộ nhớ tiến trình panel cho tới khi lệnh kết thúc.
- `output[-65536:]` chỉ cắt **sau khi** đã gom xong.
- Không giới hạn số lệnh chạy cùng lúc. Mỗi request giữ một luồng xử lý tới 135 giây.
- Unit `spanel` không có `MemoryMax` (`installer/install.sh:1055` chỉ có `Restart=always`).

**Kịch bản:** khách có một app Docker đang chạy gửi `POST /api/site-apps/{id}/exec` với `command: "yes"`. Không cần quyền gì ngoài quyền của chính khách đó.

**Đã chạy:** gọi `ShellRunner._exec` với tiến trình con in 300 MB. Panel nhận đủ 300 MB vào `stdout` sau 3,9 giây, tức khoảng 77 MB/giây trên máy thử. Với 120 giây, một request có thể dồn vài GB. Phần đi qua `docker exec` thật chưa chạy.

**Hậu quả:** panel bị OOM-kill, hoặc máy chủ cạn RAM và kernel giết tiến trình khác (MariaDB, PHP-FPM). Giới hạn bộ nhớ của container không có tác dụng vì dữ liệu dồn ở phía panel. Vài request song song làm nhanh hơn.

**Sửa:**
- Đọc output theo luồng với trần cứng (ví dụ 1 MB). Vượt trần thì dừng lệnh và báo "output bị cắt".
- Mỗi app chỉ cho một lệnh exec tại một thời điểm.
- Nên chuyển sang job nền như cài PHP, không giữ request 2 phút.
- Xem thêm P3-8: hết giờ hiện chỉ dừng client `docker`, không dừng lệnh trong container.
- Test: lệnh in nhiều hơn trần, khẳng định bộ nhớ panel không tăng theo.

---

## 3. Phát hiện P2

### A2 — P2. Push-to-Live xoá cấu hình Redis viết tay và `WP_CACHE` của site thật

**Vị trí:** `backend/app/services/wordpress_live.py:53-56` (`_WP_REDIS_DEFINE_RE`), `:97-101`, `:1961-1984`.

**Lỗi:**
- Khi push, `wp-config.php` của site thật được dựng lại **từ bản của staging**, rồi mới đặt lại `DB_*`.
- Bản sửa Z1 lọc khỏi bản đó mọi `define` có tên `WP_REDIS_*`, `WP_CACHE_KEY_SALT` và `WP_CACHE`.
- Sau đó chỉ trả lại **khối do nút 1-Click sinh ra** (`BEGIN SPANEL REDIS OBJECT CACHE`), hoặc riêng dòng `WP_CACHE_KEY_SALT`.
- Các `define` Redis do khách tự viết không được trả lại. Drop-in `object-cache.php` thì được giữ vì site thật đang có.

**Đã chạy, cả hai đều push chỉ file, API trả 200:**

| Site thật trước khi push | Sau khi push |
|---|---|
| `WP_REDIS_HOST`, `WP_REDIS_PASSWORD`, `WP_REDIS_PREFIX`, `WP_CACHE` viết tay, có drop-in | Không còn dòng nào trong bốn dòng trên. Drop-in còn. |
| `define('WP_CACHE', true)` do plugin page cache thêm, có `advanced-cache.php` | Mất dòng `WP_CACHE`. `advanced-cache.php` còn. |

**Hậu quả:**
- Trường hợp 1: drop-in quay về `127.0.0.1:6379` không mật khẩu. Theo phân tích Z4 của lần 27 (`user default off`, `redis-cache` 3.x dừng hẳn khi không kết nối được), site thật hiện trang lỗi Redis. Phần này suy từ mã plugin, chưa chạy WordPress thật.
- Trường hợp 2: page cache của site thật tắt mà không báo. Một số plugin tự thêm lại dòng này khi admin mở trang quản trị.

**Ai dính:** site cấu hình Redis bằng tay, ví dụ dán tài khoản Redis ACL của panel vào `wp-config.php` từ trước khi có nút 1-Click (v1.5.2). Site dùng 1-Click không dính: PoC cho thấy khối của nó được giữ.

**Sửa:**
- Khi `act == "sync"`, lấy `wp-config.php` **của site đích** làm gốc. Chỉ đổi `$table_prefix` khi có đẩy database. Cách này cũng bỏ được việc mang `WP_DEBUG` hay hằng số riêng của staging lên site thật.
- Nếu vẫn dựng từ bản nguồn: giữ lại mọi `define` `WP_REDIS_*` / `WP_CACHE_KEY_SALT` / `WP_CACHE` của đích, không chỉ khối 1-Click.
- Không coi `WP_CACHE` là hằng số của Redis.
- Test: push vào site có `define` Redis ngoài khối 1-Click, khẳng định các dòng đó còn nguyên.

### A3 — P2. "Bind domain" đổi site WordPress sang proxy không hỏi lại; gỡ ra thì site thành Static

**Vị trí:** `backend/app/api/site_apps.py:710-748` (bind), `:751-784` (unbind, `:770` đặt `static`), `:337` (bind lúc tạo app); `frontend/src/pages/Applications.jsx:234`, `:850`; `DockerBindDomainBar` trong `DockerToolsPanels.jsx`.

**Lỗi:**
- Danh sách chọn gồm **mọi** website của tài khoản, kể cả site WordPress/PHP đang chạy, hiện dạng `shop.com (wordpress)`.
- Bấm "Bind domain" là vhost đổi ngay sang reverse proxy. Không có hộp xác nhận. Ô "Bind to domain (optional)" trong form tạo app cũng vậy.
- Backend không lưu kiểu cũ. Khi gỡ, website luôn thành `static`. `nginx_rewrite_mode` vẫn là `front_controller`.
- Đường đổi kiểu sẵn có (`PATCH /websites/{id}`) đồng bộ luật WAF và cập nhật `nginx_rewrite_mode`. Đường mới bỏ qua cả hai.

**Đã chạy:**

| Bước | `app_type` | `nginx_rewrite_mode` |
|---|---|---|
| Ban đầu | `wordpress` | `front_controller` |
| Sau bind | `application` | `front_controller` |
| Sau unbind | `static` | `front_controller` |

Vhost `static` chỉ có `index index.html index.htm`, `try_files $uri $uri/ =404`, và trả 403 cho mọi file `.php`.

**Hậu quả:** chọn nhầm một dòng là site WordPress ngừng phục vụ. Gỡ ra không cứu được: site trả 403 cho tới khi vào Domains đổi lại kiểu. Dữ liệu và mã nguồn không mất, mã PHP không bị lộ.

**Vì sao test không bắt:** `test_bind_unbind_domain_and_services_endpoints` chỉ dùng website kiểu `static`.

**Sửa:**
- Chỉ liệt kê site `static` hoặc `application`. Với site `wordpress`/`php` thì phải xác nhận riêng, nêu rõ site sẽ ngừng chạy.
- Lưu `app_type` và `nginx_rewrite_mode` cũ khi bind, trả lại khi unbind.
- Dùng chung một hàm đổi kiểu với `websites.py`.
- Test: bind rồi unbind một site WordPress, khẳng định về lại `wordpress`.

---

## 4. Phát hiện P3

- **P3-1. FIFO trong thư mục app làm treo helper root** (suy luận, chưa chạy). `spanel-helper.sh:7516-7537`: giải nén `.zip` chỉ kiểm file đích có phải symlink hay thư mục, rồi mở `O_WRONLY|O_TRUNC`. `:7327`: file stdin của exec được mở `O_RDONLY` trước khi `fstat`. Nếu khách đặt sẵn một FIFO ở đó, lệnh `open` chờ vô hạn. Panel hết giờ thì dừng `sudo`, tiến trình root phía sau có thể vẫn treo và giữ file tạm tới 200 MB. Sửa: từ chối mọi thứ không phải file thường, mở kèm `O_NONBLOCK`; khi giải nén thì ghi ra tên tạm rồi `rename`. Cách này cũng tránh ghi đè qua hard link trên máy tắt `fs.protected_hardlinks`, và tránh để lại file dở khi lỗi giữa chừng.
- **P3-2. Push chỉ file làm rỗng `DB_PASSWORD` khi mật khẩu có dấu nháy.** `wordpress_live.py:523-541`: biểu thức đọc `DB_PASSWORD` không nhận giá trị chứa `'` hoặc `"`. `:1684` chỉ đòi có `db_name` và `db_user`. Đã chạy: `'Live"Prod!2026'` thành `''` trên site thật sau khi push. Mật khẩu do panel sinh không có dấu nháy, nên chỉ dính mật khẩu tự đặt. Sửa: đọc không được mật khẩu thì giữ nguyên dòng cũ.
- **P3-3. Lọc `define` cắt tại `);` đầu tiên.** `wordpress_live.py:53-56`. Đã chạy: `define('WP_REDIS_PASSWORD', 'ab);cd');` để lại `cd');`, `wp-config.php` của bản clone lỗi cú pháp. Hiếm gặp.
- **P3-4. Khối `location` cho thư mục con bị thay chứ không cộng dồn, và chưa phủ hết.** `wordpress_live.py:2027` truyền danh sách một phần tử, `wordpress_manager.py:3887` truyền `[]`. Đã chạy ở mức hàm: clone cùng site vào `/dev` rồi tạo staging `/staging` thì khối chỉ còn `staging`; xoá staging thì mất hết. Clone sang thư mục con của **site khác** và WordPress cài vào thư mục con vẫn chưa có `location` (phần còn lại của Z7).
- **P3-5. File `nginx.conf` tự tạo sai chỗ và gắn cứng một ứng dụng.** `spanel-helper.sh:2055`: nguồn tên `nginx.conf` luôn nhận một khối `server { listen 8080 … }`. Nếu file được mount vào `/etc/nginx/nginx.conf` thì nginx không khởi động được, vì `server` không được đứng ở cấp ngoài cùng. Khi compose có service tên `backend`, file còn chứa `proxy_pass http://backend:4000` cho `/api/`, `/sso/`, `/socket.io/` (`:1956-1980`): đây là cấu trúc của một ứng dụng cụ thể. Sửa: chỉ tạo mẫu khi đích là `conf.d/*.conf`, bỏ phần proxy gắn cứng.
- **P3-6. `npm ci` chạy trên máy chủ cho mã sẽ chạy trong container** (suy luận). `spanel-helper.sh:7650-7742` dùng Node của máy chủ (glibc), trong khi mẫu dùng `node:22-alpine` (musl). Module có phần native (`bcrypt`, `sharp`…) cài trên máy chủ sẽ không nạp được trong container. Máy không cài Node thì nút báo lỗi. Sửa: chạy `npm ci` trong chính image của service.
- **P3-7. Mẫu dựng sẵn dùng chung một mật khẩu.** `frontend/src/utils/dockerTemplates.js:22-25, 114-115`: `ChangeMeStrongDbPass2026!` cho PostgreSQL và Redis. Cảnh báo placeholder chỉ quét file `.env` trong gói `.zip`, không quét ô Environment. Cổng database không mở ra ngoài nên mức độ thấp. Sửa: sinh mật khẩu ngẫu nhiên khi nạp mẫu.
- **P3-8. Hết giờ exec không dừng lệnh trong container** (suy luận). `timeout 120` dừng client `docker`; tiến trình đã `exec` trong container chạy tiếp. Lệnh treo tích lại trong container của khách.
- **P3-9. Danh sách ứng dụng gọi helper cho từng app.** `api/site_apps.py:188-195`: mỗi lần tải danh sách, mỗi app `running`/`error` tốn một lệnh `systemctl is-active` qua sudo, app Compose thêm một lệnh `docker compose ps`, chạy tuần tự. Admin xem toàn bộ app của mọi khách sẽ chậm dần theo số app.
- **P3-10. Dọn khi tạo staging lỗi chỉ phủ bước giải nén.** `wordpress_live.py:1760` chỉ được gọi trong khối `try` của bước chép file và database. Lỗi ở bước sau (ghi `wp-config.php` tại `:1977`, search-replace) để lại thư mục và database; lần thử lại gặp 409.
- **P3-11. Chuyển file bảo mật pool: nhiều phiên bản thì lấy bản thấp nhất.** `installer/update.sh:1407`: site có cả file `…-8_1.env` và `…-8_3.env` thì file gặp trước theo thứ tự tên được giữ, file còn lại bị xoá. Nên ưu tiên phiên bản PHP site đang dùng.
- **P3-12. Form "Run Command" dùng chung cho mọi thẻ.** `Applications.jsx:132-141` (PR #112): mở tab Services của app B sau khi dùng ở app A thì ô lệnh và tên service của A vẫn còn. Nên xoá form khi đổi app.

---

## 5. Phần đã soát, không thấy lỗi

- **File compose:** nằm ở `/var/lib/spanel/apps/<user>-<app>.compose.yml`, root 0600, ngoài thư mục app. Gói `.zip` không ghi đè được. Helper vẫn tự kiểm lại các khoá cấm.
- **Giải nén `.zip`:** chặn `..`, đường dẫn tuyệt đối, `\`, NUL, symlink và file đặc biệt trong gói. Trần 200 MB nén, 1 GB giải nén, 25 000 mục, tỷ lệ nén 100. Đếm byte thật khi ghi, không tin kích thước khai báo. Đi theo `dir_fd` + `O_NOFOLLOW`. Kiểm quota trước khi giải nén với tài khoản không phải admin.
- **Exec:** tên service phải khớp biểu thức và có trong compose đã duyệt. Tên container suy từ user và tên app. File stdin đi từng cấp bằng `O_NOFOLLOW`, kiểm chủ sở hữu và trần 25 MB.
- **`npm ci`:** chạy bằng user của khách trong `run_in_tenant_home_jail`, có timeout 900 giây. Script lifecycle của npm chạy trong jail đó, không phải bằng root.
- **Gắn domain:** kiểm chủ sở hữu ở cả hai đường (khác chủ trả 403), hoàn tác khi ghi vhost lỗi.
- **Phân quyền:** mọi route mới đều qua `_owned_app`. Không thấy đường chéo khách.
- **Redis:** tiền tố theo `<domain>:s<id>:`. Socket chỉ khởi động lại khi cấu hình đổi, nên bật 1-Click không làm rớt cache của site khác.
- **Google Drive, job polling, terminal:** sửa đúng nguyên nhân đã nêu ở lần 27.
- **PR #112:** chỉ sắp xếp lại giao diện, không đổi lời gọi API. Một ghi chú nhỏ: P3-12.

---

## 6. Đề xuất cho bản kế tiếp

1. **A1 trước tiên.** Trần output và khoá một lệnh mỗi app là sửa nhỏ, nên ra bản vá riêng.
2. **A2:** đổi luồng push sang lấy `wp-config.php` của site đích làm gốc. Sửa luôn P3-2 và P3-3 trong cùng PR vì chung một đoạn mã.
3. **A3:** lọc danh sách, lưu và trả lại kiểu cũ.
4. **P3-1, P3-5, P3-6, P3-8:** hoàn thiện ba lệnh helper mới.
5. **Test:** thêm job CI chạy `site-app-upload-zip`, `site-app-exec`, `site-app-compose-deps` và phần tự tạo file bằng helper thật trên runner (có Docker sẵn), tương tự job staging vừa thêm. Bỏ bản giải nén trùng lặp chỉ dùng cho test, hoặc cho helper và test dùng chung một file Python.
6. **Phát hành:** không dời tag đã công bố; cần thêm thay đổi thì ra bản vá.
