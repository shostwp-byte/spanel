import hashlib
import hmac
import html
import json
import logging
import os
import re
import secrets
import shutil
import stat
import sys
import tempfile
import threading
import types
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

try:
    import pwd
except ImportError:  # pragma: no cover - Windows fallback
    def _fallback_getpwnam(name: str):
        raise KeyError(name)

    pwd = types.SimpleNamespace(getpwnam=_fallback_getpwnam)  # type: ignore[assignment]

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal, engine
from app.core.secrets import decrypt, encrypt
from app.models.entities import DatabaseAccount, Website
from app.services import mariadb, nginx, site_users, wordpress
from app.services.shell import CommandResult, shell

logger = logging.getLogger("spanel.wordpress_live")

WP_SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,99}$")
WP_PREFIX_RE = re.compile(r"^[a-zA-Z0-9_]{2,24}$")
DB_IDENT_RE = re.compile(r"^[a-z0-9_]{1,64}$")
WP_MEMORY_LIMIT_RE = re.compile(r"^\d{1,5}[MG]$")
WP_POST_REVISIONS_RE = re.compile(r"^(true|false|\d{1,4})$")
_TOOLKIT_STATE_LOCK = threading.RLock()

WP_REDIS_BLOCK_BEGIN = "/* BEGIN SPANEL REDIS OBJECT CACHE */"
WP_REDIS_BLOCK_END = "/* END SPANEL REDIS OBJECT CACHE */"
_PHP_STRING_LITERAL_RE = r"(?:'((?:\\.|[^'\\])*)'|\"((?:\\.|[^\"\\])*)\")"
_PHP_DEFINE_VALUE_RE = r"(?:'(?:\\.|[^'\\])*'|\"(?:\\.|[^\"\\])*\"|[^);'\"])+"
_WP_REDIS_BLOCK_RE = re.compile(
    re.escape(WP_REDIS_BLOCK_BEGIN) + r".*?" + re.escape(WP_REDIS_BLOCK_END) + r"[ \t]*\r?\n?",
    re.DOTALL,
)
_WP_REDIS_DEFINE_RE = re.compile(
    r"^[ \t]*define\s*\(\s*['\"](?:WP_REDIS_[A-Z0-9_]+|WP_CACHE_KEY_SALT)['\"]\s*,\s*"
    + _PHP_DEFINE_VALUE_RE
    + r"\s*\)\s*;\s*\r?\n?",
    re.MULTILINE,
)
_WP_CACHE_DEFINE_RE = re.compile(
    r"^[ \t]*define\s*\(\s*['\"]WP_CACHE['\"]\s*,\s*"
    + _PHP_DEFINE_VALUE_RE
    + r"\s*\)\s*;\s*\r?\n?",
    re.MULTILINE,
)
_WP_CACHE_KEY_SALT_DEFINE_RE = re.compile(
    r"^[ \t]*define\s*\(\s*['\"]WP_CACHE_KEY_SALT['\"]\s*,\s*"
    + _PHP_DEFINE_VALUE_RE
    + r"\s*\)\s*;",
    re.MULTILINE,
)


def wp_redis_prefix_for(
    site_id: int,
    domain: str,
    *,
    acl_prefix: str = "",
    subpath: str = "",
) -> str:
    """Build a unique per-site Redis key prefix / WP_CACHE_KEY_SALT.

    Includes both sanitized domain and stable numeric site_id (plus subpath when
    present) so two WordPress installs under the same Linux user sharing one
    per-user Redis Unix socket never collide on keys such as alloptions/siteurl.
    """
    clean_domain = re.sub(r"[^a-zA-Z0-9._-]", "", (domain or "").strip()) or "site"
    clean_sub = re.sub(r"[^a-zA-Z0-9._/-]", "", (subpath or "").strip().strip("/")).replace("/", "_")
    base = f"{clean_domain}:s{int(site_id)}:{clean_sub}:" if clean_sub else f"{clean_domain}:s{int(site_id)}:"
    clean_acl = (acl_prefix or "").rstrip("*")
    return f"{clean_acl}{base}"


def extract_wp_redis_block(wp_config_text: str) -> str:
    match = _WP_REDIS_BLOCK_RE.search(wp_config_text or "")
    return match.group(0).strip() if match else ""


def extract_wp_cache_key_salt_line(wp_config_text: str) -> str:
    match = _WP_CACHE_KEY_SALT_DEFINE_RE.search(wp_config_text or "")
    return match.group(0).strip() if match else ""


def strip_wp_redis_block(wp_config_text: str) -> str:
    return _WP_REDIS_BLOCK_RE.sub("", wp_config_text or "")


def strip_all_wp_redis_config(wp_config_text: str, *, strip_wp_cache: bool = True) -> str:
    """Remove SPanel Redis block and standalone WP_REDIS_* / WP_CACHE_KEY_SALT defines.

    When *strip_wp_cache* is True (default for clone/staging), also removes
    standalone WP_CACHE defines so cloned installs do not start with stale cache flags.
    """
    cleaned = strip_wp_redis_block(wp_config_text or "")
    cleaned = _WP_REDIS_DEFINE_RE.sub("", cleaned)
    if strip_wp_cache:
        cleaned = _WP_CACHE_DEFINE_RE.sub("", cleaned)
    return cleaned


def apply_wp_redis_block(wp_config_text: str, block: str) -> str:
    cleaned = strip_wp_redis_block(wp_config_text or "")
    if not block:
        return cleaned
    for marker in ("/* That's all, stop editing!", "/* Add any custom values", "require_once ABSPATH"):
        idx = cleaned.find(marker)
        if idx != -1:
            return cleaned[:idx] + block + "\n\n" + cleaned[idx:]
    sep = "\n" if cleaned.endswith("\n") else "\n\n"
    return cleaned + sep + block + "\n"


def is_redis_cache_dropin(dropin_text: str) -> bool:
    """Return True if wp-content/object-cache.php belongs to the Redis Object Cache plugin."""
    text = (dropin_text or "").strip()
    if not text:
        return True
    markers = (
        "Redis Object Cache",
        "WP_REDIS_",
        "Rhuba",
        "Till Kr",
        "Credis_Client",
        "PhpRedis",
        "predis",
        "SPANEL REDIS OBJECT CACHE",
    )
    return any(m in text for m in markers)


def disable_wp_redis_object_cache_safe(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    php_ver: str,
) -> None:
    """Safely disable WordPress Redis Object Cache even if Redis is already stopped (Z4).

    Guarantees wp-content/object-cache.php (when owned by redis-cache) is removed and
    verified absent BEFORE stripping WP_REDIS_* constants from wp-config.php, preventing
    the drop-in from falling back to unauthenticated 127.0.0.1:6379 (NOAUTH fatal error).
    """
    if settings.command_dry_run:
        return

    # 1. Best-effort WP-CLI disable & deactivate (may fail if Redis is already down)
    run_wp_cli(linux_user, php_ver, wp_dir, ["redis", "disable"], skip_plugins=False)
    run_wp_cli(linux_user, php_ver, wp_dir, ["plugin", "deactivate", "redis-cache"])

    # 2. Directly remove wp-content/object-cache.php if it still exists and belongs to redis-cache
    if wp_path_exists(wp_dir, "wp-content/object-cache.php", linux_user=linux_user, site_root=site_root):
        dropin_content = read_wp_file_text(
            wp_dir, "wp-content/object-cache.php", linux_user=linux_user, site_root=site_root
        )
        if not is_redis_cache_dropin(dropin_content):
            raise HTTPException(
                status_code=409,
                detail=(
                    "wp-content/object-cache.php belongs to another caching plugin; "
                    "aborting wp-config.php cleanup to avoid breaking the site."
                ),
            )
        delete_wp_path(linux_user, site_root, wp_dir, "wp-content/object-cache.php")

    # 3. Verify drop-in is actually gone before stripping wp-config.php
    if wp_path_exists(wp_dir, "wp-content/object-cache.php", linux_user=linux_user, site_root=site_root):
        raise HTTPException(
            status_code=500,
            detail=(
                "Could not remove wp-content/object-cache.php; keeping wp-config.php Redis settings "
                "intact so WordPress does not fall back to 127.0.0.1:6379."
            ),
        )

    # 4. Strip SPanel Redis block from wp-config.php
    existing_cfg = read_wp_file_text(wp_dir, "wp-config.php", linux_user=linux_user, site_root=site_root)
    if existing_cfg and WP_REDIS_BLOCK_BEGIN in existing_cfg:
        write_wp_file_text(
            linux_user,
            site_root,
            wp_dir,
            "wp-config.php",
            strip_wp_redis_block(existing_cfg),
            mode="0640",
        )


def find_wp_sites_using_redis_socket(
    db: Session,
    owner_id: int,
    socket_path: str,
) -> List[Dict[str, Any]]:
    """Return owner's WordPress sites actively configured to use the per-user Redis Unix socket (Z4)."""
    if settings.command_dry_run or not socket_path:
        return []
    sites = (
        db.query(Website)
        .filter(Website.owner_id == owner_id)
        .order_by(Website.id.asc())
        .all()
    )
    affected: List[Dict[str, Any]] = []
    for site in sites:
        if not site.root_path or not site.linux_user:
            continue
        site_root = Path(site.root_path)
        doc_rel = (site.document_root or "public_html").strip("/") or "public_html"
        wp_dir = site_root / doc_rel
        cfg = read_wp_file_text(wp_dir, "wp-config.php", linux_user=site.linux_user, site_root=site_root)
        if not cfg:
            continue
        uses_socket = socket_path in cfg
        has_dropin = wp_path_exists(
            wp_dir, "wp-content/object-cache.php", linux_user=site.linux_user, site_root=site_root
        )
        if uses_socket and has_dropin:
            affected.append(
                {
                    "website": site,
                    "domain": site.domain,
                    "linux_user": site.linux_user,
                    "site_root": site_root,
                    "wp_dir": wp_dir,
                    "php_version": site.php_version or "8.3",
                }
            )
    return affected


def toolkit_state_path() -> Path:
    """Return a panel-owned state file path (never in /tmp)."""
    candidates = [
        Path("/var/lib/spanel/wordpress_toolkit_state.json"),
        Path(__file__).resolve().parents[2] / "data" / "wordpress_toolkit_state.json",
    ]
    for p in candidates:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            if os.access(p.parent, os.W_OK):
                return p
        except Exception:
            continue
    fallback = Path(__file__).resolve().parents[2] / "wordpress_toolkit_state.json"
    return fallback


_toolkit_mirror_path = toolkit_state_path
_toolkit_state_mirror_path = toolkit_state_path


def _is_in_memory_engine() -> bool:
    try:
        return str( getattr(engine, "url", "") ).endswith(":memory:")
    except Exception:
        return False


def _has_symlink_component(target: Path, stop_root: Optional[Path] = None) -> bool:
    try:
        if target.is_symlink():
            return True
    except OSError:
        return True
    if stop_root is not None:
        try:
            rel = target.relative_to(stop_root)
            cur = stop_root
            if cur.is_symlink():
                return True
            for part in rel.parts:
                cur = cur / part
                if cur.is_symlink():
                    return True
        except ValueError:
            pass
    return False


def _open_tenant_regular_file_fd(
    target: Path,
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
) -> int:
    if _has_symlink_component(target, site_root):
        raise PermissionError("Symlink in tenant path is not allowed")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(target, flags)
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise PermissionError("Tenant file is not a regular file")
        if linux_user:
            try:
                expected_uid = pwd.getpwnam(linux_user).pw_uid
            except KeyError as exc:
                raise PermissionError(f"Unknown Linux user: {linux_user}") from exc
            if st.st_uid != expected_uid:
                raise PermissionError(f"Tenant file UID mismatch ({st.st_uid} != {expected_uid})")
        return fd
    except Exception:
        try:
            os.close(fd)
        except OSError:
            pass
        raise


def _ensure_toolkit_state_table() -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE IF NOT EXISTS wordpress_toolkit_state ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), "
                "payload TEXT NOT NULL, "
                "updated_at TEXT"
                ")"
            )
        )


def load_toolkit_state_safe() -> Dict[str, Any]:
    with _TOOLKIT_STATE_LOCK:
        try:
            _ensure_toolkit_state_table()
            with engine.connect() as conn:
                row = conn.execute(
                    text("SELECT payload FROM wordpress_toolkit_state WHERE id = 1")
                ).fetchone()
                if row and row[0]:
                    data = json.loads(row[0])
                    if isinstance(data, dict):
                        data.setdefault("instances", {})
                        data.setdefault("custom_sets", [])
                        return data
        except Exception as exc:
            logger.debug("load_toolkit_state_safe db read warning: %s", exc)

        if _is_in_memory_engine():
            return {"instances": {}, "custom_sets": []}

        for path in (toolkit_state_path(), Path("/etc/spanel/wordpress_toolkit_state.json")):
            if path.exists() and not path.is_symlink():
                try:
                    raw = path.read_text(encoding="utf-8")
                    data = json.loads(raw)
                    if isinstance(data, dict):
                        data.setdefault("instances", {})
                        data.setdefault("custom_sets", [])
                        save_toolkit_state_safe(data)
                        return data
                except Exception as exc:
                    logger.warning("Failed to load WP toolkit state file: %s", exc)
        return {"instances": {}, "custom_sets": []}


def save_toolkit_state_safe(state: Dict[str, Any]) -> None:
    payload = json.dumps(state, ensure_ascii=False, indent=2)
    now_iso = datetime.now(timezone.utc).isoformat()
    with _TOOLKIT_STATE_LOCK:
        try:
            _ensure_toolkit_state_table()
            with engine.begin() as conn:
                existing = conn.execute(
                    text("SELECT 1 FROM wordpress_toolkit_state WHERE id = 1")
                ).fetchone()
                if existing:
                    conn.execute(
                        text(
                            "UPDATE wordpress_toolkit_state SET payload = :payload, updated_at = :updated_at WHERE id = 1"
                        ),
                        {"payload": payload, "updated_at": now_iso},
                    )
                else:
                    conn.execute(
                        text(
                            "INSERT INTO wordpress_toolkit_state (id, payload, updated_at) VALUES (1, :payload, :updated_at)"
                        ),
                        {"payload": payload, "updated_at": now_iso},
                    )
        except Exception as exc:
            logger.warning("Failed to save WP toolkit state to DB: %s", exc)

        if _is_in_memory_engine():
            return

        path = toolkit_state_path()
        try:
            if path.is_symlink():
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(
                prefix=".wp_toolkit_state.", dir=str(path.parent), text=True
            )
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    handle.write(payload)
                os.chmod(tmp_name, 0o600)
                os.replace(tmp_name, path)
            finally:
                if os.path.exists(tmp_name):
                    try:
                        os.unlink(tmp_name)
                    except OSError:
                        pass
        except Exception as exc:
            logger.debug("save_toolkit_state_safe file mirror warning: %s", exc)


def update_toolkit_state_atomic(mutator_fn: Callable[[Dict[str, Any]], Any]) -> Any:
    """Atomically load, mutate, and persist the WordPress Toolkit state under a single re-entrant lock."""
    with _TOOLKIT_STATE_LOCK:
        state = load_toolkit_state_safe()
        result = mutator_fn(state)
        save_toolkit_state_safe(state)
        return result


def is_authorized_wp_database(
    db_name: Optional[str],
    *,
    owner_id: Optional[int] = None,
    site_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> bool:
    """Verify db_name is a valid, non-reserved customer database registered in DatabaseAccount
    and owned by owner_id (when provided). Never allow panel-level SQL on unregistered or
    other-tenant databases named in wp-config.php."""
    clean_db = (db_name or "").strip()
    if not clean_db or not DB_IDENT_RE.fullmatch(clean_db):
        return False
    if clean_db.lower() in mariadb.RESERVED_DATABASES:
        return False
    if owner_id is None and site_id is None:
        return False
    close_session = False
    session = db
    try:
        if session is None:
            session = SessionLocal()
            close_session = True
        acc = (
            session.query(DatabaseAccount)
            .filter(DatabaseAccount.db_name == clean_db)
            .first()
        )
        if acc is None:
            return False
        if owner_id is not None and acc.owner_id != owner_id:
            return False
        if site_id is not None:
            if acc.website_id is not None and acc.website_id != site_id:
                return False
            if owner_id is None:
                site = session.query(Website).filter(Website.id == site_id).first()
                if site is None or acc.owner_id != site.owner_id:
                    return False
        return True
    except Exception as exc:
        logger.debug("is_authorized_wp_database check failed for %s: %s", clean_db, exc)
        return False
    finally:
        if close_session and session is not None:
            try:
                session.close()
            except Exception:
                pass


def resolve_owned_wp_database(
    db: Session,
    site: Website,
    candidate_db_or_cfg: Any = None,
) -> Optional[DatabaseAccount]:
    """Return DatabaseAccount ONLY if owned by site.owner_id.
    Prefers an exact owned match for the DB_NAME configured in wp-config.php (Z3)
    before falling back to the oldest DatabaseAccount attached to website_id,
    so a secondary or staging database attached to the same website never shadows
    the live database. Never returns another user's DB or a reserved system DB."""
    if isinstance(candidate_db_or_cfg, dict):
        clean_candidate = str(candidate_db_or_cfg.get("db_name") or "").strip()
    else:
        clean_candidate = str(candidate_db_or_cfg or "").strip()
    if (
        clean_candidate
        and DB_IDENT_RE.fullmatch(clean_candidate)
        and clean_candidate.lower() not in mariadb.RESERVED_DATABASES
    ):
        cand_acc = (
            db.query(DatabaseAccount)
            .filter(
                DatabaseAccount.db_name == clean_candidate,
                DatabaseAccount.owner_id == site.owner_id,
            )
            .first()
        )
        if cand_acc is not None:
            if cand_acc.website_id is None:
                cand_acc.website_id = site.id
                try:
                    db.commit()
                except Exception:
                    db.rollback()
            return cand_acc

    db_acc = (
        db.query(DatabaseAccount)
        .filter(
            DatabaseAccount.website_id == site.id,
            DatabaseAccount.owner_id == site.owner_id,
        )
        .order_by(DatabaseAccount.id.asc())
        .first()
    )
    if db_acc is not None and db_acc.db_name.lower() not in mariadb.RESERVED_DATABASES:
        return db_acc

    return None


def _extract_wp_config_db_creds(wp_config_text: str) -> Dict[str, str]:
    """Extract DB_NAME, DB_USER, DB_PASSWORD, and $table_prefix from wp-config.php.

    Uses PHP string-literal matching so passwords containing single or double
    quotes (e.g. 'Live"Prod!2026' or 'Live\\'Prod!2026') are parsed cleanly.
    """
    text_val = wp_config_text or ""
    out: Dict[str, str] = {"db_name": "", "db_user": "", "db_password": "", "table_prefix": ""}
    for key, const_name in (
        ("db_name", "DB_NAME"),
        ("db_user", "DB_USER"),
        ("db_password", "DB_PASSWORD"),
    ):
        m = re.search(
            rf"define\s*\(\s*['\"]{const_name}['\"]\s*,\s*{_PHP_STRING_LITERAL_RE}\s*\)",
            text_val,
        )
        if m:
            if m.group(1) is not None:
                out[key] = m.group(1).replace("\\'", "'").replace("\\\\", "\\")
            elif m.group(2) is not None:
                out[key] = m.group(2).replace('\\"', '"').replace("\\\\", "\\")
    pm = re.search(r"\$table_prefix\s*=\s*['\"]([A-Za-z0-9_]{2,24})['\"]\s*;", text_val)
    if pm:
        out["table_prefix"] = pm.group(1)
    return out


def _set_wp_table_prefix(wp_config_text: str, table_prefix: str) -> str:
    if not table_prefix or not WP_PREFIX_RE.fullmatch(table_prefix):
        return wp_config_text
    return re.sub(
        r"(\$table_prefix\s*=\s*)['\"][A-Za-z0-9_]{1,32}['\"](\s*;)",
        rf"\1'{table_prefix}'\2",
        wp_config_text,
        count=1,
    )


def safe_reconcile_wordpress_databases(
    db: Session,
    *,
    website_id: Optional[int] = None,
    provision_missing: bool = False,
) -> int:
    """Safely link already-owned DatabaseAccount records (owner_id == site.owner_id,
    website_id IS NULL) to their Website if recorded in toolkit state.
    Never reads wp-config.php to create/alter MariaDB credentials, never changes
    DatabaseAccount.owner_id, and never runs wp core install."""
    _ = provision_missing
    reconciled = 0
    try:
        state = load_toolkit_state_safe()
        instances = state.get("instances", {})
        q = db.query(Website)
        if website_id is not None:
            q = q.filter(Website.id == website_id)
        sites = q.all()
        for site in sites:
            inst = instances.get(str(site.id))
            if not isinstance(inst, dict):
                continue
            cand_db = (inst.get("db_name") or "").strip()
            if not cand_db or not DB_IDENT_RE.fullmatch(cand_db) or cand_db.lower() in mariadb.RESERVED_DATABASES:
                continue
            existing = (
                db.query(DatabaseAccount)
                .filter(
                    DatabaseAccount.db_name == cand_db,
                    DatabaseAccount.owner_id == site.owner_id,
                )
                .first()
            )
            if existing is not None and existing.website_id is None:
                existing.website_id = site.id
                reconciled += 1
        if reconciled > 0:
            db.commit()
    except Exception as exc:
        logger.debug("safe_reconcile_wordpress_databases warning: %s", exc)
        try:
            db.rollback()
        except Exception:
            pass
    return reconciled


def run_wp_cli(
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
) -> CommandResult:
    php_flag = [f"--php-version={php_version}"] if php_version else []
    extra_skip: List[str] = []
    if skip_plugins and "--skip-plugins" not in args:
        extra_skip.append("--skip-plugins")
    if skip_themes and "--skip-themes" not in args:
        extra_skip.append("--skip-themes")
    full_args = [*args, *extra_skip, f"--path={wp_dir}", "--no-color"]
    try:
        return shell.privileged(
            "wp-site",
            helper_args=[linux_user, *php_flag, *full_args],
            fallback=["wp", *full_args],
            check=check,
            input=input_data,
            sensitive=sensitive,
        )
    except Exception as exc:
        if check:
            raise
        logger.debug("run_wp_cli fallback error: %s", exc)
        return CommandResult(command="wp", returncode=1, stdout="", stderr=str(exc))


def read_wp_file_text(
    wp_dir: Path,
    rel_path: str,
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
) -> str:
    target = wp_dir / rel_path
    try:
        fd = _open_tenant_regular_file_fd(
            target,
            linux_user=linux_user if not settings.command_dry_run else None,
            site_root=site_root,
        )
        with os.fdopen(fd, "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()
    except (FileNotFoundError, NotADirectoryError):
        return ""
    except Exception:
        pass
    if linux_user and site_root and not settings.command_dry_run:
        try:
            if _has_symlink_component(target, site_root):
                return ""
            try:
                rel_to_root = str(target.relative_to(site_root)).replace("\\", "/")
            except ValueError:
                rel_to_root = f"public_html/{rel_path.lstrip('/')}"
            res = shell.privileged(
                "terminal-exec",
                helper_args=[linux_user, str(site_root), "cat", rel_to_root],
                fallback=["cat", str(target)],
                check=False,
            )
            if res.returncode == 0 and res.stdout:
                return res.stdout
        except Exception:
            pass
    return ""


def write_wp_file_text(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    rel_path: str,
    content: str,
    mode: str = "0644",
) -> None:
    target = wp_dir / rel_path
    safe_mode = "0640" if mode == "0640" else "0644"
    try:
        rel_to_root = str(target.relative_to(site_root)).replace("\\", "/")
    except ValueError:
        rel_to_root = f"public_html/{rel_path.lstrip('/')}"
    if not settings.command_dry_run:
        res = shell.privileged(
            "site-file-write",
            helper_args=[linux_user, str(site_root), rel_to_root, safe_mode],
            fallback=[
                "sh",
                "-c",
                'mkdir -p "$(dirname "$1")" && cat >"$1" && chmod "$2" "$1"',
                "sh",
                str(target),
                safe_mode,
            ],
            input=content,
            sensitive=True,
            check=False,
        )
        if getattr(res, "returncode", 1) != 0:
            err = (getattr(res, "stderr", "") or getattr(res, "stdout", "") or "site-file-write failed").strip()
            raise HTTPException(
                status_code=500,
                detail=f"Không thể ghi tệp cấu hình WordPress ({rel_path}): {err[:200]}",
            )
        return
    try:
        if _has_symlink_component(target, site_root):
            return
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    except Exception:
        pass


def delete_wp_path(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    rel_path: str,
) -> None:
    target = wp_dir / rel_path
    if not settings.command_dry_run:
        try:
            shell.privileged(
                "rm-site",
                helper_args=[linux_user, str(site_root), str(target)],
                fallback=["rm", "-rf", "--", str(target)],
                check=False,
            )
        except Exception as exc:
            logger.debug("delete_wp_path warning: %s", exc)
        return
    try:
        if not _has_symlink_component(target, site_root) and target.exists():
            if target.is_dir():
                shutil.rmtree(target, ignore_errors=True)
            else:
                target.unlink()
    except Exception:
        pass


def purge_wp_directory(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    *,
    recreate_empty_docroot: bool = True,
) -> None:
    """Completely delete a WordPress installation directory inside site_root via O_NOFOLLOW rm-site,
    and optionally recreate an empty document_root with proper site ownership."""
    resolved_root = site_root.resolve(strict=False)
    resolved_wp = wp_dir.resolve(strict=False)
    try:
        rel_dir_path = resolved_wp.relative_to(resolved_root)
    except ValueError as exc:
        raise HTTPException(
            status_code=400,
            detail="Đường dẫn thư mục cài đặt WordPress không thuộc phạm vi website.",
        ) from exc
    if not rel_dir_path.parts or ".." in rel_dir_path.parts:
        raise HTTPException(
            status_code=400,
            detail="Từ chối xóa thư mục gốc ngoài phạm vi public_html của website.",
        )
    rel_dir = rel_dir_path.as_posix()

    if not settings.command_dry_run:
        res = shell.privileged(
            "rm-site",
            helper_args=[linux_user, str(site_root), str(wp_dir)],
            fallback=["rm", "-rf", "--", str(wp_dir)],
            check=False,
        )
        if getattr(res, "returncode", 0) != 0 and wp_dir.exists():
            err_msg = (getattr(res, "stderr", "") or getattr(res, "stdout", "") or "rm-site failed").strip()[:220]
            raise HTTPException(
                status_code=500,
                detail=f"Không thể xóa sạch mã nguồn WordPress tại {rel_dir}: {err_msg}",
            )
        if recreate_empty_docroot:
            shell.privileged(
                "site-document-root-ensure",
                helper_args=[linux_user, str(site_root), rel_dir],
                fallback=["mkdir", "-p", str(wp_dir)],
                check=False,
            )
        return

    if _has_symlink_component(wp_dir, site_root):
        raise HTTPException(
            status_code=400,
            detail="Phát hiện liên kết tượng trưng (symlink) không an toàn trong thư mục WordPress.",
        )
    if wp_dir.exists():
        for child in list(wp_dir.iterdir()):
            if child.is_symlink():
                child.unlink(missing_ok=True)
            elif child.is_dir():
                shutil.rmtree(child, ignore_errors=True)
            else:
                child.unlink(missing_ok=True)
        if not recreate_empty_docroot:
            try:
                wp_dir.rmdir()
            except OSError:
                shutil.rmtree(wp_dir, ignore_errors=True)
    elif recreate_empty_docroot:
        wp_dir.mkdir(parents=True, exist_ok=True)


def purge_wp_snapshots_directory(linux_user: str, site_root: Path) -> None:
    """Delete site_root/wp-snapshots safely when tearing down a root WordPress instance."""
    snap_dir = site_root / "wp-snapshots"
    if not settings.command_dry_run:
        try:
            shell.privileged(
                "rm-site",
                helper_args=[linux_user, str(site_root), str(snap_dir)],
                fallback=["rm", "-rf", "--", str(snap_dir)],
                check=False,
            )
        except Exception as exc:
            logger.debug("purge_wp_snapshots_directory warning: %s", exc)
        return
    try:
        if not _has_symlink_component(snap_dir, site_root) and snap_dir.exists():
            shutil.rmtree(snap_dir, ignore_errors=True)
    except Exception:
        pass


def wp_path_exists(
    wp_dir: Path,
    rel_path: str,
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
) -> bool:
    target = wp_dir / rel_path
    try:
        st = os.lstat(target)
        if stat.S_ISLNK(st.st_mode):
            return False
        if not _has_symlink_component(target, site_root):
            return True
        return False
    except (FileNotFoundError, NotADirectoryError):
        return False
    except Exception:
        pass
    if linux_user and site_root and not settings.command_dry_run:
        try:
            try:
                rel_to_root = str(target.relative_to(site_root)).replace("\\", "/")
            except ValueError:
                rel_to_root = f"public_html/{rel_path.lstrip('/')}"
            res = shell.privileged(
                "terminal-exec",
                helper_args=[linux_user, str(site_root), "stat", rel_to_root],
                fallback=["stat", str(target)],
                check=False,
            )
            return res.returncode == 0
        except Exception:
            pass
    return False


def extract_wp_cli_json(raw_stdout: Optional[str]) -> Optional[Any]:
    if not raw_stdout:
        return None
    text = raw_stdout.strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except Exception:
        pass
    for start_char, end_char in (("[", "]"), ("{", "}")):
        start_idx = text.find(start_char)
        end_idx = text.rfind(end_char)
        if start_idx != -1 and end_idx != -1 and end_idx >= start_idx:
            candidate = text[start_idx : end_idx + 1]
            try:
                return json.loads(candidate)
            except Exception:
                continue
    return None


def _run_mariadb_sql(sql: str, batch: bool = True) -> CommandResult:
    extra = ["-N", "-B"] if batch else []
    try:
        return shell.run(
            mariadb._mysql_args(extra),
            check=False,
            input=sql,
            sensitive=True,
        )
    except Exception as exc:
        logger.debug("_run_mariadb_sql warning: %s", exc)
        return CommandResult(command="mysql", returncode=1, stdout="", stderr=str(exc))


def query_wp_db_live_meta(
    db_name: str,
    table_prefix: str = "wp_",
    *,
    owner_id: Optional[int] = None,
    site_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> Dict[str, Any]:
    """Query live WordPress options and primary administrator directly from MariaDB."""
    meta: Dict[str, Any] = {
        "site_title": "",
        "site_description": "",
        "admin_email": "",
        "admin_user": "",
        "blog_public": None,
        "stylesheet": "",
        "template": "",
        "active_plugin_slugs": None,
        "auto_update_plugin_slugs": [],
    }
    try:
        clean_db = (db_name or "").strip()
        clean_prefix = (table_prefix or "wp_").strip()
        if not clean_db or settings.command_dry_run:
            return meta
        if owner_id is None and site_id is None:
            return meta
        if not DB_IDENT_RE.fullmatch(clean_db) or not WP_PREFIX_RE.fullmatch(clean_prefix):
            return meta
        if not is_authorized_wp_database(clean_db, owner_id=owner_id, site_id=site_id, db=db):
            return meta

        options_table = f"{clean_prefix}options"
        users_table = f"{clean_prefix}users"
        sql = (
            f"USE `{clean_db}`; "
            f"SELECT 'OPT', option_name, REPLACE(REPLACE(option_value, '\\r', ' '), '\\n', ' ') "
            f"FROM `{options_table}` "
            f"WHERE option_name IN ('blogname','blogdescription','admin_email','blog_public','stylesheet','template','active_plugins','auto_update_plugins'); "
            f"SELECT 'USR', user_login, user_email FROM `{users_table}` ORDER BY ID ASC LIMIT 5;\n"
        )
        res = _run_mariadb_sql(sql, batch=True)
        if res.returncode != 0 or not res.stdout:
            return meta
        admin_candidates: List[tuple[str, str]] = []
        for raw_line in res.stdout.splitlines():
            parts = raw_line.split("\t")
            if len(parts) < 3:
                continue
            kind = parts[0].strip()
            key = parts[1].strip()
            val = "\t".join(parts[2:]).strip()
            if kind == "OPT":
                if key == "blogname":
                    meta["site_title"] = val
                elif key == "blogdescription":
                    meta["site_description"] = val
                elif key == "admin_email":
                    meta["admin_email"] = val
                elif key == "blog_public":
                    meta["blog_public"] = val != "0"
                elif key == "stylesheet":
                    meta["stylesheet"] = val
                elif key == "template":
                    meta["template"] = val
                elif key == "active_plugins":
                    slugs: List[str] = []
                    for item in re.findall(r's:\d+:"([^"]+)";', val):
                        slug_part = item.split("/")[0].strip()
                        if slug_part.endswith(".php"):
                            slug_part = slug_part[:-4]
                        if slug_part and slug_part.lower() not in slugs:
                            slugs.append(slug_part.lower())
                    meta["active_plugin_slugs"] = slugs
                elif key == "auto_update_plugins":
                    auto_slugs: List[str] = []
                    for item in re.findall(r's:\d+:"([^"]+)";', val):
                        slug_part = item.split("/")[0].strip()
                        if slug_part.endswith(".php"):
                            slug_part = slug_part[:-4]
                        if slug_part and slug_part.lower() not in auto_slugs:
                            auto_slugs.append(slug_part.lower())
                    meta["auto_update_plugin_slugs"] = auto_slugs
            elif kind == "USR" and key:
                admin_candidates.append((key, val))

        if admin_candidates:
            chosen_login = admin_candidates[0][0]
            chosen_email = admin_candidates[0][1]
            for u_login, u_email in admin_candidates:
                if meta["admin_email"] and u_email.lower() == meta["admin_email"].lower():
                    chosen_login = u_login
                    chosen_email = u_email
                    break
            meta["admin_user"] = chosen_login
            if not meta["admin_email"] and chosen_email:
                meta["admin_email"] = chosen_email
    except Exception as exc:
        logger.debug("query_wp_db_live_meta warning for %s: %s", db_name, exc)
    return meta


def update_wp_db_option_direct(
    db_name: str,
    table_prefix: str,
    option_name: str,
    option_value: str,
    *,
    owner_id: Optional[int] = None,
    site_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> None:
    try:
        clean_db = (db_name or "").strip()
        clean_prefix = (table_prefix or "wp_").strip()
        if not clean_db or settings.command_dry_run:
            return
        if not DB_IDENT_RE.fullmatch(clean_db) or not WP_PREFIX_RE.fullmatch(clean_prefix):
            return
        if not is_authorized_wp_database(clean_db, owner_id=owner_id, site_id=site_id, db=db):
            return
        safe_opt = option_name.replace("'", "''")
        safe_val = option_value.replace("\\", "\\\\").replace("'", "''")
        sql = (
            f"USE `{clean_db}`; "
            f"INSERT INTO `{clean_prefix}options` (option_name, option_value, autoload) "
            f"VALUES ('{safe_opt}', '{safe_val}', 'yes') "
            f"ON DUPLICATE KEY UPDATE option_value = VALUES(option_value);\n"
        )
        _run_mariadb_sql(sql, batch=False)
    except Exception as exc:
        logger.debug("update_wp_db_option_direct warning: %s", exc)


def rename_wp_admin_user_direct(
    db_name: str,
    table_prefix: str,
    new_login: str,
    *,
    owner_id: Optional[int] = None,
    site_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> None:
    try:
        clean_db = (db_name or "").strip()
        clean_prefix = (table_prefix or "wp_").strip()
        if not clean_db or not new_login or settings.command_dry_run:
            return
        if not DB_IDENT_RE.fullmatch(clean_db) or not WP_PREFIX_RE.fullmatch(clean_prefix):
            return
        if not wordpress.WP_USER_RE.fullmatch(new_login):
            return
        if not is_authorized_wp_database(clean_db, owner_id=owner_id, site_id=site_id, db=db):
            return
        safe_login = new_login.replace("'", "''")
        sql = (
            f"USE `{clean_db}`; "
            f"UPDATE `{clean_prefix}users` SET user_login = '{safe_login}', user_nicename = '{safe_login.lower()}' "
            f"ORDER BY ID ASC LIMIT 1;\n"
        )
        _run_mariadb_sql(sql, batch=False)
    except Exception as exc:
        logger.debug("rename_wp_admin_user_direct warning: %s", exc)


def rename_wp_table_prefix_direct(
    db_name: str,
    old_prefix: str,
    new_prefix: str,
    *,
    owner_id: Optional[int] = None,
    site_id: Optional[int] = None,
    db: Optional[Session] = None,
) -> bool:
    try:
        clean_db = (db_name or "").strip()
        if not clean_db or old_prefix == new_prefix or settings.command_dry_run:
            return False
        if not DB_IDENT_RE.fullmatch(clean_db):
            return False
        if not WP_PREFIX_RE.fullmatch(old_prefix) or not WP_PREFIX_RE.fullmatch(new_prefix):
            return False
        if not is_authorized_wp_database(clean_db, owner_id=owner_id, site_id=site_id, db=db):
            return False
        tables = mariadb.get_database_tables_breakdown(clean_db)
        matching = [
            t["table_name"]
            for t in tables
            if isinstance(t.get("table_name"), str) and t["table_name"].startswith(old_prefix)
        ]
        if not matching:
            return False
        rename_pairs = [f"`{tbl}` TO `{new_prefix}{tbl[len(old_prefix):]}`" for tbl in matching]
        sql = (
            f"USE `{clean_db}`; "
            f"RENAME TABLE {', '.join(rename_pairs)}; "
            f"UPDATE `{new_prefix}options` SET option_name = '{new_prefix}user_roles' "
            f"WHERE option_name = '{old_prefix}user_roles'; "
            f"UPDATE `{new_prefix}usermeta` SET meta_key = CONCAT('{new_prefix}', SUBSTRING(meta_key, {len(old_prefix) + 1})) "
            f"WHERE meta_key LIKE '{old_prefix}%';\n"
        )
        res = _run_mariadb_sql(sql, batch=False)
        return res.returncode == 0
    except Exception as exc:
        logger.warning("rename_wp_table_prefix_direct warning: %s", exc)
        return False


def _parse_plugin_header_metadata(
    wp_dir: Path,
    slug: str,
    is_dir: bool,
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
) -> tuple[str, str]:
    default_name = slug.replace("-", " ").replace("_", " ").title()
    default_ver = "1.0.0"
    candidates: List[str] = []
    if is_dir:
        candidates.append(f"wp-content/plugins/{slug}/{slug}.php")
        candidates.append(f"wp-content/plugins/{slug}/plugin.php")
        candidates.append(f"wp-content/plugins/{slug}/index.php")
        p_dir = wp_dir / "wp-content" / "plugins" / slug
        try:
            if p_dir.exists() and p_dir.is_dir():
                for php_f in sorted(p_dir.glob("*.php"))[:6]:
                    rel = f"wp-content/plugins/{slug}/{php_f.name}"
                    if rel not in candidates:
                        candidates.append(rel)
        except Exception:
            pass
    else:
        candidates.append(f"wp-content/plugins/{slug}.php")

    for rel_path in candidates:
        txt = read_wp_file_text(wp_dir, rel_path, linux_user=linux_user, site_root=site_root)
        if not txt or "Plugin Name:" not in txt:
            continue
        head = txt[:8192]
        m_name = re.search(r"^\s*\*?\s*Plugin Name:\s*(.+)$", head, re.MULTILINE | re.IGNORECASE)
        m_ver = re.search(r"^\s*\*?\s*Version:\s*([0-9A-Za-z._-]+)", head, re.MULTILINE | re.IGNORECASE)
        name = m_name.group(1).strip() if m_name else default_name
        ver = m_ver.group(1).strip() if m_ver else default_ver
        return name, ver
    return default_name, default_ver


def _parse_theme_header_metadata(
    wp_dir: Path,
    slug: str,
    linux_user: Optional[str] = None,
    site_root: Optional[Path] = None,
) -> tuple[str, str]:
    default_name = slug.replace("-", " ").replace("_", " ").title()
    default_ver = "1.0"
    css = read_wp_file_text(wp_dir, f"wp-content/themes/{slug}/style.css", linux_user=linux_user, site_root=site_root)
    if not css:
        return default_name, default_ver
    head = css[:8192]
    m_name = re.search(r"^\s*\*?\s*Theme Name:\s*(.+)$", head, re.MULTILINE | re.IGNORECASE)
    m_ver = re.search(r"^\s*\*?\s*Version:\s*([0-9A-Za-z._-]+)", head, re.MULTILINE | re.IGNORECASE)
    name = m_name.group(1).strip() if m_name else default_name
    ver = m_ver.group(1).strip() if m_ver else default_ver
    return name, ver


def discover_live_plugins(
    wp_dir: Path,
    linux_user: Optional[str] = None,
    php_version: str = "8.4",
    site_root: Optional[Path] = None,
    db_meta: Optional[Dict[str, Any]] = None,
    *,
    use_wp_cli: bool = True,
) -> List[Dict[str, Any]]:
    """Return the exact live plugins installed on this WordPress site. Never returns fake/mock plugins."""
    try:
        if use_wp_cli and linux_user and not settings.command_dry_run:
            res = run_wp_cli(
                linux_user,
                php_version or "8.4",
                wp_dir,
                ["plugin", "list", "--format=json", "--skip-plugins", "--skip-themes"],
            )
            parsed = extract_wp_cli_json(res.stdout) if res.returncode == 0 else None
            if isinstance(parsed, list):
                return [
                    {
                        "slug": str(item.get("name") or "").strip(),
                        "name": (item.get("title") or str(item.get("name") or "").replace("-", " ").title()).strip(),
                        "version": str(item.get("version") or "1.0.0").strip(),
                        "latest_version": str(item.get("update_version") or item.get("version") or "1.0.0").strip(),
                        "update_available": item.get("update") == "available",
                        "status": "active" if item.get("status") in ("active", "active-network") else "inactive",
                        "auto_update": item.get("auto_update") == "on",
                    }
                    for item in parsed
                    if isinstance(item, dict)
                    and item.get("name")
                    and item.get("status") not in ("must-use", "dropin")
                ]

        plugins_dir = wp_dir / "wp-content" / "plugins"
        entries: List[tuple[str, bool]] = []
        listed_ok = False
        try:
            if plugins_dir.exists() and plugins_dir.is_dir():
                for item in sorted(plugins_dir.iterdir()):
                    if item.name.startswith(".") or item.name.lower() == "index.php":
                        continue
                    if item.is_dir():
                        entries.append((item.name, True))
                    elif item.is_file() and item.name.endswith(".php"):
                        entries.append((item.stem, False))
                listed_ok = True
        except Exception:
            listed_ok = False

        if not listed_ok and linux_user and site_root and not settings.command_dry_run:
            try:
                try:
                    rel_plugins = str(plugins_dir.relative_to(site_root)).replace("\\", "/")
                except ValueError:
                    rel_plugins = "public_html/wp-content/plugins"
                res_ls = shell.privileged(
                    "terminal-exec",
                    helper_args=[linux_user, str(site_root), "ls", "-1F", rel_plugins],
                    fallback=["ls", "-1F", str(plugins_dir)],
                    check=False,
                )
                if res_ls.returncode == 0 and res_ls.stdout:
                    for raw_entry in res_ls.stdout.splitlines():
                        fname = raw_entry.strip()
                        if not fname or fname.startswith(".") or fname.lower() in ("index.php", "index.php*"):
                            continue
                        if fname.endswith("/"):
                            entries.append((fname[:-1], True))
                        elif fname.endswith(".php") or fname.endswith(".php*"):
                            clean_f = fname.rstrip("*")
                            entries.append((clean_f[:-4], False))
            except Exception:
                pass

        active_slugs = set((db_meta or {}).get("active_plugin_slugs") or [])
        auto_slugs = set((db_meta or {}).get("auto_update_plugin_slugs") or [])
        found: List[Dict[str, Any]] = []
        for slug, is_dir in entries:
            p_name, p_ver = _parse_plugin_header_metadata(
                wp_dir, slug, is_dir, linux_user=linux_user, site_root=site_root
            )
            is_active = slug.lower() in active_slugs
            found.append({
                "slug": slug,
                "name": p_name,
                "version": p_ver,
                "latest_version": p_ver,
                "update_available": False,
                "status": "active" if is_active else "inactive",
                "auto_update": slug.lower() in auto_slugs,
            })
        return found
    except Exception as exc:
        logger.warning("discover_live_plugins warning: %s", exc)
        return []


def discover_live_themes(
    wp_dir: Path,
    linux_user: Optional[str] = None,
    php_version: str = "8.4",
    site_root: Optional[Path] = None,
    db_meta: Optional[Dict[str, Any]] = None,
    *,
    use_wp_cli: bool = True,
) -> List[Dict[str, Any]]:
    """Return the exact live themes installed on this WordPress site. Never returns fake/mock themes."""
    try:
        if use_wp_cli and linux_user and not settings.command_dry_run:
            res = run_wp_cli(
                linux_user,
                php_version or "8.4",
                wp_dir,
                ["theme", "list", "--format=json", "--skip-plugins", "--skip-themes"],
            )
            parsed = extract_wp_cli_json(res.stdout) if res.returncode == 0 else None
            if isinstance(parsed, list):
                return [
                    {
                        "slug": str(item.get("name") or "").strip(),
                        "name": (item.get("title") or str(item.get("name") or "").replace("-", " ").title()).strip(),
                        "version": str(item.get("version") or "1.0").strip(),
                        "latest_version": str(item.get("update_version") or item.get("version") or "1.0").strip(),
                        "update_available": item.get("update") == "available",
                        "status": "active" if item.get("status") == "active" else "inactive",
                    }
                    for item in parsed
                    if isinstance(item, dict) and item.get("name")
                ]

        themes_dir = wp_dir / "wp-content" / "themes"
        slugs: List[str] = []
        listed_ok = False
        try:
            if themes_dir.exists() and themes_dir.is_dir():
                for item in sorted(themes_dir.iterdir()):
                    if item.is_dir() and not item.name.startswith("."):
                        slugs.append(item.name)
                listed_ok = True
        except Exception:
            listed_ok = False

        if not listed_ok and linux_user and site_root and not settings.command_dry_run:
            try:
                try:
                    rel_themes = str(themes_dir.relative_to(site_root)).replace("\\", "/")
                except ValueError:
                    rel_themes = "public_html/wp-content/themes"
                res_ls = shell.privileged(
                    "terminal-exec",
                    helper_args=[linux_user, str(site_root), "ls", "-1F", rel_themes],
                    fallback=["ls", "-1F", str(themes_dir)],
                    check=False,
                )
                if res_ls.returncode == 0 and res_ls.stdout:
                    for raw_entry in res_ls.stdout.splitlines():
                        fname = raw_entry.strip()
                        if fname.endswith("/") and not fname.startswith("."):
                            slugs.append(fname[:-1])
            except Exception:
                pass

        active_stylesheet = ((db_meta or {}).get("stylesheet") or "").strip().lower()
        found: List[Dict[str, Any]] = []
        for idx, slug in enumerate(slugs):
            t_name, t_ver = _parse_theme_header_metadata(wp_dir, slug, linux_user=linux_user, site_root=site_root)
            is_active = (slug.lower() == active_stylesheet) if active_stylesheet else (idx == 0)
            found.append({
                "slug": slug,
                "name": t_name,
                "version": t_ver,
                "latest_version": t_ver,
                "update_available": False,
                "status": "active" if is_active else "inactive",
            })
        return found
    except Exception as exc:
        logger.warning("discover_live_themes warning: %s", exc)
        return []


def create_live_snapshot_archive(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    db_name: str,
    snap_id: str,
    *,
    owner_id: Optional[int] = None,
    site_id: Optional[int] = None,
    php_ver: str = "8.4",
    db: Optional[Session] = None,
    require_db_dump: bool = False,
    exclude_rel_paths: Optional[List[str]] = None,
) -> float:
    snap_id = Path((snap_id or "").strip()).name
    snap_dir = site_root / "wp-snapshots"
    snap_file = snap_dir / snap_id
    real_size_mb = 0.1
    if settings.command_dry_run or not snap_id:
        return real_size_mb
    try:
        shell.privileged(
            "terminal-exec",
            helper_args=[linux_user, str(site_root), "mkdir", "-p", "wp-snapshots"],
            fallback=["mkdir", "-p", str(snap_dir)],
            check=False,
        )
    except Exception:
        try:
            snap_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            pass

    db_dump_ok = False
    db_dump_err = ""
    if db_name and is_authorized_wp_database(db_name, owner_id=owner_id, site_id=site_id, db=db):
        rel_sql = f"wp-snapshots/{snap_id}.sql"
        sql_abs = site_root / rel_sql
        try:
            res = run_wp_cli(
                linux_user,
                php_ver,
                wp_dir,
                ["db", "export", str(sql_abs), "--add-drop-table"],
                check=False,
                sensitive=True,
            )
            if res.returncode == 0 and sql_abs.is_file() and not sql_abs.is_symlink() and sql_abs.stat().st_size > 0:
                db_dump_ok = True
            else:
                stage_dir = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
                fd, tmp_sql_str = tempfile.mkstemp(prefix="spanel-upload-", suffix=".sql", dir=stage_dir)
                os.close(fd)
                tmp_sql = Path(tmp_sql_str)
                try:
                    mariadb.export_database(db_name, str(tmp_sql))
                    if tmp_sql.exists() and not tmp_sql.is_symlink() and tmp_sql.stat().st_size > 0:
                        os.chmod(tmp_sql, 0o600)
                        res_inst = shell.privileged(
                            "site-file-install",
                            helper_args=[linux_user, str(site_root), rel_sql, str(tmp_sql)],
                            fallback=["cp", "--", str(tmp_sql), str(sql_abs)],
                            check=False,
                        )
                        if res_inst.returncode == 0 and sql_abs.is_file() and sql_abs.stat().st_size > 0:
                            db_dump_ok = True
                        else:
                            db_dump_err = (res_inst.stderr or res_inst.stdout or "site-file-install failed").strip()[:200]
                            logger.warning("Snapshot DB stage install warning: %s", db_dump_err)
                    else:
                        db_dump_err = "Database export produced an empty SQL file"
                finally:
                    try:
                        tmp_sql.unlink(missing_ok=True)
                    except OSError:
                        pass
        except Exception as exc:
            db_dump_err = str(exc)[:200]
            logger.warning("Snapshot DB dump warning: %s", exc)
    elif require_db_dump:
        db_dump_err = "Authorized WordPress database not found for pre-push snapshot"

    if require_db_dump and not db_dump_ok:
        raise HTTPException(
            status_code=500,
            detail=f"Không thể sao lưu cơ sở dữ liệu trước khi đẩy lên Live (hủy push để bảo vệ dữ liệu): {db_dump_err or 'DB dump failed'}",
        )

    try:
        rel_wp = str(wp_dir.relative_to(site_root)).replace("\\", "/")
    except ValueError:
        rel_wp = "public_html"
    tar_excludes: List[str] = []
    seen_excludes: set[str] = set()
    for ex in exclude_rel_paths or []:
        clean_ex = str(ex or "").strip().strip("/")
        if clean_ex and ".." not in clean_ex.split("/") and clean_ex not in seen_excludes:
            seen_excludes.add(clean_ex)
            if not tar_excludes:
                tar_excludes.append("--anchored")
            tar_excludes.extend(["--exclude", f"./{clean_ex}"])
    res_tar = shell.privileged(
        "terminal-exec",
        helper_args=[linux_user, str(site_root), "tar", *tar_excludes, "-czf", f"wp-snapshots/{snap_id}", "-C", rel_wp, "."],
        fallback=["tar", *tar_excludes, "-czf", str(snap_file), "-C", str(wp_dir), "."],
        check=False,
    )
    if res_tar.returncode != 0:
        err_msg = (res_tar.stderr or res_tar.stdout or "tar -czf failed").strip()[:240]
        raise HTTPException(status_code=500, detail=f"Không thể tạo tệp nén Snapshot: {err_msg}")
    try:
        if snap_file.exists() and not snap_file.is_symlink():
            real_size_mb = max(0.01, round(snap_file.stat().st_size / (1024 * 1024), 2))
    except Exception:
        pass
    return real_size_mb


def restore_live_snapshot(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    db_name: str,
    snapshot_id: Optional[str],
    *,
    inst: Optional[Dict[str, Any]] = None,
    owner_id: Optional[int] = None,
    site_id: Optional[int] = None,
    php_ver: str = "8.4",
    db: Optional[Session] = None,
) -> str:
    snap_id = Path((snapshot_id or "").strip()).name
    if not snap_id:
        raise HTTPException(status_code=400, detail="Vui lòng chọn bản Snapshot cần khôi phục.")
    effective_inst = inst
    if effective_inst is None and site_id is not None:
        effective_inst = (load_toolkit_state_safe().get("instances") or {}).get(str(site_id))
    if isinstance(effective_inst, dict):
        known_ids = {
            str(s.get("id") or "").strip()
            for s in (effective_inst.get("snapshots") or [])
            if isinstance(s, dict) and s.get("id")
        }
        if snap_id not in known_ids:
            raise HTTPException(
                status_code=404,
                detail=f"Không tìm thấy bản Snapshot {snap_id} trong danh sách sao lưu hợp lệ.",
            )
    snap_file = site_root / "wp-snapshots" / snap_id
    if not settings.command_dry_run:
        if not wp_path_exists(site_root, f"wp-snapshots/{snap_id}", linux_user, site_root):
            raise HTTPException(status_code=404, detail=f"Không tìm thấy tệp Snapshot {snap_id} trên ổ đĩa.")
        try:
            rel_wp = str(wp_dir.relative_to(site_root)).replace("\\", "/")
        except ValueError:
            rel_wp = "public_html"
        res_tar = shell.privileged(
            "terminal-exec",
            helper_args=[linux_user, str(site_root), "tar", "-xzf", f"wp-snapshots/{snap_id}", "-C", rel_wp],
            fallback=["tar", "-xzf", str(snap_file), "-C", str(wp_dir)],
            check=False,
        )
        if res_tar.returncode != 0:
            err_msg = (res_tar.stderr or res_tar.stdout or "tar -xzf failed").strip()[:240]
            raise HTTPException(status_code=500, detail=f"Không thể giải nén bản Snapshot {snap_id}: {err_msg}")
        # Ensure any legacy in-docroot SQL dump extracted from older archives is removed immediately
        delete_wp_path(linux_user, site_root, wp_dir, ".spanel-db-snapshot.sql")
        sql_dump = site_root / "wp-snapshots" / f"{snap_id}.sql"
        if (
            db_name
            and is_authorized_wp_database(db_name, owner_id=owner_id, site_id=site_id, db=db)
            and wp_path_exists(site_root, f"wp-snapshots/{snap_id}.sql", linux_user, site_root)
        ):
            res = run_wp_cli(
                linux_user,
                php_ver,
                wp_dir,
                ["db", "import", str(sql_dump)],
                check=False,
                sensitive=True,
            )
            if res.returncode != 0:
                err_msg = (res.stderr or res.stdout or "wp db import failed").strip()[:240]
                raise HTTPException(
                    status_code=400,
                    detail=f"Khôi phục cơ sở dữ liệu từ Snapshot thất bại: {err_msg}",
                )
    return snap_id


def delete_live_snapshot(
    linux_user: str,
    site_root: Path,
    inst: Dict[str, Any],
    snapshot_id: Optional[str],
) -> str:
    snap_id = Path((snapshot_id or "").strip()).name
    if snap_id:
        for fname in (snap_id, f"{snap_id}.sql"):
            snap_file = site_root / "wp-snapshots" / fname
            if not settings.command_dry_run:
                try:
                    shell.privileged(
                        "rm-site",
                        helper_args=[linux_user, str(site_root), str(snap_file)],
                        fallback=["rm", "-f", "--", str(snap_file)],
                        check=False,
                    )
                except Exception:
                    pass
            else:
                try:
                    if not _has_symlink_component(snap_file, site_root) and snap_file.exists() and snap_file.is_file():
                        snap_file.unlink()
                except Exception:
                    pass
    inst["snapshots"] = [s for s in (inst.get("snapshots") or []) if s.get("id") != snap_id]
    return snap_id


def execute_live_clone_or_sync(
    *,
    act: str,
    site: Website,
    target_site: Website,
    db: Session,
    inst: Dict[str, Any],
    state: Dict[str, Any],
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    php_ver: str,
    target_linux_user: str,
    target_site_root: Path,
    target_wp_dir: Path,
    target_subpath: str,
    sync_files: bool,
    sync_database: bool,
    src_cfg_text: str,
    src_db_name: str,
    src_prefix: str,
    set_wp_config_constant_fn: Callable[[str, str, str], str],
    force_new_db: bool = False,
    target_db_name_override: Optional[str] = None,
    source_url_override: Optional[str] = None,
    exclude_rel_paths: Optional[List[str]] = None,
    update_target_instance: bool = True,
) -> Dict[str, Any]:
    target_php_ver = target_site.php_version or php_ver or "8.4"
    try:
        target_linux_user = site_users.ensure_site_runtime(
            target_site.domain, str(target_site_root), target_php_ver, target_linux_user
        )
    except Exception:
        pass

    if not target_subpath.strip("/"):
        target_site.app_type = "wordpress"
        target_site.nginx_rewrite_mode = "front_controller"
    target_site.php_version = target_php_ver
    target_site.linux_user = target_linux_user
    target_site.root_path = str(target_site_root)
    db.commit()

    target_key = str(target_site.id)
    cloned_state = json.loads(json.dumps(inst))
    cloned_state["installed"] = True
    cloned_state["detached"] = False
    cloned_state["subpath"] = target_subpath

    same_site_subpath = target_site.id == site.id and str(wp_dir) != str(target_wp_dir)
    must_create_new_db = bool(
        force_new_db or (act == "clone" and (same_site_subpath or bool(target_subpath.strip("/"))))
    )

    # Snapshot target's own Redis cache configuration and DB credentials BEFORE any file sync so:
    # - act=="clone" (Clone / Create Staging) strips all source Redis config & drop-in
    #   (prevents sharing WP_REDIS_PREFIX / WP_CACHE_KEY_SALT over the same per-user socket).
    # - act=="sync" (Push-to-Live / Sync) preserves the target's own Redis block, drop-in
    #   status, and (when sync_database=False or matching live DB) live wp-config DB credentials (Z3).
    existing_target_cfg = ""
    existing_target_db_creds: Dict[str, str] = {"db_name": "", "db_user": "", "db_password": "", "table_prefix": ""}
    existing_target_redis_block = ""
    existing_target_cache_salt_line = ""
    existing_target_had_dropin = False
    if act == "sync":
        existing_target_cfg = (
            read_wp_file_text(
                target_wp_dir, "wp-config.php", linux_user=target_linux_user, site_root=target_site_root
            )
            or ""
        )
        existing_target_db_creds = _extract_wp_config_db_creds(existing_target_cfg)
        existing_target_redis_block = extract_wp_redis_block(existing_target_cfg)
        if not existing_target_redis_block:
            existing_target_cache_salt_line = extract_wp_cache_key_salt_line(existing_target_cfg)
        existing_target_had_dropin = wp_path_exists(
            target_wp_dir, "wp-content/object-cache.php", linux_user=target_linux_user, site_root=target_site_root
        )

    target_db_acc = None
    if target_db_name_override:
        target_db_acc = (
            db.query(DatabaseAccount)
            .filter(
                DatabaseAccount.db_name == target_db_name_override,
                DatabaseAccount.owner_id == target_site.owner_id,
            )
            .first()
        )
    elif not must_create_new_db:
        target_db_acc = resolve_owned_wp_database(
            db,
            target_site,
            existing_target_db_creds.get("db_name") or None,
        )
        if target_db_acc is not None and src_db_name and target_db_acc.db_name == src_db_name and act == "clone":
            target_db_acc = None

    created_new_db_acc = False
    preserve_existing_target_db = bool(
        act == "sync"
        and not sync_database
        and existing_target_db_creds.get("db_name")
        and existing_target_db_creds.get("db_user")
    )
    if preserve_existing_target_db:
        # Z3: On files-only push/sync, never provision a new DB or overwrite live DB credentials.
        clone_db_name = existing_target_db_creds["db_name"]
        clone_db_user = existing_target_db_creds["db_user"]
        clone_db_pass = existing_target_db_creds["db_password"]
    elif not target_db_acc:
        from app.api.databases import enforce_user_database_limit
        from app.models.entities import User

        target_owner = db.query(User).filter(User.id == target_site.owner_id).first()
        if target_owner is not None:
            enforce_user_database_limit(db, target_owner)
        if act == "clone":
            cloned_state["site_title"] = f"{inst.get('site_title') or site.domain} (Clone)"
        seed = f"{target_site.domain}_{'stg' if same_site_subpath or force_new_db else 'cln'}_{secrets.token_hex(3)}"
        try:
            db_info = mariadb.create_database(seed, prefix="wp")
            clone_db_name = db_info["db_name"]
            clone_db_user = db_info["db_user"]
            clone_db_pass = db_info["db_password"]
        except Exception:
            clone_db_name = mariadb.safe_db_identifier(seed, "wp")
            clone_db_user = mariadb.safe_db_identifier(clone_db_name, "u")
            clone_db_pass = mariadb.random_password(20)
            try:
                mariadb.create_database_credentials(
                    clone_db_name, clone_db_user, clone_db_pass, allow_existing_user=False
                )
            except Exception:
                pass
        if src_db_name and clone_db_name == src_db_name:
            raise HTTPException(
                status_code=409,
                detail="Không thể dùng chung cơ sở dữ liệu giữa site nguồn và đích khi nhân bản/staging.",
            )
        existing_clone_db = db.query(DatabaseAccount).filter(DatabaseAccount.db_name == clone_db_name).first()
        if not existing_clone_db:
            target_db_acc = DatabaseAccount(
                owner_id=target_site.owner_id,
                website_id=target_site.id,
                db_name=clone_db_name,
                db_user=clone_db_user,
                db_password=encrypt(clone_db_pass),
            )
            db.add(target_db_acc)
            created_new_db_acc = True
        elif existing_clone_db.owner_id == target_site.owner_id:
            existing_clone_db.website_id = target_site.id
            existing_clone_db.db_user = clone_db_user
            existing_clone_db.db_password = encrypt(clone_db_pass)
            target_db_acc = existing_clone_db
        else:
            raise HTTPException(status_code=409, detail="Xung đột tên cơ sở dữ liệu khi nhân bản.")
        db.commit()
    else:
        clone_db_name = target_db_acc.db_name
        clone_db_user = target_db_acc.db_user
        try:
            clone_db_pass = decrypt(target_db_acc.db_password)
        except Exception:
            clone_db_pass = mariadb.random_password(20)

    if sync_database and src_db_name and clone_db_name and src_db_name == clone_db_name:
        raise HTTPException(
            status_code=400,
            detail="Cơ sở dữ liệu nguồn và đích trùng nhau — hủy thao tác để bảo vệ dữ liệu production.",
        )

    created_target_subpath_dir = False

    def _cleanup_on_failure() -> None:
        if created_target_subpath_dir:
            try:
                purge_wp_directory(
                    target_linux_user,
                    target_site_root,
                    target_wp_dir,
                    recreate_empty_docroot=False,
                )
            except Exception:
                pass
        if not created_new_db_acc:
            return
        try:
            mariadb.drop_database(clone_db_name, clone_db_user)
        except Exception:
            pass
        try:
            if target_db_acc is not None:
                db.delete(target_db_acc)
                db.commit()
        except Exception:
            try:
                db.rollback()
            except Exception:
                pass

    try:
        if sync_files and not settings.command_dry_run and str(wp_dir) != str(target_wp_dir):
            src_stage_rel = f"wp-snapshots/.clone-src-{secrets.token_hex(6)}.tar.gz"
            src_stage_abs = site_root / src_stage_rel
            rel_stage = ".spanel-wp-clone-stage.tar.gz"
            stage_dest = target_site_root / rel_stage
            tmp_upload: Optional[Path] = None
            try:
                shell.privileged(
                    "terminal-exec",
                    helper_args=[linux_user, str(site_root), "mkdir", "-p", "wp-snapshots"],
                    fallback=["mkdir", "-p", str(site_root / "wp-snapshots")],
                    check=False,
                )
                try:
                    rel_src_wp = str(wp_dir.relative_to(site_root)).replace("\\", "/")
                except ValueError:
                    rel_src_wp = "public_html"
                tar_excludes: List[str] = []
                seen_excludes: set[str] = set()
                all_excludes = list(exclude_rel_paths or [])
                if same_site_subpath and target_subpath.strip("/"):
                    all_excludes.append(target_subpath.strip("/"))
                for ex in all_excludes:
                    clean_ex = str(ex or "").strip().strip("/")
                    if clean_ex and ".." not in clean_ex.split("/") and clean_ex not in seen_excludes:
                        seen_excludes.add(clean_ex)
                        if not tar_excludes:
                            tar_excludes.append("--anchored")
                        tar_excludes.extend(["--exclude", f"./{clean_ex}"])
                res_pack = shell.privileged(
                    "terminal-exec",
                    helper_args=[linux_user, str(site_root), "tar", *tar_excludes, "-czf", src_stage_rel, "-C", rel_src_wp, "."],
                    fallback=["tar", *tar_excludes, "-czf", str(src_stage_abs), "-C", str(wp_dir), "."],
                    check=False,
                )
                if res_pack.returncode != 0:
                    err_msg = (res_pack.stderr or res_pack.stdout or "Failed to archive source WordPress files").strip()[:240]
                    raise HTTPException(status_code=500, detail=f"Không thể đóng gói mã nguồn WordPress nguồn: {err_msg}")

                try:
                    src_fd = _open_tenant_regular_file_fd(src_stage_abs, linux_user=linux_user, site_root=site_root)
                except Exception as exc:
                    raise HTTPException(status_code=500, detail=f"Gói nguồn không hợp lệ: {exc}") from exc

                dst_fd = -1
                try:
                    stage_dir = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
                    dst_fd, tmp_upload_str = tempfile.mkstemp(prefix="spanel-upload-", suffix=".tar.gz", dir=stage_dir)
                    tmp_upload = Path(tmp_upload_str)
                    with os.fdopen(src_fd, "rb") as src_f:
                        src_fd = -1
                        with os.fdopen(dst_fd, "wb") as dst_f:
                            dst_fd = -1
                            while True:
                                chunk = src_f.read(65536)
                                if not chunk:
                                    break
                                dst_f.write(chunk)
                    os.chmod(tmp_upload, 0o600)
                finally:
                    if src_fd >= 0:
                        try:
                            os.close(src_fd)
                        except OSError:
                            pass
                    if dst_fd >= 0:
                        try:
                            os.close(dst_fd)
                        except OSError:
                            pass

                res_install = shell.privileged(
                    "site-file-install",
                    helper_args=[target_linux_user, str(target_site_root), rel_stage, str(tmp_upload)],
                    fallback=["cp", "--", str(tmp_upload), str(stage_dest)],
                    check=False,
                )
                if res_install.returncode != 0:
                    err_msg = (res_install.stderr or res_install.stdout or "site-file-install failed").strip()[:240]
                    raise HTTPException(status_code=500, detail=f"Không thể chuyển gói mã nguồn sang site đích: {err_msg}")

                try:
                    rel_dst_wp = str(target_wp_dir.relative_to(target_site_root)).replace("\\", "/")
                except ValueError:
                    rel_dst_wp = "public_html"

                # Z2: Create target_wp_dir (e.g. public_html/staging) before tar -xzf -C
                # and remember whether we created it so failure rolls it back cleanly.
                target_existed_before = (
                    wp_path_exists(
                        target_site_root,
                        rel_dst_wp,
                        linux_user=target_linux_user,
                        site_root=target_site_root,
                    )
                    or target_wp_dir.exists()
                )
                res_mkdir = shell.privileged(
                    "terminal-exec",
                    helper_args=[target_linux_user, str(target_site_root), "mkdir", "-p", rel_dst_wp],
                    fallback=["mkdir", "-p", str(target_wp_dir)],
                    check=False,
                )
                if res_mkdir.returncode != 0:
                    err_msg = (res_mkdir.stderr or res_mkdir.stdout or "mkdir -p failed").strip()[:240]
                    raise HTTPException(status_code=500, detail=f"Không thể tạo thư mục đích WordPress ({rel_dst_wp}): {err_msg}")
                if target_subpath.strip("/") and not target_existed_before:
                    created_target_subpath_dir = True

                delete_wp_path(target_linux_user, target_site_root, target_wp_dir, "index.html")
                res_extract = shell.privileged(
                    "terminal-exec",
                    helper_args=[
                        target_linux_user,
                        str(target_site_root),
                        "tar",
                        "-xzf",
                        rel_stage,
                        "-C",
                        rel_dst_wp,
                    ],
                    fallback=["tar", "-xzf", str(stage_dest), "-C", str(target_wp_dir)],
                    check=False,
                )
                delete_wp_path(target_linux_user, target_site_root, target_site_root, rel_stage)
                if res_extract.returncode != 0:
                    err_msg = (res_extract.stderr or res_extract.stdout or "tar -xzf failed").strip()[:240]
                    raise HTTPException(status_code=500, detail=f"Không thể giải nén mã nguồn tại site đích: {err_msg}")
                wordpress.fix_permissions(str(target_site_root), target_linux_user)
            except HTTPException:
                raise
            except Exception as exc:
                logger.warning("Clone/Sync file copy error: %s", exc)
                raise HTTPException(status_code=500, detail=f"Đồng bộ tệp mã nguồn WordPress thất bại: {exc}") from exc
            finally:
                if tmp_upload is not None:
                    try:
                        tmp_upload.unlink(missing_ok=True)
                    except OSError:
                        pass
                delete_wp_path(linux_user, site_root, site_root, src_stage_rel)

        if sync_database and not settings.command_dry_run:
            # Z3: Never silently skip database copy when sync_database=True and either DB is unauthorized/missing.
            if not src_db_name or not is_authorized_wp_database(src_db_name, owner_id=site.owner_id, db=db):
                raise HTTPException(
                    status_code=400,
                    detail="Cơ sở dữ liệu WordPress nguồn không tồn tại hoặc không thuộc quyền sở hữu của tài khoản.",
                )
            if not clone_db_name or not is_authorized_wp_database(clone_db_name, owner_id=target_site.owner_id, db=db):
                raise HTTPException(
                    status_code=400,
                    detail="Cơ sở dữ liệu WordPress đích không tồn tại hoặc không thuộc quyền sở hữu của tài khoản.",
                )
            try:
                with tempfile.TemporaryDirectory(prefix="spanel-wpdb-") as tmp_dir:
                    tmp_sql = Path(tmp_dir) / "clone.sql"
                    mariadb.export_database(src_db_name, str(tmp_sql))
                    mariadb.import_database_as_tenant(
                        clone_db_name,
                        str(tmp_sql),
                        db_user=clone_db_user,
                        db_password=clone_db_pass,
                    )
            except HTTPException:
                raise
            except Exception as exc:
                logger.warning("Clone/Sync database copy error: %s", exc)
                raise HTTPException(status_code=500, detail=f"Đồng bộ cơ sở dữ liệu WordPress thất bại: {exc}") from exc
    except Exception:
        _cleanup_on_failure()
        raise

    if act == "sync" and existing_target_cfg.strip():
        # R28 A2 + P3-2: Push-to-Live starts from the destination (live) wp-config.php
        # so manual WP_REDIS_* constants, WP_CACHE (used by page-cache drop-ins such
        # as advanced-cache.php), custom production constants, and quoted DB_PASSWORD
        # lines are never stripped or overwritten.
        target_cfg = existing_target_cfg
        if sync_database and src_prefix:
            target_cfg = _set_wp_table_prefix(target_cfg, src_prefix)
        live_db_name = existing_target_db_creds.get("db_name") or ""
        live_db_user = existing_target_db_creds.get("db_user") or ""
        if clone_db_name and clone_db_name != live_db_name:
            target_cfg = set_wp_config_constant_fn(target_cfg, "DB_NAME", f"'{clone_db_name}'")
        if clone_db_user and clone_db_user != live_db_user:
            target_cfg = set_wp_config_constant_fn(target_cfg, "DB_USER", f"'{clone_db_user}'")
        if (
            not preserve_existing_target_db
            and clone_db_pass
            and (
                clone_db_name != live_db_name
                or clone_db_user != live_db_user
                or not existing_target_db_creds.get("db_password")
            )
        ):
            escaped_pw = clone_db_pass.replace("\\", "\\\\").replace("'", "\\'")
            target_cfg = set_wp_config_constant_fn(target_cfg, "DB_PASSWORD", f"'{escaped_pw}'")
    else:
        target_cfg = strip_all_wp_redis_config(
            src_cfg_text
            or wordpress._render_wp_config(
                clone_db_name, clone_db_user, clone_db_pass, table_prefix=src_prefix
            )
        )
        if act == "sync":
            if existing_target_redis_block:
                target_cfg = apply_wp_redis_block(target_cfg, existing_target_redis_block)
            elif existing_target_cache_salt_line:
                target_cfg = apply_wp_redis_block(target_cfg, existing_target_cache_salt_line)
            if not sync_database and existing_target_db_creds.get("table_prefix"):
                target_cfg = _set_wp_table_prefix(target_cfg, existing_target_db_creds["table_prefix"])
        target_cfg = set_wp_config_constant_fn(target_cfg, "DB_NAME", f"'{clone_db_name}'")
        target_cfg = set_wp_config_constant_fn(target_cfg, "DB_USER", f"'{clone_db_user}'")
        escaped_pw = (clone_db_pass or "").replace("\\", "\\\\").replace("'", "\\'")
        if clone_db_pass or not preserve_existing_target_db:
            target_cfg = set_wp_config_constant_fn(target_cfg, "DB_PASSWORD", f"'{escaped_pw}'")
    write_wp_file_text(target_linux_user, target_site_root, target_wp_dir, "wp-config.php", target_cfg, "0640")

    # Isolate Redis object-cache drop-in:
    # - Cloned / staging installs must start with Redis cache disabled (remove copied drop-in).
    # - Synced installs only keep drop-in if target already had one enabled before sync.
    if act == "clone" or not existing_target_had_dropin:
        delete_wp_path(target_linux_user, target_site_root, target_wp_dir, "wp-content/object-cache.php")

    src_scheme = "https" if site.ssl_enabled else "http"
    dst_scheme = "https" if target_site.ssl_enabled else "http"
    src_sub = f"/{inst['subpath'].strip('/')}" if inst.get("subpath", "").strip("/") else ""
    dst_sub = f"/{target_subpath.strip('/')}" if target_subpath.strip("/") else ""
    src_url = source_url_override.rstrip("/") if source_url_override else f"{src_scheme}://{site.domain}{src_sub}"
    dst_url = f"{dst_scheme}://{target_site.domain}{dst_sub}"

    if sync_database:
        update_wp_db_option_direct(
            clone_db_name, src_prefix, "siteurl", dst_url, owner_id=target_site.owner_id, db=db
        )
        update_wp_db_option_direct(
            clone_db_name, src_prefix, "home", dst_url, owner_id=target_site.owner_id, db=db
        )
        if src_url != dst_url:
            run_wp_cli(
                target_linux_user,
                target_php_ver,
                target_wp_dir,
                ["search-replace", "--all-tables", "--precise", "--skip-plugins", "--skip-themes", "--", src_url, dst_url],
            )
        if act == "sync" and existing_target_had_dropin and not settings.command_dry_run:
            # Flush target object cache so post-push DB updates take effect immediately.
            try:
                run_wp_cli(
                    target_linux_user,
                    target_php_ver,
                    target_wp_dir,
                    ["cache", "flush"],
                    skip_plugins=False,
                )
            except Exception:
                pass

    try:
        from app.api.websites import _rewrite_website_vhost

        php_socket = site_users.site_php_fpm_socket(target_linux_user, str(target_site_root), target_php_ver)
        eff_app_type = target_site.app_type if target_subpath.strip("/") else "wordpress"
        eff_rewrite_mode = (target_site.nginx_rewrite_mode or "front_controller") if target_subpath.strip("/") else "front_controller"
        vhost_overrides: Dict[str, Any] = {}
        if same_site_subpath and target_subpath.strip("/"):
            vhost_overrides["wp_staging_subpaths"] = [target_subpath.strip("/").lower()]
        _rewrite_website_vhost(
            target_site,
            root_path=str(target_site_root),
            linux_user=target_linux_user,
            app_type=eff_app_type,
            php_version=target_php_ver,
            php_fpm_socket_override=php_socket,
            document_root=target_site.document_root or "public_html",
            rewrite_mode=eff_rewrite_mode,
            **vhost_overrides,
        )
    except Exception:
        pass

    cloned_state["db_name"] = clone_db_name
    cloned_state["db_user"] = clone_db_user
    cloned_state["table_prefix"] = src_prefix
    cloned_state["installed_at"] = datetime.now(timezone.utc).isoformat()
    if update_target_instance and not same_site_subpath:
        state.setdefault("instances", {})[target_key] = cloned_state

    return {
        "db_name": clone_db_name,
        "db_user": clone_db_user,
        "created_new_db": created_new_db_acc,
        "src_url": src_url,
        "dst_url": dst_url,
        "target_wp_dir": str(target_wp_dir),
    }


def drop_staging_database(
    db: Session,
    *,
    owner_id: int,
    staging_db_name: str,
    live_db_name: str = "",
    fallback_db_user: str = "",
) -> bool:
    """Safely drop a dedicated staging database and its DatabaseAccount (never touching live_db_name)."""
    stg_name = (staging_db_name or "").strip()
    live_name = (live_db_name or "").strip()
    if not stg_name or (live_name and stg_name == live_name):
        return False
    stg_db_acc = (
        db.query(DatabaseAccount)
        .filter(
            DatabaseAccount.db_name == stg_name,
            DatabaseAccount.owner_id == owner_id,
        )
        .first()
    )
    if stg_db_acc is None:
        return False
    drop_user = stg_db_acc.db_user or fallback_db_user
    try:
        mariadb.drop_database(stg_db_acc.db_name, drop_user)
    except Exception as exc:
        logger.warning("Failed to drop staging database %s: %s", stg_db_acc.db_name, exc)
        # P3-6: Do not delete the DatabaseAccount row if MariaDB failed to drop the DB,
        # otherwise the database becomes an untrackable orphan.
        raise HTTPException(
            status_code=500,
            detail=f"Không thể xóa cơ sở dữ liệu staging '{stg_db_acc.db_name}': {exc}",
        ) from exc
    db.delete(stg_db_acc)
    db.commit()
    return True


def apply_wp_password_protection(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    inst: Optional[Dict[str, Any]] = None,
    *,
    enabled: Optional[bool] = None,
    username: Optional[str] = None,
    password: Optional[str] = None,
    auth_user: Optional[str] = None,
    auth_password: Optional[str] = None,
    saved_inst: Optional[Dict[str, Any]] = None,
) -> None:
    """Enforce HTTP Basic Auth via an MU-plugin with PBKDF2-HMAC-SHA256 instead of
    writing plaintext .htpasswd into public_html."""
    target_inst = inst if isinstance(inst, dict) else (saved_inst if isinstance(saved_inst, dict) else {})
    eff_user = username if username is not None else auth_user
    eff_pass = password if password is not None else auth_password

    if eff_user is not None and eff_user.strip():
        clean_u = re.sub(r"[^a-zA-Z0-9._@-]", "", eff_user.strip())[:64]
        if clean_u:
            target_inst["password_protection_user"] = clean_u
            target_inst["basic_auth_user"] = clean_u
    if eff_pass is not None and eff_pass.strip():
        raw_pw = eff_pass.strip()
        if len(raw_pw) < 6:
            raise HTTPException(
                status_code=400,
                detail="Mật khẩu bảo vệ trang phải có ít nhất 6 ký tự.",
            )
        salt = secrets.token_hex(16)
        digest = hashlib.pbkdf2_hmac("sha256", raw_pw.encode("utf-8"), salt.encode("ascii"), 100_000).hex()
        target_inst["password_protection_hash"] = f"pbkdf2_sha256$100000${salt}${digest}"
        target_inst.pop("password_protection_password", None)

    want_enabled = bool(enabled) if enabled is not None else bool(target_inst.get("password_protection_enabled"))
    if want_enabled:
        pw_hash = target_inst.get("password_protection_hash") or ""
        if not pw_hash.startswith("pbkdf2_sha256$"):
            target_inst["password_protection_enabled"] = False
            if isinstance(target_inst.get("toggles"), dict):
                target_inst["toggles"]["password_protection"] = False
            raise HTTPException(
                status_code=400,
                detail="Vui lòng thiết lập mật khẩu bảo vệ trang (tối thiểu 6 ký tự) trước khi bật khóa HTTP Basic Auth.",
            )

    if enabled is not None:
        target_inst["password_protection_enabled"] = bool(enabled)
        if isinstance(target_inst.get("toggles"), dict):
            target_inst["toggles"]["password_protection"] = bool(enabled)

    # Always remove any legacy plaintext .htpasswd from docroot
    delete_wp_path(linux_user, site_root, wp_dir, ".htpasswd")

    if target_inst.get("password_protection_enabled"):
        pw_hash = target_inst.get("password_protection_hash") or ""
        _, iter_str, salt, digest = pw_hash.split("$", 3)
        user_str = (
            re.sub(
                r"[^a-zA-Z0-9._@-]",
                "",
                (target_inst.get("password_protection_user") or target_inst.get("basic_auth_user") or "preview"),
            )
            or "preview"
        )
        target_inst["password_protection_user"] = user_str
        target_inst["basic_auth_user"] = user_str
        mu_php = (
            "<?php\n"
            "/**\n"
            " * Plugin Name: SPanel HTTP Basic Auth Guard\n"
            " * Description: Enforces HTTP Basic Auth across Nginx + PHP-FPM without exposing .htpasswd.\n"
            " */\n"
            "if (defined('WP_CLI') && WP_CLI) { return; }\n"
            "if (defined('DOING_CRON') && DOING_CRON) { return; }\n"
            "add_action('init', function() {\n"
            f"    $expected_user = '{user_str}';\n"
            f"    $salt = '{salt}';\n"
            f"    $expected_digest = '{digest}';\n"
            "    $u = isset($_SERVER['PHP_AUTH_USER']) ? (string)$_SERVER['PHP_AUTH_USER'] : '';\n"
            "    $p = isset($_SERVER['PHP_AUTH_PW']) ? (string)$_SERVER['PHP_AUTH_PW'] : '';\n"
            f"    $calc = hash_pbkdf2('sha256', $p, $salt, {int(iter_str)}, 64, false);\n"
            "    if (!hash_equals($expected_user, $u) || !hash_equals($expected_digest, $calc)) {\n"
            "        header('WWW-Authenticate: Basic realm=\"Protected WordPress Site\"');\n"
            "        header('HTTP/1.0 401 Unauthorized');\n"
            "        exit('401 Unauthorized - Protected by SPanel');\n"
            "    }\n"
            "}, 1);\n"
        )
        write_wp_file_text(
            linux_user,
            site_root,
            wp_dir,
            "wp-content/mu-plugins/spanel-password-protect.php",
            mu_php,
            "0640",
        )
    else:
        delete_wp_path(
            linux_user,
            site_root,
            wp_dir,
            "wp-content/mu-plugins/spanel-password-protect.php",
        )
    clear_nginx_fastcgi_cache()


def clear_nginx_fastcgi_cache() -> None:
    """Flush Nginx FastCGI page cache so visitor-facing mode/config changes take effect immediately."""
    if settings.command_dry_run:
        return
    try:
        shell.privileged(
            "fastcgi-cache-clear",
            fallback=["sh", "-c", "rm -rf /var/cache/nginx/spanel-fastcgi/* 2>/dev/null || true"],
            check=False,
        )
    except Exception as exc:
        logger.debug("clear_nginx_fastcgi_cache warning: %s", exc)


def sync_wordpress_fastcgi_cache_vhost(domain: str, enabled: bool) -> bool:
    """Enable or disable the SPANEL FASTCGI CACHE blocks in the website's Nginx vhost."""
    if settings.command_dry_run:
        return True
    try:
        target = nginx._vhost_path(domain)
        if not target.exists():
            return False
        existing = target.read_text(encoding="utf-8")
        new_content = nginx._replace_fastcgi_cache_blocks(existing, enabled=bool(enabled))
        if new_content != existing:
            nginx._write_backup(target, existing)
            target.write_text(new_content, encoding="utf-8")
            nginx._test_and_reload(target, existing)
        if not enabled:
            clear_nginx_fastcgi_cache()
        return True
    except Exception as exc:
        logger.debug("sync_wordpress_fastcgi_cache_vhost(%s, %s) skipped: %s", domain, enabled, exc)
        return False


MAINTENANCE_BG_PRESETS: Dict[str, str] = {
    "emerald_ocean": "linear-gradient(135deg, #064e3b 0%, #0f172a 55%, #022c22 100%)",
    "midnight_nebula": "linear-gradient(135deg, #1e1b4b 0%, #0f172a 52%, #3b0764 100%)",
    "warm_sunrise": "linear-gradient(135deg, #7c2d12 0%, #1e293b 55%, #0f172a 100%)",
}
MAX_MAINTENANCE_BG_BYTES = 5 * 1024 * 1024
DEFAULT_MAINTENANCE_TITLE = "Website đang bảo trì nâng cấp"
DEFAULT_MAINTENANCE_MESSAGE = "Website đang được bảo trì và nâng cấp định kỳ. Vui lòng quay lại sau ít phút!"


def detect_safe_image_extension(raw_bytes: bytes) -> Optional[str]:
    """Inspect magic bytes to confirm genuine raster image content (JPG, PNG, WEBP, GIF)."""
    if not raw_bytes:
        return None
    if raw_bytes.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WEBP":
        return "webp"
    if raw_bytes.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    return None


def sanitize_maintenance_bg_url(raw_url: Optional[str]) -> str:
    """Validate and normalize a maintenance background image URL (site-relative /... or https://...)."""
    clean = (raw_url or "").strip()
    if not clean:
        return ""
    if len(clean) > 500 or any(ord(ch) < 32 or ch in "'\"()\\;<>" for ch in clean):
        raise HTTPException(
            status_code=400,
            detail="Đường dẫn hình nền bảo trì chứa ký tự không hợp lệ hoặc quá dài.",
        )
    if clean.startswith("/"):
        if clean.startswith("//") or ".." in clean:
            raise HTTPException(
                status_code=400,
                detail="Đường dẫn hình nền nội bộ không hợp lệ.",
            )
        return clean
    if re.match(r"^https://[A-Za-z0-9.\-]+(?::\d{1,5})?(?:/[^\s]*)?$", clean):
        return clean
    raise HTTPException(
        status_code=400,
        detail="Đường dẫn hình nền bảo trì phải bắt đầu bằng https:// hoặc tải ảnh trực tiếp từ máy tính.",
    )


def maintenance_bypass_token_for_secret(secret_hex: str) -> str:
    clean_secret = (secret_hex or "").strip()
    if not clean_secret:
        return ""
    return hmac.new(clean_secret.encode("ascii", errors="ignore"), b"wp_maint_admin", hashlib.sha256).hexdigest()


def ensure_maintenance_bypass_secret(inst: Dict[str, Any]) -> str:
    existing = str(inst.get("maintenance_bypass_secret") or "").strip()
    if re.fullmatch(r"^[0-9a-f]{32,64}$", existing):
        return existing
    fresh = secrets.token_hex(24)
    inst["maintenance_bypass_secret"] = fresh
    return fresh


def remove_maintenance_background_image(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    inst: Dict[str, Any],
) -> None:
    old_rel = str(inst.get("maintenance_bg_rel_path") or "").strip()
    if old_rel and not (".." in old_rel or old_rel.startswith("/")):
        delete_wp_path(linux_user, site_root, wp_dir, old_rel)
    inst["maintenance_bg_rel_path"] = ""
    inst["maintenance_bg_url"] = ""


def install_maintenance_background_image(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    subpath: str,
    raw_bytes: bytes,
    inst: Dict[str, Any],
) -> Dict[str, str]:
    """Validate magic bytes, stage securely, and install a maintenance background image into wp-content/maintenance-assets/."""
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="Tệp ảnh tải lên đang rỗng.")
    if len(raw_bytes) > MAX_MAINTENANCE_BG_BYTES:
        raise HTTPException(status_code=400, detail="Kích thước ảnh nền vượt quá giới hạn tối đa 5 MB.")
    ext = detect_safe_image_extension(raw_bytes)
    if not ext:
        raise HTTPException(
            status_code=400,
            detail="Định dạng ảnh không hợp lệ. Chỉ chấp nhận tệp ảnh thật JPG, PNG, WEBP hoặc GIF.",
        )

    fname = f"maintenance-bg-{secrets.token_hex(8)}.{ext}"
    rel_inside_wp = f"wp-content/maintenance-assets/{fname}"
    target_abs = wp_dir / rel_inside_wp
    try:
        rel_to_root = str(target_abs.relative_to(site_root)).replace("\\", "/")
    except ValueError:
        rel_to_root = f"public_html/{rel_inside_wp}"

    if not settings.command_dry_run:
        stage_dir = "/tmp" if os.name != "nt" and Path("/tmp").is_dir() else None
        fd, tmp_upload_str = tempfile.mkstemp(prefix="spanel-upload-", suffix=f".{ext}", dir=stage_dir)
        tmp_upload = Path(tmp_upload_str)
        try:
            with os.fdopen(fd, "wb") as handle:
                fd = -1
                handle.write(raw_bytes)
            os.chmod(tmp_upload, 0o600)
            res = shell.privileged(
                "site-file-install",
                helper_args=[linux_user, str(site_root), rel_to_root, str(tmp_upload)],
                fallback=[
                    "sh",
                    "-c",
                    'mkdir -p "$(dirname "$2")" && cp -- "$1" "$2" && chmod 0644 "$2"',
                    "sh",
                    str(tmp_upload),
                    str(target_abs),
                ],
                check=False,
            )
            if getattr(res, "returncode", 1) != 0:
                err_msg = (getattr(res, "stderr", "") or getattr(res, "stdout", "") or "site-file-install failed").strip()[:220]
                raise HTTPException(
                    status_code=500,
                    detail=f"Không thể lưu ảnh nền trang bảo trì: {err_msg}",
                )
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
            try:
                tmp_upload.unlink(missing_ok=True)
            except OSError:
                pass
    else:
        if not _has_symlink_component(target_abs, site_root):
            target_abs.parent.mkdir(parents=True, exist_ok=True)
            target_abs.write_bytes(raw_bytes)

    old_rel = str(inst.get("maintenance_bg_rel_path") or "").strip()
    if old_rel and old_rel != rel_inside_wp and not (".." in old_rel or old_rel.startswith("/")):
        delete_wp_path(linux_user, site_root, wp_dir, old_rel)

    clean_sub = (subpath or "").strip().strip("/")
    url_prefix = f"/{clean_sub}" if clean_sub else ""
    bg_url = f"{url_prefix}/{rel_inside_wp}"
    inst["maintenance_bg_rel_path"] = rel_inside_wp
    inst["maintenance_bg_url"] = bg_url
    return {"bg_rel_path": rel_inside_wp, "bg_url": bg_url}


def render_maintenance_dropin_php(
    site_title: str,
    title: str,
    message: str,
    bg_url: str = "",
    bg_preset: str = "emerald_ocean",
    overlay_opacity: int = 55,
) -> str:
    """Render wp-content/maintenance.php so WordPress Core serves an HTTP 503 page with the exact user-configured message & background."""
    safe_site_title = html.escape((site_title or "Website").strip()[:160], quote=True)
    safe_heading = html.escape((title or DEFAULT_MAINTENANCE_TITLE).strip()[:200], quote=True)
    raw_msg = (message or DEFAULT_MAINTENANCE_MESSAGE).strip()[:2000]
    safe_msg_html = "<br>\n".join(html.escape(line, quote=True) for line in raw_msg.splitlines()) or html.escape(
        DEFAULT_MAINTENANCE_MESSAGE, quote=True
    )

    preset_css = MAINTENANCE_BG_PRESETS.get(bg_preset or "", MAINTENANCE_BG_PRESETS["emerald_ocean"])
    safe_bg = sanitize_maintenance_bg_url(bg_url) if bg_url else ""
    clamped_overlay = max(20, min(90, int(overlay_opacity if overlay_opacity is not None else 55)))
    alpha_top = round(clamped_overlay / 100.0, 2)
    alpha_bottom = round(min(0.95, (clamped_overlay + 12) / 100.0), 2)

    if safe_bg:
        body_bg_css = (
            f"background-color: #0f172a;\n"
            f"            background-image: linear-gradient(180deg, rgba(15, 23, 42, {alpha_top}) 0%, rgba(2, 6, 23, {alpha_bottom}) 100%), url('{safe_bg}');\n"
            f"            background-size: cover;\n"
            f"            background-position: center center;\n"
            f"            background-repeat: no-repeat;\n"
            f"            background-attachment: fixed;"
        )
    else:
        body_bg_css = f"background: {preset_css};"

    return (
        "<?php\n"
        "$protocol = (isset($_SERVER['SERVER_PROTOCOL']) && in_array($_SERVER['SERVER_PROTOCOL'], array('HTTP/1.1', 'HTTP/2', 'HTTP/2.0', 'HTTP/3'), true))\n"
        "    ? $_SERVER['SERVER_PROTOCOL']\n"
        "    : 'HTTP/1.0';\n"
        "header(\"$protocol 503 Service Unavailable\", true, 503);\n"
        "header('Content-Type: text/html; charset=utf-8');\n"
        "header('Retry-After: 3600');\n"
        "header('Cache-Control: no-store, no-cache, must-revalidate, max-age=0');\n"
        "header('Pragma: no-cache');\n"
        "?>\n"
        "<!DOCTYPE html>\n"
        "<html lang=\"vi\">\n"
        "<head>\n"
        "    <meta charset=\"utf-8\">\n"
        "    <meta name=\"viewport\" content=\"width=device-width, initial-scale=1\">\n"
        "    <meta name=\"robots\" content=\"noindex, nofollow\">\n"
        f"    <title>{safe_heading} — {safe_site_title}</title>\n"
        "    <style>\n"
        "        * { box-sizing: border-box; margin: 0; padding: 0; }\n"
        "        body {\n"
        "            min-height: 100vh;\n"
        "            display: flex;\n"
        "            align-items: center;\n"
        "            justify-content: center;\n"
        "            padding: 24px;\n"
        "            font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, 'Helvetica Neue', Arial, sans-serif;\n"
        "            color: #f8fafc;\n"
        f"            {body_bg_css}\n"
        "        }\n"
        "        .maint-card {\n"
        "            width: 100%;\n"
        "            max-width: 640px;\n"
        "            padding: 44px 40px;\n"
        "            border-radius: 24px;\n"
        "            background: rgba(15, 23, 42, 0.72);\n"
        "            backdrop-filter: blur(18px);\n"
        "            -webkit-backdrop-filter: blur(18px);\n"
        "            border: 1px solid rgba(255, 255, 255, 0.16);\n"
        "            box-shadow: 0 25px 60px -15px rgba(0, 0, 0, 0.55);\n"
        "            text-align: center;\n"
        "        }\n"
        "        .maint-badge {\n"
        "            display: inline-flex;\n"
        "            align-items: center;\n"
        "            gap: 8px;\n"
        "            padding: 6px 14px;\n"
        "            border-radius: 999px;\n"
        "            background: rgba(16, 185, 129, 0.18);\n"
        "            border: 1px solid rgba(52, 211, 153, 0.35);\n"
        "            color: #6ee7b7;\n"
        "            font-size: 12px;\n"
        "            font-weight: 700;\n"
        "            letter-spacing: 0.06em;\n"
        "            text-transform: uppercase;\n"
        "            margin-bottom: 22px;\n"
        "        }\n"
        "        .maint-dot {\n"
        "            width: 8px;\n"
        "            height: 8px;\n"
        "            border-radius: 50%;\n"
        "            background: #34d399;\n"
        "            box-shadow: 0 0 10px #34d399;\n"
        "            animation: maintPulse 1.8s ease-in-out infinite;\n"
        "        }\n"
        "        @keyframes maintPulse {\n"
        "            0%, 100% { opacity: 1; transform: scale(1); }\n"
        "            50% { opacity: 0.45; transform: scale(0.85); }\n"
        "        }\n"
        "        h1 {\n"
        "            font-size: clamp(24px, 4vw, 34px);\n"
        "            font-weight: 800;\n"
        "            line-height: 1.28;\n"
        "            color: #ffffff;\n"
        "            margin-bottom: 16px;\n"
        "            letter-spacing: -0.02em;\n"
        "        }\n"
        "        .maint-message {\n"
        "            font-size: 16px;\n"
        "            line-height: 1.7;\n"
        "            color: #cbd5e1;\n"
        "            margin-bottom: 28px;\n"
        "            word-break: break-word;\n"
        "        }\n"
        "        .maint-footer {\n"
        "            padding-top: 20px;\n"
        "            border-top: 1px solid rgba(255, 255, 255, 0.1);\n"
        "            font-size: 13px;\n"
        "            color: #94a3b8;\n"
        "        }\n"
        "        @media (max-width: 480px) {\n"
        "            .maint-card { padding: 32px 24px; border-radius: 20px; }\n"
        "        }\n"
        "    </style>\n"
        "</head>\n"
        "<body>\n"
        "    <main class=\"maint-card\" role=\"main\">\n"
        "        <div class=\"maint-badge\"><span class=\"maint-dot\"></span>Đang bảo trì hệ thống</div>\n"
        f"        <h1>{safe_heading}</h1>\n"
        f"        <div class=\"maint-message\">{safe_msg_html}</div>\n"
        f"        <div class=\"maint-footer\">&copy; <?php echo gmdate('Y'); ?> {safe_site_title}</div>\n"
        "    </main>\n"
        "</body>\n"
        "</html>\n"
    )


def render_maintenance_flag_php(bypass_sig: str) -> str:
    """Render .maintenance with dynamic time() so it never auto-expires after 10 minutes,
    while allowing verified 1-Click SSO / admin HMAC cookie / wp-login.php through."""
    safe_sig = re.sub(r"[^0-9a-f]", "", (bypass_sig or "").lower())
    return (
        "<?php\n"
        "// Managed by SPanel WordPress Manager\n"
        "$__spanel_bypass = false;\n"
        f"if ('{safe_sig}' !== '' && isset($_COOKIE['spanel_maint_bypass']) && is_string($_COOKIE['spanel_maint_bypass']) && hash_equals('{safe_sig}', $_COOKIE['spanel_maint_bypass'])) {{\n"
        "    $__spanel_bypass = true;\n"
        "} elseif (isset($_GET['spanel_sso']) && is_string($_GET['spanel_sso']) && is_file(__DIR__ . '/wp-content/mu-plugins/spanel-sso-login.php')) {\n"
        "    $__spanel_bypass = true;\n"
        "} elseif (isset($_SERVER['SCRIPT_NAME']) && strpos((string)$_SERVER['SCRIPT_NAME'], 'wp-login.php') !== false) {\n"
        "    $__spanel_bypass = true;\n"
        "}\n"
        "$upgrading = $__spanel_bypass ? 0 : time();\n"
    )


def render_maintenance_bypass_mu_plugin_php(bypass_sig: str) -> str:
    """Grant and revoke the HMAC maintenance bypass cookie automatically for authenticated WP administrators."""
    safe_sig = re.sub(r"[^0-9a-f]", "", (bypass_sig or "").lower())
    return (
        "<?php\n"
        "/**\n"
        " * Plugin Name: SPanel Maintenance Admin Bypass\n"
        " * Description: Allows authenticated WordPress administrators to access wp-admin and preview the site while Maintenance Mode is active.\n"
        " */\n"
        "if (defined('WP_CLI') && WP_CLI) { return; }\n"
        "add_action('wp_login', function($user_login, $user) {\n"
        "    if (is_object($user) && function_exists('user_can') && user_can($user, 'manage_options')) {\n"
        f"        @setcookie('spanel_maint_bypass', '{safe_sig}', time() + 43200, '/', '', is_ssl(), true);\n"
        "    }\n"
        "}, 10, 2);\n"
        "add_action('init', function() {\n"
        "    if (function_exists('is_user_logged_in') && is_user_logged_in() && function_exists('current_user_can') && current_user_can('manage_options')) {\n"
        f"        if (!isset($_COOKIE['spanel_maint_bypass']) || $_COOKIE['spanel_maint_bypass'] !== '{safe_sig}') {{\n"
        f"            @setcookie('spanel_maint_bypass', '{safe_sig}', time() + 43200, '/', '', is_ssl(), true);\n"
        "        }\n"
        "    }\n"
        "}, 1);\n"
        "add_action('wp_logout', function() {\n"
        "    @setcookie('spanel_maint_bypass', '', time() - 3600, '/', '', is_ssl(), true);\n"
        "});\n"
    )


def apply_wp_maintenance_mode(
    linux_user: str,
    site_root: Path,
    wp_dir: Path,
    *,
    php_ver: str,
    site_title: str,
    inst: Dict[str, Any],
    enabled: Optional[bool] = None,
    title: Optional[str] = None,
    message: Optional[str] = None,
    bg_url: Optional[str] = None,
    bg_preset: Optional[str] = None,
    overlay_opacity: Optional[int] = None,
) -> None:
    """Persist maintenance configuration, render wp-content/maintenance.php, toggle .maintenance, and flush Nginx FastCGI cache."""
    if title is not None:
        clean_title = title.strip()[:200]
        inst["maintenance_title"] = clean_title or DEFAULT_MAINTENANCE_TITLE
    elif not inst.get("maintenance_title"):
        inst["maintenance_title"] = DEFAULT_MAINTENANCE_TITLE

    if message is not None:
        clean_msg = message.strip()[:2000]
        inst["maintenance_message"] = clean_msg or DEFAULT_MAINTENANCE_MESSAGE
    elif not inst.get("maintenance_message"):
        inst["maintenance_message"] = DEFAULT_MAINTENANCE_MESSAGE

    if bg_preset is not None:
        inst["maintenance_bg_preset"] = (
            bg_preset if bg_preset in MAINTENANCE_BG_PRESETS else "emerald_ocean"
        )
    elif inst.get("maintenance_bg_preset") not in MAINTENANCE_BG_PRESETS:
        inst["maintenance_bg_preset"] = "emerald_ocean"

    if overlay_opacity is not None:
        inst["maintenance_bg_overlay"] = max(20, min(90, int(overlay_opacity)))
    elif inst.get("maintenance_bg_overlay") is None:
        inst["maintenance_bg_overlay"] = 55

    if bg_url is not None:
        sanitized_url = sanitize_maintenance_bg_url(bg_url)
        old_rel = str(inst.get("maintenance_bg_rel_path") or "").strip()
        # If the user cleared bg_url or switched to an external https:// URL, clean up any old uploaded file
        if old_rel and (not sanitized_url or sanitized_url.startswith("https://")):
            if not (".." in old_rel or old_rel.startswith("/")):
                delete_wp_path(linux_user, site_root, wp_dir, old_rel)
            inst["maintenance_bg_rel_path"] = ""
        inst["maintenance_bg_url"] = sanitized_url

    toggles = inst.setdefault("toggles", {})
    if enabled is not None:
        toggles["maintenance_mode"] = bool(enabled)
    is_active = bool(toggles.get("maintenance_mode", False))

    secret = ensure_maintenance_bypass_secret(inst)
    bypass_sig = maintenance_bypass_token_for_secret(secret)

    dropin_php = render_maintenance_dropin_php(
        site_title=site_title or inst.get("site_title") or "Website",
        title=inst.get("maintenance_title") or DEFAULT_MAINTENANCE_TITLE,
        message=inst.get("maintenance_message") or DEFAULT_MAINTENANCE_MESSAGE,
        bg_url=inst.get("maintenance_bg_url") or "",
        bg_preset=inst.get("maintenance_bg_preset") or "emerald_ocean",
        overlay_opacity=int(inst.get("maintenance_bg_overlay") or 55),
    )
    write_wp_file_text(linux_user, site_root, wp_dir, "wp-content/maintenance.php", dropin_php, "0644")

    if is_active:
        mu_bypass = render_maintenance_bypass_mu_plugin_php(bypass_sig)
        write_wp_file_text(
            linux_user,
            site_root,
            wp_dir,
            "wp-content/mu-plugins/spanel-maintenance-bypass.php",
            mu_bypass,
            "0640",
        )
        maint_flag = render_maintenance_flag_php(bypass_sig)
        write_wp_file_text(linux_user, site_root, wp_dir, ".maintenance", maint_flag, "0644")
    else:
        delete_wp_path(linux_user, site_root, wp_dir, ".maintenance")
        delete_wp_path(linux_user, site_root, wp_dir, "wp-content/mu-plugins/spanel-maintenance-bypass.php")
        run_wp_cli(linux_user, php_ver, wp_dir, ["maintenance-mode", "deactivate"])

    clear_nginx_fastcgi_cache()

