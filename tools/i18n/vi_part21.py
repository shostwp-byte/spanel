# Round 26 (Part 21): Translations for v1.5.1 fixes (WP Staging push warnings,
# PHP-FPM global hardening notice, Google Drive target UI, SSH migration fingerprint UI, Licensing).

PART21 = {
    'Push staging changes to live site "{domain}"?': 'Đẩy thay đổi từ staging lên website chính "{domain}"?',
    "Warning: Syncing the database will overwrite live orders, comments, and content created since staging was cloned.": "Cảnh báo: Đồng bộ cơ sở dữ liệu sẽ ghi đè các đơn hàng, bình luận và nội dung mới phát sinh trên bản chính kể từ lúc tạo staging.",
    "A recovery snapshot will be created before overwriting.": "Hệ thống sẽ tự động tạo snapshot khôi phục trước khi ghi đè.",
    "No automatic pre-push snapshot will be created.": "Sẽ không tạo snapshot tự động trước khi ghi đè.",
    "Functions marked as Global are locked server-wide by PHP-FPM Hardening ({mode}) and cannot be re-enabled per site.": "Các hàm gắn nhãn Toàn cục đang bị khóa ở mức máy chủ bởi PHP-FPM Hardening ({mode}) và không thể bật lại riêng cho từng site.",
    "Locked globally by PHP-FPM Hardening": "Đang bị khóa toàn cục bởi PHP-FPM Hardening",
    "Global": "Toàn cục",
}
