"""PR-14 / Round 25 Hardening: PostgreSQL & Per-User Redis ACL/Socket API endpoints."""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.database import get_db
from app.core.permissions import is_admin_role
from app.models.entities import DatabaseAccount, User
from app.services import pg_redis, quota
from app.services.audit import log_action

router = APIRouter(prefix="/pg-redis", tags=["pg-redis"])


class PostgresCreatePayload(BaseModel):
    name: str = Field(min_length=2, max_length=48)
    password: Optional[str] = Field(default=None, min_length=12, max_length=128)


class PasswordRotatePayload(BaseModel):
    password: Optional[str] = Field(default=None, min_length=12, max_length=128)
    rotate: bool = Field(default=True)


class RedisSocketPayload(BaseModel):
    memory_mb: int = Field(default=128, ge=32, le=4096)


@router.get("/status")
def get_pg_redis_status(current_user: User = Depends(get_current_user)):
    is_admin = is_admin_role(current_user.role)
    caps = pg_redis.capabilities()
    return {
        **caps,
        "postgres_databases": pg_redis.list_postgres_databases(
            current_user.id, is_admin=is_admin, owner_username=current_user.username
        ),
        "redis_acl": pg_redis.get_user_redis_acl(current_user.id, owner_username=current_user.username),
        "redis_socket": pg_redis.get_user_redis_socket(current_user.id, owner_username=current_user.username),
    }


@router.post("/postgres/databases")
def create_postgres_db(
    payload: PostgresCreatePayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_admin = is_admin_role(current_user.role)
    limit = -1 if is_admin else quota.effective_limit(current_user, "database_limit")
    existing_mysql = 0
    if not is_admin and db is not None:
        existing_mysql = db.query(DatabaseAccount).filter(DatabaseAccount.owner_id == current_user.id).count()
    try:
        res = pg_redis.create_postgres_database(
            owner_id=current_user.id,
            owner_username=current_user.username,
            raw_name=payload.name,
            password=payload.password,
            database_limit=limit,
            existing_mysql_count=existing_mysql,
            is_admin=is_admin,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "create_postgres_database", res["db_name"], request=request)
    return res


@router.post("/postgres/databases/{db_name}/password")
def rotate_postgres_db_password(
    db_name: str,
    payload: PasswordRotatePayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_admin = is_admin_role(current_user.role)
    try:
        res = pg_redis.rotate_postgres_password(
            db_name=db_name,
            owner_id=current_user.id,
            is_admin=is_admin,
            owner_username=current_user.username,
            password=payload.password,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "rotate_postgres_password", db_name, request=request)
    return res


@router.delete("/postgres/databases/{db_name}")
def delete_postgres_db(
    db_name: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    is_admin = is_admin_role(current_user.role)
    try:
        pg_redis.delete_postgres_database(
            db_name=db_name,
            owner_id=current_user.id,
            is_admin=is_admin,
            owner_username=current_user.username,
        )
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "delete_postgres_database", db_name, request=request)
    return {"status": "deleted", "db_name": db_name}


def _ensure_redis_entitlement(db: Session, current_user: User) -> Optional[object]:
    """Enforce package.redis_access for non-admin callers and return their package if present."""
    if is_admin_role(current_user.role):
        return getattr(current_user, "package", None)
    pkg = getattr(current_user, "package", None)
    if pkg is None and db is not None and getattr(current_user, "package_id", None):
        from app.models.entities import UserPackage

        pkg = db.query(UserPackage).filter(UserPackage.id == current_user.package_id).first()
    if pkg is not None and not bool(getattr(pkg, "redis_access", False)):
        raise HTTPException(status_code=403, detail="Redis access is not enabled for this package")
    return pkg


@router.post("/redis/acl")
def provision_redis_acl(
    payload: PasswordRotatePayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    _ensure_redis_entitlement(db, current_user)
    try:
        res = pg_redis.provision_user_redis_acl(
            owner_id=current_user.id,
            owner_username=current_user.username,
            password=payload.password,
            rotate=payload.rotate,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "provision_redis_acl", res["redis_username"], res["key_prefix"], request=request)
    return res


@router.delete("/redis/acl")
def revoke_redis_acl(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    try:
        revoked = pg_redis.revoke_user_redis_acl(owner_id=current_user.id, owner_username=current_user.username)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if revoked:
        log_action(db, current_user.id, "revoke_redis_acl", current_user.username, request=request)
    return {"status": "revoked" if revoked else "not_found"}


@router.post("/redis/socket")
def enable_redis_socket(
    payload: RedisSocketPayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services import site_users

    pkg = _ensure_redis_entitlement(db, current_user)
    requested_mb = int(payload.memory_mb)
    if not is_admin_role(current_user.role):
        mem_cap_source = int(
            getattr(pkg, "memory_max_mb", 0) or getattr(current_user, "memory_max_mb", 0) or 0
        )
        max_allowed_mb = max(64, min(512, mem_cap_source // 2)) if mem_cap_source > 0 else 512
        if requested_mb > max_allowed_mb:
            raise HTTPException(
                status_code=400,
                detail=f"Requested Redis memory ({requested_mb} MB) exceeds package limit ({max_allowed_mb} MB)",
            )
    try:
        linux_user = site_users.linux_user_for_panel_username(current_user.username)
        res = pg_redis.provision_user_redis_socket(
            owner_id=current_user.id,
            linux_user=linux_user,
            owner_username=current_user.username,
            memory_mb=requested_mb,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "enable_redis_socket", res["socket_path"], f"memory_mb={res['memory_mb']}", request=request)
    return res


@router.delete("/redis/socket")
def disable_redis_socket(
    request: Request,
    disable_sites: bool = False,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    from app.services import wordpress_live

    existing_sock = pg_redis.get_user_redis_socket(current_user.id, owner_username=current_user.username)
    affected_sites = (
        wordpress_live.find_wp_sites_using_redis_socket(db, current_user.id, existing_sock.get("socket_path", ""))
        if existing_sock
        else []
    )
    if affected_sites:
        domains = [item["domain"] for item in affected_sites]
        if not disable_sites:
            raise HTTPException(
                status_code=409,
                detail=(
                    f"Cannot stop per-user Redis socket while WordPress Redis Object Cache is still active on: "
                    f"{', '.join(domains)}. Disable Redis Object Cache on those sites first "
                    f"(or confirm stopping with disable_sites=true so SPanel disables them safely)."
                ),
            )
        for item in affected_sites:
            wordpress_live.disable_wp_redis_object_cache_safe(
                item["linux_user"],
                item["site_root"],
                item["wp_dir"],
                item["php_version"],
            )

    try:
        disabled = pg_redis.disable_user_redis_socket(owner_id=current_user.id, owner_username=current_user.username)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if disabled:
        log_action(db, current_user.id, "disable_redis_socket", current_user.username, request=request)
    return {
        "status": "disabled" if disabled else "not_found",
        "disabled_wordpress_sites": [item["domain"] for item in affected_sites],
    }
