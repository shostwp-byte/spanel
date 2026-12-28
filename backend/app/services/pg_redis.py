"""PR-14 / Round 25 Hardening: Managed PostgreSQL Databases & Per-User Redis ACL/Socket Isolation.

Provides tenant-isolated PostgreSQL database/role provisioning, stable encrypted
Redis 6+ ACL accounts restricted strictly to `user:<username>:*` with dangerous,
administrative, blocking, and key-enumeration commands stripped
(`-@dangerous -@admin -@blocking -scan -randomkey`), and per-user isolated Redis
Unix sockets inside `user-<uid>.slice`.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import string
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from app.core import secrets as spanel_secrets
from app.core.config import settings
from app.services.shell import shell

logger = logging.getLogger("spanel.pg_redis")

_DEFAULT_STATE = Path("/var/lib/spanel/pg_redis_state.json")
_FALLBACK_STATE = Path(__file__).resolve().parent.parent.parent / ".spanel_pg_redis_state.json"

_lock = threading.Lock()
_in_flight_pg_dbs: set[str] = set()
_custom_state_path: Optional[Path] = None

PG_IDENT_RE = re.compile(r"^[a-z][a-z0-9_]{1,62}$")
REDIS_USER_RE = re.compile(r"^[a-z][a-z0-9_-]{1,48}$")
# V1 hardening: disallow $, \, ', ", whitespace, control chars and semicolons.
SAFE_PASSWORD_RE = re.compile(r"^[A-Za-z0-9._~!@#%^&*()+=-]{12,128}$")
RESERVED_PG_NAMES = frozenset({"postgres", "template0", "template1", "spanel", "root", "admin"})
REDIS_ACL_DENIED_CATEGORIES = ("-@dangerous", "-@admin", "-@blocking", "-scan", "-randomkey")


def validate_safe_password(pw: str) -> str:
    if not SAFE_PASSWORD_RE.match(pw or ""):
        raise ValueError(
            "Password must be 12-128 safe ASCII characters (letters, digits, and ._~!@#%^&*()+=-; no $, \\, quotes, or spaces)."
        )
    return pw


def set_state_path_for_tests(path: Optional[Path]) -> None:
    global _custom_state_path
    with _lock:
        _custom_state_path = Path(path) if path is not None else None
        _in_flight_pg_dbs.clear()


def _state_path() -> Path:
    if _custom_state_path is not None:
        return _custom_state_path
    try:
        if _DEFAULT_STATE.parent.exists() and os.access(_DEFAULT_STATE.parent, os.W_OK):
            return _DEFAULT_STATE
    except OSError:
        pass
    return _FALLBACK_STATE


def _load_state() -> dict[str, Any]:
    path = _state_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            return {
                "postgres_dbs": list(raw.get("postgres_dbs") or []),
                "redis_acls": dict(raw.get("redis_acls") or {}),
                "redis_sockets": dict(raw.get("redis_sockets") or {}),
            }
    except (OSError, ValueError):
        pass
    return {"postgres_dbs": [], "redis_acls": {}, "redis_sockets": {}}


def _save_state(state: dict[str, Any]) -> None:
    path = _state_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)


def _generate_secret(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits
    return "".join(secrets.choice(alphabet) for _ in range(max(16, length)))


def _owner_matches(record: dict[str, Any], owner_id: int, expected_username: Optional[str] = None) -> bool:
    if int(record.get("owner_id", -1)) != int(owner_id):
        return False
    if expected_username:
        stored_user = (record.get("owner_username") or "").strip().lower()
        if stored_user and stored_user != expected_username.strip().lower():
            return False
    return True


def _public_acl_record(entry: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in entry.items() if k not in ("password", "password_enc")}


def normalize_pg_ident(owner_username: str, raw_name: str) -> str:
    """Build a safe tenant-prefixed PostgreSQL identifier without long-username collisions."""
    clean_owner = re.sub(r"[^a-z0-9_]", "_", str(owner_username or "").lower()).strip("_")
    if not clean_owner:
        prefix = "u"
    elif len(clean_owner) <= 16:
        prefix = clean_owner
    else:
        digest = hashlib.sha256(str(owner_username).lower().encode("utf-8")).hexdigest()[:4]
        prefix = f"{clean_owner[:11]}_{digest}"
    if not prefix[0].isalpha():
        prefix = f"u_{prefix}"[:16]
    suffix = re.sub(r"[^a-z0-9_]", "_", str(raw_name or "").lower()).strip("_")
    if not suffix:
        raise ValueError("Database name is required.")
    candidate = suffix if suffix.startswith(f"{prefix}_") else f"{prefix}_{suffix}"
    candidate = candidate[:63]
    if candidate in RESERVED_PG_NAMES or not PG_IDENT_RE.match(candidate):
        raise ValueError("Invalid PostgreSQL identifier (use lowercase letters, digits, underscores).")
    return candidate


def normalize_redis_username(owner_username: str) -> str:
    clean = re.sub(r"[^a-z0-9_-]", "_", str(owner_username or "").lower()).strip("_-")[:40]
    if not clean or not clean[0].isalpha():
        clean = f"u_{clean or 'user'}"
    if not REDIS_USER_RE.match(clean):
        raise ValueError("Invalid Redis ACL username.")
    return clean


def redis_key_prefix_for(username: str) -> str:
    return f"user:{normalize_redis_username(username)}:*"


def capabilities() -> dict[str, bool]:
    if settings.command_dry_run:
        return {"postgres_installed": True, "redis_installed": True}
    return {
        "postgres_installed": bool(shutil.which("psql")),
        "redis_installed": bool(shutil.which("redis-cli")),
    }


def list_postgres_databases(
    owner_id: int,
    *,
    is_admin: bool = False,
    owner_username: Optional[str] = None,
) -> list[dict[str, Any]]:
    with _lock:
        state = _load_state()
    items = state["postgres_dbs"]
    if not is_admin:
        items = [d for d in items if _owner_matches(d, owner_id, owner_username)]
    return items


def create_postgres_database(
    *,
    owner_id: int,
    owner_username: str,
    raw_name: str,
    password: Optional[str] = None,
    database_limit: int = -1,
    existing_mysql_count: int = 0,
    is_admin: bool = False,
) -> dict[str, Any]:
    db_name = normalize_pg_ident(owner_username, raw_name)
    db_user = db_name
    pw = validate_safe_password((password or "").strip() or _generate_secret(24))

    with _lock:
        state = _load_state()
        owned_pg = [d for d in state["postgres_dbs"] if _owner_matches(d, owner_id, owner_username)]
        total_dbs = len(owned_pg) + max(0, int(existing_mysql_count or 0))
        if not is_admin and database_limit >= 0 and total_dbs >= database_limit:
            raise ValueError(f"Database limit reached ({database_limit} total MySQL + PostgreSQL databases).")
        if db_name in _in_flight_pg_dbs or any(d["db_name"] == db_name for d in state["postgres_dbs"]):
            raise ValueError(f"PostgreSQL database '{db_name}' already exists.")
        _in_flight_pg_dbs.add(db_name)

    try:
        if not settings.command_dry_run:
            res = shell.privileged(
                "pg-db-create",
                helper_args=[db_name, db_user],
                input=pw + "\n",
                sensitive=True,
                check=False,
                timeout=30,
                fallback=["true"],
            )
            if res.returncode != 0:
                raise RuntimeError(
                    (res.stderr or res.stdout or "Failed to create PostgreSQL database").strip()[-300:]
                )

        record = {
            "db_name": db_name,
            "db_user": db_user,
            "owner_id": int(owner_id),
            "owner_username": owner_username,
            "host": "127.0.0.1",
            "port": 5432,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        with _lock:
            state = _load_state()
            state["postgres_dbs"].append(record)
            _save_state(state)
    finally:
        with _lock:
            _in_flight_pg_dbs.discard(db_name)

    return {
        **record,
        "password": pw,
        "connection_uri": f"postgresql://{db_user}:{pw}@127.0.0.1:5432/{db_name}",
    }


def rotate_postgres_password(
    *,
    db_name: str,
    owner_id: int,
    is_admin: bool = False,
    owner_username: Optional[str] = None,
    password: Optional[str] = None,
) -> dict[str, Any]:
    with _lock:
        state = _load_state()
        target = next((d for d in state["postgres_dbs"] if d["db_name"] == db_name), None)
    if not target or (not is_admin and not _owner_matches(target, owner_id, owner_username)):
        raise LookupError("PostgreSQL database not found.")

    pw = validate_safe_password((password or "").strip() or _generate_secret(24))

    if not settings.command_dry_run:
        res = shell.privileged(
            "pg-db-password",
            helper_args=[target["db_user"]],
            input=pw + "\n",
            sensitive=True,
            check=False,
            timeout=30,
            fallback=["true"],
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "Failed to update PostgreSQL password").strip()[-300:])

    return {
        "db_name": target["db_name"],
        "db_user": target["db_user"],
        "password": pw,
        "connection_uri": f"postgresql://{target['db_user']}:{pw}@127.0.0.1:5432/{target['db_name']}",
    }


def delete_postgres_database(
    *,
    db_name: str,
    owner_id: int,
    is_admin: bool = False,
    owner_username: Optional[str] = None,
) -> bool:
    with _lock:
        state = _load_state()
        target = next((d for d in state["postgres_dbs"] if d["db_name"] == db_name), None)
    if not target or (not is_admin and not _owner_matches(target, owner_id, owner_username)):
        raise LookupError("PostgreSQL database not found.")

    if not settings.command_dry_run:
        res = shell.privileged(
            "pg-db-drop",
            helper_args=[target["db_name"], target["db_user"]],
            check=False,
            timeout=30,
            fallback=["true"],
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "Failed to drop PostgreSQL database").strip()[-300:])

    with _lock:
        state = _load_state()
        state["postgres_dbs"] = [d for d in state["postgres_dbs"] if d["db_name"] != db_name]
        _save_state(state)
    return True


def get_user_redis_acl(owner_id: int, *, owner_username: Optional[str] = None) -> Optional[dict[str, Any]]:
    with _lock:
        state = _load_state()
    entry = state["redis_acls"].get(str(int(owner_id)))
    if not isinstance(entry, dict):
        return None
    if not _owner_matches(entry, owner_id, owner_username):
        return None
    return _public_acl_record(entry)


def provision_user_redis_acl(
    *,
    owner_id: int,
    owner_username: str,
    password: Optional[str] = None,
    rotate: bool = False,
) -> dict[str, Any]:
    """Create, reuse, or rotate a Per-User Redis ACL isolated strictly to `user:<username>:*`.

    When `rotate=False` and `password` is None (e.g. provisioning a second Laravel/WP app),
    returns the existing encrypted ACL credentials instead of rotating and breaking prior apps.
    """
    redis_user = normalize_redis_username(owner_username)
    prefix = redis_key_prefix_for(redis_user)

    if not rotate and password is None:
        with _lock:
            state = _load_state()
            existing = state["redis_acls"].get(str(int(owner_id)))
        if (
            isinstance(existing, dict)
            and _owner_matches(existing, owner_id, owner_username)
            and existing.get("redis_username") == redis_user
            and existing.get("password_enc")
        ):
            try:
                existing_pw = spanel_secrets.decrypt(existing["password_enc"])
                if existing_pw:
                    pub = _public_acl_record(existing)
                    return {
                        **pub,
                        "password": existing_pw,
                        "connection_uri": f"redis://{redis_user}:{existing_pw}@127.0.0.1:6379/0",
                    }
            except RuntimeError:
                logger.warning("Failed to decrypt stored Redis ACL password for owner_id=%s; rotating.", owner_id)

    pw = validate_safe_password((password or "").strip() or _generate_secret(24))

    if not settings.command_dry_run:
        res = shell.privileged(
            "redis-acl-set",
            helper_args=[redis_user, prefix],
            input=pw + "\n",
            sensitive=True,
            check=False,
            timeout=20,
            fallback=["true"],
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "Failed to configure Redis ACL").strip()[-300:])

    public_record = {
        "owner_id": int(owner_id),
        "owner_username": owner_username,
        "redis_username": redis_user,
        "key_prefix": prefix,
        "host": "127.0.0.1",
        "port": 6379,
        "restrictions": list(REDIS_ACL_DENIED_CATEGORIES),
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    stored_record = {
        **public_record,
        "password_enc": spanel_secrets.encrypt(pw),
    }
    with _lock:
        state = _load_state()
        state["redis_acls"][str(int(owner_id))] = stored_record
        _save_state(state)

    return {
        **public_record,
        "password": pw,
        "connection_uri": f"redis://{redis_user}:{pw}@127.0.0.1:6379/0",
    }


def revoke_user_redis_acl(*, owner_id: int, owner_username: Optional[str] = None) -> bool:
    with _lock:
        state = _load_state()
        entry = state["redis_acls"].get(str(int(owner_id)))
    if not isinstance(entry, dict) or not _owner_matches(entry, owner_id, owner_username):
        return False

    if not settings.command_dry_run:
        res = shell.privileged(
            "redis-acl-del",
            helper_args=[entry["redis_username"]],
            check=False,
            timeout=20,
            fallback=["true"],
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "Failed to revoke Redis ACL").strip()[-300:])

    with _lock:
        state = _load_state()
        state["redis_acls"].pop(str(int(owner_id)), None)
        _save_state(state)
    return True


def get_user_redis_socket(owner_id: int, *, owner_username: Optional[str] = None) -> Optional[dict[str, Any]]:
    with _lock:
        state = _load_state()
    entry = state["redis_sockets"].get(str(int(owner_id)))
    if not isinstance(entry, dict):
        return None
    if not _owner_matches(entry, owner_id, owner_username):
        return None
    return dict(entry)


def provision_user_redis_socket(
    *,
    owner_id: int,
    linux_user: str,
    owner_username: Optional[str] = None,
    memory_mb: Optional[int] = None,
) -> dict[str, Any]:
    """Start an isolated Per-User Redis instance on a private Unix Socket inside user-<uid>.slice.

    When memory_mb is None (e.g. WordPress 1-Click Redis enable), preserves the user's
    existing configured memory limit instead of silently resetting it to 128 MB (P3-3).
    """
    safe_user = normalize_redis_username(linux_user)
    if memory_mb is None:
        existing_sock = get_user_redis_socket(owner_id, owner_username=owner_username)
        effective_mem = int((existing_sock or {}).get("memory_mb") or 128)
    else:
        effective_mem = int(memory_mb or 128)
    mem = max(32, min(4096, effective_mem))
    socket_path = f"/home/{safe_user}/.redis/redis.sock"

    if not settings.command_dry_run:
        res = shell.privileged(
            "redis-socket-enable",
            helper_args=[safe_user, str(mem)],
            check=False,
            timeout=30,
            fallback=["true"],
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "Failed to start per-user Redis socket").strip()[-300:])

    record = {
        "owner_id": int(owner_id),
        "owner_username": owner_username or safe_user,
        "linux_user": safe_user,
        "mode": "unix_socket",
        "socket_path": socket_path,
        "memory_mb": mem,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    with _lock:
        state = _load_state()
        state["redis_sockets"][str(int(owner_id))] = record
        _save_state(state)
    return dict(record)


def disable_user_redis_socket(*, owner_id: int, owner_username: Optional[str] = None) -> bool:
    with _lock:
        state = _load_state()
        entry = state["redis_sockets"].get(str(int(owner_id)))
    if not isinstance(entry, dict) or not _owner_matches(entry, owner_id, owner_username):
        return False

    if not settings.command_dry_run:
        res = shell.privileged(
            "redis-socket-disable",
            helper_args=[entry["linux_user"]],
            check=False,
            timeout=20,
            fallback=["true"],
        )
        if res.returncode != 0:
            raise RuntimeError((res.stderr or res.stdout or "Failed to stop per-user Redis socket").strip()[-300:])

    with _lock:
        state = _load_state()
        state["redis_sockets"].pop(str(int(owner_id)), None)
        _save_state(state)
    return True


def teardown_owner_resources(owner_id: int) -> dict[str, Any]:
    """Drop all PostgreSQL databases, Redis ACL, and Per-User Redis socket for a deleted user.

    Best-effort: helper errors are logged and state entries are always cleaned up so an
    already-removed database or systemd unit cannot wedge user deletion.
    """
    dropped_pg: list[str] = []
    revoked_acl = False
    disabled_socket = False

    with _lock:
        state = _load_state()
        pg_targets = [d for d in state["postgres_dbs"] if int(d.get("owner_id", -1)) == int(owner_id)]
        acl_entry = state["redis_acls"].get(str(int(owner_id)))
        sock_entry = state["redis_sockets"].get(str(int(owner_id)))

    for target in pg_targets:
        db_name = target["db_name"]
        try:
            if not settings.command_dry_run:
                res = shell.privileged(
                    "pg-db-drop",
                    helper_args=[db_name, target["db_user"]],
                    check=False,
                    timeout=30,
                    fallback=["true"],
                )
                if res.returncode != 0:
                    logger.warning("teardown pg-db-drop %s failed: %s", db_name, (res.stderr or res.stdout or "").strip())
        except Exception as exc:  # noqa: BLE001
            logger.warning("teardown pg-db-drop %s error: %s", db_name, exc)
        dropped_pg.append(db_name)

    if isinstance(acl_entry, dict):
        try:
            if not settings.command_dry_run:
                res = shell.privileged(
                    "redis-acl-del",
                    helper_args=[acl_entry["redis_username"]],
                    check=False,
                    timeout=20,
                    fallback=["true"],
                )
                if res.returncode != 0:
                    logger.warning("teardown redis-acl-del %s failed: %s", acl_entry["redis_username"], (res.stderr or res.stdout or "").strip())
        except Exception as exc:  # noqa: BLE001
            logger.warning("teardown redis-acl-del error: %s", exc)
        revoked_acl = True

    if isinstance(sock_entry, dict):
        try:
            if not settings.command_dry_run:
                res = shell.privileged(
                    "redis-socket-disable",
                    helper_args=[sock_entry["linux_user"]],
                    check=False,
                    timeout=20,
                    fallback=["true"],
                )
                if res.returncode != 0:
                    logger.warning("teardown redis-socket-disable %s failed: %s", sock_entry["linux_user"], (res.stderr or res.stdout or "").strip())
        except Exception as exc:  # noqa: BLE001
            logger.warning("teardown redis-socket-disable error: %s", exc)
        disabled_socket = True

    if pg_targets or acl_entry or sock_entry:
        with _lock:
            state = _load_state()
            state["postgres_dbs"] = [d for d in state["postgres_dbs"] if int(d.get("owner_id", -1)) != int(owner_id)]
            state["redis_acls"].pop(str(int(owner_id)), None)
            state["redis_sockets"].pop(str(int(owner_id)), None)
            _save_state(state)

    return {
        "postgres_dbs": dropped_pg,
        "redis_acl_revoked": revoked_acl,
        "redis_socket_disabled": disabled_socket,
    }


def resolve_app_redis_config(*, owner_id: int, owner_username: str, linux_user: Optional[str] = None) -> dict[str, Any]:
    """Return isolated Redis connection details for Laravel / WordPress (Unix Socket preferred, stable ACL fallback).

    Never returns unauthenticated 127.0.0.1:6379 credentials and never rotates an existing ACL password.
    """
    sock = get_user_redis_socket(owner_id, owner_username=owner_username)
    if sock and sock.get("socket_path"):
        return {
            "mode": "unix_socket",
            "scheme": "unix",
            "path": sock["socket_path"],
            "host": sock["socket_path"],
            "port": 0,
            "username": "",
            "password": "",
            "prefix": f"user:{normalize_redis_username(owner_username)}:",
        }
    acl = provision_user_redis_acl(owner_id=owner_id, owner_username=owner_username, rotate=False)
    return {
        "mode": "acl",
        "scheme": "tcp",
        "path": "",
        "host": acl["host"],
        "port": acl["port"],
        "username": acl["redis_username"],
        "password": acl["password"],
        "prefix": acl["key_prefix"].rstrip("*"),
    }
