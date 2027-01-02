import contextvars
import json
import logging
import os
import re
import secrets
import shlex
import stat
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import Role, ensure_role, is_admin_role, normalize_role
from app.core.secrets import decrypt, encrypt
from app.models.entities import DatabaseAccount, User, Website
from app.services import cron, mariadb, nginx, site_users, teardown, wordpress, wordpress_live
from app.services.audit import log_action
from app.services.shell import shell

_WP_ACCESS_ROLE_CTX: contextvars.ContextVar[str] = contextvars.ContextVar("wp_access_role", default="")


async def _capture_wp_access_role(request: Request):
    token = _WP_ACCESS_ROLE_CTX.set((request.headers.get("x-access-role") or "").strip().lower())
    try:
        yield
    finally:
        _WP_ACCESS_ROLE_CTX.reset(token)


router = APIRouter(
    prefix="/wordpress-manager",
    tags=["wordpress-manager"],
    dependencies=[Depends(_capture_wp_access_role)],
)
logger = logging.getLogger("spanel.wordpress_manager")

WP_SLUG_RE = re.compile(r"^[a-zA-Z0-9._-]{1,120}$")
WP_SLUG_RE = wordpress_live.WP_SLUG_RE
WP_PREFIX_RE = re.compile(r"^[a-zA-Z0-9_]{2,24}$")
SUBPATH_RE = re.compile(r"^[a-zA-Z0-9._/-]{0,120}$")

DEFAULT_PACKAGE_SETS: List[Dict[str, Any]] = [
    {
        "id": "essential_speed_seo",
        "name": "SEO & Tốc độ Cốt lõi (Essential Speed & SEO)",
        "description": "Bộ công cụ tối ưu tốc độ bộ đệm, chuẩn hóa SEO và trình soạn thảo cổ điển nhẹ nhàng.",
        "is_builtin": True,
        "plugins": ["classic-editor", "wordpress-seo", "wp-fastest-cache", "Autoptimize"],
        "themes": ["twentytwentyfour"],
    },
    {
        "id": "woocommerce_pro",
        "name": "Thương mại điện tử (WooCommerce Store)",
        "description": "Bộ cài đặt sẵn cho cửa hàng trực tuyến với WooCommerce, biểu mẫu liên hệ và bảo mật.",
        "is_builtin": True,
        "plugins": ["woocommerce", "contact-form-7", "wordpress-seo", "classic-editor"],
        "themes": ["storefront"],
    },
    {
        "id": "security_shield",
        "name": "Bảo mật & Chống Spam (Security Shield)",
        "description": "Tăng cường tường lửa ứng dụng, giới hạn đăng nhập sai và bảo vệ biểu mẫu khỏi bot.",
        "is_builtin": True,
        "plugins": ["wordfence", "limit-login-attempts-reloaded", "akismet"],
        "themes": [],
    },
]

CURATED_WPORG_PLUGINS: List[Dict[str, Any]] = [
    {
        "slug": "classic-editor",
        "name": "Classic Editor",
        "version": "1.6.7",
        "author": "WordPress Contributors",
        "rating": 98,
        "active_installs": 5000000,
        "short_description": "Enables the previous 'classic' editor and the old-style Edit Post screen with TinyMCE.",
    },
    {
        "slug": "wordpress-seo",
        "name": "Yoast SEO",
        "version": "24.5",
        "author": "Team Yoast",
        "rating": 96,
        "active_installs": 10000000,
        "short_description": "Improve your WordPress SEO: Write better content and have a fully optimized WordPress site.",
    },
    {
        "slug": "woocommerce",
        "name": "WooCommerce",
        "version": "9.7.1",
        "author": "Automattic",
        "rating": 92,
        "active_installs": 7000000,
        "short_description": "Everything you need to launch an online store in days and keep it growing for years.",
    },
    {
        "slug": "elementor",
        "name": "Elementor Website Builder",
        "version": "3.27.6",
        "author": "Elementor.com",
        "rating": 94,
        "active_installs": 10000000,
        "short_description": "The Elementor Website Builder has it all: drag and drop page builder, pixel perfect design.",
    },
    {
        "slug": "contact-form-7",
        "name": "Contact Form 7",
        "version": "6.0.4",
        "author": "Takayuki Miyoshi",
        "rating": 84,
        "active_installs": 10000000,
        "short_description": "Just another contact form plugin. Simple but flexible.",
    },
    {
        "slug": "litespeed-cache",
        "name": "LiteSpeed Cache / Page Optimization",
        "version": "6.5.4",
        "author": "LiteSpeed Technologies",
        "rating": 96,
        "active_installs": 6000000,
        "short_description": "All-in-one page cache, image optimization, CSS/JS minification and object cache.",
    },
    {
        "slug": "wordfence",
        "name": "Wordfence Security – Firewall, Malware Scan, and Login Security",
        "version": "8.0.3",
        "author": "Wordfence",
        "rating": 95,
        "active_installs": 5000000,
        "short_description": "Firewall, malware scanner, two-factor authentication and comprehensive WordPress security.",
    },
    {
        "slug": "updraftplus",
        "name": "UpdraftPlus: WP Backup & Migration Plugin",
        "version": "1.25.2",
        "author": "TeamUpdraft",
        "rating": 96,
        "active_installs": 3000000,
        "short_description": "Backup and restoration made easy. Complete scheduled backups to cloud or local storage.",
    },
]

CURATED_WPORG_THEMES: List[Dict[str, Any]] = [
    {
        "slug": "astra",
        "name": "Astra",
        "version": "4.8.12",
        "author": "Brainstorm Force",
        "rating": 98,
        "active_installs": 1000000,
        "short_description": "Fast, fully customizable & beautiful WordPress theme suitable for blog, business and WooCommerce.",
    },
    {
        "slug": "hello-elementor",
        "name": "Hello Elementor",
        "version": "3.3.0",
        "author": "Elementor Team",
        "rating": 94,
        "active_installs": 1000000,
        "short_description": "A plain-vanilla & lightweight theme for Elementor page builder.",
    },
    {
        "slug": "generatepress",
        "name": "GeneratePress",
        "version": "3.5.1",
        "author": "Tom Usborne",
        "rating": 99,
        "active_installs": 600000,
        "short_description": "GeneratePress is a lightweight WordPress theme built with a focus on speed and usability.",
    },
    {
        "slug": "oceanwp",
        "name": "OceanWP",
        "version": "4.0.5",
        "author": "OceanWP",
        "rating": 98,
        "active_installs": 700000,
        "short_description": "Multi-purpose theme with deep WooCommerce integration and responsive design.",
    },
    {
        "slug": "storefront",
        "name": "Storefront",
        "version": "4.6.1",
        "author": "Automattic",
        "rating": 90,
        "active_installs": 100000,
        "short_description": "The official WooCommerce theme, built for speed and seamless e-commerce integration.",
    },
    {
        "slug": "twentytwentyfive",
        "name": "Twenty Twenty-Five",
        "version": "1.1",
        "author": "the WordPress team",
        "rating": 92,
        "active_installs": 800000,
        "short_description": "Simple, adaptable block theme designed for blogs, portfolios, and businesses.",
    },
]


SECURITY_CHECK_DEFINITIONS: List[Dict[str, Any]] = [
    {
        "id": "disallow_file_edit",
        "title": "Chặn sửa file PHP trong wp-admin (DISALLOW_FILE_EDIT)",
        "description": "Ngăn kẻ tấn công chèn mã độc qua trình sửa Theme/Plugin nếu lộ mật khẩu quản trị.",
        "critical": True,
    },
    {
        "id": "xmlrpc_blocked",
        "title": "Vô hiệu hóa cổng XML-RPC (xmlrpc.php)",
        "description": "Chặn tấn công dò mật khẩu hàng loạt (Brute-force multicall) và DDoS Pingback.",
        "critical": True,
    },
    {
        "id": "uploads_php_blocked",
        "title": "Chặn thực thi PHP trong thư mục /wp-content/uploads",
        "description": "Ngăn chặn chạy Webshell giả dạng file ảnh hoặc tài liệu tải lên.",
        "critical": True,
    },
    {
        "id": "permissions_strict",
        "title": "Chuẩn hóa quyền hạn wp-config.php (0640) & thư mục (0755)",
        "description": "Bảo vệ thông tin kết nối Database và khóa bảo mật không bị đọc trái phép.",
        "critical": True,
    },
    {
        "id": "keys_salts_fresh",
        "title": "Khóa xác thực & Security Salts đạt chuẩn mật mã",
        "description": "Đảm bảo 8 khóa AUTH_KEY / SECURE_AUTH_SALT trong wp-config.php có độ dài an toàn.",
        "critical": False,
    },
    {
        "id": "sensitive_files_blocked",
        "title": "Ẩn các tệp lộ thông tin phiên bản (readme.html, wp-config-sample.php)",
        "description": "Xóa hoặc chặn truy cập các tệp mẫu tiết lộ phiên bản WordPress cho bot quét lỗ hổng.",
        "critical": False,
    },
    {
        "id": "author_enum_blocked",
        "title": "Chống dò tên đăng nhập quản trị (?author=1)",
        "description": "Ngăn chặn việc quét URL tác giả để thu thập danh sách username quản trị viên.",
        "critical": False,
    },
    {
        "id": "custom_table_prefix",
        "title": "Sử dụng tiền tố bảng Database tuỳ chỉnh (khác wp_)",
        "description": "Giúp giảm thiểu rủi ro từ các cuộc tấn công SQL Injection tự động nhắm vào bảng wp_users.",
        "critical": False,
    },
    {
        "id": "no_default_admin_user",
        "title": "Không sử dụng tài khoản quản trị mặc định 'admin'",
        "description": "Đổi tên đăng nhập 'admin' mặc định sang tên riêng để chống dò mật khẩu.",
        "critical": False,
    },
]


# ── State Persistence Helper ─────────────────────────────────────────────────

def _toolkit_state_path() -> Path:
    return wordpress_live.toolkit_state_path()


def _load_toolkit_state() -> Dict[str, Any]:
    return wordpress_live.load_toolkit_state_safe()


def _save_toolkit_state(state: Dict[str, Any]) -> None:
    wordpress_live.save_toolkit_state_safe(state)


def _update_toolkit_state_atomic(mutator_fn):
    """Atomically reload, mutate, and persist toolkit state under the re-entrant lock (P3-8)."""
    with wordpress_live._TOOLKIT_STATE_LOCK:
        fresh = _load_toolkit_state()
        result = mutator_fn(fresh)
        _save_toolkit_state(fresh)
        return result


def _visible_custom_sets(state: Dict[str, Any], current_user: User) -> List[Dict[str, Any]]:
    raw_sets = state.get("custom_sets") or []
    if is_admin_role(getattr(current_user, "role", None)):
        return list(raw_sets)
    uid = getattr(current_user, "id", None)
    return [s for s in raw_sets if isinstance(s, dict) and s.get("owner_id") in (None, uid)]


# ── Helpers for Website Access & WP-CLI Execution ────────────────────────────

def _require_end_user_wp_access(current_user: User, request: Optional[Request] = None) -> None:
    role = normalize_role(getattr(current_user, "role", None))
    access_role = (
        (request.headers.get("x-access-role") or "").strip().lower()
        if (request is not None and getattr(request, "headers", None))
        else _WP_ACCESS_ROLE_CTX.get()
    )
    if is_admin_role(getattr(current_user, "role", None)) or role == Role.reseller:
        if access_role not in {"user", "end_user"}:
            raise HTTPException(
                status_code=403,
                detail="WordPress Manager is only available in User Access Role. Please switch Access Role to User or use 'Login as' on an End User account.",
            )


def _get_accessible_website(website_id: int, db: Session, current_user: User) -> Website:
    _require_end_user_wp_access(current_user)
    site = db.query(Website).filter(Website.id == website_id).first()
    if not site:
        raise HTTPException(status_code=404, detail="Website not found")
    if site.owner_id != current_user.id:
        raise HTTPException(status_code=403, detail="Insufficient permissions")
    return site


def _resolve_site_paths(site: Website, db: Session, subpath: str = "") -> tuple[str, Path, Path]:
    owner = db.query(User).filter(User.id == site.owner_id).first()
    linux_user = site.linux_user or (
        site_users.linux_user_for_panel_username(owner.username)
        if owner
        else site_users.linux_user_for_domain(site.domain)
    )
    root_str = site.root_path or (
        site_users.site_root_for_panel_user(owner.username, site.domain)
        if owner
        else site_users.site_root_for_domain(site.domain)
    )
    root = Path(root_str)
    docroot = site_users.document_root(root, site.document_root or "public_html")
    clean_sub = (subpath or "").strip().strip("/")
    if clean_sub:
        if ".." in clean_sub or not SUBPATH_RE.fullmatch(clean_sub):
            raise HTTPException(status_code=400, detail="Invalid subdirectory path")
        target = docroot / clean_sub
    else:
        target = docroot
    return linux_user, root, target


def _run_wp_cli(
    linux_user: str,
    php_version: str,
    wp_dir: Path,
    args: List[str],
    *,
    check: bool = False,
    input_data: Optional[str] = None,
    sensitive: bool = False,
    skip_plugins: bool = True,
    skip_themes: bool = True,
):
    if linux_user is not None:
        return wordpress_live.run_wp_cli(
            linux_user,
            php_version,
            wp_dir,
            args,
            check=check,
            input_data=input_data,
            sensitive=sensitive,
            skip_plugins=skip_plugins,
            skip_themes=skip_themes,
        )
    php_flag = [f"--php-version={php_version}"] if php_version else []
    extra_skip: List[str] = []
    if skip_plugins and "--skip-plugins" not in args:
        extra_skip.append("--skip-plugins")
    if skip_themes and "--skip-themes" not in args:
        extra_skip.append("--skip-themes")
    full_args = [*args, *extra_skip, f"--path={wp_dir}", "--no-color"]
    return shell.privileged(
        "wp-site",
        helper_args=[linux_user, *php_flag, *full_args],
        fallback=["wp", *full_args],
        check=check,
        input=input_data,
        sensitive=sensitive,
    )


def _read_wp_file_text(
    wp_dir: Path,
    rel_path: str,
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
) -> str:
    return wordpress_live.read_wp_file_text(wp_dir, rel_path, linux_user=linux_user, site_root=site_root)


def _write_wp_file_text(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    rel_path: str,
    content: str,
    mode: str = "0644",
) -> None:
    if linux_user is not None:
        return wordpress_live.write_wp_file_text(linux_user, site_root, wp_dir, rel_path, content, mode=mode)
    target = wp_dir / rel_path
    try:
        rel_to_root = str(target.relative_to(site_root)).replace("\\", "/")
    except ValueError:
        rel_to_root = f"public_html/{rel_path.lstrip('/')}"
    if not settings.command_dry_run:
        shell.privileged(
            "site-file-write",
            helper_args=[linux_user, str(site_root), rel_to_root, mode],
            fallback=[
                "sh",
                "-c",
                'mkdir -p "$(dirname "$1")" && cat >"$1" && chmod "$2" "$1"',
                "sh",
                str(target),
                mode,
            ],
            input=content,
            sensitive=True,
            check=False,
        )


def _parse_wp_config_details(config_text: str) -> Dict[str, Any]:
    info: Dict[str, Any] = {
        "db_name": "",
        "db_user": "",
        "db_password": "",
        "db_host": "localhost",
        "table_prefix": "wp_",
        "wp_debug": False,
        "wp_debug_log": False,
        "wp_debug_display": False,
        "script_debug": False,
        "wp_cache": False,
        "disable_wp_cron": False,
        "disallow_file_edit": False,
        "wp_memory_limit": "256M",
        "wp_max_memory_limit": "512M",
        "wp_post_revisions": "10",
        "salts_count": 0,
    }
    if not config_text:
        return info

    for key, field_name in [
        ("DB_NAME", "db_name"),
        ("DB_USER", "db_user"),
        ("DB_PASSWORD", "db_password"),
        ("DB_HOST", "db_host"),
        ("WP_MEMORY_LIMIT", "wp_memory_limit"),
        ("WP_MAX_MEMORY_LIMIT", "wp_max_memory_limit"),
    ]:
        m = re.search(rf"define\(\s*['\"]{key}['\"]\s*,\s*['\"]((?:\\.|[^'\"])*)['\"]\s*\)", config_text)
        if m:
            info[field_name] = m.group(1).replace("\\'", "'").replace("\\\\", "\\")

    m_prefix = re.search(r"\$table_prefix\s*=\s*['\"]([^'\"]+)['\"]", config_text)
    if m_prefix:
        info["table_prefix"] = m_prefix.group(1)

    for const_name, field_key in [
        ("WP_DEBUG", "wp_debug"),
        ("WP_DEBUG_LOG", "wp_debug_log"),
        ("WP_DEBUG_DISPLAY", "wp_debug_display"),
        ("SCRIPT_DEBUG", "script_debug"),
        ("WP_CACHE", "wp_cache"),
        ("DISABLE_WP_CRON", "disable_wp_cron"),
        ("DISALLOW_FILE_EDIT", "disallow_file_edit"),
    ]:
        m_bool = re.search(
            rf"define\(\s*['\"]{const_name}['\"]\s*,\s*(true|false|1|0|'true'|'false')\s*\)",
            config_text,
            re.IGNORECASE,
        )
        if m_bool:
            val = m_bool.group(1).strip("'\"").lower()
            info[field_key] = val in ("true", "1")

    m_rev = re.search(
        r"define\(\s*['\"]WP_POST_REVISIONS['\"]\s*,\s*([a-zA-Z0-9_'\"]+)\s*\)",
        config_text,
    )
    if m_rev:
        info["wp_post_revisions"] = m_rev.group(1).strip("'\"")

    salts = 0
    for salt_key in wordpress.WP_SALT_KEYS:
        m_salt = re.search(
            rf"define\(\s*['\"]{salt_key}['\"]\s*,\s*['\"]([^'\"]*)['\"]\s*\)",
            config_text,
        )
        if m_salt and len(m_salt.group(1).strip()) >= 24 and "put your unique phrase" not in m_salt.group(1).lower():
            salts += 1
    info["salts_count"] = salts
    return info


def _set_wp_config_constant(config_text: str, name: str, raw_php_expr: str) -> str:
    pattern = re.compile(
        rf"define\(\s*['\"]{re.escape(name)}['\"]\s*,\s*[^)]+\)\s*;",
        re.IGNORECASE,
    )
    new_line = f"define('{name}', {raw_php_expr});"
    if pattern.search(config_text):
        return pattern.sub(lambda _: new_line, config_text, count=1)

    anchor = re.search(r"(/\*.*?stop editing.*?\*/|require_once\s+ABSPATH)", config_text, re.IGNORECASE)
    if anchor:
        idx = anchor.start()
        return config_text[:idx] + new_line + "\n" + config_text[idx:]
    return config_text.rstrip() + "\n" + new_line + "\n"


def _detect_wp_version(
    wp_dir: Path,
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
) -> str:
    ver_file = _read_wp_file_text(wp_dir, "wp-includes/version.php", linux_user=linux_user, site_root=site_root)
    if ver_file:
        m = re.search(r"\$wp_version\s*=\s*['\"]([^'\"]+)['\"]", ver_file)
        if m:
            return m.group(1)
    return ""


def _subpath_uploads_php_rule(subpath: str) -> str:
    clean_sub = (subpath or "").strip("/")
    return (
        f"location ^~ /{clean_sub}/wp-content/uploads/ "
        f"{{ expires 30d; location ~* \\.php$ {{ deny all; }} }}"
    )


def _legacy_subpath_uploads_php_rules(subpath: str) -> Tuple[str, ...]:
    clean_sub = (subpath or "").strip("/")
    return (
        f"location ~* ^/{clean_sub}/wp-content/uploads/.*\\.php$ {{ deny all; }}",
        f"location ^~ /{clean_sub}/wp-content/uploads/ {{ location ~* \\.php$ {{ deny all; }} }}",
    )


def _legacy_subpath_uploads_php_rule(subpath: str) -> str:
    return _legacy_subpath_uploads_php_rules(subpath)[0]


def _vhost_blocks_uploads_php(site: Optional[Website], subpath: str = "") -> bool:
    if site is None:
        return False
    clean_sub = (subpath or "").strip("/")
    expected_prefix = f"/{clean_sub}/wp-content/uploads/" if clean_sub else "/wp-content/uploads/"
    custom_text = getattr(site, "nginx_custom", "") or ""
    if expected_prefix in custom_text and "deny all" in custom_text:
        return True
    try:
        custom_file = Path("/etc/nginx/spanel/custom") / f"{site.domain}.conf"
        if custom_file.is_file():
            cf_text = custom_file.read_text(encoding="utf-8", errors="replace")
            if expected_prefix in cf_text and "deny all" in cf_text:
                return True
    except Exception:
        pass
    try:
        vhost_file = Path(settings.nginx_sites_available) / f"{site.domain}.conf"
        if vhost_file.is_file():
            content = vhost_file.read_text(encoding="utf-8", errors="replace")
            if (expected_prefix in content or "/(?:uploads|files)/.*\\.php$" in content) and "deny all" in content:
                return True
    except Exception:
        pass
    if not clean_sub and getattr(site, "app_type", "") == "wordpress":
        return True
    return False


def _wp_config_permissions_strict(
    wp_dir: Path,
    linux_user: Optional[str],
    site_root: Optional[Path],
    sec_overrides: Dict[str, Any],
) -> bool:
    if settings.command_dry_run:
        return bool(sec_overrides.get("permissions_strict", True))
    cfg_target = wp_dir / "wp-config.php"
    try:
        st = os.lstat(cfg_target)
        if stat.S_ISLNK(st.st_mode):
            return False
        if os.name == "nt":
            return bool(sec_overrides.get("permissions_strict", True))
        mode_bits = stat.S_IMODE(st.st_mode)
        return (mode_bits & 0o007) == 0 and mode_bits in (0o600, 0o640)
    except PermissionError:
        if linux_user and site_root:
            try:
                rel_cfg = str(cfg_target.relative_to(site_root)).replace("\\", "/")
                res = shell.privileged(
                    "terminal-exec",
                    helper_args=[linux_user, str(site_root), "stat", "-c", "%a", rel_cfg],
                    fallback=["stat", "-c", "%a", str(cfg_target)],
                    check=False,
                )
                octal_str = (res.stdout or "").strip()
                if re.fullmatch(r"[0-7]{3,4}", octal_str):
                    mode_val = int(octal_str, 8)
                    return (mode_val & 0o007) == 0 and mode_val in (0o600, 0o640)
            except Exception:
                pass
    except OSError:
        pass
    return bool(sec_overrides.get("permissions_strict", True))


def _require_wp_cli_ok(res: Any, action_label: str) -> None:
    if not settings.command_dry_run and getattr(res, "returncode", 0) != 0:
        raw_err = (getattr(res, "stderr", "") or getattr(res, "stdout", "") or f"{action_label} failed").strip()
        lines = [line.strip() for line in raw_err.splitlines() if line.strip()]
        # Strip only PHP runtime warning/notice/deprecated lines (e.g. open_basedir
        # probes for /home/wp-cli.yml) while preserving WP-CLI Warning: and Error:
        # lines plus PHP Fatal/Parse errors so users always see the actual root cause.
        clean_lines = [
            line
            for line in lines
            if not line.startswith(("PHP Warning:", "PHP Notice:", "PHP Deprecated:"))
        ]
        chosen = " | ".join(clean_lines) or raw_err
        raise HTTPException(
            status_code=400,
            detail=f"{action_label} thất bại: {chosen[:240]}",
        )


def _sync_wp_system_cron(
    site: Website,
    linux_user: str,
    subpath: str = "",
    interval_minutes: int = 15,
    *,
    enabled: bool = False,
) -> None:
    """Create or remove a jailed system cron job for WordPress when DISABLE_WP_CRON is toggled."""
    if settings.command_dry_run:
        return
    eff_user = (site.linux_user or linux_user or "").strip()
    if not eff_user or eff_user == "www-data":
        return
    clean_sub = (subpath or "").strip().strip("/")
    try:
        entries = cron.list_cron_entries(site.domain, eff_user)
        for entry in reversed(entries):
            cmd = str(entry.get("command") or "")
            is_match = False
            if clean_sub:
                if f"{clean_sub}/wp-cron.php" in cmd or f"/{clean_sub}/wp-cron.php" in cmd:
                    is_match = True
            else:
                if "cron event run --due-now" in cmd or (
                    "wp-cron.php" in cmd and "/wp-cron.php" not in cmd.replace("public_html/wp-cron.php", "wp-cron.php")
                ):
                    is_match = True
            if is_match:
                cron.delete_cron(site.domain, int(entry["index"]), eff_user)

        if enabled:
            mins = max(1, min(60, int(interval_minutes or 15)))
            schedule = "0 * * * *" if mins >= 60 else (f"*/{mins} * * * *" if mins > 1 else "* * * * *")
            target_cmd = (
                f"php -q {clean_sub}/wp-cron.php >/dev/null 2>&1"
                if clean_sub
                else "wp cron event run --due-now >/dev/null 2>&1"
            )
            prev_user = site.linux_user
            try:
                if not site.linux_user:
                    site.linux_user = eff_user
                cron.add_cron(site, schedule, target_cmd)
            finally:
                if prev_user is None and site.linux_user == eff_user:
                    pass
    except Exception as exc:
        logger.warning("_sync_wp_system_cron(%s, enabled=%s) warning: %s", site.domain, enabled, exc)


def _evaluate_security_checks(
    wp_dir: Path,
    config_info: Dict[str, Any],
    saved_inst: Dict[str, Any],
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
    live_admin_user: Optional[str] = None,
    site: Optional[Website] = None,
) -> List[Dict[str, Any]]:
    sec_overrides = saved_inst.get("security_overrides") or {}
    uploads_ht = _read_wp_file_text(wp_dir, "wp-content/uploads/.htaccess", linux_user=linux_user, site_root=site_root)
    root_ht = _read_wp_file_text(wp_dir, ".htaccess", linux_user=linux_user, site_root=site_root)
    effective_admin = (live_admin_user or saved_inst.get("admin_user") or "admin").strip()

    checks_map = {
        "disallow_file_edit": bool(config_info.get("disallow_file_edit")),
        "xmlrpc_blocked": bool(
            wordpress_live.wp_path_exists(wp_dir, "wp-content/mu-plugins/spanel-block-xmlrpc.php", linux_user, site_root)
            or ("xmlrpc.php" in root_ht)
            or wordpress_live.wp_path_exists(wp_dir, ".spanel-block-xmlrpc", linux_user, site_root)
        ),
        "uploads_php_blocked": bool(
            _vhost_blocks_uploads_php(site, saved_inst.get("subpath") or "")
            or (settings.command_dry_run and ("php" in uploads_ht.lower()))
        ),
        "permissions_strict": _wp_config_permissions_strict(wp_dir, linux_user, site_root, sec_overrides),
        "keys_salts_fresh": int(config_info.get("salts_count") or 0) >= 8 or bool(sec_overrides.get("keys_salts_fresh")),
        "sensitive_files_blocked": bool(
            not wordpress_live.wp_path_exists(wp_dir, "readme.html", linux_user, site_root)
            and not wordpress_live.wp_path_exists(wp_dir, "wp-config-sample.php", linux_user, site_root)
        ),
        "author_enum_blocked": bool(
            wordpress_live.wp_path_exists(wp_dir, "wp-content/mu-plugins/spanel-block-author-scan.php", linux_user, site_root)
        ),
        "custom_table_prefix": (config_info.get("table_prefix") or "wp_") != "wp_",
        "no_default_admin_user": effective_admin.lower() != "admin",
    }

    results = []
    for item in SECURITY_CHECK_DEFINITIONS:
        cid = item["id"]
        if settings.command_dry_run and cid in sec_overrides:
            passed = bool(sec_overrides[cid])
        else:
            passed = bool(checks_map.get(cid, False))
        results.append({
            **item,
            "passed": passed,
        })
    return results


def reconcile_wordpress_databases(db: Session, website_id: Optional[int] = None, *, provision_missing: bool = True) -> int:
    """Self-heal missing or orphaned DatabaseAccount rows for WordPress websites
    and ensure the MariaDB database, user credentials, and WordPress core tables
    are created and synchronized with wp-config.php."""
    return wordpress_live.safe_reconcile_wordpress_databases(db, website_id=website_id, provision_missing=False)


def _dir_mtime_sig(path: Path) -> str:
    try:
        st = os.lstat(path)
        if stat.S_ISLNK(st.st_mode) or not stat.S_ISDIR(st.st_mode):
            return ""
        parts: List[str] = []
        with os.scandir(path) as it:
            for entry in it:
                name = entry.name
                if not name or name.startswith(".") or name.lower() == "index.php":
                    continue
                try:
                    est = entry.stat(follow_symlinks=False)
                    parts.append(f"{name}:{est.st_mtime_ns}")
                except OSError:
                    parts.append(name)
        parts.sort()
        return f"{st.st_mtime_ns}:{len(parts)}:{','.join(parts)}"
    except OSError:
        return ""


def _build_instance_summary(
    site: Website,
    db: Session,
    state: Dict[str, Any],
    *,
    refresh: bool = False,
) -> Optional[Dict[str, Any]]:
    inst_key = str(site.id)
    saved = (state.get("instances") or {}).get(inst_key) or {}
    if saved.get("detached"):
        return None

    subpath = saved.get("subpath") or ""
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, subpath)
    has_wp_files = (
        wordpress_live.wp_path_exists(wp_dir, "wp-config.php", linux_user, site_root)
        or wordpress_live.wp_path_exists(wp_dir, "wp-includes/version.php", linux_user, site_root)
    )

    if not settings.command_dry_run and not has_wp_files:
        return None
    if site.app_type != "wordpress" and not has_wp_files and not saved.get("installed"):
        return None

    php_ver = site.php_version or "8.4"
    config_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
    cfg = _parse_wp_config_details(config_text)
    detected_ver = _detect_wp_version(wp_dir, linux_user=linux_user, site_root=site_root) or saved.get("wp_version") or "6.7.2"
    latest_ver = saved.get("latest_wp_version") or detected_ver or "6.7.2"
    try:
        if tuple(int(x) for x in re.findall(r"\d+", detected_ver)[:3]) >= tuple(int(x) for x in re.findall(r"\d+", latest_ver)[:3]):
            latest_ver = detected_ver
    except Exception:
        pass

    # Lookup matching DatabaseAccount if not in wp-config.php
    linked_acc = db.query(DatabaseAccount).filter(DatabaseAccount.website_id == site.id).first()
    db_name = cfg["db_name"] or saved.get("db_name") or (linked_acc.db_name if linked_acc else f"wp_{site.domain.replace('.', '_')[:24]}")
    db_user = cfg["db_user"] or saved.get("db_user") or (linked_acc.db_user if linked_acc else db_name)
    table_prefix = cfg["table_prefix"] if config_text else (saved.get("table_prefix") or "wp_")

    db_size_mb = 0.0
    table_count = 0
    db_acc = db.query(DatabaseAccount).filter(DatabaseAccount.db_name == db_name).first() or linked_acc
    db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg.get("db_name") or saved.get("db_name"))
    db_name = db_acc.db_name if db_acc else ""
    db_user = db_acc.db_user if db_acc else ""
    now_ts = time.time()
    if (
        not refresh
        and db_name
        and saved.get("_db_stats_db") == db_name
        and saved.get("table_count") is not None
        and (now_ts - float(saved.get("_db_stats_ts") or 0)) < 180
    ):
        table_count = int(saved.get("table_count") or 0)
        db_size_mb = float(saved.get("db_size_mb") or 0.0)
    else:
        try:
            tables = mariadb.get_database_tables_breakdown(db_acc.db_name if db_acc else db_name)
            table_count = len(tables)
            sz_bytes = sum(int(t.get("total_bytes") or 0) for t in tables)
            if db_acc and sz_bytes > 0 and getattr(db_acc, "size_bytes", 0) != sz_bytes:
                db_acc.size_bytes = sz_bytes
                db.commit()
            if sz_bytes > 0:
                db_size_mb = round(float(sz_bytes) / (1024 * 1024), 2)
            if inst_key in (state.get("instances") or {}):
                saved["_db_stats_db"] = db_name
                saved["_db_stats_ts"] = round(now_ts, 1)
                saved["table_count"] = table_count
                saved["db_size_mb"] = db_size_mb
        except Exception:
            if db_acc and int(getattr(db_acc, "size_bytes", 0) or 0) > 0:
                db_size_mb = round(float(db_acc.size_bytes) / (1024 * 1024), 2)

    db_meta = wordpress_live.query_wp_db_live_meta(db_name, table_prefix, owner_id=site.owner_id, site_id=site.id, db=db)
    live_site_title = db_meta.get("site_title") or saved.get("site_title") or site.domain
    live_site_desc = (
        db_meta.get("site_description")
        if db_meta.get("site_description") != ""
        else (saved.get("site_description") or "")
    )
    live_admin_user = db_meta.get("admin_user") or saved.get("admin_user") or "admin"
    live_admin_email = db_meta.get("admin_email") or saved.get("admin_email") or f"admin@{site.domain}"

    toggles_saved = saved.get("toggles") or {}
    maintenance_active = wordpress_live.wp_path_exists(wp_dir, ".maintenance", linux_user, site_root)
    htpasswd_active = (
        wordpress_live.wp_path_exists(wp_dir, "wp-content/mu-plugins/spanel-password-protect.php", linux_user, site_root)
        or wordpress_live.wp_path_exists(wp_dir, ".htpasswd", linux_user, site_root)
    )
    search_indexing = (
        bool(db_meta["blog_public"])
        if db_meta.get("blog_public") is not None
        else bool(toggles_saved.get("search_engine_indexing", True))
    )

    toggles = {
        "search_engine_indexing": search_indexing,
        "caching_enabled": bool(cfg["wp_cache"]) if config_text else bool(toggles_saved.get("caching_enabled", cfg["wp_cache"])),
        "maintenance_mode": maintenance_active,
        "debugging": bool(cfg["wp_debug"]) if config_text else bool(toggles_saved.get("debugging", cfg["wp_debug"])),
        "debug_log": bool(cfg["wp_debug_log"]) if config_text else bool(toggles_saved.get("debug_log", cfg["wp_debug_log"])),
        "debug_display": bool(cfg["wp_debug_display"]) if config_text else bool(toggles_saved.get("debug_display", cfg["wp_debug_display"])),
        "password_protection": htpasswd_active or bool(toggles_saved.get("password_protection", False)),
        "disable_wp_cron": bool(cfg["disable_wp_cron"]) if config_text else bool(toggles_saved.get("disable_wp_cron", cfg["disable_wp_cron"])),
    }
    if settings.command_dry_run:
        toggles["maintenance_mode"] = maintenance_active or bool(toggles_saved.get("maintenance_mode", False))
    else:
        toggles["password_protection"] = htpasswd_active

    sec_checks = _evaluate_security_checks(
        wp_dir, cfg, saved, linux_user=linux_user, site_root=site_root, live_admin_user=live_admin_user, site=site
    )
    passed_count = sum(1 for c in sec_checks if c["passed"])
    critical_failed = any(c["critical"] and not c["passed"] for c in sec_checks)
    security_status = "ok" if passed_count == len(sec_checks) else ("warning" if not critical_failed or passed_count >= 5 else "critical")

    plugins_sig = _dir_mtime_sig(wp_dir / "wp-content" / "plugins")
    themes_sig = _dir_mtime_sig(wp_dir / "wp-content" / "themes")
    prev_plugins_by_slug = {
        str(p.get("slug") or "").lower(): p
        for p in (saved.get("plugins") or [])
        if isinstance(p, dict) and p.get("slug")
    }
    prev_themes_by_slug = {
        str(th.get("slug") or "").lower(): th
        for th in (saved.get("themes") or [])
        if isinstance(th, dict) and th.get("slug")
    }

    if settings.command_dry_run and "plugins" in saved:
        plugins_list = list(saved.get("plugins") or [])
    elif (
        not refresh
        and plugins_sig
        and saved.get("_plugins_dir_sig") == plugins_sig
        and isinstance(saved.get("plugins"), list)
    ):
        active_set = (
            {s.lower() for s in (db_meta.get("active_plugin_slugs") or [])}
            if db_meta.get("active_plugin_slugs") is not None
            else None
        )
        auto_set = {s.lower() for s in (db_meta.get("auto_update_plugin_slugs") or [])}
        plugins_list = []
        for p in saved.get("plugins") or []:
            if not isinstance(p, dict):
                continue
            item = dict(p)
            slug_l = str(item.get("slug") or "").lower()
            if active_set is not None and slug_l:
                item["status"] = "active" if slug_l in active_set else "inactive"
            if db_meta.get("active_plugin_slugs") is not None and slug_l:
                item["auto_update"] = slug_l in auto_set
            plugins_list.append(item)
    else:
        plugins_list = _default_plugins_for_instance(
            wp_dir,
            linux_user=linux_user,
            php_version=php_ver,
            site_root=site_root,
            db_meta=db_meta,
            use_wp_cli=refresh,
        )
        if not refresh and prev_plugins_by_slug:
            for item in plugins_list:
                prev = prev_plugins_by_slug.get(str(item.get("slug") or "").lower())
                if prev and prev.get("version") == item.get("version"):
                    if prev.get("latest_version"):
                        item["latest_version"] = prev["latest_version"]
                    if "update_available" in prev:
                        item["update_available"] = bool(prev["update_available"])

    if settings.command_dry_run and "themes" in saved:
        themes_list = list(saved.get("themes") or [])
    elif (
        not refresh
        and themes_sig
        and saved.get("_themes_dir_sig") == themes_sig
        and isinstance(saved.get("themes"), list)
    ):
        active_stylesheet = str(db_meta.get("stylesheet") or "").strip().lower()
        themes_list = []
        for th in saved.get("themes") or []:
            if not isinstance(th, dict):
                continue
            item = dict(th)
            slug_l = str(item.get("slug") or "").lower()
            if active_stylesheet and slug_l:
                item["status"] = "active" if slug_l == active_stylesheet else "inactive"
            themes_list.append(item)
    else:
        themes_list = _default_themes_for_instance(
            wp_dir,
            linux_user=linux_user,
            php_version=php_ver,
            site_root=site_root,
            db_meta=db_meta,
            use_wp_cli=refresh,
        )
        if not refresh and prev_themes_by_slug:
            for item in themes_list:
                prev = prev_themes_by_slug.get(str(item.get("slug") or "").lower())
                if prev and prev.get("version") == item.get("version"):
                    if prev.get("latest_version"):
                        item["latest_version"] = prev["latest_version"]
                    if "update_available" in prev:
                        item["update_available"] = bool(prev["update_available"])

    active_theme = next(
        (th["name"] for th in themes_list if th.get("status") == "active"),
        (themes_list[0]["name"] if themes_list else (db_meta.get("stylesheet") or "None")),
    )
    if inst_key in (state.get("instances") or {}):
        saved["plugins"] = plugins_list
        saved["themes"] = themes_list
        if plugins_sig:
            saved["_plugins_dir_sig"] = plugins_sig
        if themes_sig:
            saved["_themes_dir_sig"] = themes_sig

    snapshots = _list_site_snapshots(site_root, saved)

    url_scheme = "https" if site.ssl_enabled else "http"
    clean_sub = f"/{subpath.strip('/')}" if subpath.strip("/") else ""

    return {
        "id": site.id,
        "website_id": site.id,
        "domain": site.domain,
        "subpath": clean_sub,
        "url": f"{url_scheme}://{site.domain}{clean_sub}",
        "root_path": str(site_root),
        "public_path": str(wp_dir),
        "document_root": site.document_root or "public_html",
        "linux_user": linux_user,
        "php_version": site.php_version or "8.4",
        "ssl_enabled": bool(site.ssl_enabled),
        "ssl_mode": site.ssl_mode or "none",
        "site_title": live_site_title,
        "site_description": live_site_desc,
        "language": saved.get("language") or "vi",
        "wp_version": detected_ver,
        "latest_wp_version": latest_ver,
        "update_available": detected_ver != latest_ver,
        "admin_user": live_admin_user,
        "admin_email": live_admin_email,
        "db_name": db_name,
        "db_user": db_user,
        "db_host": cfg["db_host"] or "localhost",
        "table_prefix": table_prefix,
        "db_size_mb": db_size_mb,
        "database": {"table_count": table_count, "size_mb": db_size_mb},
        "wp_memory_limit": cfg["wp_memory_limit"] if config_text else (saved.get("wp_memory_limit") or "256M"),
        "wp_max_memory_limit": cfg["wp_max_memory_limit"] if config_text else (saved.get("wp_max_memory_limit") or "512M"),
        "wp_post_revisions": str(cfg["wp_post_revisions"] if config_text else (saved.get("wp_post_revisions") or "10")),
        "toggles": toggles,
        "maintenance_title": saved.get("maintenance_title") or wordpress_live.DEFAULT_MAINTENANCE_TITLE,
        "maintenance_message": saved.get("maintenance_message") or wordpress_live.DEFAULT_MAINTENANCE_MESSAGE,
        "maintenance_bg_url": saved.get("maintenance_bg_url") or "",
        "maintenance_bg_preset": saved.get("maintenance_bg_preset") or "emerald_ocean",
        "maintenance_bg_overlay": int(saved.get("maintenance_bg_overlay") if saved.get("maintenance_bg_overlay") is not None else 55),
        "basic_auth_user": saved.get("basic_auth_user") or "",
        "password_protection_configured": bool(saved.get("password_protection_hash")),
        "cron_interval_minutes": int(saved.get("cron_interval_minutes") or 15),
        "plugins": plugins_list,
        "themes": themes_list,
        "plugins_count": len(plugins_list),
        "plugins_active_count": sum(1 for p in plugins_list if p.get("status") == "active"),
        "plugins_updatable_count": sum(1 for p in plugins_list if p.get("update_available")),
        "themes_count": len(themes_list),
        "themes_updatable_count": sum(1 for th in themes_list if th.get("update_available")),
        "active_theme": active_theme,
        "security_status": security_status,
        "security_passed": passed_count,
        "security_total": len(sec_checks),
        "security_checks": sec_checks,
        "permissions_policy": getattr(site, "permissions_policy", None) or "",
        "snapshots": snapshots,
        "installed_at": saved.get("installed_at") or (site.created_at.isoformat() if getattr(site, "created_at", None) else None),
    }


def _default_plugins_for_instance(
    wp_dir: Path,
    linux_user: Optional[str] = None,
    php_version: str = "8.4",
    site_root: Optional[Path] = None,
    db_meta: Optional[Dict[str, Any]] = None,
    *,
    use_wp_cli: bool = True,
) -> List[Dict[str, Any]]:
    live = wordpress_live.discover_live_plugins(
        wp_dir,
        linux_user=linux_user,
        php_version=php_version,
        site_root=site_root,
        db_meta=db_meta,
        use_wp_cli=use_wp_cli,
    )
    if live or not settings.command_dry_run:
        return live
    plugins_dir = wp_dir / "wp-content" / "plugins"
    found: List[Dict[str, Any]] = []
    if plugins_dir.exists() and plugins_dir.is_dir():
        try:
            for item in sorted(plugins_dir.iterdir()):
                if item.is_dir() and not item.name.startswith("."):
                    found.append({
                        "slug": item.name,
                        "name": item.name.replace("-", " ").title(),
                        "version": "1.0.0",
                        "latest_version": "1.0.0",
                        "update_available": False,
                        "status": "active",
                        "auto_update": True,
                    })
        except Exception:
            pass
    return found


def _default_themes_for_instance(
    wp_dir: Path,
    linux_user: Optional[str] = None,
    php_version: str = "8.4",
    site_root: Optional[Path] = None,
    db_meta: Optional[Dict[str, Any]] = None,
    *,
    use_wp_cli: bool = True,
) -> List[Dict[str, Any]]:
    live = wordpress_live.discover_live_themes(
        wp_dir,
        linux_user=linux_user,
        php_version=php_version,
        site_root=site_root,
        db_meta=db_meta,
        use_wp_cli=use_wp_cli,
    )
    if live or not settings.command_dry_run:
        return live
    themes_dir = wp_dir / "wp-content" / "themes"
    found: List[Dict[str, Any]] = []
    if themes_dir.exists() and themes_dir.is_dir():
        try:
            for idx, item in enumerate(sorted(themes_dir.iterdir())):
                if item.is_dir() and not item.name.startswith("."):
                    found.append({
                        "slug": item.name,
                        "name": item.name.replace("-", " ").title(),
                        "version": "1.1",
                        "latest_version": "1.1",
                        "update_available": False,
                        "status": "active" if idx == 0 else "inactive",
                    })
        except Exception:
            pass
    return found


def _list_site_snapshots(site_root: Path, saved: Dict[str, Any]) -> List[Dict[str, Any]]:
    snaps = list(saved.get("snapshots") or [])
    snap_dir = site_root / "wp-snapshots"
    if not settings.command_dry_run:
        snaps = [s for s in snaps if s.get("id") and (snap_dir / str(s["id"])).exists()]
    return [dict(s) for s in snaps if isinstance(s, dict) and s.get("id")]


# ── Pydantic Request Models (extracted to app/schemas/wordpress_manager.py) ──
from app.schemas.wordpress_manager import (  # noqa: F401
    WpApplySetPayload,
    WpGeneralUpdatePayload,
    WpInstallPayload,
    WpPackageSetCreatePayload,
    WpPluginActionPayload,
    WpSecurityActionPayload,
    WpThemeActionPayload,
    WpTogglesPayload,
    WpToolsActionPayload,
)


def _load_laravel_state_readonly() -> Dict[str, Any]:
    try:
        from app.api.laravel_manager import _load_toolkit_state as _load_lv_state

        data = _load_lv_state()
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    for cand in (
        Path("/var/lib/spanel/laravel_toolkit_state.json"),
        Path("/etc/spanel/laravel_toolkit.json"),
    ):
        try:
            if cand.is_file() and not cand.is_symlink():
                data = json.loads(cand.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(data, dict):
                    return data
        except Exception:
            continue
    return {"instances": {}}


def _is_website_occupied(
    site: Any,
    wp_state: Dict[str, Any],
    lv_state: Dict[str, Any],
    active_wp_ids: Optional[set] = None,
) -> bool:
    sid = getattr(site, "id", None)
    inst_key = str(sid)
    wp_inst = (wp_state.get("instances") or {}).get(inst_key) or {}
    lv_inst = (lv_state.get("instances") or {}).get(inst_key) or {}
    is_wp = (
        (active_wp_ids is not None and sid in active_wp_ids)
        or getattr(site, "app_type", None) == "wordpress"
        or (bool(wp_inst.get("installed")) and not bool(wp_inst.get("detached")))
    )
    docroot_rel = (getattr(site, "document_root", "") or "").strip().rstrip("/")
    is_lv = (
        getattr(site, "nginx_rewrite_mode", None) == "laravel"
        or docroot_rel.endswith("/public")
        or docroot_rel == "public"
        or (bool(lv_inst.get("installed")) and not bool(lv_inst.get("detached")))
    )
    is_app = getattr(site, "app_id", None) is not None or getattr(site, "app_type", None) in {
        "application",
        "node",
        "python",
        "docker",
        "compose",
    }
    return bool(is_wp or is_lv or is_app)


def _evaluate_user_app_quota(
    db: Session,
    user: Any,
    websites: List[Any],
    wp_state: Dict[str, Any],
    active_wp_ids: Optional[set] = None,
) -> Tuple[Dict[str, Any], set]:
    from app.services import quota

    lv_state = _load_laravel_state_readonly()
    occupied_ids: set = set()
    for w in websites or []:
        if _is_website_occupied(w, wp_state, lv_state, active_wp_ids):
            occupied_ids.add(getattr(w, "id", None))

    w_limit = quota.effective_limit(user, "website_limit")
    s_limit = quota.effective_limit(user, "subdomain_limit")
    if w_limit < 0:
        max_total_websites = -1
    elif w_limit == 0:
        max_total_websites = 0
    else:
        max_total_websites = -1 if s_limit < 0 else (w_limit + s_limit)

    occupied_count = len(occupied_ids)
    available_websites_count = sum(
        1 for w in (websites or []) if getattr(w, "id", None) not in occupied_ids
    )
    db_limit = quota.effective_limit(user, "database_limit")
    try:
        raw_db_cnt = db.query(DatabaseAccount).filter(
            DatabaseAccount.owner_id == getattr(user, "id", 0)
        ).count()
        databases_used = raw_db_cnt if isinstance(raw_db_cnt, int) else 0
    except Exception:
        databases_used = 0

    website_quota_ok = (max_total_websites < 0) or (
        max_total_websites > 0 and occupied_count < max_total_websites
    )
    db_quota_ok = db_limit != 0
    can_install = bool(website_quota_ok and db_quota_ok and available_websites_count > 0)
    quota = {
        "website_limit": w_limit,
        "subdomain_limit": s_limit,
        "max_total_websites": max_total_websites,
        "occupied_websites_count": occupied_count,
        "available_websites_count": available_websites_count,
        "database_limit": db_limit,
        "databases_used": databases_used,
        "can_install": can_install,
    }
    return quota, occupied_ids


# ── API Endpoints ────────────────────────────────────────────────────────────

@router.get("/instances")
def list_wp_instances(
    refresh: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_end_user_wp_access(current_user)
    reconcile_wordpress_databases(db)
    query = db.query(Website).filter(Website.owner_id == current_user.id)
    websites = query.order_by(Website.id.desc()).all()

    do_refresh = (
        bool(refresh)
        if isinstance(refresh, (bool, int, str)) and str(refresh).lower() not in ("0", "false", "")
        else False
    )
    state = _load_toolkit_state()
    state_before = json.dumps(state, sort_keys=True, ensure_ascii=False)
    instances: List[Dict[str, Any]] = []
    for site in websites:
        try:
            summary = _build_instance_summary(site, db, state, refresh=do_refresh)
            if summary:
                instances.append(summary)
        except Exception as exc:
            logger.error("Error building WordPress instance summary for %s: %s", getattr(site, "domain", site.id), exc)
    if json.dumps(state, sort_keys=True, ensure_ascii=False) != state_before:
        _save_toolkit_state(state)

    active_wp_ids = {inst.get("website_id") or inst.get("id") for inst in instances}
    quota, occupied_ids = _evaluate_user_app_quota(
        db, current_user, websites, state, active_wp_ids
    )
    custom_sets = _visible_custom_sets(state, current_user)
    return {
        "instances": instances,
        "sets": [*DEFAULT_PACKAGE_SETS, *custom_sets],
        "quota": quota,
        "websites": [
            {
                "id": w.id,
                "domain": w.domain,
                "php_version": w.php_version or "8.4",
                "ssl_enabled": bool(w.ssl_enabled),
                "app_type": w.app_type,
                "occupied": w.id in occupied_ids,
            }
            for w in websites
        ],
    }


@router.post("/scan")
def scan_wp_instances(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_end_user_wp_access(current_user)
    reconcile_wordpress_databases(db)
    query = db.query(Website).filter(Website.owner_id == current_user.id)
    websites = query.all()

    state = _load_toolkit_state()
    instances_state = state.setdefault("instances", {})
    discovered = 0

    for site in websites:
        inst_key = str(site.id)
        cur = instances_state.get(inst_key) or {}
        saved_sub = (cur.get("subpath") or "").strip()
        linux_user, site_root, wp_dir = _resolve_site_paths(site, db, saved_sub)
        has_wp = (
            wordpress_live.wp_path_exists(wp_dir, "wp-config.php", linux_user, site_root)
            or wordpress_live.wp_path_exists(wp_dir, "wp-includes/version.php", linux_user, site_root)
        )
        should_attach = has_wp or (settings.command_dry_run and site.app_type == "wordpress")
        if should_attach:
            was_known = bool(cur.get("installed")) and not bool(cur.get("detached"))
            if not saved_sub.strip("/") and site.app_type != "wordpress":
                site.app_type = "wordpress"
            if cur.get("detached"):
                cur["detached"] = False
            cur["installed"] = True
            instances_state[inst_key] = cur
            if not was_known:
                discovered += 1
        elif not settings.command_dry_run and not has_wp:
            # Never resurrect an empty directory or removed site when Scan is clicked
            if inst_key in instances_state and not cur.get("detached"):
                instances_state.pop(inst_key, None)

    db.commit()
    _save_toolkit_state(state)
    reconcile_wordpress_databases(db)
    return {
        "discovered": discovered,
        "message": f"Đã quét {len(websites)} tên miền và đồng bộ {discovered} website WordPress mới.",
    }


@router.post("/install")
def install_wp_instance(
    payload: WpInstallPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_end_user_wp_access(current_user)
    site: Optional[Website] = None
    if payload.website_id:
        site = _get_accessible_website(payload.website_id, db, current_user)
    elif payload.domain:
        site = db.query(Website).filter(Website.domain == payload.domain.strip().lower()).first()
        if site:
            site = _get_accessible_website(site.id, db, current_user)
    if not site:
        raise HTTPException(status_code=404, detail="Vui lòng chọn tên miền hợp lệ để cài đặt WordPress.")

    admin_user = (payload.admin_user or "wpmanager").strip()
    if not wordpress.WP_USER_RE.fullmatch(admin_user):
        raise HTTPException(status_code=400, detail="Tên tài khoản Admin WordPress không hợp lệ (3-60 ký tự chữ/số).")

    admin_password = (payload.admin_password or "").strip() or mariadb.random_password(16)
    if len(admin_password) < 10:
        raise HTTPException(status_code=400, detail="Mật khẩu Admin WordPress phải có ít nhất 10 ký tự.")

    admin_email = (payload.admin_email or f"admin@{site.domain}").strip()
    site_title = (payload.site_title or site.domain).strip()
    table_prefix = (payload.table_prefix or "wp_sp_").strip()
    if not table_prefix.endswith("_"):
        table_prefix += "_"
    if not WP_PREFIX_RE.fullmatch(table_prefix):
        table_prefix = "wp_sp_"

    # 0. Enforce owner website, storage & database quota before installing
    from app.api.databases import enforce_user_database_limit
    from app.services import storage_quota

    site_owner = db.query(User).filter(User.id == site.owner_id).first()
    if site_owner is None or not hasattr(site_owner, "role"):
        site_owner = current_user
    if not is_admin_role(getattr(site_owner, "role", None)):
        storage_quota.enforce_user_storage_quota(db, site_owner)
    subpath_clean_install = (payload.subpath or "").strip("/")
    if not subpath_clean_install:
        try:
            owner_websites = db.query(Website).filter(Website.owner_id == site.owner_id).all()
            if not isinstance(owner_websites, list) or not owner_websites:
                owner_websites = [site]
        except Exception:
            owner_websites = [site]
        state_check = _load_toolkit_state()
        quota_check, occupied_ids_check = _evaluate_user_app_quota(
            db, site_owner, owner_websites, state_check
        )
        if getattr(site, "id", None) in occupied_ids_check:
            raise HTTPException(
                status_code=403,
                detail="Tên miền này đã được cài đặt ứng dụng. Vui lòng chọn tên miền khác hoặc gỡ ứng dụng hiện tại.",
            )
        max_total_sites = quota_check.get("max_total_websites", -1)
        if max_total_sites == 0 or (
            max_total_sites > 0 and len(occupied_ids_check) >= max_total_sites
        ):
            raise HTTPException(
                status_code=403,
                detail="Đã đạt giới hạn số lượng website cho phép của gói dịch vụ.",
            )

    reusing_existing_db = False
    existing_check = None
    if payload.db_mode == "existing":
        if payload.database_id is not None:
            existing_check = db.query(DatabaseAccount).filter(DatabaseAccount.id == payload.database_id).first()
        elif payload.db_name:
            existing_check = db.query(DatabaseAccount).filter(DatabaseAccount.db_name == payload.db_name.strip()).first()
        if existing_check is None:
            raise HTTPException(status_code=404, detail="Database not found. Please create the database first.")
        if existing_check.owner_id != site.owner_id:
            raise HTTPException(status_code=403, detail="Cannot bind a database owned by another user.")
        reusing_existing_db = True
    if not reusing_existing_db:
        enforce_user_database_limit(db, site_owner)

    # 1. Ensure runtime & PHP version
    php_ver = (payload.php_version or site.php_version or "8.4").strip()
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, payload.subpath)
    try:
        linux_user = site_users.ensure_site_runtime(site.domain, str(site_root), php_ver, linux_user)
    except Exception as exc:
        logger.warning("ensure_site_runtime warning on WP install: %s", exc)

    subpath_clean_install = (payload.subpath or "").strip("/")
    if not subpath_clean_install:
        site.app_type = "wordpress"
        site.nginx_rewrite_mode = "front_controller"
    site.php_version = php_ver
    site.linux_user = linux_user
    site.root_path = str(site_root)

    # 2. Provision or bind MySQL Database
    db_acc: Optional[DatabaseAccount] = None
    if payload.db_mode == "existing" and existing_check is not None:
        try:
            stored_db_pass = decrypt(existing_check.db_password)
        except Exception as exc:
            raise HTTPException(status_code=400, detail="Stored database password cannot be decrypted; please reset database password first.") from exc
        if payload.db_password and payload.db_password.strip() and payload.db_password.strip() != stored_db_pass:
            raise HTTPException(status_code=403, detail="Provided database password does not match the database account.")
        db_info = {
            "db_name": existing_check.db_name,
            "db_user": existing_check.db_user,
            "db_password": stored_db_pass,
        }
        existing_check.website_id = site.id
        db_acc = existing_check
    else:
        seed = f"{site.domain}_{secrets.token_hex(2)}"
        try:
            db_info = mariadb.create_database(seed, prefix="wp")
        except Exception as exc:
            logger.warning("Auto database creation fallback: %s", exc)
            fallback_name = mariadb.safe_db_identifier(seed, "wp")
            db_info = {
                "db_name": fallback_name,
                "db_user": mariadb.safe_db_identifier(fallback_name, "u"),
                "db_password": mariadb.random_password(20),
            }

        existing_acc = db.query(DatabaseAccount).filter(DatabaseAccount.db_name == db_info["db_name"]).first()
        if existing_acc and existing_acc.owner_id == site.owner_id:
            existing_acc.owner_id = site.owner_id
            existing_acc.website_id = site.id
            existing_acc.db_user = db_info["db_user"]
            existing_acc.db_password = encrypt(db_info["db_password"])
            db_acc = existing_acc
        elif not existing_acc:
            db_acc = DatabaseAccount(
                owner_id=site.owner_id,
                website_id=site.id,
                db_name=db_info["db_name"],
                db_user=db_info["db_user"],
                db_password=encrypt(db_info["db_password"]),
            )
            db.add(db_acc)

    db.commit()
    created_new_db = not reusing_existing_db and db_acc is not None

    # Remove default SPanel placeholder index.html safely via helper so WordPress index.php takes precedence
    wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, "index.html")

    # 3. Install WordPress files & wp-config.php
    prev_app_type = site.app_type
    prev_rewrite_mode = site.nginx_rewrite_mode
    try:
        wordpress.install_wordpress(
            domain=site.domain,
            db=db_info,
            title=site_title,
            admin_user=admin_user,
            admin_password=admin_password,
            admin_email=admin_email,
            php_version=php_ver,
            linux_user=linux_user,
            root_path=str(site_root),
            table_prefix=table_prefix,
            subpath=subpath_clean_install,
            ssl_enabled=bool(site.ssl_enabled),
        )
    except Exception as exc:
        logger.warning("WP-CLI install_wordpress fallback: %s", exc)

    if not settings.command_dry_run and not wordpress_live.wp_path_exists(
        wp_dir, "wp-includes/version.php", linux_user, site_root
    ):
        if created_new_db and db_acc is not None:
            try:
                teardown.drop_database_record(db, db_acc)
            except Exception:
                pass
        if not subpath_clean_install:
            site.app_type = "php"
            site.nginx_rewrite_mode = "none"
        else:
            site.app_type = prev_app_type
            site.nginx_rewrite_mode = prev_rewrite_mode
        db.commit()
        raise HTTPException(
            status_code=502,
            detail="Không thể tải và khởi tạo bộ mã nguồn WordPress (thiếu wp-includes/version.php). Đã tự động hoàn tác cơ sở dữ liệu.",
        )

    # Ensure wp-config.php has the exact table_prefix, DISALLOW_FILE_EDIT, and WP_MEMORY_LIMIT
    cfg_content = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
    if not cfg_content:
        cfg_content = wordpress._render_wp_config(
            db_info["db_name"], db_info["db_user"], db_info["db_password"], table_prefix=table_prefix
        )
    else:
        cfg_content = re.sub(
            r"\$table_prefix\s*=\s*['\"][^'\"]+['\"]\s*;",
            f"$table_prefix = '{table_prefix}';",
            cfg_content,
        )
    cfg_content = _set_wp_config_constant(cfg_content, "DISALLOW_FILE_EDIT", "true")
    cfg_content = _set_wp_config_constant(cfg_content, "WP_MEMORY_LIMIT", "'256M'")
    _write_wp_file_text(linux_user, site_root, wp_dir, "wp-config.php", cfg_content, "0640")

    # Ensure WordPress core database tables exist (if install_wordpress had to fall back)
    try:
        tables = mariadb.get_database_tables_breakdown(db_info["db_name"])
        if not tables and wordpress_live.wp_path_exists(wp_dir, "wp-includes/version.php", linux_user, site_root):
            scheme = "https" if site.ssl_enabled else "http"
            install_url = f"{scheme}://{site.domain}/{subpath_clean_install}" if subpath_clean_install else f"{scheme}://{site.domain}"
            _run_wp_cli(
                linux_user,
                php_ver,
                wp_dir,
                [
                    "core", "install",
                    f"--url={install_url}",
                    f"--title={site_title}",
                    f"--admin_user={admin_user}",
                    "--prompt=admin_password",
                    f"--admin_email={admin_email}",
                    "--skip-email",
                ],
                input_data=admin_password + "\n",
                sensitive=True,
            )
            tables = mariadb.get_database_tables_breakdown(db_info["db_name"])
        if db_acc is not None and tables:
            db_acc.size_bytes = sum(int(t.get("total_bytes") or 0) for t in tables)
            db.commit()
    except Exception as exc:
        logger.warning("Post-install DB table check warning: %s", exc)

    # Update Nginx vhost for WordPress front controller (and subpath uploads PHP block if applicable)
    try:
        from app.api.websites import _rewrite_website_vhost

        if subpath_clean_install:
            rule_line = _subpath_uploads_php_rule(subpath_clean_install)
            prev_custom = site.nginx_custom or ""
            if rule_line not in prev_custom:
                site.nginx_custom = (prev_custom.rstrip("\n") + ("\n" if prev_custom.strip() else "") + rule_line + "\n")
                db.commit()
        php_socket = site_users.site_php_fpm_socket(linux_user, str(site_root), php_ver)
        eff_app_type = site.app_type if subpath_clean_install else "wordpress"
        eff_rewrite_mode = (site.nginx_rewrite_mode or "front_controller") if subpath_clean_install else "front_controller"
        _rewrite_website_vhost(
            site,
            root_path=str(site_root),
            linux_user=linux_user,
            app_type=eff_app_type,
            php_version=php_ver,
            php_fpm_socket_override=php_socket,
            document_root=site.document_root or "public_html",
            rewrite_mode=eff_rewrite_mode,
        )
    except Exception as exc:
        logger.warning("Nginx rewrite on WP install warning: %s", exc)

    # 4. Starter Set plugins/themes
    starter_plugins = list(
        _default_plugins_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root)
    )
    if payload.starter_set and payload.starter_set != "none":
        state_tmp = _load_toolkit_state()
        all_sets = [*DEFAULT_PACKAGE_SETS, *_visible_custom_sets(state_tmp, current_user)]
        chosen_set = next((s for s in all_sets if s["id"] == payload.starter_set), None)
        if chosen_set:
            for slug in chosen_set.get("plugins") or []:
                clean_slug = slug.strip().lower()
                if not WP_SLUG_RE.fullmatch(clean_slug):
                    continue
                _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "install", clean_slug, "--activate", "--force"])
                if settings.command_dry_run and not any(p["slug"].lower() == slug.lower() for p in starter_plugins):
                    starter_plugins.append({
                        "slug": slug,
                        "name": slug.replace("-", " ").title(),
                        "version": "Latest",
                        "latest_version": "Latest",
                        "update_available": False,
                        "status": "active",
                        "auto_update": True,
                    })
            for t_slug in chosen_set.get("themes") or []:
                clean_t_slug = t_slug.strip().lower()
                if not WP_SLUG_RE.fullmatch(clean_t_slug):
                    continue
                _run_wp_cli(linux_user, php_ver, wp_dir, ["theme", "install", clean_t_slug, "--force"])
            if not settings.command_dry_run:
                starter_plugins = _default_plugins_for_instance(
                    wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root
                )

    # 5. Persist instance state
    detected_wp_ver = _detect_wp_version(wp_dir, linux_user=linux_user, site_root=site_root) or "6.7.2"
    state = _load_toolkit_state()
    inst_key = str(site.id)
    state.setdefault("instances", {})[inst_key] = {
        "installed": True,
        "detached": False,
        "subpath": payload.subpath.strip(),
        "site_title": site_title,
        "site_description": payload.site_description,
        "language": payload.language or "vi",
        "wp_version": detected_wp_ver,
        "latest_wp_version": detected_wp_ver,
        "admin_user": admin_user,
        "admin_email": admin_email,
        "db_name": db_info["db_name"],
        "db_user": db_info["db_user"],
        "table_prefix": table_prefix,
        "wp_memory_limit": "256M",
        "wp_max_memory_limit": "512M",
        "wp_post_revisions": "10",
        "plugins": starter_plugins,
        "themes": _default_themes_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root),
        "security_overrides": {
            "disallow_file_edit": True,
            "permissions_strict": True,
            "keys_salts_fresh": True,
            "custom_table_prefix": table_prefix != "wp_",
            "no_default_admin_user": admin_user.lower() != "admin",
        },
        "installed_at": datetime.now(timezone.utc).isoformat(),
    }
    _save_toolkit_state(state)

    return {
        "message": f"Đã cài đặt WordPress thành công trên {site.domain}!",
        "instance": _build_instance_summary(site, db, state),
        "credentials": {
            "admin_user": admin_user,
            "admin_password": admin_password,
            "admin_email": admin_email,
            "db_name": db_info["db_name"],
            "db_user": db_info["db_user"],
        },
    }


@router.post("/instances/{website_id}/detach")
def detach_wp_instance(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {})
    inst["detached"] = True
    _save_toolkit_state(state)
    return {"message": f"Đã ngắt liên kết {site.domain} khỏi WordPress Manager (giữ nguyên toàn bộ file & database)."}


@router.post("/instances/{website_id}/remove")
def remove_wp_instance(
    website_id: int,
    drop_database: bool = Query(default=True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst_key = str(site.id)
    saved = (state.get("instances") or {}).get(inst_key) or {}
    subpath_clean = (saved.get("subpath") or "").strip().strip("/")
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, subpath_clean)

    # 1. Read wp-config.php BEFORE deleting source files so scanned sites also drop their database accurately
    cfg_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
    cfg = _parse_wp_config_details(cfg_text)
    db_acc = wordpress_live.resolve_owned_wp_database(
        db, site, cfg.get("db_name") or saved.get("db_name")
    )

    # 2. Remove managed WordPress system cron job if any
    _sync_wp_system_cron(site, linux_user, subpath_clean, enabled=False)

    # 3. Completely purge WordPress files inside public_html (or subpath) and recreate empty document_root
    wordpress_live.purge_wp_directory(
        linux_user,
        site_root,
        wp_dir,
        recreate_empty_docroot=(not bool(subpath_clean)),
    )
    if not subpath_clean:
        wordpress_live.purge_wp_snapshots_directory(linux_user, site_root)

    # 4. Drop associated MySQL Database + DatabaseAccount row simultaneously when requested (default True)
    should_drop_db = drop_database if isinstance(drop_database, bool) else True
    dropped_db_name: Optional[str] = None
    if should_drop_db and db_acc is not None:
        dropped_db_name = db_acc.db_name
        teardown.drop_database_record(db, db_acc)

    # 5. Reset Website & Nginx vhost and flush FastCGI cache
    if subpath_clean:
        rule_line = _subpath_uploads_php_rule(subpath_clean)
        legacy_rules = _legacy_subpath_uploads_php_rules(subpath_clean)
        all_known_rules = (rule_line, *legacy_rules)
        prev_custom = site.nginx_custom or ""
        if any(r in prev_custom for r in all_known_rules):
            kept = [ln for ln in prev_custom.splitlines() if ln.strip() not in all_known_rules]
            site.nginx_custom = ("\n".join(kept) + "\n") if kept else ""
    else:
        site.app_type = "php"
        site.nginx_rewrite_mode = "none"

    db.commit()

    if not settings.command_dry_run:
        try:
            from app.api.websites import _rewrite_website_vhost

            php_ver = site.php_version or "8.4"
            php_socket = site_users.site_php_fpm_socket(linux_user, str(site_root), php_ver)
            _rewrite_website_vhost(
                site,
                root_path=str(site_root),
                linux_user=linux_user,
                app_type=site.app_type or "php",
                php_version=php_ver,
                php_fpm_socket_override=php_socket,
                document_root=site.document_root or "public_html",
                rewrite_mode=site.nginx_rewrite_mode or "none",
            )
        except Exception as exc:
            logger.warning("Nginx rewrite on WP remove warning: %s", exc)
        wordpress_live.clear_nginx_fastcgi_cache()

    if isinstance(state.get("instances"), dict):
        state["instances"].pop(inst_key, None)
    _save_toolkit_state(state)

    db_msg = f" và cơ sở dữ liệu '{dropped_db_name}'" if dropped_db_name else ""
    return {
        "message": f"Đã xóa sạch mã nguồn WordPress tại {site.domain}{('/' + subpath_clean) if subpath_clean else ''}{db_msg}.",
        "dropped_database": dropped_db_name,
        "removed_path": str(wp_dir),
    }


@router.post("/instances/{website_id}/sso-login")
def create_wp_sso_login(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Generate a 90-second single-use self-deleting mu-plugin for 1-Click wp-admin SSO."""
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    saved = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, saved.get("subpath") or "")

    cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
    db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg.get("db_name") or saved.get("db_name"))
    db_meta = wordpress_live.query_wp_db_live_meta(
        db_acc.db_name if db_acc else "",
        cfg["table_prefix"] or saved.get("table_prefix") or "wp_",
        owner_id=site.owner_id,
        site_id=site.id,
        db=db,
    )

    sso_token = secrets.token_urlsafe(36)
    expires_at = int(time.time()) + 90
    admin_login = (db_meta.get("admin_user") or saved.get("admin_user") or "admin").replace("'", "")
    if not wordpress.WP_USER_RE.fullmatch(admin_login):
        admin_login = "admin"

    bypass_secret = wordpress_live.ensure_maintenance_bypass_secret(saved)
    bypass_sig = wordpress_live.maintenance_bypass_token_for_secret(bypass_secret)
    _save_toolkit_state(state)

    mu_plugin_php = (
        "<?php\n"
        "/**\n"
        " * SPanel WordPress Manager 1-Click Single-Use SSO Token\n"
        " * Automatically deletes itself immediately upon use or expiration.\n"
        " */\n"
        "if (!defined('ABSPATH')) { exit; }\n"
        "add_action('init', function () {\n"
        f"    if (time() > {expires_at}) {{\n"
        "        @unlink(__FILE__);\n"
        "        return;\n"
        "    }\n"
        "    if (!isset($_GET['spanel_sso'])) { return; }\n"
        f"    if (!hash_equals('{sso_token}', (string) $_GET['spanel_sso'])) {{\n"
        "        @unlink(__FILE__);\n"
        "        wp_die('Invalid or expired SPanel SSO token.');\n"
        "    }\n"
        "    @unlink(__FILE__);\n"
        f"    $user = get_user_by('login', '{admin_login}');\n"
        "    if (!$user) {\n"
        "        $admins = get_users(['role' => 'administrator', 'number' => 1, 'orderby' => 'ID', 'order' => 'ASC']);\n"
        "        $user = !empty($admins) ? $admins[0] : null;\n"
        "    }\n"
        "    if ($user) {\n"
        "        wp_clear_auth_cookie();\n"
        "        wp_set_current_user($user->ID);\n"
        "        wp_set_auth_cookie($user->ID, true);\n"
        f"        if ('{bypass_sig}' !== '') {{\n"
        f"            @setcookie('spanel_maint_bypass', '{bypass_sig}', time() + 43200, '/', '', is_ssl(), true);\n"
        "        }\n"
        "        wp_safe_redirect(admin_url());\n"
        "        exit;\n"
        "    }\n"
        "}, 1);\n"
    )

    _write_wp_file_text(
        linux_user,
        site_root,
        wp_dir,
        "wp-content/mu-plugins/spanel-sso-login.php",
        mu_plugin_php,
        "0640",
    )

    scheme = "https" if site.ssl_enabled else "http"
    sub = f"/{saved['subpath'].strip('/')}" if saved.get("subpath", "").strip("/") else ""
    sso_url = f"{scheme}://{site.domain}{sub}/wp-login.php?spanel_sso={urllib.parse.quote(sso_token)}"
    return {
        "sso_url": sso_url,
        "expires_in_seconds": 90,
        "admin_user": admin_login,
    }


@router.put("/instances/{website_id}/general")
def update_wp_general(
    website_id: int,
    payload: WpGeneralUpdatePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = payload.php_version or site.php_version or "8.4"
    cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
    db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
    db_name = db_acc.db_name if db_acc else ""
    table_prefix = cfg["table_prefix"] or inst.get("table_prefix") or "wp_"

    if payload.site_title is not None:
        clean_title = payload.site_title.strip()
        inst["site_title"] = clean_title
        _run_wp_cli(linux_user, php_ver, wp_dir, ["option", "update", "blogname", clean_title])
        wordpress_live.update_wp_db_option_direct(db_name, table_prefix, "blogname", clean_title, owner_id=site.owner_id, site_id=site.id, db=db)

    if payload.site_description is not None:
        clean_desc = payload.site_description.strip()
        inst["site_description"] = clean_desc
        _run_wp_cli(linux_user, php_ver, wp_dir, ["option", "update", "blogdescription", clean_desc])
        wordpress_live.update_wp_db_option_direct(db_name, table_prefix, "blogdescription", clean_desc, owner_id=site.owner_id, site_id=site.id, db=db)

    if payload.php_version and payload.php_version != site.php_version:
        site.php_version = payload.php_version
        try:
            from app.api.websites import _rewrite_website_vhost

            site_users.ensure_site_runtime(site.domain, str(site_root), site.php_version, linux_user)
            php_socket = site_users.site_php_fpm_socket(linux_user, str(site_root), site.php_version)
            _rewrite_website_vhost(
                site,
                root_path=str(site_root),
                linux_user=linux_user,
                app_type=site.app_type,
                php_version=site.php_version,
                php_fpm_socket_override=php_socket,
                document_root=site.document_root or "public_html",
                rewrite_mode=site.nginx_rewrite_mode or "front_controller",
            )
        except Exception as exc:
            logger.warning("PHP version switch warning: %s", exc)
        try:
            if not settings.command_dry_run:
                cron.retarget_php_binary(site)
        except Exception as exc:
            logger.debug("retarget_php_binary on WP general update warning: %s", exc)
        db.commit()

    if payload.admin_user:
        clean_admin = payload.admin_user.strip()
        if not wordpress.WP_USER_RE.fullmatch(clean_admin):
            raise HTTPException(status_code=400, detail="Tên tài khoản Admin WordPress không hợp lệ (3-60 ký tự chữ/số).")
        inst["admin_user"] = clean_admin
        wordpress_live.rename_wp_admin_user_direct(db_name, table_prefix, inst["admin_user"], owner_id=site.owner_id, site_id=site.id, db=db)
        inst.setdefault("security_overrides", {})["no_default_admin_user"] = inst["admin_user"].lower() != "admin"

    if payload.admin_email:
        inst["admin_email"] = payload.admin_email.strip()
        _run_wp_cli(linux_user, php_ver, wp_dir, ["option", "update", "admin_email", inst["admin_email"]])
        wordpress_live.update_wp_db_option_direct(db_name, table_prefix, "admin_email", inst["admin_email"], owner_id=site.owner_id, site_id=site.id, db=db)

    if payload.admin_password:
        if len(payload.admin_password) < 10 or "\r" in payload.admin_password or "\n" in payload.admin_password:
            raise HTTPException(status_code=400, detail="Mật khẩu mới phải có tối thiểu 10 ký tự và không chứa ký tự xuống dòng.")
        db_meta_pw = wordpress_live.query_wp_db_live_meta(
            db_name, table_prefix, owner_id=site.owner_id, site_id=site.id, db=db
        )
        target_user = (
            payload.admin_user
            or db_meta_pw.get("admin_user")
            or inst.get("admin_user")
            or "admin"
        ).strip()
        try:
            res_pw = wordpress.reset_admin_password(
                str(wp_dir),
                target_user,
                payload.admin_password,
                linux_user=linux_user,
                php_version=php_ver,
            )
            _require_wp_cli_ok(res_pw, "Đặt lại mật khẩu quản trị WordPress")
        except HTTPException:
            raise
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Không thể đặt lại mật khẩu cho tài khoản '{target_user}': {exc}",
            ) from exc

    _save_toolkit_state(state)
    return {
        "message": "Đã lưu thông tin cấu hình WordPress thành công.",
        "instance": _build_instance_summary(site, db, state),
    }


@router.put("/instances/{website_id}/toggles")
def update_wp_toggles(
    website_id: int,
    payload: WpTogglesPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    if not isinstance(state.get("instances"), dict):
        state["instances"] = {}
    if not isinstance(state["instances"].get(str(site.id)), dict):
        state["instances"][str(site.id)] = {"installed": True}
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    if not isinstance(inst.get("toggles"), dict):
        inst["toggles"] = {}
    toggles = inst.setdefault("toggles", {})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"
    config_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
    cfg = _parse_wp_config_details(config_text)
    db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg.get("db_name") or inst.get("db_name"))
    db_name = db_acc.db_name if db_acc else ""
    table_prefix = cfg["table_prefix"] or inst.get("table_prefix") or "wp_"
    config_changed = False

    if payload.search_engine_indexing is not None:
        toggles["search_engine_indexing"] = payload.search_engine_indexing
        val_str = "1" if payload.search_engine_indexing else "0"
        _run_wp_cli(
            linux_user,
            php_ver,
            wp_dir,
            ["option", "update", "blog_public", val_str],
        )
        wordpress_live.update_wp_db_option_direct(db_name, table_prefix, "blog_public", val_str, owner_id=site.owner_id, site_id=site.id, db=db)

    if payload.caching_enabled is not None:
        toggles["caching_enabled"] = payload.caching_enabled
        if config_text:
            config_text = _set_wp_config_constant(
                config_text, "WP_CACHE", "true" if payload.caching_enabled else "false"
            )
            config_changed = True
        wordpress_live.sync_wordpress_fastcgi_cache_vhost(site.domain, bool(payload.caching_enabled))
        if not payload.caching_enabled:
            _run_wp_cli(linux_user, php_ver, wp_dir, ["cache", "flush"])
            wordpress_live.clear_nginx_fastcgi_cache()

    has_maintenance_update = any(
        val is not None
        for val in (
            payload.maintenance_mode,
            payload.maintenance_title,
            payload.maintenance_message,
            payload.maintenance_bg_url,
            payload.maintenance_bg_preset,
            payload.maintenance_bg_overlay,
        )
    )
    if has_maintenance_update:
        db_meta_maint = wordpress_live.query_wp_db_live_meta(
            db_name, table_prefix, owner_id=site.owner_id, site_id=site.id, db=db
        )
        eff_site_title = db_meta_maint.get("site_title") or inst.get("site_title") or site.domain
        wordpress_live.apply_wp_maintenance_mode(
            linux_user=linux_user,
            site_root=site_root,
            wp_dir=wp_dir,
            php_ver=php_ver,
            site_title=eff_site_title,
            inst=inst,
            enabled=payload.maintenance_mode,
            title=payload.maintenance_title,
            message=payload.maintenance_message,
            bg_url=payload.maintenance_bg_url,
            bg_preset=payload.maintenance_bg_preset,
            overlay_opacity=payload.maintenance_bg_overlay,
        )

    if payload.debugging is None and (payload.debug_log is not None or payload.debug_display is not None):
        payload.debugging = bool(toggles.get("debugging", False))
    if payload.debugging is not None:
        toggles["debugging"] = payload.debugging
        if payload.debug_log is not None:
            toggles["debug_log"] = payload.debug_log
        elif payload.debugging:
            toggles["debug_log"] = True
        if payload.debug_display is not None:
            toggles["debug_display"] = payload.debug_display
        if config_text:
            config_text = _set_wp_config_constant(
                config_text, "WP_DEBUG", "true" if toggles["debugging"] else "false"
            )
            config_text = _set_wp_config_constant(
                config_text, "WP_DEBUG_LOG", "true" if toggles.get("debug_log", False) else "false"
            )
            config_text = _set_wp_config_constant(
                config_text, "WP_DEBUG_DISPLAY", "true" if toggles.get("debug_display", False) else "false"
            )
            config_changed = True

    if payload.password_protection is not None:
        try:
            wordpress_live.apply_wp_password_protection(
                linux_user=linux_user,
                site_root=site_root,
                wp_dir=wp_dir,
                enabled=bool(payload.password_protection),
                auth_user=(payload.basic_auth_user or inst.get("basic_auth_user") or inst.get("password_protection_user") or ""),
                auth_password=(payload.basic_auth_password or ""),
                saved_inst=inst,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        toggles["password_protection"] = payload.password_protection
        if payload.basic_auth_user:
            inst["basic_auth_user"] = payload.basic_auth_user.strip()

    if payload.disable_wp_cron is not None:
        toggles["disable_wp_cron"] = payload.disable_wp_cron
        if payload.cron_interval_minutes:
            inst["cron_interval_minutes"] = int(payload.cron_interval_minutes)
        if config_text:
            config_text = _set_wp_config_constant(
                config_text, "DISABLE_WP_CRON", "true" if payload.disable_wp_cron else "false"
            )
            config_changed = True
        _sync_wp_system_cron(
            site,
            linux_user,
            inst.get("subpath") or "",
            int(inst.get("cron_interval_minutes") or 15),
            enabled=bool(payload.disable_wp_cron),
        )

    if config_changed and config_text:
        _write_wp_file_text(linux_user, site_root, wp_dir, "wp-config.php", config_text, "0640")

    _save_toolkit_state(state)
    return {
        "message": "Đã cập nhật trạng thái công tắc cấu hình WordPress.",
        "instance": _build_instance_summary(site, db, state),
    }


@router.post("/instances/{website_id}/maintenance-background")
async def upload_wp_maintenance_background(
    website_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    subpath = inst.get("subpath") or ""
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, subpath)
    php_ver = site.php_version or "8.4"

    raw_bytes = await file.read(wordpress_live.MAX_MAINTENANCE_BG_BYTES + 1)
    uploaded = wordpress_live.install_maintenance_background_image(
        linux_user=linux_user,
        site_root=site_root,
        wp_dir=wp_dir,
        subpath=subpath,
        raw_bytes=raw_bytes,
        inst=inst,
    )
    wordpress_live.apply_wp_maintenance_mode(
        linux_user=linux_user,
        site_root=site_root,
        wp_dir=wp_dir,
        php_ver=php_ver,
        site_title=inst.get("site_title") or site.domain,
        inst=inst,
        enabled=None,
    )
    _save_toolkit_state(state)
    return {
        "message": "Đã tải lên và áp dụng hình nền cho trang bảo trì.",
        "bg_url": uploaded["bg_url"],
        "instance": _build_instance_summary(site, db, state),
    }


@router.delete("/instances/{website_id}/maintenance-background")
def delete_wp_maintenance_background(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    subpath = inst.get("subpath") or ""
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, subpath)
    php_ver = site.php_version or "8.4"

    wordpress_live.remove_maintenance_background_image(linux_user, site_root, wp_dir, inst)
    wordpress_live.apply_wp_maintenance_mode(
        linux_user=linux_user,
        site_root=site_root,
        wp_dir=wp_dir,
        php_ver=php_ver,
        site_title=inst.get("site_title") or site.domain,
        inst=inst,
        enabled=None,
    )
    _save_toolkit_state(state)
    return {
        "message": "Đã gỡ hình nền tùy chỉnh khỏi trang bảo trì.",
        "instance": _build_instance_summary(site, db, state),
    }


@router.get("/instances/{website_id}/debug-log")
def read_wp_debug_log(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = (state.get("instances") or {}).get(str(site.id)) or {}
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    content = _read_wp_file_text(wp_dir, "wp-content/debug.log", linux_user=linux_user, site_root=site_root)
    lines = content.splitlines()[-250:] if content else []
    return {
        "log": "\n".join(lines) if lines else "Không có lỗi nào được ghi nhận trong wp-content/debug.log.",
        "has_content": bool(lines),
    }


@router.delete("/instances/{website_id}/debug-log")
def clear_wp_debug_log(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = (state.get("instances") or {}).get(str(site.id)) or {}
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    _write_wp_file_text(linux_user, site_root, wp_dir, "wp-content/debug.log", "", "0640")
    return {"message": "Đã dọn sạch tệp wp-content/debug.log."}


# ── Plugins Management ───────────────────────────────────────────────────────

@router.get("/instances/{website_id}/plugins")
def list_instance_plugins(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"

    # Try live WP-CLI JSON output first
    res = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "list", "--format=json", "--skip-plugins", "--skip-themes"])
    raw_list = wordpress_live.extract_wp_cli_json(res.stdout) if res.returncode == 0 else None
    if isinstance(raw_list, list):
        try:
            plugins = [
                {
                    "slug": item.get("name", ""),
                    "name": item.get("title") or item.get("name", "").replace("-", " ").title(),
                    "version": item.get("version") or "1.0.0",
                    "latest_version": item.get("update_version") or item.get("version") or "1.0.0",
                    "update_available": item.get("update") == "available",
                    "status": "active" if item.get("status") in ("active", "active-network") else "inactive",
                    "auto_update": item.get("auto_update") == "on",
                }
                for item in raw_list
                if item.get("status") not in ("must-use", "dropin")
            ]
            inst["plugins"] = plugins
            _save_toolkit_state(state)
            return {"plugins": plugins}
        except Exception:
            pass

    if not settings.command_dry_run or "plugins" not in inst:
        cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
        db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
        db_meta = wordpress_live.query_wp_db_live_meta(db_acc.db_name if db_acc else (cfg["db_name"] or ""), cfg["table_prefix"] or "wp_", owner_id=site.owner_id, site_id=site.id, db=db)
        inst["plugins"] = _default_plugins_for_instance(
            wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root, db_meta=db_meta
        )
        _save_toolkit_state(state)
    return {"plugins": inst["plugins"]}


@router.post("/instances/{website_id}/plugins")
def manage_instance_plugins(
    website_id: int,
    payload: WpPluginActionPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"
    cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
    db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
    db_name = db_acc.db_name if db_acc else (cfg["db_name"] or "")
    db_meta = wordpress_live.query_wp_db_live_meta(db_name, cfg["table_prefix"] or "wp_", owner_id=site.owner_id, site_id=site.id, db=db)
    plugins: List[Dict[str, Any]] = list(
        inst.get("plugins")
        if (settings.command_dry_run and "plugins" in inst)
        else _default_plugins_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root, db_meta=db_meta)
    )

    slug = (payload.slug or "").strip()
    if slug and not WP_SLUG_RE.fullmatch(slug):
        raise HTTPException(status_code=400, detail="Plugin slug không hợp lệ.")

    act = payload.action
    msg = "Đã cập nhật trạng thái Plugin."

    if act in ("activate", "deactivate", "toggle") and slug:
        matched_plugin = next((p for p in plugins if p["slug"].lower() == slug.lower()), None)
        cur_status = matched_plugin.get("status") if matched_plugin else "inactive"
        new_status = (
            "active"
            if act == "activate"
            else "inactive"
            if act == "deactivate"
            else ("inactive" if cur_status == "active" else "active")
        )
        wp_cmd = "activate" if new_status == "active" else "deactivate"
        res_act = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", wp_cmd, slug, "--skip-plugins", "--skip-themes"])
        _require_wp_cli_ok(res_act, f"{'Kích hoạt' if new_status == 'active' else 'Vô hiệu hóa'} plugin '{slug}'")
        if matched_plugin:
            matched_plugin["status"] = new_status
        disp_name = matched_plugin["name"] if matched_plugin else slug
        msg = f"Đã {'kích hoạt' if new_status == 'active' else 'vô hiệu hóa'} plugin {disp_name}."

    elif act == "update" and slug:
        res_upd = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "update", slug, "--skip-plugins", "--skip-themes"])
        _require_wp_cli_ok(res_upd, f"Cập nhật plugin '{slug}'")
        for p in plugins:
            if p["slug"].lower() == slug.lower():
                p["version"] = p.get("latest_version") or p["version"]
                p["update_available"] = False
                msg = f"Đã cập nhật plugin {p['name']} lên phiên bản {p['version']}."
                break

    elif act == "update_all":
        res_upd_all = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "update", "--all", "--skip-plugins", "--skip-themes"])
        _require_wp_cli_ok(res_upd_all, "Cập nhật hàng loạt Plugins")
        for p in plugins:
            p["version"] = p.get("latest_version") or p["version"]
            p["update_available"] = False
        msg = "Đã cập nhật tất cả Plugins lên phiên bản mới nhất."

    elif act == "delete" and slug:
        _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "deactivate", slug, "--skip-plugins", "--skip-themes"])
        _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "delete", slug, "--skip-plugins", "--skip-themes"])
        wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, f"wp-content/plugins/{slug}")
        wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, f"wp-content/plugins/{slug}.php")
        if not settings.command_dry_run and wordpress_live.wp_path_exists(
            wp_dir, f"wp-content/plugins/{slug}", linux_user, site_root
        ):
            raise HTTPException(status_code=500, detail=f"Không thể xóa thư mục plugin '{slug}' trên đĩa.")
        plugins = [p for p in plugins if p["slug"].lower() != slug.lower()]
        msg = f"Đã gỡ bỏ hoàn toàn plugin {slug}."

    elif act == "install" and slug:
        cli_args = ["plugin", "install", slug, "--force", "--skip-plugins", "--skip-themes"]
        if payload.activate_after_install:
            cli_args.append("--activate")
        res_inst = _run_wp_cli(linux_user, php_ver, wp_dir, cli_args)
        if res_inst.returncode != 0 and not settings.command_dry_run:
            err_detail = (res_inst.stderr or res_inst.stdout or "WP-CLI install failed").strip()
            raise HTTPException(status_code=400, detail=f"Không thể cài đặt plugin '{slug}': {err_detail[:240]}")
        wporg_match = next((item for item in CURATED_WPORG_PLUGINS if item["slug"].lower() == slug.lower()), None)
        ver = wporg_match["version"] if wporg_match else "1.0.0"
        title = wporg_match["name"] if wporg_match else slug.replace("-", " ").title()
        existing = next((p for p in plugins if p["slug"].lower() == slug.lower()), None)
        if existing:
            existing["status"] = "active" if payload.activate_after_install else existing["status"]
            existing["update_available"] = False
        else:
            plugins.insert(
                0,
                {
                    "slug": slug,
                    "name": title,
                    "version": ver,
                    "latest_version": ver,
                    "update_available": False,
                    "status": "active" if payload.activate_after_install else "inactive",
                    "auto_update": True,
                },
            )
        msg = f"Đã cài đặt{' và kích hoạt' if payload.activate_after_install else ''} plugin {title}!"

    if not settings.command_dry_run:
        db_meta_after = wordpress_live.query_wp_db_live_meta(db_name, cfg["table_prefix"] or "wp_", owner_id=site.owner_id, site_id=site.id, db=db)
        plugins = _default_plugins_for_instance(
            wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root, db_meta=db_meta_after
        )
    inst["plugins"] = plugins
    inst["_plugins_dir_sig"] = _dir_mtime_sig(wp_dir / "wp-content" / "plugins")
    _save_toolkit_state(state)
    return {
        "message": msg,
        "plugins": plugins,
        "instance": _build_instance_summary(site, db, state),
    }


# ── Themes Management ────────────────────────────────────────────────────────

@router.get("/instances/{website_id}/themes")
def list_instance_themes(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"

    res = _run_wp_cli(linux_user, php_ver, wp_dir, ["theme", "list", "--format=json", "--skip-plugins", "--skip-themes"])
    raw_list = wordpress_live.extract_wp_cli_json(res.stdout) if res.returncode == 0 else None
    if isinstance(raw_list, list):
        try:
            themes = [
                {
                    "slug": item.get("name", ""),
                    "name": item.get("title") or item.get("name", "").replace("-", " ").title(),
                    "version": item.get("version") or "1.0",
                    "latest_version": item.get("update_version") or item.get("version") or "1.0",
                    "update_available": item.get("update") == "available",
                    "status": "active" if item.get("status") == "active" else "inactive",
                }
                for item in raw_list
            ]
            inst["themes"] = themes
            _save_toolkit_state(state)
            return {"themes": themes}
        except Exception:
            pass

    if not settings.command_dry_run or "themes" not in inst:
        cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
        db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
        db_meta = wordpress_live.query_wp_db_live_meta(db_acc.db_name if db_acc else (cfg["db_name"] or ""), cfg["table_prefix"] or "wp_", owner_id=site.owner_id, site_id=site.id, db=db)
        inst["themes"] = _default_themes_for_instance(
            wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root, db_meta=db_meta
        )
        _save_toolkit_state(state)
    return {"themes": inst["themes"]}


@router.post("/instances/{website_id}/themes")
def manage_instance_themes(
    website_id: int,
    payload: WpThemeActionPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"
    cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
    db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
    db_name = db_acc.db_name if db_acc else (cfg["db_name"] or "")
    table_prefix = cfg["table_prefix"] or inst.get("table_prefix") or "wp_"
    db_meta = wordpress_live.query_wp_db_live_meta(db_name, table_prefix, owner_id=site.owner_id, site_id=site.id, db=db)
    themes: List[Dict[str, Any]] = list(
        inst.get("themes")
        if (settings.command_dry_run and "themes" in inst)
        else _default_themes_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root, db_meta=db_meta)
    )

    slug = (payload.slug or "").strip()
    if slug and not WP_SLUG_RE.fullmatch(slug):
        raise HTTPException(status_code=400, detail="Theme slug không hợp lệ.")

    act = payload.action
    msg = "Đã cập nhật giao diện Theme."

    if act == "activate" and slug:
        res_th_act = _run_wp_cli(linux_user, php_ver, wp_dir, ["theme", "activate", slug, "--skip-plugins", "--skip-themes"])
        _require_wp_cli_ok(res_th_act, f"Kích hoạt giao diện '{slug}'")
        wordpress_live.update_wp_db_option_direct(db_name, table_prefix, "stylesheet", slug, owner_id=site.owner_id, site_id=site.id, db=db)
        wordpress_live.update_wp_db_option_direct(db_name, table_prefix, "template", slug, owner_id=site.owner_id, site_id=site.id, db=db)
        for th in themes:
            th["status"] = "active" if th["slug"].lower() == slug.lower() else "inactive"
        msg = f"Đã kích hoạt giao diện {slug}."

    elif act == "update" and slug:
        res_th_upd = _run_wp_cli(linux_user, php_ver, wp_dir, ["theme", "update", slug, "--skip-plugins", "--skip-themes"])
        _require_wp_cli_ok(res_th_upd, f"Cập nhật giao diện '{slug}'")
        for th in themes:
            if th["slug"].lower() == slug.lower():
                th["version"] = th.get("latest_version") or th["version"]
                th["update_available"] = False
                msg = f"Đã cập nhật giao diện {th['name']}."
                break

    elif act == "update_all":
        res_th_all = _run_wp_cli(linux_user, php_ver, wp_dir, ["theme", "update", "--all", "--skip-plugins", "--skip-themes"])
        _require_wp_cli_ok(res_th_all, "Cập nhật hàng loạt giao diện Themes")
        for th in themes:
            th["version"] = th.get("latest_version") or th["version"]
            th["update_available"] = False
        msg = "Đã cập nhật toàn bộ giao diện Themes."

    elif act == "delete" and slug:
        target = next((th for th in themes if th["slug"].lower() == slug.lower()), None)
        if target and target.get("status") == "active":
            raise HTTPException(status_code=400, detail="Không thể xóa giao diện đang được kích hoạt (Active Theme).")
        _run_wp_cli(linux_user, php_ver, wp_dir, ["theme", "delete", slug, "--skip-plugins", "--skip-themes"])
        wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, f"wp-content/themes/{slug}")
        if not settings.command_dry_run and wordpress_live.wp_path_exists(
            wp_dir, f"wp-content/themes/{slug}", linux_user, site_root
        ):
            raise HTTPException(status_code=500, detail=f"Không thể xóa thư mục giao diện '{slug}' trên đĩa.")
        themes = [th for th in themes if th["slug"].lower() != slug.lower()]
        msg = f"Đã xóa giao diện {slug}."

    elif act == "install" and slug:
        cli_args = ["theme", "install", slug, "--force", "--skip-plugins", "--skip-themes"]
        if payload.activate_after_install:
            cli_args.append("--activate")
        res_inst = _run_wp_cli(linux_user, php_ver, wp_dir, cli_args)
        if res_inst.returncode != 0 and not settings.command_dry_run:
            err_detail = (res_inst.stderr or res_inst.stdout or "WP-CLI theme install failed").strip()
            raise HTTPException(status_code=400, detail=f"Không thể cài đặt giao diện '{slug}': {err_detail[:240]}")
        wporg_match = next((item for item in CURATED_WPORG_THEMES if item["slug"].lower() == slug.lower()), None)
        ver = wporg_match["version"] if wporg_match else "1.0.0"
        title = wporg_match["name"] if wporg_match else slug.replace("-", " ").title()
        if payload.activate_after_install:
            for th in themes:
                th["status"] = "inactive"
        existing = next((th for th in themes if th["slug"].lower() == slug.lower()), None)
        if existing:
            if payload.activate_after_install:
                existing["status"] = "active"
        else:
            themes.insert(
                0,
                {
                    "slug": slug,
                    "name": title,
                    "version": ver,
                    "latest_version": ver,
                    "update_available": False,
                    "status": "active" if payload.activate_after_install else "inactive",
                },
            )
        msg = f"Đã cài đặt{' và kích hoạt' if payload.activate_after_install else ''} giao diện {title}!"

    if not settings.command_dry_run:
        db_meta_after = wordpress_live.query_wp_db_live_meta(db_name, table_prefix, owner_id=site.owner_id, site_id=site.id, db=db)
        themes = _default_themes_for_instance(
            wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root, db_meta=db_meta_after
        )
    inst["themes"] = themes
    inst["_themes_dir_sig"] = _dir_mtime_sig(wp_dir / "wp-content" / "themes")
    _save_toolkit_state(state)
    return {
        "message": msg,
        "themes": themes,
        "instance": _build_instance_summary(site, db, state),
    }


# ── WordPress.org Official Directory Search ──────────────────────────────────

@router.get("/wporg/search")
def search_wporg_directory(
    kind: str = Query(default="plugins", pattern="^(plugins|themes)$"),
    q: str = Query(default="", max_length=100),
    current_user: User = Depends(get_current_user),
):
    search_term = (q or "").strip()
    if search_term:
        try:
            if kind == "plugins":
                api_url = (
                    "https://api.wordpress.org/plugins/info/1.2/?action=query_plugins"
                    f"&request[search]={urllib.parse.quote(search_term)}&request[per_page]=12"
                )
            else:
                api_url = (
                    "https://api.wordpress.org/themes/info/1.2/?action=query_themes"
                    f"&request[search]={urllib.parse.quote(search_term)}&request[per_page]=12"
                )
            req = urllib.request.Request(api_url, headers={"User-Agent": "SPanel-WordPress-Toolkit/1.0"})
            with urllib.request.urlopen(req, timeout=4) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                raw_items = data.get("plugins" if kind == "plugins" else "themes") or []
                items = [
                    {
                        "slug": it.get("slug", ""),
                        "name": re.sub(r"<[^>]+>", "", it.get("name", "")),
                        "version": it.get("version", "1.0"),
                        "author": re.sub(r"<[^>]+>", "", str(it.get("author", ""))),
                        "rating": int(it.get("rating", 90) or 90),
                        "active_installs": int(it.get("active_installs", 0) or 0),
                        "short_description": it.get("short_description") or it.get("description", "")[:160],
                        "screenshot_url": it.get("screenshot_url") or "",
                    }
                    for it in raw_items
                    if it.get("slug")
                ]
                if items:
                    return {"items": items}
        except Exception:
            pass

    curated = CURATED_WPORG_PLUGINS if kind == "plugins" else CURATED_WPORG_THEMES
    if not search_term:
        return {"items": curated}
    low = search_term.lower()
    filtered = [
        item for item in curated if low in item["slug"].lower() or low in item["name"].lower() or low in item["short_description"].lower()
    ]
    return {"items": filtered or curated[:4]}


# ── Security Hardening & Core Integrity ──────────────────────────────────────

@router.post("/instances/{website_id}/security")
def apply_wp_security(
    website_id: int,
    payload: WpSecurityActionPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"

    if payload.action == "verify_checksums":
        res = _run_wp_cli(linux_user, php_ver, wp_dir, ["core", "verify-checksums"])
        ok = res.returncode == 0
        combined_out = "\n".join(
            part.strip() for part in (res.stdout or "", res.stderr or "") if part and part.strip()
        )
        return {
            "ok": ok,
            "verified": ok,
            "message": (
                "Đã xác minh chữ ký SHA-256 mã nguồn gốc WordPress: Tất cả tệp hệ thống đều nguyên vẹn 100%!"
                if ok
                else "CẢNH BÁO: Phát hiện tệp mã nguồn gốc WordPress không khớp chữ ký SHA-256 hoặc có tệp lạ!"
            ),
            "output": combined_out or (
                "Success: WordPress installation verifies against checksums."
                if ok
                else "Error: WordPress installation failed checksum verification."
            ),
        }

    if payload.action == "reinstall_core":
        res_reinst = _run_wp_cli(linux_user, php_ver, wp_dir, ["core", "download", "--force", "--skip-content"])
        _require_wp_cli_ok(res_reinst, "Tải lại mã nguồn gốc WordPress sạch")
        try:
            wordpress.fix_permissions(str(site_root), linux_user)
        except Exception:
            pass
        wordpress_live.clear_nginx_fastcgi_cache()
        return {
            "ok": True,
            "message": "Đã tải lại bộ mã nguồn gốc WordPress sạch (giữ nguyên 100% wp-content và Database).",
            "instance": _build_instance_summary(site, db, state),
        }

    target_ids = payload.check_ids or [c["id"] for c in SECURITY_CHECK_DEFINITIONS]
    turn_on = payload.action != "revert"
    sec_overrides = inst.setdefault("security_overrides", {})
    config_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
    cfg = _parse_wp_config_details(config_text)
    db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
    db_name = db_acc.db_name if db_acc else (cfg["db_name"] or "")
    table_prefix = cfg["table_prefix"] or inst.get("table_prefix") or "wp_"
    config_dirty = False

    for cid in target_ids:
        sec_overrides[cid] = turn_on
        if cid == "disallow_file_edit" and config_text:
            config_text = _set_wp_config_constant(config_text, "DISALLOW_FILE_EDIT", "true" if turn_on else "false")
            config_dirty = True
        elif cid == "xmlrpc_blocked":
            if turn_on:
                _write_wp_file_text(
                    linux_user,
                    site_root,
                    wp_dir,
                    "wp-content/mu-plugins/spanel-block-xmlrpc.php",
                    "<?php\nadd_filter('xmlrpc_enabled', '__return_false');\n",
                    "0644",
                )
                _write_wp_file_text(linux_user, site_root, wp_dir, ".spanel-block-xmlrpc", "1\n", "0644")
            else:
                wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, "wp-content/mu-plugins/spanel-block-xmlrpc.php")
                wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, ".spanel-block-xmlrpc")
        elif cid == "keys_salts_fresh" and turn_on:
            _run_wp_cli(linux_user, php_ver, wp_dir, ["config", "shuffle-salts"])
            refreshed = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
            if refreshed:
                config_text = refreshed
        elif cid == "permissions_strict" and turn_on:
            try:
                wordpress.fix_permissions(str(site_root), linux_user)
            except Exception:
                pass
            if config_text:
                config_dirty = True
        elif cid == "uploads_php_blocked" and turn_on:
            _write_wp_file_text(
                linux_user,
                site_root,
                wp_dir,
                "wp-content/uploads/.htaccess",
                "<Files *.php>\ndeny from all\n</Files>\n",
                "0644",
            )
            subpath_clean = (inst.get("subpath") or "").strip("/")
            if not settings.command_dry_run:
                from app.api.websites import _rewrite_website_vhost

                if subpath_clean:
                    rule_line = _subpath_uploads_php_rule(subpath_clean)
                    legacy_rules = _legacy_subpath_uploads_php_rules(subpath_clean)
                    all_known_rules = (rule_line, *legacy_rules)
                    prev_custom = site.nginx_custom or ""
                    if rule_line not in prev_custom or any(lr in prev_custom for lr in legacy_rules):
                        cleaned_lines = [
                            ln for ln in prev_custom.splitlines()
                            if ln.strip() not in all_known_rules
                        ]
                        cleaned_lines.append(rule_line)
                        next_custom = ("\n".join(cleaned_lines) + "\n").lstrip("\n")
                        try:
                            site.nginx_custom = next_custom
                            php_socket = site_users.site_php_fpm_socket(linux_user, str(site_root), php_ver)
                            _rewrite_website_vhost(
                                site,
                                root_path=str(site_root),
                                linux_user=linux_user,
                                app_type=site.app_type,
                                php_version=php_ver,
                                php_fpm_socket_override=php_socket,
                                document_root=site.document_root or "public_html",
                                rewrite_mode=site.nginx_rewrite_mode or "none",
                            )
                            db.commit()
                        except Exception as exc:
                            site.nginx_custom = prev_custom
                            db.rollback()
                            raise HTTPException(
                                status_code=500,
                                detail=f"Không thể cập nhật cấu hình Nginx vhost khi bật chặn PHP trong uploads: {exc}",
                            ) from exc
                elif site.app_type != "wordpress":
                    prev_app_type = site.app_type
                    prev_rewrite_mode = site.nginx_rewrite_mode
                    try:
                        php_socket = site_users.site_php_fpm_socket(linux_user, str(site_root), php_ver)
                        _rewrite_website_vhost(
                            site,
                            root_path=str(site_root),
                            linux_user=linux_user,
                            app_type="wordpress",
                            php_version=php_ver,
                            php_fpm_socket_override=php_socket,
                            document_root=site.document_root or "public_html",
                            rewrite_mode="front_controller",
                        )
                        site.app_type = "wordpress"
                        site.nginx_rewrite_mode = "front_controller"
                        db.commit()
                    except Exception as exc:
                        site.app_type = prev_app_type
                        site.nginx_rewrite_mode = prev_rewrite_mode
                        db.rollback()
                        raise HTTPException(
                            status_code=500,
                            detail=f"Không thể cập nhật cấu hình Nginx vhost khi bật chặn PHP trong uploads: {exc}",
                        ) from exc
        elif cid == "uploads_php_blocked" and not turn_on:
            wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, "wp-content/uploads/.htaccess")
            wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, "wp-content/uploads/.spanel-no-php")
            subpath_clean = (inst.get("subpath") or "").strip("/")
            if not settings.command_dry_run and subpath_clean:
                rule_line = _subpath_uploads_php_rule(subpath_clean)
                legacy_rules = _legacy_subpath_uploads_php_rules(subpath_clean)
                all_known_rules = (rule_line, *legacy_rules)
                prev_custom = site.nginx_custom or ""
                if any(r in prev_custom for r in all_known_rules):
                    from app.api.websites import _rewrite_website_vhost

                    kept_lines = [
                        ln for ln in prev_custom.splitlines()
                        if ln.strip() not in all_known_rules
                    ]
                    site.nginx_custom = ("\n".join(kept_lines) + "\n") if kept_lines else ""
                    try:
                        php_socket = site_users.site_php_fpm_socket(linux_user, str(site_root), php_ver)
                        _rewrite_website_vhost(
                            site,
                            root_path=str(site_root),
                            linux_user=linux_user,
                            app_type=site.app_type,
                            php_version=php_ver,
                            php_fpm_socket_override=php_socket,
                            document_root=site.document_root or "public_html",
                            rewrite_mode=site.nginx_rewrite_mode or "none",
                        )
                        db.commit()
                    except Exception:
                        site.nginx_custom = prev_custom
                        db.rollback()
        elif cid == "sensitive_files_blocked":
            if turn_on:
                wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, "readme.html")
                wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, "wp-config-sample.php")
        elif cid == "author_enum_blocked" and turn_on:
            _write_wp_file_text(
                linux_user,
                site_root,
                wp_dir,
                "wp-content/mu-plugins/spanel-block-author-scan.php",
                "<?php\nif (!is_admin() && isset($_REQUEST['author'])) { wp_safe_redirect(home_url(), 301); exit; }\n",
                "0644",
            )
        elif cid == "author_enum_blocked" and not turn_on:
            wordpress_live.delete_wp_path(linux_user, site_root, wp_dir, "wp-content/mu-plugins/spanel-block-author-scan.php")
        elif cid == "custom_table_prefix":
            if turn_on:
                if table_prefix == "wp_":
                    new_pfx = "wp_sp_"
                    if wordpress_live.rename_wp_table_prefix_direct(db_name, table_prefix, new_pfx, owner_id=site.owner_id, site_id=site.id, db=db) or settings.command_dry_run:
                        inst["prev_prefix_before_sec"] = table_prefix
                        table_prefix = new_pfx
                        inst["table_prefix"] = new_pfx
                        if config_text:
                            config_text = re.sub(r"\$table_prefix\s*=\s*['\"][^'\"]+['\"]\s*;", f"$table_prefix = '{new_pfx}';", config_text)
                            config_dirty = True
            else:
                prev_pfx = str(inst.get("prev_prefix_before_sec") or "").strip()
                if prev_pfx and WP_PREFIX_RE.fullmatch(prev_pfx) and table_prefix != prev_pfx:
                    if wordpress_live.rename_wp_table_prefix_direct(db_name, table_prefix, prev_pfx, owner_id=site.owner_id, site_id=site.id, db=db) or settings.command_dry_run:
                        table_prefix = prev_pfx
                        inst["table_prefix"] = prev_pfx
                        inst.pop("prev_prefix_before_sec", None)
                        if config_text:
                            config_text = re.sub(r"\$table_prefix\s*=\s*['\"][^'\"]+['\"]\s*;", f"$table_prefix = '{prev_pfx}';", config_text)
                            config_dirty = True
        elif cid == "no_default_admin_user" and turn_on:
            db_meta_sec = wordpress_live.query_wp_db_live_meta(
                db_name, table_prefix, owner_id=site.owner_id, site_id=site.id, db=db
            )
            cur_admin = (db_meta_sec.get("admin_user") or inst.get("admin_user") or "admin").strip()
            if cur_admin.lower() == "admin" or payload.new_admin_username:
                new_admin = (payload.new_admin_username or "wpadmin_sec").strip()
                if not wordpress.WP_USER_RE.fullmatch(new_admin) or new_admin.lower() == "admin":
                    raise HTTPException(status_code=400, detail="Tên tài khoản quản trị mới không hợp lệ.")
                wordpress_live.rename_wp_admin_user_direct(db_name, table_prefix, new_admin, owner_id=site.owner_id, site_id=site.id, db=db)
                if cur_admin.lower() == "admin":
                    inst["prev_admin_user_before_sec"] = cur_admin
                inst["admin_user"] = new_admin
        elif cid == "no_default_admin_user" and not turn_on:
            prev_admin = str(inst.get("prev_admin_user_before_sec") or "").strip()
            if prev_admin and wordpress.WP_USER_RE.fullmatch(prev_admin):
                wordpress_live.rename_wp_admin_user_direct(db_name, table_prefix, prev_admin, owner_id=site.owner_id, site_id=site.id, db=db)
                inst["admin_user"] = prev_admin
                inst.pop("prev_admin_user_before_sec", None)

    if config_dirty and config_text:
        _write_wp_file_text(linux_user, site_root, wp_dir, "wp-config.php", config_text, "0640")

    _save_toolkit_state(state)
    return {
        "message": (
            f"Đã kích hoạt {len(target_ids)} lớp bảo vệ Hardening cho {site.domain}."
            if turn_on
            else f"Đã hoàn tác {len(target_ids)} thiết lập bảo mật."
        ),
        "instance": _build_instance_summary(site, db, state),
    }


# ── Quick Tools, Clone, Sync & Snapshots ─────────────────────────────────────

@router.post("/instances/{website_id}/tools")
def execute_wp_tool(
    website_id: int,
    payload: WpToolsActionPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"
    act = payload.action

    if act == "clear_cache":
        _run_wp_cli(linux_user, php_ver, wp_dir, ["cache", "flush"])
        _run_wp_cli(linux_user, php_ver, wp_dir, ["transient", "delete", "--all"])
        wordpress_live.clear_nginx_fastcgi_cache()
        return {"message": f"Đã dọn sạch Object Cache, Transients & Nginx FastCGI Cache cho {site.domain}."}

    if act == "optimize_db":
        cfg_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
        cfg = _parse_wp_config_details(cfg_text)
        cfg_db_name = (cfg.get("db_name") or "").strip()
        db_acc = wordpress_live.resolve_owned_wp_database(
            db, site, cfg_db_name or inst.get("db_name")
        )
        # B1: Only take the direct backend fast-path when the resolved DB matches
        # DB_NAME declared in wp-config.php (or wp-config.php has no DB_NAME).
        # Otherwise fall back to WP-CLI so external/custom DBs are targeted accurately.
        db_matches_config = (
            db_acc is not None
            and bool(db_acc.db_name)
            and (not cfg_db_name or db_acc.db_name == cfg_db_name)
        )
        if db_matches_config:
            try:
                from app.services import db_backends, resource_monitor, storage_quota
                from app.services.audit import log_action

                backend = db_backends.backend_for(db_acc)
                try:
                    opt_res = backend.optimize(db_acc.db_name, repair_non_innodb=True)
                except TypeError:
                    opt_res = backend.optimize(db_acc.db_name)
                count = int((opt_res or {}).get("optimized_tables") or 0)
                try:
                    resource_monitor.collect_and_enforce_mysql_quotas(db)
                    storage_quota.forget_user_storage(db_acc.owner_id)
                    log_action(db, current_user.id, "optimize_database", db_acc.db_name)
                except Exception:
                    pass
                return {
                    "message": (
                        f"Đã tối ưu hóa (Optimize) {count} bảng cơ sở dữ liệu "
                        f"({db_acc.db_name}) của {site.domain}."
                    )
                }
            except Exception as exc:
                raise HTTPException(
                    status_code=400,
                    detail=f"Tối ưu hóa cơ sở dữ liệu WordPress thất bại: {str(exc)[:240]}",
                ) from exc
        res_opt = _run_wp_cli(linux_user, php_ver, wp_dir, ["db", "optimize"])
        _require_wp_cli_ok(res_opt, "Tối ưu hóa cơ sở dữ liệu WordPress")
        _run_wp_cli(linux_user, php_ver, wp_dir, ["db", "repair"])
        return {"message": f"Đã tối ưu hóa (Optimize) và sửa lỗi (Repair) tất cả các bảng Database của {site.domain}."}

    if act == "update_core":
        res_core = _run_wp_cli(linux_user, php_ver, wp_dir, ["core", "update"])
        _require_wp_cli_ok(res_core, "Nâng cấp WordPress Core")
        _run_wp_cli(linux_user, php_ver, wp_dir, ["core", "update-db"])
        inst["wp_version"] = _detect_wp_version(wp_dir, linux_user=linux_user, site_root=site_root) or inst.get("latest_wp_version") or "6.7.2"
        inst["latest_wp_version"] = inst["wp_version"]
        _save_toolkit_state(state)
        return {
            "message": f"Đã nâng cấp WordPress Core trên {site.domain} lên phiên bản {inst['wp_version']}.",
            "instance": _build_instance_summary(site, db, state),
        }

    if act == "search_replace":
        old_val = (payload.search_from or "").strip()
        new_val = (payload.replace_to or "").strip()
        if not old_val or not new_val:
            raise HTTPException(status_code=400, detail="Vui lòng nhập đầy đủ chuỗi cần tìm và chuỗi thay thế.")
        if old_val.startswith("-") or new_val.startswith("-"):
            raise HTTPException(status_code=400, detail="Chuỗi tìm kiếm hoặc thay thế không được bắt đầu bằng dấu '-'.")
        cli_args = ["search-replace", "--all-tables", "--precise"]
        if payload.dry_run:
            cli_args.append("--dry-run")
        cli_args.extend(["--", old_val, new_val])
        res = _run_wp_cli(linux_user, php_ver, wp_dir, cli_args)
        _require_wp_cli_ok(res, "Tìm kiếm & Thay thế chuỗi trong Database")
        return {
            "message": (
                f"Đã chạy thử (Dry-run) thay thế '{old_val}' → '{new_val}'."
                if payload.dry_run
                else f"Đã thay thế an toàn '{old_val}' → '{new_val}' trong toàn bộ Database."
            ),
            "output": (res.stdout or "Success: Replaced serialized & plain strings across tables.").strip(),
        }

    if act == "update_config":
        config_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
        if payload.wp_memory_limit:
            inst["wp_memory_limit"] = payload.wp_memory_limit.strip()
            mem_val = payload.wp_memory_limit.strip().upper()
            if not wordpress_live.WP_MEMORY_LIMIT_RE.fullmatch(mem_val):
                raise HTTPException(status_code=400, detail="WP_MEMORY_LIMIT không hợp lệ (ví dụ: 256M, 512M).")
            inst["wp_memory_limit"] = mem_val
            if config_text:
                config_text = _set_wp_config_constant(config_text, "WP_MEMORY_LIMIT", f"'{inst['wp_memory_limit']}'")
        if payload.wp_max_memory_limit:
            inst["wp_max_memory_limit"] = payload.wp_max_memory_limit.strip()
            max_mem_val = payload.wp_max_memory_limit.strip().upper()
            if not wordpress_live.WP_MEMORY_LIMIT_RE.fullmatch(max_mem_val):
                raise HTTPException(status_code=400, detail="WP_MAX_MEMORY_LIMIT không hợp lệ (ví dụ: 512M, 1024M).")
            inst["wp_max_memory_limit"] = max_mem_val
            if config_text:
                config_text = _set_wp_config_constant(
                    config_text, "WP_MAX_MEMORY_LIMIT", f"'{inst['wp_max_memory_limit']}'"
                )
        if payload.wp_post_revisions is not None:
            inst["wp_post_revisions"] = str(payload.wp_post_revisions).strip()
            rev_val = str(payload.wp_post_revisions).strip().lower()
            if not wordpress_live.WP_POST_REVISIONS_RE.fullmatch(rev_val):
                raise HTTPException(status_code=400, detail="WP_POST_REVISIONS chỉ chấp nhận true, false hoặc số nguyên 0-999.")
            inst["wp_post_revisions"] = rev_val
            if config_text:
                config_text = _set_wp_config_constant(config_text, "WP_POST_REVISIONS", inst["wp_post_revisions"])
        if config_text:
            _write_wp_file_text(linux_user, site_root, wp_dir, "wp-config.php", config_text, "0640")
        _save_toolkit_state(state)
        return {
            "message": "Đã lưu cấu hình tài nguyên wp-config.php.",
            "instance": _build_instance_summary(site, db, state),
        }

    if act == "create_snapshot":
        snap_id = f"wp-snap-{site.domain.replace('.', '-')}-{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.tar.gz"
        cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
        db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
        real_size_mb = wordpress_live.create_live_snapshot_archive(
            linux_user, site_root, wp_dir, db_acc.db_name if db_acc else (cfg["db_name"] or ""), snap_id, owner_id=site.owner_id, site_id=site.id, db=db
        )
        snaps = list(inst.get("snapshots") or [])
        snaps.insert(
            0,
            {
                "id": snap_id,
                "label": (payload.snapshot_label or "Manual Recovery Point").strip(),
                "created_at": datetime.now(timezone.utc).isoformat(),
                "size_mb": real_size_mb,
                "wp_version": inst.get("wp_version") or "6.7.2",
            },
        )
        inst["snapshots"] = snaps
        _save_toolkit_state(state)
        return {
            "message": f"Đã tạo bản sao lưu nhanh (Snapshot: {snap_id}) gồm toàn bộ mã nguồn và Database!",
            "instance": _build_instance_summary(site, db, state),
        }

    if act == "restore_snapshot":
        snap_id = (payload.snapshot_id or "").strip()
        if not snap_id:
            raise HTTPException(status_code=400, detail="Vui lòng chọn bản Snapshot cần khôi phục.")
        cfg = _parse_wp_config_details(_read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root))
        db_acc = wordpress_live.resolve_owned_wp_database(db, site, cfg)
        wordpress_live.restore_live_snapshot(
            linux_user,
            site_root,
            wp_dir,
            db_acc.db_name if db_acc else (cfg["db_name"] or ""),
            snap_id,
            inst=inst,
            owner_id=site.owner_id,
            site_id=site.id,
            php_ver=php_ver,
            db=db,
        )
        return {
            "message": f"Đã khôi phục thành công website {site.domain} về thời điểm Snapshot {snap_id}.",
            "instance": _build_instance_summary(site, db, state),
        }

    if act == "delete_snapshot":
        snap_id = (payload.snapshot_id or "").strip()
        wordpress_live.delete_live_snapshot(linux_user, site_root, inst, snap_id)
        inst["snapshots"] = [s for s in (inst.get("snapshots") or []) if s.get("id") != snap_id]
        _save_toolkit_state(state)
        return {
            "message": f"Đã xóa bản Snapshot {snap_id}.",
            "instance": _build_instance_summary(site, db, state),
        }

    if act in ("clone", "sync"):
        target_site: Optional[Website] = None
        if payload.target_website_id:
            target_site = _get_accessible_website(payload.target_website_id, db, current_user)
        elif payload.target_domain:
            target_site = db.query(Website).filter(Website.domain == payload.target_domain.strip().lower()).first()
            if target_site:
                target_site = _get_accessible_website(target_site.id, db, current_user)
        if not target_site:
            raise HTTPException(status_code=404, detail="Vui lòng chọn tên miền đích hợp lệ.")

        if act == "clone":
            from app.api.databases import enforce_user_database_limit

            has_target_db = (
                db.query(DatabaseAccount)
                .filter(
                    DatabaseAccount.website_id == target_site.id,
                    DatabaseAccount.owner_id == target_site.owner_id,
                )
                .first()
            )
            if not has_target_db:
                target_owner = db.query(User).filter(User.id == target_site.owner_id).first() or current_user
                enforce_user_database_limit(db, target_owner)

        target_subpath = (payload.target_subpath or "").strip()
        src_subpath_norm = (inst.get("subpath") or "").strip().strip("/")
        dst_subpath_norm = target_subpath.strip("/")
        if target_site.id == site.id and dst_subpath_norm == src_subpath_norm:
            raise HTTPException(
                status_code=400,
                detail="Không thể nhân bản hoặc đồng bộ đè lên chính thư mục nguồn của cùng một tên miền.",
            )
        if not payload.sync_files and not payload.sync_database:
            raise HTTPException(
                status_code=400,
                detail="Vui lòng bật ít nhất một tùy chọn đồng bộ (Mã nguồn Files hoặc Cơ sở dữ liệu Database).",
            )
        target_linux_user, target_site_root, target_wp_dir = _resolve_site_paths(target_site, db, target_subpath)
        src_cfg_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
        src_cfg = _parse_wp_config_details(src_cfg_text)
        src_db_acc = wordpress_live.resolve_owned_wp_database(db, site, src_cfg)
        wordpress_live.execute_live_clone_or_sync(
            act=act,
            site=site,
            target_site=target_site,
            db=db,
            inst=inst,
            state=state,
            linux_user=linux_user,
            site_root=site_root,
            wp_dir=wp_dir,
            php_ver=php_ver,
            target_linux_user=target_linux_user,
            target_site_root=target_site_root,
            target_wp_dir=target_wp_dir,
            target_subpath=target_subpath,
            sync_files=payload.sync_files,
            sync_database=payload.sync_database,
            src_cfg_text=src_cfg_text,
            src_db_name=src_db_acc.db_name if src_db_acc else (src_cfg["db_name"] or ""),
            src_prefix=src_cfg["table_prefix"] or inst.get("table_prefix") or "wp_",
            set_wp_config_constant_fn=_set_wp_config_constant,
        )
        _save_toolkit_state(state)

        return {
            "message": (
                f"Đã nhân bản (Clone) toàn bộ mã nguồn + Database từ {site.domain} sang {target_site.domain} và cập nhật siteurl tự động!"
                if act == "clone"
                else f"Đã đồng bộ dữ liệu (Sync) từ {site.domain} sang {target_site.domain} thành công!"
            ),
            "target_instance": _build_instance_summary(target_site, db, state),
        }

    raise HTTPException(status_code=400, detail=f"Unsupported WordPress tool action: {act}")


# ── Package Sets (Plugin & Theme Bundles) ────────────────────────────────────

@router.post("/sets")
def create_package_set(
    payload: WpPackageSetCreatePayload,
    current_user: User = Depends(get_current_user),
):
    _require_end_user_wp_access(current_user)
    name = (payload.name or "").strip()
    if not name:
        raise HTTPException(status_code=400, detail="Vui lòng nhập tên Bộ cài đặt (Package Set).")
    plugin_slugs = [s.strip().lower() for s in payload.plugins if s.strip()]
    theme_slugs = [s.strip().lower() for s in payload.themes if s.strip()]
    for s in [*plugin_slugs, *theme_slugs]:
        if not WP_SLUG_RE.fullmatch(s):
            raise HTTPException(status_code=400, detail=f"Slug '{s}' không hợp lệ.")
    state = _load_toolkit_state()
    custom_sets = list(state.get("custom_sets") or [])
    new_set = {
        "id": f"custom_{secrets.token_hex(4)}",
        "name": name,
        "description": payload.description.strip(),
        "is_builtin": False,
        "owner_id": current_user.id,
        "plugins": [s.strip() for s in payload.plugins if s.strip()],
        "themes": [s.strip() for s in payload.themes if s.strip()],
    }
    new_set["plugins"] = plugin_slugs
    new_set["themes"] = theme_slugs
    custom_sets.append(new_set)
    state["custom_sets"] = custom_sets
    _save_toolkit_state(state)
    custom_sets = _visible_custom_sets(state, current_user)
    return {
        "message": f"Đã tạo bộ cài mẫu '{name}'.",
        "sets": [*DEFAULT_PACKAGE_SETS, *custom_sets],
    }


@router.delete("/sets/{set_id}")
def delete_package_set(
    set_id: str,
    current_user: User = Depends(get_current_user),
):
    _require_end_user_wp_access(current_user)
    state = _load_toolkit_state()
    raw_sets = list(state.get("custom_sets") or [])
    target_set = next((s for s in raw_sets if s.get("id") == set_id), None)
    if not target_set:
        raise HTTPException(status_code=404, detail="Không tìm thấy Bộ cài mẫu.")
    if current_user.role != "admin" and target_set.get("owner_id") != current_user.id:
        raise HTTPException(status_code=403, detail="Không có quyền xóa Bộ cài mẫu này.")
    custom_sets = [s for s in (state.get("custom_sets") or []) if s.get("id") != set_id]
    state["custom_sets"] = custom_sets
    _save_toolkit_state(state)
    custom_sets = _visible_custom_sets(state, current_user)
    return {
        "message": "Đã xóa bộ cài mẫu.",
        "sets": [*DEFAULT_PACKAGE_SETS, *custom_sets],
    }


@router.post("/sets/apply")
def apply_package_set(
    payload: WpApplySetPayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _require_end_user_wp_access(current_user)
    state = _load_toolkit_state()
    all_sets = [*DEFAULT_PACKAGE_SETS, *(state.get("custom_sets") or [])]
    all_sets = [*DEFAULT_PACKAGE_SETS, *_visible_custom_sets(state, current_user)]
    chosen = next((s for s in all_sets if s.get("id") == payload.set_id), None)
    if not chosen:
        raise HTTPException(status_code=404, detail="Không tìm thấy Bộ cài mẫu.")

    if not payload.website_ids:
        raise HTTPException(status_code=400, detail="Vui lòng chọn ít nhất một website WordPress để áp dụng Bộ cài mẫu.")

    applied = 0
    failed_items: List[str] = []
    for wid in payload.website_ids:
        site = _get_accessible_website(wid, db, current_user)
        inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
        linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
        php_ver = site.php_version or "8.4"
        plugins = list(inst.get("plugins") or _default_plugins_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root))
        themes = list(inst.get("themes") or _default_themes_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root))

        for p_slug in chosen.get("plugins") or []:
            clean_p = p_slug.strip().lower()
            if not WP_SLUG_RE.fullmatch(clean_p):
                continue
            res_p = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "install", clean_p, "--activate", "--force"])
            if not settings.command_dry_run and res_p.returncode != 0:
                failed_items.append(f"{site.domain}:{clean_p}")
            if settings.command_dry_run and not any(p["slug"].lower() == clean_p for p in plugins):
                plugins.append({
                    "slug": clean_p,
                    "name": clean_p.replace("-", " ").title(),
                    "version": "Latest",
                    "latest_version": "Latest",
                    "update_available": False,
                    "status": "active",
                    "auto_update": True,
                })
        for t_slug in chosen.get("themes") or []:
            clean_t = t_slug.strip().lower()
            if not WP_SLUG_RE.fullmatch(clean_t):
                continue
            res_t = _run_wp_cli(linux_user, php_ver, wp_dir, ["theme", "install", clean_t, "--force"])
            if not settings.command_dry_run and res_t.returncode != 0:
                failed_items.append(f"{site.domain}:{clean_t}")
            if settings.command_dry_run and not any(th["slug"].lower() == clean_t for th in themes):
                themes.append({
                    "slug": clean_t,
                    "name": clean_t.replace("-", " ").title(),
                    "version": "Latest",
                    "latest_version": "Latest",
                    "update_available": False,
                    "status": "inactive",
                })
        if not settings.command_dry_run:
            plugins = _default_plugins_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root)
            themes = _default_themes_for_instance(wp_dir, linux_user=linux_user, php_version=php_ver, site_root=site_root)
        inst["plugins"] = plugins
        inst["themes"] = themes
        applied += 1

    _save_toolkit_state(state)
    if failed_items and applied > 0:
        return {
            "message": (
                f"Đã áp dụng bộ gói '{chosen['name']}' cho {applied} website, "
                f"tuy nhiên có {len(failed_items)} gói không tải được ({', '.join(failed_items[:4])})."
            ),
            "failed_items": failed_items,
        }
    return {
        "message": f"Đã cài đặt bộ gói '{chosen['name']}' cho {applied} website WordPress!",
    }


class WpRedisTogglePayload(BaseModel):
    enabled: bool = True
    use_unix_socket: bool = True


_WP_REDIS_BLOCK_BEGIN = wordpress_live.WP_REDIS_BLOCK_BEGIN
_WP_REDIS_BLOCK_END = wordpress_live.WP_REDIS_BLOCK_END


def _php_single_quoted(val: str) -> str:
    return "'" + str(val).replace("\\", "\\\\").replace("'", "\\'") + "'"


def _render_wp_redis_block(constants: Dict[str, Any]) -> str:
    lines = [_WP_REDIS_BLOCK_BEGIN]
    for key, val in constants.items():
        if isinstance(val, bool):
            php_val = "true" if val else "false"
        elif isinstance(val, int):
            php_val = str(val)
        elif isinstance(val, list):
            items = ", ".join(_php_single_quoted(x) for x in val)
            php_val = f"[{items}]"
        else:
            php_val = _php_single_quoted(str(val))
        lines.append(f"if (!defined('{key}')) {{ define('{key}', {php_val}); }}")
    lines.append(_WP_REDIS_BLOCK_END)
    return "\n".join(lines)


def _strip_wp_redis_block(wp_config_text: str) -> str:
    return wordpress_live.strip_wp_redis_block(wp_config_text)


def _apply_wp_redis_block(wp_config_text: str, block: str) -> str:
    return wordpress_live.apply_wp_redis_block(wp_config_text, block)


def _parse_wp_redis_status_from_config(wp_config_text: str) -> tuple[bool, str, str, str]:
    """Return (configured, mode, socket_path, prefix) from SPanel's managed wp-config.php block."""
    if not wp_config_text or _WP_REDIS_BLOCK_BEGIN not in wp_config_text:
        return False, "disabled", "", ""
    m_block = re.search(
        re.escape(_WP_REDIS_BLOCK_BEGIN) + r"(.*?)" + re.escape(_WP_REDIS_BLOCK_END),
        wp_config_text,
        re.DOTALL,
    )
    if not m_block:
        return False, "disabled", "", ""
    body = m_block.group(1)
    m_scheme = re.search(r"define\('WP_REDIS_SCHEME',\s*'([^']+)'\)", body)
    m_path = re.search(r"define\('WP_REDIS_PATH',\s*'([^']+)'\)", body)
    m_prefix = re.search(r"define\('WP_REDIS_PREFIX',\s*'([^']+)'\)", body)
    scheme = (m_scheme.group(1) if m_scheme else "").strip().lower()
    mode = "unix_socket" if scheme == "unix" else ("acl" if scheme == "tcp" else "configured")
    return True, mode, (m_path.group(1) if m_path else ""), (m_prefix.group(1) if m_prefix else "")


@router.get("/{website_id}/redis-object-cache")
def get_wordpress_redis_object_cache_status(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Inspect isolated Per-User Redis Object Cache state for a WordPress site."""
    from app.services import pg_redis as pg_redis_svc

    site = _get_accessible_website(website_id, db, current_user)
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db)
    site_owner = db.query(User).filter(User.id == site.owner_id).first()
    owner_username = site_owner.username if site_owner else linux_user

    caps = pg_redis_svc.capabilities()
    user_socket = pg_redis_svc.get_user_redis_socket(site.owner_id, owner_username=owner_username)
    user_acl = pg_redis_svc.get_user_redis_acl(site.owner_id, owner_username=owner_username)

    configured = False
    mode = "disabled"
    socket_path = user_socket.get("socket_path", "") if isinstance(user_socket, dict) else f"/home/{linux_user}/.redis/redis.sock"
    prefix = wordpress_live.wp_redis_prefix_for(site.id, site.domain)
    dropin_exists = False

    if not settings.command_dry_run:
        existing_cfg = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
        configured, parsed_mode, parsed_sock, parsed_prefix = _parse_wp_redis_status_from_config(existing_cfg)
        if configured:
            mode = parsed_mode
            if parsed_sock:
                socket_path = parsed_sock
            if parsed_prefix:
                prefix = parsed_prefix
        dropin_exists = wordpress_live.wp_path_exists(
            wp_dir,
            "wp-content/object-cache.php",
            linux_user=linux_user,
            site_root=site_root,
        )

    return {
        "enabled": bool(configured and (dropin_exists or settings.command_dry_run)),
        "wp_config_configured": configured,
        "object_cache_dropin": dropin_exists,
        "domain": site.domain,
        "mode": mode if configured else "disabled",
        "socket_path": socket_path,
        "prefix": prefix,
        "redis_installed": bool(caps.get("redis_installed")),
        "user_socket_active": bool(user_socket),
        "user_acl_active": bool(user_acl),
    }


@router.post("/{website_id}/redis-object-cache")
def toggle_wordpress_redis_object_cache(
    website_id: int,
    payload: WpRedisTogglePayload,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Enable or disable isolated Per-User Redis Object Cache for a WordPress site (PR-15 / R25)."""
    from app.services import pg_redis as pg_redis_svc

    site = _get_accessible_website(website_id, db, current_user)
    linux_user, site_root, wp_dir = _resolve_site_paths(site, db)
    site_owner = db.query(User).filter(User.id == site.owner_id).first()
    owner_username = site_owner.username if site_owner else linux_user
    php_ver = site.php_version or "8.3"

    if not payload.enabled:
        wordpress_live.disable_wp_redis_object_cache_safe(linux_user, site_root, wp_dir, php_ver)
        return {"enabled": False, "domain": site.domain, "mode": "disabled"}

    if payload.use_unix_socket:
        try:
            cfg = pg_redis_svc.provision_user_redis_socket(
                owner_id=site.owner_id,
                linux_user=linux_user,
                owner_username=owner_username,
                memory_mb=None,
            )
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=500, detail=f"Failed to start per-user Redis socket: {exc}") from exc
        site_prefix = wordpress_live.wp_redis_prefix_for(site.id, site.domain)
        constants: Dict[str, Any] = {
            "WP_REDIS_SCHEME": "unix",
            "WP_REDIS_PATH": cfg["socket_path"],
            "WP_REDIS_PREFIX": site_prefix,
            "WP_CACHE_KEY_SALT": site_prefix,
            "WP_CACHE": True,
        }
    else:
        try:
            cfg = pg_redis_svc.provision_user_redis_acl(
                owner_id=site.owner_id,
                owner_username=owner_username,
                rotate=False,
            )
        except (ValueError, RuntimeError) as exc:
            raise HTTPException(status_code=500, detail=f"Failed to configure per-user Redis ACL: {exc}") from exc
        site_prefix = wordpress_live.wp_redis_prefix_for(
            site.id, site.domain, acl_prefix=cfg["key_prefix"]
        )
        constants = {
            "WP_REDIS_SCHEME": "tcp",
            "WP_REDIS_HOST": cfg["host"],
            "WP_REDIS_PORT": int(cfg["port"]),
            "WP_REDIS_PASSWORD": [cfg["redis_username"], cfg["password"]],
            "WP_REDIS_PREFIX": site_prefix,
            "WP_CACHE_KEY_SALT": site_prefix,
            "WP_CACHE": True,
        }

    # Write constants via stdin into wp-config.php (never pass Redis password in wp-cli argv).
    if not settings.command_dry_run:
        existing_cfg = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
        if not existing_cfg:
            raise HTTPException(status_code=400, detail="wp-config.php not found in WordPress directory.")
        updated_cfg = _apply_wp_redis_block(existing_cfg, _render_wp_redis_block(constants))
        _write_wp_file_text(linux_user, site_root, wp_dir, "wp-config.php", updated_cfg, mode="0640")
        chk = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "is-installed", "redis-cache"])
        if chk.returncode == 0:
            act = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "activate", "redis-cache"])
        else:
            act = _run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "install", "redis-cache", "--activate"])
        if act.returncode != 0:
            err = (act.stderr or act.stdout or "Failed to activate redis-cache plugin").strip()[-300:]
            raise HTTPException(status_code=500, detail=f"Redis Object Cache plugin error: {err}")
        # Plugin-registered `wp redis enable` requires plugins to be loaded (skip_plugins=False).
        en = _run_wp_cli(linux_user, php_ver, wp_dir, ["redis", "enable"], skip_plugins=False)
        if en.returncode != 0:
            en = _run_wp_cli(linux_user, php_ver, wp_dir, ["redis", "enable", "--force"], skip_plugins=False)
        if en.returncode != 0:
            err = (en.stderr or en.stdout or "Failed to enable Redis object cache drop-in").strip()[-300:]
            raise HTTPException(status_code=500, detail=f"Failed to enable Redis Object Cache: {err}")

    return {
        "enabled": True,
        "domain": site.domain,
        "mode": "unix_socket" if payload.use_unix_socket else "acl",
        "socket_path": cfg.get("socket_path", ""),
        "prefix": constants["WP_REDIS_PREFIX"],
    }


# ── PR-20 / R26: WordPress Staging & Push-to-Live 1-Click ────────────────────

_STAGING_SUBPATH_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,31}$")
_RESERVED_STAGING_SUBPATHS = frozenset(
    {
        "wp-admin",
        "wp-content",
        "wp-includes",
        "cgi-bin",
        "well-known",
        "acme-challenge",
        "public_html",
        "wp-snapshots",
    }
)


class WpStagingCreatePayload(BaseModel):
    subpath: str = Field(default="staging", min_length=2, max_length=32)
    target_website_id: Optional[int] = None
    disable_indexing: bool = True
    label: str = Field(default="Staging", max_length=64)


class WpStagingPushPayload(BaseModel):
    sync_files: bool = True
    sync_database: bool = True
    create_backup_snapshot: bool = True


def _staging_url(target_site: Website, subpath: str) -> str:
    scheme = "https" if target_site.ssl_enabled else "http"
    clean = subpath.strip("/")
    return f"{scheme}://{target_site.domain}/{clean}" if clean else f"{scheme}://{target_site.domain}"


def _validate_staging_subpath(raw_subpath: str) -> str:
    cleaned = (raw_subpath or "staging").strip().strip("/").lower()
    if cleaned.startswith(".") or not _STAGING_SUBPATH_RE.fullmatch(cleaned):
        raise HTTPException(
            status_code=400,
            detail="Staging subpath must be 2-32 lowercase letters, digits, hyphens, or underscores (no leading dot).",
        )
    if cleaned in _RESERVED_STAGING_SUBPATHS:
        raise HTTPException(
            status_code=400,
            detail=f"Staging subpath '{cleaned}' is reserved and cannot be used.",
        )
    return cleaned


@router.get("/instances/{website_id}/staging")
def get_wordpress_staging(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = (state.get("instances") or {}).get(str(site.id)) or {}
    staging = inst.get("staging")
    if not isinstance(staging, dict) or not staging.get("active"):
        return {"exists": False, "domain": site.domain, "staging": None}
    return {"exists": True, "domain": site.domain, "staging": dict(staging)}


@router.post("/instances/{website_id}/staging")
def create_wordpress_staging(
    website_id: int,
    payload: WpStagingCreatePayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PR-20 / R26: Clone a live WordPress site into an isolated staging subpath or subdomain."""
    from app.services import job_queue, storage_quota

    site = _get_accessible_website(website_id, db, current_user)
    staging_owner = db.query(User).filter(User.id == site.owner_id).first() or current_user
    if not is_admin_role(getattr(staging_owner, "role", None)):
        storage_quota.enforce_user_storage_quota(db, staging_owner)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})

    # X7: Reject creating a second staging while one is already active.
    existing_staging = inst.get("staging")
    if isinstance(existing_staging, dict) and existing_staging.get("active"):
        raise HTTPException(
            status_code=409,
            detail="An active staging environment already exists for this website. Delete it before creating a new one.",
        )

    linux_user, site_root, wp_dir = _resolve_site_paths(site, db, inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"

    target_site = site
    if payload.target_website_id is not None:
        target_site = _get_accessible_website(payload.target_website_id, db, current_user)
        if target_site.id == site.id:
            target_subpath = _validate_staging_subpath(payload.subpath)
        else:
            target_subpath = ""
    else:
        target_subpath = _validate_staging_subpath(payload.subpath)

    src_subpath_norm = (inst.get("subpath") or "").strip().strip("/")
    if target_site.id == site.id and target_subpath == src_subpath_norm:
        raise HTTPException(status_code=400, detail="Staging destination cannot overwrite the live directory.")

    target_linux_user, target_site_root, target_wp_dir = _resolve_site_paths(target_site, db, target_subpath)

    # X7 & P3-7: Refuse to overwrite an existing directory (colocated) or non-empty site (cross-site).
    if target_site.id == site.id:
        if (
            wordpress_live.wp_path_exists(
                wp_dir,
                target_subpath,
                linux_user=target_linux_user,
                site_root=target_site_root,
            )
            or target_wp_dir.exists()
        ):
            raise HTTPException(
                status_code=409,
                detail=f"Destination directory '{target_subpath}' already exists. Choose a different staging subpath.",
            )
    else:
        has_existing_wp = wordpress_live.wp_path_exists(
            target_wp_dir,
            "wp-config.php",
            linux_user=target_linux_user,
            site_root=target_site_root,
        )
        non_placeholder_entries: List[str] = []
        if not has_existing_wp and target_wp_dir.is_dir():
            try:
                non_placeholder_entries = [
                    p.name
                    for p in target_wp_dir.iterdir()
                    if p.name not in {"index.html", ".well-known", "cgi-bin"}
                ]
            except OSError:
                non_placeholder_entries = []
        if has_existing_wp or non_placeholder_entries:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Target website '{target_site.domain}' already contains files or an existing WordPress installation. "
                    "Use an empty domain or subdomain for cross-site staging."
                ),
            )

    src_cfg_text = _read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
    src_cfg = _parse_wp_config_details(src_cfg_text)
    src_db_acc = wordpress_live.resolve_owned_wp_database(db, site, src_cfg)
    src_db_name = src_db_acc.db_name if src_db_acc else (src_cfg["db_name"] or "")
    same_site = target_site.id == site.id

    with job_queue.track_job(
        "wp_staging_create",
        f"WordPress Staging Create ({site.domain})",
        owner_id=current_user.id,
        owner_username=current_user.username,
    ):
        clone_res = wordpress_live.execute_live_clone_or_sync(
            act="clone",
            site=site,
            target_site=target_site,
            db=db,
            inst=inst,
            state=state,
            linux_user=linux_user,
            site_root=site_root,
            wp_dir=wp_dir,
            php_ver=php_ver,
            target_linux_user=target_linux_user,
            target_site_root=target_site_root,
            target_wp_dir=target_wp_dir,
            target_subpath=target_subpath,
            sync_files=True,
            sync_database=True,
            src_cfg_text=src_cfg_text,
            src_db_name=src_db_name,
            src_prefix=src_cfg["table_prefix"] or inst.get("table_prefix") or "wp_",
            set_wp_config_constant_fn=_set_wp_config_constant,
            force_new_db=True,
            exclude_rel_paths=[target_subpath] if same_site and target_subpath else None,
            update_target_instance=not same_site,
        )
        if payload.disable_indexing and not settings.command_dry_run:
            _run_wp_cli(target_linux_user, php_ver, target_wp_dir, ["option", "update", "blog_public", "0"])

    staging_meta = {
        "active": True,
        "label": (payload.label or "Staging").strip(),
        "target_website_id": target_site.id,
        "target_domain": target_site.domain,
        "subpath": target_subpath,
        "url": _staging_url(target_site, target_subpath),
        "db_name": (clone_res or {}).get("db_name") or "",
        "db_user": (clone_res or {}).get("db_user") or "",
        "disable_indexing": bool(payload.disable_indexing),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "last_pushed_at": None,
        "last_pre_push_snapshot": None,
    }
    cloned_target_inst = (state.get("instances") or {}).get(str(target_site.id)) if not same_site else None

    def _commit_staging_create(fresh_state: Dict[str, Any]) -> None:
        fresh_insts = fresh_state.setdefault("instances", {})
        fresh_live = fresh_insts.setdefault(str(site.id), {"installed": True})
        fresh_live["staging"] = staging_meta
        if not same_site and isinstance(cloned_target_inst, dict):
            fresh_insts[str(target_site.id)] = cloned_target_inst

    _update_toolkit_state_atomic(_commit_staging_create)
    log_action(db, current_user.id, "wp_staging_create", site.domain, staging_meta["url"], request=request)
    return {"exists": True, "domain": site.domain, "staging": staging_meta}


@router.post("/instances/{website_id}/staging/push-to-live")
def push_wordpress_staging_to_live(
    website_id: int,
    payload: WpStagingPushPayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PR-20 / R26: Push staging changes to production with verified pre-push snapshot and cache purge."""
    from app.services import job_queue, nginx as nginx_svc

    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
    staging = inst.get("staging")
    if not isinstance(staging, dict) or not staging.get("active"):
        raise HTTPException(status_code=404, detail="No active staging environment exists for this website.")
    if not payload.sync_files and not payload.sync_database:
        raise HTTPException(status_code=400, detail="Select at least Files or Database to push to live.")

    staging_site = _get_accessible_website(int(staging["target_website_id"]), db, current_user)
    staging_subpath = str(staging.get("subpath") or "")
    live_subpath = str(inst.get("subpath") or "")
    php_ver = site.php_version or "8.4"
    same_site = staging_site.id == site.id

    live_linux_user, live_site_root, live_wp_dir = _resolve_site_paths(site, db, live_subpath)
    stg_linux_user, stg_site_root, stg_wp_dir = _resolve_site_paths(staging_site, db, staging_subpath)

    live_cfg = _parse_wp_config_details(
        _read_wp_file_text(live_wp_dir, "wp-config.php", linux_user=live_linux_user, site_root=live_site_root)
    )
    live_db_acc = wordpress_live.resolve_owned_wp_database(db, site, live_cfg)
    live_db_name = live_db_acc.db_name if live_db_acc else (live_cfg["db_name"] or "")

    # Y18: Preserve the live site's original blog_public setting instead of forcing 1.
    orig_live_blog_public: Optional[str] = None
    if payload.sync_database and not settings.command_dry_run:
        res_bp = _run_wp_cli(live_linux_user, php_ver, live_wp_dir, ["option", "get", "blog_public"], check=False)
        if getattr(res_bp, "returncode", 1) == 0:
            val = (res_bp.stdout or "").strip()
            if val in {"0", "1"}:
                orig_live_blog_public = val

    pre_push_snap_id: Optional[str] = None
    with job_queue.track_job(
        "wp_staging_push",
        f"WordPress Push-to-Live ({site.domain})",
        owner_id=current_user.id,
        owner_username=current_user.username,
    ):
        new_snap_entry: Optional[Dict[str, Any]] = None
        if payload.create_backup_snapshot:
            pre_push_snap_id = (
                f"wp-prepush-{site.domain.replace('.', '-')}-"
                f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}.tar.gz"
            )
            snap_mb = wordpress_live.create_live_snapshot_archive(
                live_linux_user,
                live_site_root,
                live_wp_dir,
                live_db_name,
                pre_push_snap_id,
                owner_id=site.owner_id,
                site_id=site.id,
                php_ver=php_ver,
                db=db,
                require_db_dump=bool(payload.sync_database),
                exclude_rel_paths=[staging_subpath] if same_site and staging_subpath else None,
            )
            new_snap_entry = {
                "id": pre_push_snap_id,
                "label": "Auto Pre-Push Recovery Point",
                "created_at": datetime.now(timezone.utc).isoformat(),
                "size_mb": snap_mb,
                "wp_version": inst.get("wp_version") or "6.7.2",
            }

        stg_cfg_text = _read_wp_file_text(stg_wp_dir, "wp-config.php", linux_user=stg_linux_user, site_root=stg_site_root)
        stg_cfg = _parse_wp_config_details(stg_cfg_text)
        stg_db_acc = wordpress_live.resolve_owned_wp_database(db, staging_site, stg_cfg)
        stg_db_name = str(staging.get("db_name") or (stg_db_acc.db_name if stg_db_acc else "") or (stg_cfg["db_name"] or ""))
        stg_url = str(staging.get("url") or _staging_url(staging_site, staging_subpath))

        wordpress_live.execute_live_clone_or_sync(
            act="sync",
            site=staging_site,
            target_site=site,
            db=db,
            inst=inst,
            state=state,
            linux_user=stg_linux_user,
            site_root=stg_site_root,
            wp_dir=stg_wp_dir,
            php_ver=php_ver,
            target_linux_user=live_linux_user,
            target_site_root=live_site_root,
            target_wp_dir=live_wp_dir,
            target_subpath=live_subpath,
            sync_files=payload.sync_files,
            sync_database=payload.sync_database,
            src_cfg_text=stg_cfg_text,
            src_db_name=stg_db_name,
            src_prefix=stg_cfg["table_prefix"] or inst.get("table_prefix") or "wp_",
            set_wp_config_constant_fn=_set_wp_config_constant,
            target_db_name_override=live_db_name or None,
            source_url_override=stg_url,
            update_target_instance=False,
        )

        if not settings.command_dry_run:
            if payload.sync_database and orig_live_blog_public is not None:
                _run_wp_cli(live_linux_user, php_ver, live_wp_dir, ["option", "update", "blog_public", orig_live_blog_public])
            _run_wp_cli(live_linux_user, php_ver, live_wp_dir, ["cache", "flush"])
        aliases = [a.domain for a in (getattr(site, "aliases", None) or []) if getattr(a, "domain", None)]
        nginx_svc.purge_site_fastcgi_cache(site.domain, aliases=aliases)

    pushed_at = datetime.now(timezone.utc).isoformat()
    staging["last_pushed_at"] = pushed_at
    staging["last_pre_push_snapshot"] = pre_push_snap_id

    def _commit_staging_push(fresh_state: Dict[str, Any]) -> None:
        fresh_live = fresh_state.setdefault("instances", {}).setdefault(str(site.id), {"installed": True})
        fresh_stg = fresh_live.get("staging") if isinstance(fresh_live.get("staging"), dict) else dict(staging)
        fresh_stg["last_pushed_at"] = pushed_at
        fresh_stg["last_pre_push_snapshot"] = pre_push_snap_id
        fresh_live["staging"] = fresh_stg
        if new_snap_entry is not None:
            fresh_snaps = list(fresh_live.get("snapshots") or [])
            fresh_snaps.insert(0, new_snap_entry)
            fresh_live["snapshots"] = fresh_snaps

    _update_toolkit_state_atomic(_commit_staging_push)
    log_action(
        db,
        current_user.id,
        "wp_staging_push_to_live",
        site.domain,
        f"files={payload.sync_files} db={payload.sync_database} snapshot={pre_push_snap_id or 'none'}",
        request=request,
    )
    return {
        "pushed": True,
        "domain": site.domain,
        "pre_push_snapshot": pre_push_snap_id,
        "staging": staging,
    }


@router.delete("/instances/{website_id}/staging")
def delete_wordpress_staging(
    website_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PR-20 / R26: Delete staging directory via rm-site, drop staging DB, and clean toolkit state."""
    site = _get_accessible_website(website_id, db, current_user)
    state = _load_toolkit_state()
    inst = (state.get("instances") or {}).get(str(site.id))
    staging = (inst or {}).get("staging")
    if not isinstance(staging, dict) or not staging.get("active"):
        return {"deleted": False, "domain": site.domain}

    target_site_id = int(staging.get("target_website_id") or site.id)
    staging_subpath = str(staging.get("subpath") or "").strip("/")

    # Determine live site's DB name so we can strictly guarantee we never drop the live DB.
    live_linux_user, live_site_root, live_wp_dir = _resolve_site_paths(site, db, str(inst.get("subpath") or ""))
    live_cfg = _parse_wp_config_details(
        _read_wp_file_text(live_wp_dir, "wp-config.php", linux_user=live_linux_user, site_root=live_site_root)
    )
    live_db_name = str(live_cfg.get("db_name") or inst.get("db_name") or "").strip()

    # X5 & P3-7: Properly purge staging directory via purge_wp_directory (rm-site, checked).
    if staging_subpath and target_site_id == site.id and _STAGING_SUBPATH_RE.fullmatch(staging_subpath):
        linux_user, site_root, stg_dir = _resolve_site_paths(site, db, staging_subpath)
        wordpress_live.purge_wp_directory(
            linux_user,
            site_root,
            stg_dir,
            recreate_empty_docroot=False,
        )
        # Z7: Remove the colocated staging subpath location block from the live vhost.
        try:
            from app.api.websites import _rewrite_website_vhost

            _rewrite_website_vhost(site, wp_staging_subpaths=[])
        except Exception:
            pass
    elif target_site_id != site.id:
        # P3-7: Purge cross-site staging files so deleting staging never leaves broken WP files
        # pointing at the dropped staging database.
        cross_site = db.query(Website).filter(Website.id == target_site_id).first()
        if cross_site is not None and (cross_site.owner_id == site.owner_id or current_user.role == "admin"):
            cross_user, cross_root, cross_wp_dir = _resolve_site_paths(cross_site, db, "")
            wordpress_live.purge_wp_directory(
                cross_user,
                cross_root,
                cross_wp_dir,
                recreate_empty_docroot=True,
            )

    # X5 & P3-6: Drop dedicated staging database & DatabaseAccount via wordpress_live (never drop live DB).
    wordpress_live.drop_staging_database(
        db,
        owner_id=site.owner_id,
        staging_db_name=str(staging.get("db_name") or ""),
        live_db_name=live_db_name,
        fallback_db_user=str(staging.get("db_user") or ""),
    )

    def _commit_staging_delete(fresh_state: Dict[str, Any]) -> None:
        fresh_insts = fresh_state.setdefault("instances", {})
        if str(site.id) in fresh_insts and isinstance(fresh_insts[str(site.id)], dict):
            fresh_insts[str(site.id)]["staging"] = None
        if target_site_id != site.id:
            fresh_insts.pop(str(target_site_id), None)

    _update_toolkit_state_atomic(_commit_staging_delete)
    log_action(db, current_user.id, "wp_staging_delete", site.domain, staging.get("url") or "", request=request)
    return {"deleted": True, "domain": site.domain}
