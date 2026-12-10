# Thẩm định SPanel — Lần 24: tag `v1.0.16`

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** tag `v1.0.16` (annotated) → `506f3dc`, đúng bằng đầu `main`.
- **Phạm vi:** `e6faa66..506f3dc` (từ chỗ lần 23 dừng ở `v1.0.15`). Gồm 7 commit, 24 file, +2706 / −1220:
  - **PR #44** (merge commit `31ca13e`): đưa `release/1.0.14` (`v1.0.14` + `v1.0.15`) vào `main`. Không có mã mới.
  - **PR #45** `fix/audit-round23` (5 commit): sửa F1–F9, U1, U2 của lần 23, nâng phiên bản lên `1.0.16`.
  - **PR #46** `fix/login-cleanup-v1.0.16` (1 commit): bỏ nhãn host/SSL/footer ở trang đăng nhập.
  - **PR #47** `fix/sftp-password-modal-layout` (1 commit): chỉnh hộp thoại đặt mật khẩu SFTP, thêm alias CSS `.modal-actions`.
- **Đối chiếu quy tắc sửa (lần 14, mục 0):**
  - Nhánh phát hành chỉ nhận mã đã merge: **đạt**. Không có tính năng dở dang nào vào `main`.
  - Mỗi mục một commit, không commit thẳng vào `main`: **đạt**. `main` chỉ gồm 4 merge commit của PR #44–#47, tiến thẳng từ `0220fd1`, không force-push. Các mục được gom đúng như lần 23 đề xuất (F1+F2, U1, F3+F4, U2+F5–F9).
  - **Test gọi mã thật: không đạt** với 8/11 test mới (xem N2). Đạt với U1, U2, F8.
  - PR + CI xanh trước khi merge, tag mới cắt sau merge, không dời tag cũ: **đạt**. `v1.0.12`–`v1.0.15` giữ nguyên vị trí. `v1.0.16` cắt trên `main` 3 giây sau khi PR #47 merge.
  - CI chạy trên mọi nhánh: **đạt** (`on: push: branches: ['**']`).
- **Kiểm chứng:**
  - Đọc toàn bộ diff trừ `vi.js` và `vi_part17/18.py`. Ba file này mình so bằng script: nạp `vi.js` cũ và mới như module, đối chiếu từng khoá và giá trị, rồi tìm khoá bị mất trong mã nguồn `frontend/src`.
  - Đọc lại mã quanh từng chỗ sửa: `loadSiteApps`, effect chuyển hướng, effect đồng bộ tuỳ chọn, hàm dọn phiên khi đăng xuất, vòng SFTP của `reconcile_site_owned_records`, `PasswordField`, `t()` trong `i18n.js`.
  - CI: mọi lần chạy trên `main` đều xanh, kể cả `506f3dc` (run `48242956857`). Có một lần đỏ trên PR #45 (run `47738289613`): chỉ job "Large deletion guard" báo `vi.js` mất hơn 150 dòng, chạy lại xanh sau khi gắn nhãn. Xem N1.
  - **Chưa chạy pytest** tại máy (thiếu fastapi). **Chưa build frontend**, chưa mở giao diện thật, chưa thử trên VPS. N4 và N5 vì vậy là suy ra từ mã, chưa thấy tận mắt.
- **Ngày lập:** 10/12/2026 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

**`v1.0.16` đóng đủ 12 mục của lần 23** (Q1, F1–F9, U1, U2). Quy trình phát hành lần này đúng: PR #44 merge không squash nên `v1.0.15` đã là tổ tiên của `main`, tag mới cắt trên `main` sau merge.

**Không có lỗi P1 hay P2.** Có 5 mục P3:

- **N1:** lần sinh lại `vi.js` làm mất bản dịch tiếng Việt của 11 chuỗi đang dùng (nút "Add Domain", trang Websites, Files).
- **N2:** 8/11 test mới chỉ dò chuỗi trong file nguồn, trái quy tắc 3.
- **N3:** CHANGELOG `v1.0.16` thiếu nội dung PR #46, #47 và ghi sai ngày.
- **N4:** alias `.modal-actions` có thể làm lệch chân hộp thoại ở Mail, Backups, Databases.
- **N5:** ô 2FA `maxLength={1}` có thể chặn tự điền mã.

**Nên sửa trước:** N1 (người dùng tiếng Việt thấy ngay) và N2 (vì chính nó để lọt N1).

---

## 1. Đối chiếu lần 23

| Mục | Kết luận | Ghi chú |
|---|---|---|
| Q1 tag trước khi merge | **Đạt** | PR #44 merge bằng merge commit `31ca13e`, `e6faa66` là tổ tiên của `main`. Tag `v1.0.14`, `v1.0.15` không dời. PR #41–#43 đã đóng, #40 hiện MERGED. `v1.0.16` cắt trên `main`. Chưa có bước CI kiểm tag nằm trên `main` (mục này là tuỳ chọn) |
| F1 bộ lọc tạm ngưng | **Đạt** | `Users.jsx:136-137` dùng `u.is_active` |
| F2 F5 trang Node.js bị đẩy về Dashboard | **Đạt** | `siteApps.loaded` đặt trong `loadSiteApps` (cả khi request lỗi), xoá khi đăng xuất. Effect chuyển hướng chờ `siteAppsReady`. Trang hiện "Loading..." thay cho "addon missing" trong lúc chờ. Sửa luôn `applications`, `docker_manager` |
| F3 tuỳ chọn ghi đè, trộn khi "Login as" | **Đạt** | Bỏ GET/PATCH khi `currentUser.impersonated` (trường này có thật, `auth.py:747`). Lựa chọn ở trang đăng nhập được giữ và PATCH lên server sau khi đăng nhập |
| F4 drawer di động | **Đạt** | `effectivelyCollapsed = sidebarCollapsed && !drawerOpen` dùng ở cả ba chỗ |
| F5 ô 2FA | **Đạt** | Mảng 6 vị trí cố định, dán xử lý trong `onPaste`. Có tác dụng phụ, xem N5 |
| F6 lỗi đăng nhập hiện hai lần | **Đạt** | Toast bỏ `error` ở màn đăng nhập. Cả bước 2FA và bước mật khẩu đều có hộp lỗi nội tuyến nên không mất thông báo |
| F7 ghim bằng bàn phím | **Đạt** | Thoát sớm khi `e.target !== e.currentTarget` |
| F8 chuỗi tiếng Việt thêm tay | **Đạt một phần** | 190 chuỗi redesign đã vào `vi_part17/18.py`, `vi.js` sinh lại khớp từng byte. Nhưng 13 chuỗi thêm tay cũ hơn bị mất, xem N1 |
| F9 lối vào tạm ngưng cho reseller | **Đạt** | Mục `suspend` có lại trong menu reseller, trang nằm trong `RESELLER_ALLOWED_PAGES` |
| U1 reconcile coi mọi SFTP là lệch | **Đạt** | So với `chroot_path_for(linux_user)`. Tên không hợp lệ thì bỏ qua. Fake trong test round 22 đã trả về đúng dạng. Test mới khẳng định tài khoản lành không gọi `ensure_account` |
| U2 PATCH `owner_id` | **Đạt** | Từ chối 400 khi `owner_id` đi kèm trường khác, kiểm trước mọi thay đổi. `emit_audit=True`. Giao diện chỉ gửi riêng `owner_id` (`App.jsx:2555`) nên không bị ảnh hưởng |

---

## 2. Phát hiện

### N1 — P3. Sinh lại `vi.js` làm mất bản dịch của 11 chuỗi đang dùng
`frontend/src/locales/vi.js` (commit `0d732e0`).

`vi.js` cũ có **hai** khối thêm tay, không phải một:
- Khối cuối file (dòng 2981–3170, 190 chuỗi redesign). Lần 23 chỉ nêu khối này, và nó đã được chuyển vào `vi_part17/18.py`.
- Khối đầu file (dòng 29–47, dùng nháy đơn), thêm từ trước đợt redesign. **Lần 23 của mình bỏ sót khối này.** Nó không nằm trong `vi_part*.py` nào, nên `gen_vi.py` ghi đè mất.

So `vi` cũ và mới: 2933 → 2912 khoá. 13 khoá mất hẳn bản dịch, trong đó 11 khoá vẫn được gọi qua `t()`. `t()` so khớp chính xác (`i18n.js:103`), nên giao diện tiếng Việt giờ hiện tiếng Anh ở các chỗ sau:

| Khoá | Bản dịch đã mất | Nơi dùng |
|---|---|---|
| `Add Domain` | Thêm tên miền | `DashboardView.jsx:65`, `Websites.jsx:2734` |
| `Domain settings` | Cài đặt tên miền | `Websites.jsx:468, 1602, 2636` |
| `Search domain, alias, or path` | Tìm kiếm tên miền, bí danh hoặc đường dẫn | `Websites.jsx:2142` |
| `No domains match this search.` | Không có tên miền nào khớp với tìm kiếm. | `Websites.jsx:2416` |
| `Configure PHP version, domain pointers (aliases/redirects), and custom Nginx directives.` | Cấu hình phiên bản PHP, … | `Websites.jsx:471` |
| `Adding domain...` | Đang thêm tên miền... | `App.jsx:2618` |
| `Added domain {domain}. Root folder: /domains/{domain}/public_html` | Đã thêm tên miền {domain}. … | `App.jsx:2622` |
| `File path` | Đường dẫn tệp | `Files.jsx:1175, 2267` |
| `Path:` | Đường dẫn: | `Files.jsx:1160, 1165, 1169` |
| `Root` | Thư mục gốc | `Files.jsx:1320`, `Cron.jsx:485` |
| `Shortcut` | Lối tắt | `Files.jsx:1301` |

Hai khoá còn lại (`Creates the domain virtual host…`, `Add the first domain for this hosting account.`) không còn chỗ nào gọi.

"Large deletion guard" đã báo đúng file này trên PR #45 và được cho qua bằng nhãn `allow-large-deletion`.

**Sửa:** thêm 11 chuỗi trên vào một `vi_part*.py` rồi chạy lại `gen_vi.py`. Lấy bản dịch từ `git show e6faa66:frontend/src/locales/vi.js`, dòng 29–47.

**Ghi chú kèm theo, không phải lỗi:**
- 13 khoá đổi cách dịch vì bản redesign trùng khoá với part cũ và part cũ được giữ. Ví dụ `Admin`: "Quản trị viên (Admin)" → "Quản trị"; `Starter`: "Cơ bản (Starter)" → "Khởi đầu"; `Stopped`: "Đang dừng" → "Đã dừng"; `Up to date`: "Đã cập nhật mới nhất" → "Đã mới nhất". Đối tác xem lại có đúng ý không.
- `gen_vi.py` gộp part theo `sorted()` kiểu chuỗi: `1, 10, 11, …, 18, 2, …, 9`. Khi trùng khoá thì `vi_part9` thắng `vi_part18`. Hiện chỉ 2 khoá trùng mà khác giá trị, nhưng nên sắp theo số để part mới thắng part cũ.

### N2 — P3 (quy tắc 3). 8/11 test của round 23 chỉ dò chuỗi trong file nguồn
`tests/test_release_round23_regressions.py`

Test F1, F2, F3, F4, F5, F6, F7, F9 đều có dạng `assert "<một dòng mã>" in app_src`. Hai test F1 và F5 có chạy `node`, nhưng script chép lại logic vào trong test chứ không nạp mã thật, và bị bỏ qua nếu máy không có `node`.

Hậu quả: đổi tên biến hay xuống dòng là test đỏ dù hành vi đúng. Ngược lại, hành vi sai mà chuỗi còn nguyên thì test vẫn xanh. Test F8 chỉ kiểm `vi.js` khớp bản sinh ra, không kiểm bản sinh ra có đủ chuỗi, nên N1 lọt qua.

Quy tắc 3 của lần 14 ghi rõ "không thêm test kiểu grep chuỗi trong file nguồn".

**Sửa:**
- Tách logic thuần ra hàm riêng (lọc trạng thái user, sửa ô OTP, điều kiện `siteAppsReady`) rồi test bằng vitest, thêm bước `npm test` vào job Frontend của CI.
- Thêm test độ phủ i18n: mọi chuỗi trong `t('…')` ở `frontend/src` phải có trong `vi` hoặc `keptInEnglish`. Test này bắt được N1 và mọi lần mất chuỗi sau này.

### N3 — P3. CHANGELOG `v1.0.16` thiếu PR #46, #47 và ghi sai ngày
`CHANGELOG.md`: mục `[v1.0.16] — 2026-12-07` chỉ kể PR #45. Tag cắt ngày 09/12, gồm thêm PR #46 (bỏ nhãn host/SSL/footer ở trang đăng nhập) và PR #47 (hộp thoại mật khẩu SFTP, đổi kiểu `.modal-actions` và `.modal-header h3` toàn cục).

**Sửa:** bổ sung hai mục và sửa ngày thành 2026-12-09 ở bản kế tiếp. Không dời tag.

### N4 — P3 (chưa xem giao diện). Alias `.modal-actions` có thể lệch ở các hộp thoại khác
`frontend/src/ui.css` (PR #47) cho `.modal-actions` nhận kiểu chân hộp thoại: nền, viền trên, `padding: 14px 22px`.

`brand.css:696` đã có `.modal-card > .modal-actions{padding:0 20px 18px}`. Luật này có độ ưu tiên cao hơn (2 class so với 1), nên ở các hộp thoại mà `.modal-actions` là con trực tiếp của `.modal-card`, phần padding vẫn là `0 20px 18px` trong khi nền và viền trên là của luật mới. Kết quả dự đoán: nút dính sát đường viền trên.

Nơi có thể bị: `Mail.jsx:1104, 1117, 1135`; `Backups.jsx:2591`; `Databases.jsx:328`. Chính `Sftp.jsx` thì đã chuyển sang `.modal-footer` nên không dính.

**Sửa:** mở các hộp thoại trên để xác nhận. Nếu lệch, xoá luật ở `brand.css:696` hoặc đổi các hộp thoại đó sang `.modal-footer`.

### N5 — P3 (chưa thử trên thiết bị). Ô 2FA `maxLength={1}` có thể chặn tự điền mã
`frontend/src/components/auth/LoginView.jsx:344`

Ô đầu có `autoComplete="one-time-code"`. Khi bàn phím iOS hoặc trình quản lý mật khẩu điền cả 6 số vào ô đang focus, `maxLength={1}` cắt còn 1 số, và `handleOtpDigitChange` cũng chỉ lấy ký tự cuối. Bản cũ (`maxLength={6}`) nhận được trường hợp này qua nhánh "dán". Dán bằng Ctrl+V vẫn chạy vì có `onPaste`.

`maxLength={1}` là đề xuất của mình ở lần 23, chưa tính trường hợp tự điền.

**Sửa:** bỏ `maxLength`, trong `handleOtpDigitChange` nếu nhận từ 2 chữ số trở lên thì rải từ ô hiện tại sang phải, còn 1 chữ số thì thay ô hiện tại. Thử trên iOS Safari và một trình quản lý mật khẩu.

---

## 3. Phần đã soát, không thấy lỗi
- **PR #46:** chỉ bỏ phần hiển thị (nhãn TLS, host:port, footer). Không đụng luồng đăng nhập. Còn sót prop `panelPort` không dùng, vô hại.
- **PR #47:** `KeyRound`, `Save` đều đã import. `PasswordField` có sẵn các prop `showGenerator`, `showCopy`, `showToggle`. Ô "Current password" tắt nút sinh mật khẩu và nút copy, mặc định ẩn. Listener Escape được gỡ khi đóng.
- **U1:** nhánh `ValueError` chỉ bỏ so chroot, vẫn sửa `owner_id` khi lệch.
- **U2:** kiểm trộn trường đứng trước mọi thay đổi và sau kiểm quyền.
- **F2:** admin không bị ảnh hưởng (effect thoát sớm với `isAdmin`). Đăng xuất rồi đăng nhập lại thì `loadSiteApps` chạy lại.
- **Số phiên bản** nhất quán ở `VERSION`, `version.py`, `README.md`, hai `install.sh`.

---

## 4. Đề xuất cho bản vá kế tiếp (`v1.0.17`)

1. **N1:** thêm lại 11 chuỗi vào `vi_part*.py`, sinh lại `vi.js`. Sắp part theo số trong `gen_vi.py`.
2. **N2:** test độ phủ i18n; chuyển test giao diện sang vitest gọi hàm thật.
3. **N5, N4:** xử lý tự điền OTP; kiểm chân hộp thoại Mail/Backups/Databases.
4. **N3:** bổ sung CHANGELOG.
