# Thẩm định SPanel — Lần 23: tag `v1.0.15` (gồm `v1.0.13`, `v1.0.14`)

- **Repo:** `github.com/shostwp-byte/spanel`
- **Bản thẩm định:** tag `v1.0.15` (annotated) → `e6faa66`, trên nhánh `release/1.0.14`.
- **Phạm vi:** `4a7455c..e6faa66` (từ chỗ lần 22 dừng ở `v1.0.12`). Gồm 19 commit, 50 file, +9132 / −988:
  - **`v1.0.13`** (PR #38, #39, đã merge vào `main` @ `0220fd1`): sửa T1–T3 của lần 22.
  - **`v1.0.14`** (Phase 1–5 redesign giao diện, API tuỳ chọn giao diện) và **`v1.0.15`** (biểu đồ telemetry, sidebar, gom menu, trang đăng nhập mới): toàn bộ nằm trên `release/1.0.14`, **PR #44 vẫn OPEN**; PR #40–#43 cũng OPEN.
- **Đối chiếu quy tắc sửa (lần 14, mục 0):**
  - Mỗi mục một commit, đi qua PR, CI xanh: **đạt** cho `v1.0.13`. CI của `release/1.0.14` xanh (run `47666542544`, `47666537812`).
  - Không commit thẳng vào `main`: **đạt**. `main` tiến thẳng từ `4a7455c` lên `0220fd1`, không force-push.
  - Tag cũ không bị dời: `v1.0.12` vẫn ở `4a7455c`.
  - **Tag chỉ cắt sau khi merge: không đạt** với `v1.0.14` và `v1.0.15` (xem Q1).
  - Test gọi mã thật: **đạt một phần**. Test round 22 gọi `update_website` và `reconcile_site_owned_records` thật, nhưng giả `sftp_accounts.ensure_account` trả về sai dạng, nên che mất lỗi U1.
- **Kiểm chứng:**
  - Đọc toàn bộ diff `websites.py`, `teardown.py`, `update.sh`, `users.py`, `schemas.py`, migration `user_ui_preferences`, cùng hàm `ensure_sftp_account` trong `spanel-helper.sh` và `_acquire_deploy_lock` (để chắc lồng khoá không tự chặn).
  - Frontend: một agent phụ đọc diff `frontend/` từ `0220fd1` đến `e6faa66` (App.jsx, shell, dashboard, LoginView, hooks, Users/Packages/Mail). Mình đã đọc lại mã cho F1, F2, F4, F5, F8.
  - **Chưa chạy pytest** tại máy (thiếu fastapi). **Chưa thử trên VPS**, chưa mở giao diện thật.
- **Ngày lập:** 07/12/2026 · **Thực hiện:** Claude (Anthropic)

---

## Kết luận

**`v1.0.13` đóng đủ T1, T2, T3 của lần 22.** Hai đường đổi chủ giờ dùng chung một hàm. `update.sh` có bước dọn dữ liệu đã lệch chủ.

**Vấn đề lớn nhất là quy trình (Q1).** `v1.0.14` và `v1.0.15` được tag trên nhánh `release/1.0.14` khi PR #44 chưa merge. `update.sh` mặc định `UPDATE_CHANNEL=release` và lấy tag lớn nhất theo `sort -V`. Vì vậy **mọi máy bấm cập nhật đều nhận `v1.0.15`**, tức mã chưa vào `main` và chưa qua bước duyệt PR.

**Không có lỗi P1 về bảo mật hay mất dữ liệu.** Có 2 lỗi P2 ở giao diện:
- **F1:** bộ lọc "Đang tạm ngưng" và trang `/suspend` không bao giờ ra kết quả.
- **F2:** End User F5 trên trang Node.js Manager bị đẩy về Dashboard.

Còn lại là P3.

**Cần làm trước khi coi `v1.0.15` là bản phát hành:** Q1, F1, F2.

---

## 1. Đối chiếu lần 22

| Mục | Kết luận | Ghi chú |
|---|---|---|
| T1 PATCH `owner_id` bỏ lại DB/SFTP/mail/DNS | **Đạt** | Nhánh `owner_id` của `update_website` giờ lấy `site_operation_lock` rồi gọi thẳng `_transfer_website_owner_locked` (thêm tham số `sync_waf_rules`, `error_status`, `emit_audit`, `warnings_out`). Một đường duy nhất chuyển DB, SFTP (+chroot), SiteApp, DNS, mail, maildir và kiểm quota DB/SFTP/mailbox/storage. `update_website` không giữ khoá nào khác, nên khoá không lồng (`_acquire_deploy_lock` không reentrant). `update.sh` thêm `migrate_reconcile_site_owned_records`. Test: PATCH rồi xoá chủ cũ, DB của chủ mới còn. Còn lỗi phụ U1 |
| T2 Nhánh "chuyển về thất bại" chưa đồng bộ | **Đạt** | Nhánh này gọi `reconcile_site_owned_records(website_ids=[id])`, ghi lại vhost nếu vhost mới chưa kịp ghi, resync worker và quên cache storage của cả hai chủ trước khi commit. Nhánh chuyển về thành công gọi thêm `db.rollback()` |
| T3 Docstring `_per_host_connection_limits` | **Đạt** | Đã ghi rõ trường hợp `<= 3` |

---

## 2. Phát hiện

### Q1 — P1 (quy trình). `v1.0.14`, `v1.0.15` được tag trước khi merge, và máy khách đã tự nhận bản này
- `git branch -r --contains e6faa66` chỉ ra `origin/release/1.0.14`. `origin/main` vẫn ở `0220fd1` (`v1.0.13`).
- PR #44 (tiêu đề "release: v1.0.14") còn OPEN nhưng đã chứa luôn các commit của `v1.0.15`. PR #40–#43 cũng còn OPEN, và nội dung của chúng đã nằm trong #44.
- `installer/update.sh`: `UPDATE_CHANNEL="${UPDATE_CHANNEL-release}"`, `latest_release_tag` lấy tag lớn nhất khớp `v*.*.*`. Nghĩa là `v1.0.15` đã là bản cập nhật mặc định.
- CHANGELOG của `v1.0.15` tự ghi "cắt từ nhánh `release/1.0.14`".

**Hậu quả:** khách nhận mã chưa merge và chưa duyệt. Nếu đối tác sửa tiếp trên `main` rồi tag `v1.0.16` từ `main`, mọi thay đổi giao diện của `v1.0.14`–`v1.0.15` sẽ biến mất khỏi máy khách ở lần cập nhật sau, trừ khi nhánh release được merge.

**Đề xuất:**
- Merge PR #44 vào `main` (merge commit, không squash) để `e6faa66` thành tổ tiên của `main`. **Không dời hay xoá tag.** Đổi tiêu đề PR thành `v1.0.14 + v1.0.15`.
- Đóng PR #40–#43 vì đã có trong #44.
- Từ bản sau: chỉ tag trên `main` sau khi PR merge. Có thể thêm bước CI kiểm commit được tag phải nằm trên `main`.

### F1 — P2. Bộ lọc "Đang tạm ngưng" và trang `/suspend` luôn rỗng
`frontend/src/pages/Users.jsx:136-137`

Bộ lọc mới đọc `u.is_suspended` và `u.status === 'suspended'`. `UserOut` (`schemas.py` ≈ 598) không có hai trường này, chỉ có `is_active`. Chính trang này ở dòng 457 và 715 dùng `is_active` để hiện nhãn "Suspended".

**Tái hiện:** tạm ngưng một user, mở `/suspend` hoặc chọn "Suspended Only". Danh sách rỗng. "Active Only" vẫn hiện user đã tạm ngưng.

**Sửa:** `suspended` ⇔ `!u.is_active`, `active` ⇔ `u.is_active`. Thêm test kiểm bằng dữ liệu `is_active: false`.

### F2 — P2. End User tải lại `/nodejs-manager` bị đẩy về Dashboard
`frontend/src/App.jsx:3500-3515` (dòng `page === 'nodejs_manager' && !nodejsManagerEnabled` mới thêm), `nodejsManagerEnabled` ở :1750.

Effect chuyển hướng chạy ngay khi `addons.loaded`. Lúc đó `siteApps` còn là giá trị khởi tạo, chưa có `nodejs_manager_enabled`, vì `loadSiteApps` (:3473) chỉ bắt đầu sau khi có danh sách addon. Điều kiện vì vậy sai và gọi `navigateToPage('dashboard', { replace: true })` trước khi `/site-apps` trả về.

**Tái hiện:** End User có Node.js Manager, mở `/nodejs-manager`, bấm F5 ⇒ về Dashboard. Bookmark và link chia sẻ cũng hỏng theo.

Hai trang `applications` và `docker_manager` trong cùng effect đã có lỗi tương tự từ trước (qua `siteApps.limit > 0`).

**Sửa:** thêm cờ `siteApps.loaded` (đặt trong `loadSiteApps`) và bỏ qua các điều kiện dựa trên `siteApps` cho đến khi cờ bật.

### U1 — P3. `reconcile_site_owned_records` coi mọi tài khoản SFTP là "lệch", và test che mất điều này
`backend/app/services/teardown.py`, vòng SFTP:

```python
needs_chroot = bool(site.root_path and sftp_acc.chroot_path != site.root_path)
```

`sftp_accounts.ensure_account` trả về `chroot_path_for(sub)` = `/var/lib/spanel-sftp/<sub>`, không bao giờ bằng `site.root_path`. Vì vậy:

- Mỗi lần chạy `update.sh`, **mọi** tài khoản SFTP đều bị gọi lại `sftp-account-ensure`. Mỗi lần gọi ghi lại unit mount và chạy `systemctl daemon-reload`. Có N tài khoản thì N lần daemon-reload.
- `counts["sftp_accounts"]` luôn khác 0, nên lần nào cũng in "Reconciled drifted site-owned records" và commit. Log báo "đã sửa dữ liệu lệch" dù không có gì lệch, làm mất tác dụng cảnh báo.
- Nếu thư mục site đã mất (site hỏng), `ensure_sftp_account` `deny` và log warning mỗi lần cập nhật.

Test `test_t1_reconcile_site_owned_records_repairs_drifted_data_and_is_idempotent` (và test T1, T2) giả `ensure_account` bằng `lambda pu, su, rp: rp`, tức trả về đường dẫn site. Đó là lý do test idempotent vẫn qua.

**Sửa:** so với `sftp_accounts.chroot_path_for(sftp_acc.linux_user)`, hoặc chỉ gọi `ensure_account` khi `needs_owner`. Đổi các fake thành `lambda pu, su, rp: sftp_accounts.chroot_path_for(su)`. Sửa luôn assert ở test T1 (dòng ≈ 189 đang mong `chroot_path` kết thúc bằng `/t1bob/t1.example.com`).

### U2 — P3. PATCH `owner_id` commit giữa chừng, audit mất chi tiết chủ mới
`websites.py` `update_website` (≈ 1500–1520):

- `_transfer_website_owner_locked` tự `db.commit()`. Commit này ghi luôn các trường PATCH xử lý trước nó trong cùng request (status, document_root, đổi mode). Nếu bước sau (`nginx_custom`, `http_flood`) lỗi, API trả 400 nhưng việc đổi chủ đã xong. Giao diện hiện chỉ gửi `owner_id` riêng, nên chưa gặp trong thực tế.
- `emit_audit=False`, nên log chỉ còn `update_website <domain>`, không có `new_owner=...` như đường `/transfer-owner`. Một hành động chuyển tài sản giữa hai tenant nên có audit riêng.

**Sửa:** cho nhánh `owner_id` để `emit_audit=True` (hoặc ghi `transfer_website_owner` với `new_owner`). Hoặc từ chối PATCH gửi `owner_id` kèm trường khác.

### F3 — P3. Tuỳ chọn từ server ghi đè lựa chọn ở trang đăng nhập; "Login as" trộn tuỳ chọn hai tài khoản
`App.jsx:541` (`persistUiPreferences`), `:567-585` (effect đồng bộ).

- Đổi ngôn ngữ hoặc giao diện ở trang đăng nhập không lưu lên server. Sau khi đăng nhập, GET `/users/me/preferences` áp lại giá trị cũ. Ví dụ server lưu `vi`, chọn EN ở trang đăng nhập rồi đăng nhập ⇒ giao diện quay về tiếng Việt.
- Khi admin dùng "Login as", tuỳ chọn của khách (theme, lang, ghim, sidebar) được áp vào trình duyệt admin và ghi vào localStorage. Admin bấm đổi gì cũng bị PATCH vào **tài khoản khách**. Thoát impersonate xong, các trường admin chưa từng lưu trên server vẫn giữ giá trị của khách.

**Sửa:** bỏ GET/PATCH khi `currentUser.impersonated`. Lưu lựa chọn ở trang đăng nhập, hoặc không áp `lang`/`theme` từ server nếu người dùng vừa đổi trong phiên.

### F4 — P3. Drawer di động không hiện mục menu khi sidebar đang thu gọn
`frontend/src/components/shell/SidebarShell.jsx:212-214`: `isExpanded = !sidebarCollapsed && …`.

`sidebar_collapsed` giờ đồng bộ qua server. Thu gọn sidebar trên desktop thì mở menu trên điện thoại chỉ thấy tiêu đề nhóm. Bấm vào nhóm lại gọi `onToggleCollapse`, PATCH `sidebar_collapsed: false` và mở luôn sidebar desktop.

**Sửa:** bỏ qua `sidebarCollapsed` khi `drawerOpen`.

### F5 — P3. Ô nhập mã 2FA sai khi sửa giữa chừng
`frontend/src/components/auth/LoginView.jsx:90-105`

- Mỗi ô có `maxLength={6}`. Gõ vào ô đã có số thì giá trị dài 2 ký tự và rơi vào nhánh "dán": nhập 6 số, bấm ô 3, gõ 1 số ⇒ mã còn 2 số.
- `nextDigits.join('')` bỏ ô trống, nên gõ vào ô 3 khi ô 1–2 trống thì số chạy về ô 1.

**Sửa:** `maxLength={1}`, xử lý dán trong `onPaste`, lưu mảng 6 vị trí cố định.

### F6 — P3. Lỗi đăng nhập hiện hai lần
`App.jsx:4955-4978` → `LoginView.jsx:329, 408, 579`: `error` vừa truyền qua `errorMessage` (hộp lỗi nội tuyến), vừa nằm trong `notificationsNode` (toast). Bỏ `error` khỏi toast ở màn đăng nhập.

### F7 — P3. Không ghim được bằng bàn phím ở lưới chức năng
`frontend/src/components/dashboard/FeatureGroupsGrid.jsx:149-176`: nút ghim nằm trong `div role="button"` có `onKeyDown` bắt Enter/Space rồi `onSelectNav`. Enter trên nút ghim nổi lên cha và mở trang. Trong handler cha, thoát sớm khi `e.target !== e.currentTarget`.

### F8 — P3. 190 chuỗi tiếng Việt mới sẽ mất ở lần sinh lại `vi.js`
`frontend/src/locales/vi.js:2981-3170`. Đầu file ghi rõ file được sinh từ `tools/i18n/vi_part*.py` và sẽ bị ghi đè. Không có thay đổi nào trong `tools/` ở phạm vi này. Chuyển các chuỗi vào `vi_part*.py` rồi chạy `gen_vi.py`.

### F9 — P3. Reseller không còn lối vào "Tạm ngưng / Bỏ tạm ngưng"
Mục sidebar đã bị gỡ. Thanh chế độ con trong `Users.jsx` chỉ hiện cho admin. Route `/suspend` chỉ mở được bằng gõ URL, và đang hỏng do F1. Thêm lại mục menu, hoặc bỏ route và dùng bộ lọc trạng thái.

### Ghi chú
- Clone cục bộ có tag `v1.0.6`, `v1.0.7`, `v1.0.9` khác với remote (`git fetch --tags` báo "would clobber"). Đây là chuyện cũ, ngoài phạm vi lần này. Chỉ cần nhớ: máy nào clone trước khi các tag đó bị dời sẽ giữ tag cũ.

---

## 3. Phần đã soát, không thấy lỗi
- **API tuỳ chọn:** `GET/PATCH /api/users/me/preferences` bắt buộc đăng nhập, khai báo trước `/{user_id}`. Chỉ nhận 4 khoá (`pinned` tối đa 50 phần tử, mỗi phần tử khớp `^[a-z0-9_-]{1,64}$`; `theme`, `lang` dạng `Literal`). Đọc lại cũng lọc khoá, nên dữ liệu rác trong cột không lọt ra. Migration idempotent, nối đúng head `tasks_max_2048_once`. `database.py` thêm cột dự phòng.
- **Menu theo vai trò:** mọi trang admin cũ vẫn tới được (một số dời vào thanh chế độ con của Users/Packages và Ctrl+K, đều chỉ cho admin). Menu và Ctrl+K của reseller/user không lộ mục admin. Preview mode tính lại theo `effectiveRole`. Ghim lọc qua `navSections` nên ghim của vai trò khác không lọt sang.
- **Trang đăng nhập mới:** giữ đủ passkey, "dùng mã", bước 2FA, ghi nhớ, demo, đặt mật khẩu mới, đổi ngôn ngữ/giao diện. Không log hay lưu mật khẩu.
- **Hook, biểu đồ:** đọc localStorage đều có try/catch. Listener, `ResizeObserver`, `requestAnimationFrame`, timer đều được dọn. Lịch sử telemetry giới hạn 20 điểm và xoá khi đăng xuất. Reseller/User không gọi `/api/services/resource-usage`.
- **XSS:** không có `dangerouslySetInnerHTML` mới. Dữ liệu người dùng hiện dạng text.
- **Font tự host** khớp CSP `font-src 'self'`.

---

## 4. Đề xuất cho bản vá kế tiếp (`v1.0.16`)

1. **Q1:** merge PR #44 vào `main` (không squash, không dời tag), đóng #40–#43. Từ nay chỉ tag trên `main`.
2. **F1, F2:** sửa bộ lọc tạm ngưng theo `is_active`, thêm cờ `siteApps.loaded` cho effect chuyển hướng.
3. **U1:** so chroot đúng chỗ, sửa fake trong test round 22.
4. **F3, F4:** không đồng bộ tuỳ chọn khi impersonate; drawer bỏ qua trạng thái thu gọn.
5. Tuỳ chọn, gom một commit: U2, F5–F9.
