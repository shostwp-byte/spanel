"""Applications: install, run and keep alive.

An app belongs to a panel user, not to a website. It gets its own directory, its
own loopback port and its own systemd unit — a Node process or a container. A
website set to "application" mode points at one, and nginx proxies the domain to
that port; that side lives in app/api/websites.py.
"""

from pathlib import Path
from typing import Optional
import json

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, UploadFile, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import Role, ensure_role, is_admin_role
from app.models.entities import SiteApp, User
from app.schemas.schemas import (
    ComposeValidateRequest,
    NodeInstallRequest,
    SiteAppBindDomainRequest,
    SiteAppControl,
    SiteAppCreate,
    SiteAppExecRequest,
    SiteAppInstallDepsRequest,
    SiteAppOut,
    SiteAppUpdate,
)
from app.services import addons, site_apps
from app.services.audit import log_action

# The whole feature is an addon, so nothing here answers on a panel that has not
# installed it. One guard on the router rather than a check per handler, which is
# the kind of thing that gets forgotten on the next route someone adds.
router = APIRouter(
    prefix="/site-apps",
    tags=["site-apps"],
    dependencies=[Depends(addons.require_application)],
)
# Separate prefix on purpose: under /site-apps these would be shadowed by
# /{app_id}/status and answer 422 instead of dispatching here.
runtime_router = APIRouter(
    prefix="/site-runtimes",
    tags=["site-apps"],
)


def _owned_app(db: Session, current_user: User, app_id: int) -> SiteApp:
    app = db.query(SiteApp).filter(SiteApp.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if app.owner_id != current_user.id:
        ensure_role(current_user.role, Role.admin)
    return app


def _resolve_owner(db: Session, current_user: User, owner_id: int | None) -> User:
    if owner_id is None or owner_id == current_user.id:
        return current_user
    ensure_role(current_user.role, Role.admin)
    owner = db.query(User).filter(User.id == owner_id).first()
    if not owner:
        raise HTTPException(status_code=404, detail="Owner not found")
    return owner


def _app_out(app: SiteApp) -> dict:
    payload = SiteAppOut.model_validate(app).model_dump()
    # Where the customer uploads code. Their SFTP is chrooted to their home, so
    # the path is reachable without going through the panel.
    try:
        payload["directory"] = str(site_apps.directory_for(app))
    except (ValueError, OSError):
        payload["directory"] = ""
    try:
        payload["unit"] = site_apps.unit_name(app)
    except ValueError:
        payload["unit"] = ""
    try:
        token = site_apps.webhook_token_for(app)
        payload["webhook_token"] = token
        payload["webhook_secret"] = site_apps.webhook_secret_for(app)
        payload["webhook_path"] = f"/api/site-apps/webhook/{app.id}/{token}"
    except Exception:
        payload["webhook_token"] = ""
        payload["webhook_secret"] = ""
        payload["webhook_path"] = ""
    payload["websites"] = [website.domain for website in app.websites]
    return payload


def _load_json_dict(path_str: str) -> dict:
    p = Path(path_str)
    if p.is_file():
        try:
            data = json.loads(p.read_text(encoding="utf-8", errors="ignore"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {"instances": {}}


def _website_quota_status(db: Session, owner: User, owner_apps: list | None = None) -> dict:
    from app.models.entities import Website
    from app.services import quota

    w_limit = quota.effective_limit(owner, "website_limit")
    s_limit = quota.effective_limit(owner, "subdomain_limit")
    if w_limit < 0:
        max_total_websites = -1
    elif w_limit == 0:
        max_total_websites = 0
    else:
        max_total_websites = -1 if s_limit < 0 else (w_limit + s_limit)

    try:
        websites = db.query(Website).filter(Website.owner_id == owner.id).all()
        if not isinstance(websites, list):
            websites = []
    except Exception:
        websites = []

    wp_state = _load_json_dict("/etc/spanel/wp_toolkit.json")
    lv_state = _load_json_dict("/etc/spanel/laravel_toolkit.json")
    occupied_websites_count = 0
    for w in websites:
        inst_key = str(getattr(w, "id", ""))
        wp_inst = (wp_state.get("instances") or {}).get(inst_key) or {}
        lv_inst = (lv_state.get("instances") or {}).get(inst_key) or {}
        docroot_rel = (getattr(w, "document_root", "") or "").strip().rstrip("/")
        is_wp = getattr(w, "app_type", None) == "wordpress" or (
            bool(wp_inst.get("installed")) and not bool(wp_inst.get("detached"))
        )
        is_lv = (
            getattr(w, "nginx_rewrite_mode", None) == "laravel"
            or docroot_rel.endswith("/public")
            or docroot_rel == "public"
            or (bool(lv_inst.get("installed")) and not bool(lv_inst.get("detached")))
        )
        is_app = getattr(w, "app_id", None) is not None or getattr(w, "app_type", None) in {
            "application",
            "node",
            "python",
            "docker",
            "compose",
        }
        if is_wp or is_lv or is_app:
            occupied_websites_count += 1

    if owner_apps is None:
        try:
            owner_apps = db.query(SiteApp).filter(SiteApp.owner_id == owner.id).all()
            if not isinstance(owner_apps, list):
                owner_apps = []
        except Exception:
            owner_apps = []
    unlinked_apps = sum(1 for a in owner_apps if not getattr(a, "websites", None))
    total_occupied_slots = occupied_websites_count + unlinked_apps
    website_quota_reached = (max_total_websites == 0) or (
        max_total_websites > 0 and total_occupied_slots >= max_total_websites
    )
    return {
        "max_total_websites": max_total_websites,
        "occupied_websites_count": total_occupied_slots,
        "website_quota_reached": bool(website_quota_reached),
    }


@router.get("")
def list_site_apps(
    owner_id: int | None = Query(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_role(current_user.role, Role.end_user)
    query = db.query(SiteApp)
    if is_admin_role(current_user.role):
        if owner_id is not None:
            query = query.filter(SiteApp.owner_id == owner_id)
    else:
        query = query.filter(SiteApp.owner_id == current_user.id)
    apps = query.order_by(SiteApp.id).all()
    if not settings.command_dry_run:
        dirty = False
        for app in apps:
            if app.status in {"running", "error"}:
                if _reconcile_live_status(db, app, commit=False):
                    dirty = True
        if dirty:
            db.commit()
    quota_info = _website_quota_status(db, current_user, apps if not is_admin_role(current_user.role) else None)
    return {
        "items": [_app_out(app) for app in apps],
        "limit": site_apps.app_limit_for(current_user),
        "used": site_apps.count_apps_for_owner(db, current_user.id),
        "memory_ceiling_mb": site_apps.memory_ceiling_for(current_user),
        "port_range": [site_apps.PORT_RANGE_START, site_apps.PORT_RANGE_END],
        "max_total_websites": quota_info["max_total_websites"],
        "occupied_websites_count": quota_info["occupied_websites_count"],
        "website_quota_reached": quota_info["website_quota_reached"],
        "nodejs_manager_enabled": bool(getattr(settings, "nodejs_manager_enabled", True)),
    }


@router.get("/suggest-port")
def suggest_port(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    try:
        return {"port": site_apps.allocate_port(db)}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/compose/validate")
def validate_compose(payload: ComposeValidateRequest, current_user: User = Depends(get_current_user)):
    """Report what the panel can run from a pasted compose file.

    A dry run: nothing is stored, so the customer can paste, read the issues and
    fix them before committing to an application.
    """
    ensure_role(current_user.role, Role.end_user)
    from app.services import compose

    # Same registry rule as a container application: admins may reach a registry
    # the panel does not ship in its allowlist, customers may not.
    enforce = not is_admin_role(current_user.role)
    variables = compose.read_variables(payload.env or "")
    # A dry run cannot know which website will point here, so the two panel names
    # stand in for themselves; the real values are filled in at deploy.
    variables.setdefault("spanel_URL", "https://<domain>")
    variables.setdefault("spanel_DOMAIN", "<domain>")
    return compose.analyse(payload.compose_source or "", payload.web_service or "",
                           enforce, variables, web_port=payload.web_port).as_dict()


@router.post("")
def create_site_app(payload: SiteAppCreate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    owner = _resolve_owner(db, current_user, payload.owner_id)
    is_admin = is_admin_role(current_user.role)
    if not is_admin and _website_quota_status(db, owner)["website_quota_reached"]:
        raise HTTPException(status_code=403, detail="Website limit reached for your hosting package")
    try:
        site_apps.ensure_app_quota(db, owner, is_admin)
        name = site_apps.validate_name(payload.name)
        kind = site_apps.validate_kind(payload.kind)
        memory_limit_mb = site_apps.validate_memory_mb(
            payload.memory_limit_mb,
            None if is_admin else site_apps.memory_ceiling_for(owner),
        )
        start_kind, start_arg, node_major = (None, None, None)
        image, container_port, cpu_limit = (None, 3000, "1")
        compose_source, web_service = ("", None)
        if kind == "node":
            start_kind, start_arg = site_apps.validate_start(payload.start_kind, payload.start_arg)
            node_major = site_apps.validate_node_major(payload.node_major) or "22"
        elif kind == "python":
            start_kind, start_arg = site_apps.validate_start(
                payload.start_kind or "uvicorn",
                payload.start_arg or "main:app",
            )
        elif kind == "docker":
            image = site_apps.validate_image(payload.image, enforce_registry=not is_admin)
            container_port = site_apps.validate_container_port(payload.container_port)
            cpu_limit = site_apps.validate_cpu_limit(payload.cpu_limit)
        else:
            from app.services import compose as compose_service

            cpu_limit = site_apps.validate_cpu_limit(payload.cpu_limit)
            variables = compose_service.read_variables(payload.env or "")
            variables.setdefault("spanel_URL", "https://<domain>")
            variables.setdefault("spanel_DOMAIN", "<domain>")
            plan = compose_service.analyse(payload.compose_source or "", payload.web_service or "",
                                           enforce_registry=not is_admin, variables=variables,
                                           web_port=payload.container_port)
            if not plan.ok:
                raise HTTPException(
                    status_code=400,
                    detail={"message": "Compose file cannot be imported as it is", "issues": [i.as_dict() for i in plan.issues]},
                )
            compose_source = payload.compose_source or ""
            web_service = plan.web_service
            container_port = next(s.container_port for s in plan.services if s.name == plan.web_service)
        env = site_apps.validate_env(payload.env)
        port = site_apps.allocate_port(db, payload.port)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Pre-validate optional website_id before creating the SiteApp row so cross-tenant
    # or invalid domain picks fail cleanly before any DB write.
    bind_website = None
    if payload.website_id is not None:
        from app.models.entities import Website

        bind_website = db.query(Website).filter(Website.id == payload.website_id).first()
        if not bind_website:
            raise HTTPException(status_code=404, detail="Website not found")
        if bind_website.owner_id != owner.id:
            raise HTTPException(status_code=403, detail="Website and application must belong to the same account")
        if bind_website.owner_id != current_user.id:
            ensure_role(current_user.role, Role.admin)

    app = SiteApp(
        owner_id=owner.id,
        name=name,
        kind=kind,
        start_kind=start_kind,
        start_arg=start_arg,
        node_major=node_major,
        image=image,
        container_port=container_port,
        cpu_limit=cpu_limit,
        env=env,
        compose_source=compose_source,
        web_service=web_service,
        port=port,
        memory_limit_mb=memory_limit_mb,
        autostart=bool(payload.autostart),
    )
    db.add(app)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="You already have an application with that name") from exc
    db.refresh(app)

    if bind_website is not None:
        try:
            _bind_website_to_site_app(db, bind_website, app)
        except (RuntimeError, ValueError, OSError) as exc:
            db.delete(app)
            db.commit()
            raise HTTPException(
                status_code=400,
                detail=f"Cannot configure Nginx proxy for {bind_website.domain}: {exc}",
            ) from exc
        db.commit()
        db.refresh(app)

    # So the customer can upload code straight away instead of having to deploy
    # an empty application first.
    try:
        site_apps.ensure_directory(app)
    except (RuntimeError, ValueError):
        pass
    log_action(
        db,
        current_user.id,
        "create_site_app",
        owner.username,
        f"{name} :{port}" + (f" -> {bind_website.domain}" if bind_website is not None else ""),
    )
    return _app_out(app)


def _reapply_runtime(db: Session, app: SiteApp, previous_name: str | None = None) -> None:
    """Rewrite the unit and restart, but only for an app already deployed."""
    units = Path("/etc/systemd/system")
    if not (units / f"{site_apps.unit_name(app, previous_name)}.service").exists():
        return
    if previous_name and previous_name != app.name:
        # A rename moves the unit, so the old one has to go or it keeps running
        # the app under a name nothing points at any more.
        try:
            site_apps.delete_runtime(app, previous_name)
        except (RuntimeError, ValueError):
            pass
    try:
        site_apps.write_runtime(app)
        # Fetch first, so the containers currently serving stay up while the new
        # image downloads. A bad tag then fails here, with the old ones running.
        site_apps.fetch_images(app)
        site_apps.control(app, "restart")
    except (RuntimeError, ValueError) as exc:
        app.status = "error"
        app.last_error = f"Could not restart on the new port: {exc}"[-2000:]
        db.commit()
        return
    running = site_apps.settled_state(app) == "active"
    app.status = "running" if running else "error"
    app.last_error = "" if running else "The application did not come back on the new port. Check the log."
    db.commit()


def _resync_websites(app: SiteApp) -> None:
    """Every domain serving this app has to follow its port."""
    from app.api.websites import _rewrite_website_vhost  # circular at import time

    for website in app.websites:
        try:
            _rewrite_website_vhost(website, app_port=app.port)
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Cannot write Nginx config for {website.domain}: {exc}",
            ) from exc


@router.put("/{app_id}")
def update_site_app(app_id: int, payload: SiteAppUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    owner = db.query(User).filter(User.id == app.owner_id).first() or current_user
    is_admin = is_admin_role(current_user.role)
    previous_port = app.port
    # Everything the systemd unit is built from. Change any of these on a
    # deployed app and the running process is out of date until it is rewritten.
    UNIT_FIELDS = ("port", "memory_limit_mb", "cpu_limit", "image", "container_port",
                   "start_kind", "start_arg", "node_major", "env", "name",
                   "compose_source", "web_service")
    before = {field: getattr(app, field) for field in UNIT_FIELDS}
    try:
        if payload.name is not None:
            app.name = site_apps.validate_name(payload.name)
        if payload.memory_limit_mb is not None:
            app.memory_limit_mb = site_apps.validate_memory_mb(
                payload.memory_limit_mb,
                None if is_admin else site_apps.memory_ceiling_for(owner),
            )
        if payload.autostart is not None:
            app.autostart = bool(payload.autostart)
        if payload.node_major is not None:
            app.node_major = site_apps.validate_node_major(payload.node_major)
        if payload.image is not None:
            app.image = site_apps.validate_image(payload.image, enforce_registry=not is_admin)
        if payload.container_port is not None:
            app.container_port = site_apps.validate_container_port(payload.container_port)
        if payload.cpu_limit is not None:
            app.cpu_limit = site_apps.validate_cpu_limit(payload.cpu_limit)
        if payload.env is not None:
            app.env = site_apps.validate_env(payload.env)
        if app.kind == "compose" and (payload.compose_source is not None or payload.web_service is not None
                                      or payload.env is not None):
            from app.services import compose as compose_service

            source = payload.compose_source if payload.compose_source is not None else app.compose_source
            wanted = payload.web_service if payload.web_service is not None else app.web_service
            variables = site_apps.compose_variables(app)
            variables.setdefault("spanel_URL", "https://<domain>")
            variables.setdefault("spanel_DOMAIN", "<domain>")
            plan = compose_service.analyse(source or "", wanted or "", enforce_registry=not is_admin,
                                           variables=variables, web_port=payload.container_port)
            if not plan.ok:
                db.rollback()
                raise HTTPException(
                    status_code=400,
                    detail={"message": "Compose file cannot be imported as it is", "issues": [i.as_dict() for i in plan.issues]},
                )
            app.compose_source = source or ""
            app.web_service = plan.web_service
            app.container_port = next(s.container_port for s in plan.services if s.name == plan.web_service)
        if payload.start_kind is not None or payload.start_arg is not None:
            app.start_kind, app.start_arg = site_apps.validate_start(
                payload.start_kind or app.start_kind,
                payload.start_arg or app.start_arg,
            )
        if payload.port is not None and int(payload.port) != previous_port:
            app.port = site_apps.allocate_port(db, payload.port, exclude_app_id=app.id)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=409, detail="An application with that name or port already exists") from exc
    db.refresh(app)

    if app.name != before["name"]:
        try:
            site_apps.rename_directory(app, before["name"])
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if app.kind in ("docker", "compose") or any(getattr(app, field) != before[field] for field in UNIT_FIELDS):
        # The unit still carries the old port, memory cap or start command until
        # it is rewritten, so a change that only touched the database would leave
        # the running process stale until someone thought to press Deploy.
        #
        # A container app re-applies even when nothing in the file changed: with
        # a tag like :latest the version that should run moves without the text
        # moving, and saving is how someone asks for what the tag points at now.
        _reapply_runtime(db, app, before["name"])
    if app.port != previous_port:
        _resync_websites(app)

    log_action(db, current_user.id, "update_site_app", app.name, f":{app.port}")
    return _app_out(app)


@router.delete("/{app_id}")
def delete_site_app(app_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    if app.websites:
        domains = ", ".join(website.domain for website in app.websites)
        raise HTTPException(
            status_code=409,
            detail=f"This application still serves {domains}. Point those websites at something else first.",
        )
    name, port = app.name, app.port
    try:
        site_apps.delete_runtime(app)
    except (RuntimeError, ValueError):
        pass
    db.delete(app)
    db.commit()
    log_action(db, current_user.id, "delete_site_app", name, f":{port}")
    return {"deleted": name, "port": port}


# --- runtime lifecycle ------------------------------------------------------

def _record_status(db: Session, app: SiteApp, status: str, error: str = "") -> None:
    app.status = status
    app.last_error = (error or "")[-2000:]
    db.commit()


@router.post("/{app_id}/deploy")
def deploy_site_app(app_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Fetch what the app needs, write its unit, and start it."""
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    steps: list[str] = []
    try:
        if app.kind == "compose":
            # The unit and the generated file come first: pulling reads that file.
            unit = site_apps.write_runtime(app)
            steps.append(site_apps.fetch_images(app))
        else:
            if app.kind == "docker":
                steps.append(site_apps.fetch_images(app))
            else:
                try:
                    steps.append(site_apps.install_dependencies(app))
                except RuntimeError as exc:
                    # No package.json is normal for a single-file entry point.
                    if "no package.json" not in str(exc).lower():
                        raise
            unit = site_apps.write_runtime(app)
        site_apps.control(app, "enable" if app.autostart else "disable")
        site_apps.control(app, "restart")
    except (RuntimeError, ValueError) as exc:
        _record_status(db, app, "error", str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Give it a few seconds to fall over before calling the deploy a success.
    state = site_apps.settled_state(app)
    running = state == "active"
    trouble = ""
    if running and app.kind == "compose":
        # `docker compose up` stays attached through a container's crash loop, so
        # the unit being active says nothing about the containers themselves.
        trouble = site_apps.compose_trouble(app)
        running = not trouble
    _record_status(
        db,
        app,
        "running" if running else "error",
        "" if running
        else trouble or f"The application did not stay running (systemd reports '{state}'). Check the log.",
    )
    log_action(db, current_user.id, "deploy_site_app", app.name, f":{app.port} {state}")
    return {
        "unit": unit,
        "status": app.status,
        "running": running,
        "output": "\n".join(step for step in steps if step)[-4000:],
    }


@router.post("/{app_id}/control")
def control_site_app(app_id: int, payload: SiteAppControl, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    try:
        output = site_apps.control(app, payload.action)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    running = site_apps.is_running(app)
    _record_status(db, app, "running" if running else "stopped")
    log_action(db, current_user.id, f"{payload.action}_site_app", app.name, "")
    return {"action": payload.action, "running": running, "status": app.status, "output": output[-2000:]}


def _reconcile_live_status(db: Session, app: SiteApp, *, commit: bool = True) -> bool:
    """Sync stored SiteApp status/last_error with live systemd + container state.

    Returns True when the DB row changed so callers can batch commits cleanly.
    """
    state = site_apps.active_state(app)
    if state in {"activating", "reloading", "deactivating"}:
        # Still transitioning; leave stored status alone until settled.
        return False
    running = state == "active"
    trouble = site_apps.compose_trouble(app) if running and app.kind == "compose" else ""
    changed = False
    if running and not trouble:
        if app.status != "running" or (app.last_error or ""):
            app.status = "running"
            app.last_error = ""
            changed = True
    elif running and trouble:
        if app.status != "error" or app.last_error != trouble:
            app.status = "error"
            app.last_error = trouble
            changed = True
    elif state in {"inactive", "dead"} and app.status == "running":
        app.status = "stopped"
        app.last_error = ""
        changed = True
    elif state == "failed" and app.status == "running":
        app.status = "error"
        app.last_error = "The application is no longer running (systemd reports 'failed'). Check the log."
        changed = True
    if changed and commit:
        db.commit()
    return changed


@router.get("/{app_id}/status")
def site_app_status(app_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    running = site_apps.is_running(app)
    trouble = site_apps.compose_trouble(app) if running and app.kind == "compose" else ""
    if running and not trouble:
        if app.status != "running" or (app.last_error or ""):
            _record_status(db, app, "running", "")
    elif running and trouble:
        if app.status != "error" or app.last_error != trouble:
            _record_status(db, app, "error", trouble)
    return {
        "running": running and not trouble,
        "unit": site_apps.unit_name(app),
        "status": "error" if trouble else ("running" if running else app.status),
        "last_error": trouble or ("" if running else app.last_error),
    }


@router.get("/{app_id}/logs")
def site_app_logs(app_id: int, lines: int = 200, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    try:
        return {"log": site_apps.logs(app, lines)}
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.get("/{app_id}/services")
def site_app_services(app_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Return declared services and live Docker container states for a Compose or Docker app."""
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    if app.kind == "compose":
        plan = site_apps.compose_plan(app)
        live_states = site_apps.compose_service_states(app) or []
        by_name = {str(item.get("service") or ""): item for item in live_states}
        services = []
        for svc in plan.services:
            live = by_name.get(svc.name, {})
            services.append(
                {
                    "name": svc.name,
                    "image": svc.image,
                    "web": svc.name == (app.web_service or plan.web_service),
                    "container_port": svc.container_port,
                    "state": live.get("state") or ("running" if app.status == "running" and settings.command_dry_run else "stopped"),
                    "restarts": int(live.get("restarts") or 0),
                    "oom": bool(live.get("oom")),
                    "exit": live.get("exit"),
                }
            )
        return {"kind": app.kind, "services": services}
    if app.kind == "docker":
        return {
            "kind": app.kind,
            "services": [
                {
                    "name": app.name,
                    "image": app.image or "",
                    "web": True,
                    "container_port": app.container_port,
                    "state": "running" if app.status == "running" else "stopped",
                    "restarts": 0,
                    "oom": False,
                    "exit": None,
                }
            ],
        }
    return {"kind": app.kind, "services": []}


_RESTORABLE_APP_TYPES = {"wordpress", "php", "static"}


def _bind_website_to_site_app(db: Session, website, app: SiteApp) -> None:
    """Bind *website* to *app* using the unified website mode transition helper,
    recording the website's prior non-application mode so unbinding can restore it.
    """
    from app.api.websites import switch_website_app_type

    saved_prev_type = website.prev_app_type
    saved_prev_rewrite = website.prev_nginx_rewrite_mode
    cur_type = (website.app_type or "").strip().lower()
    if cur_type in _RESTORABLE_APP_TYPES:
        website.prev_app_type = cur_type
        website.prev_nginx_rewrite_mode = website.nginx_rewrite_mode or (
            "front_controller" if cur_type == "wordpress" else "none"
        )
    try:
        switch_website_app_type(db, website, "application", next_app=app, rewrite_mode="none")
    except Exception:
        website.prev_app_type = saved_prev_type
        website.prev_nginx_rewrite_mode = saved_prev_rewrite
        raise


def _infer_restored_website_mode(website) -> tuple[str, str]:
    """Return (app_type, nginx_rewrite_mode) to restore when detaching a website from an app."""
    saved_type = (getattr(website, "prev_app_type", None) or "").strip().lower()
    saved_rewrite = (getattr(website, "prev_nginx_rewrite_mode", None) or "").strip().lower()
    if saved_type in _RESTORABLE_APP_TYPES:
        default_rw = "front_controller" if saved_type == "wordpress" else "none"
        eff_rw = saved_rewrite if saved_rewrite in {"none", "front_controller", "laravel", "custom"} else default_rw
        return saved_type, eff_rw

    # Legacy fallback for sites bound before prev_app_type was persisted: inspect docroot
    root_path = (getattr(website, "root_path", None) or "").strip()
    doc_rel = (getattr(website, "document_root", None) or "public_html").strip().strip("/")
    if root_path:
        docroot = Path(root_path) / doc_rel if doc_rel else Path(root_path)
        try:
            if (docroot / "wp-config.php").is_file():
                return "wordpress", "front_controller"
            if (docroot / "index.php").is_file():
                return "php", "none"
        except OSError:
            pass
    return "static", "none"


@router.post("/{app_id}/bind-domain")
def bind_domain_to_site_app(
    app_id: int,
    payload: SiteAppBindDomainRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Point an owned website directly at this application and rewrite its Nginx reverse proxy."""
    from app.models.entities import Website

    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    website = db.query(Website).filter(Website.id == payload.website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if website.owner_id != app.owner_id:
        raise HTTPException(status_code=403, detail="Website and application must belong to the same account")
    if website.owner_id != current_user.id:
        ensure_role(current_user.role, Role.admin)

    try:
        _bind_website_to_site_app(db, website, app)
    except (RuntimeError, ValueError, OSError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Cannot configure Nginx proxy for {website.domain}: {exc}") from exc

    db.commit()
    db.refresh(app)
    # Re-apply runtime if a deployed Compose file uses ${spanel_URL} / ${spanel_DOMAIN}
    if app.kind == "compose" and ("spanel_URL" in (app.compose_source or "") or "spanel_DOMAIN" in (app.compose_source or "")):
        _reapply_runtime(db, app)
    log_action(db, current_user.id, "bind_site_app_domain", app.name, website.domain)
    return {"bound": website.domain, "previous_app_type": website.prev_app_type, "app": _app_out(app)}


@router.delete("/{app_id}/bind-domain/{website_id}")
def unbind_domain_from_site_app(
    app_id: int,
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Detach a website from this application and restore its previous mode (wordpress/php/static)."""
    from app.api.websites import switch_website_app_type
    from app.models.entities import Website

    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website or website.app_id != app.id:
        raise HTTPException(status_code=404, detail="Website is not bound to this application")
    if website.owner_id != current_user.id:
        ensure_role(current_user.role, Role.admin)

    restored_type, restored_rewrite = _infer_restored_website_mode(website)
    saved_prev_type = website.prev_app_type
    saved_prev_rewrite = website.prev_nginx_rewrite_mode
    try:
        switch_website_app_type(
            db,
            website,
            restored_type,
            next_app=None,
            rewrite_mode=restored_rewrite,
        )
        website.prev_app_type = None
        website.prev_nginx_rewrite_mode = None
    except (RuntimeError, ValueError, OSError) as exc:
        website.prev_app_type = saved_prev_type
        website.prev_nginx_rewrite_mode = saved_prev_rewrite
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Cannot rewrite Nginx config for {website.domain}: {exc}") from exc

    db.commit()
    db.refresh(app)
    log_action(db, current_user.id, "unbind_site_app_domain", app.name, f"{website.domain} -> {restored_type}")
    return {"unbound": website.domain, "restored_app_type": restored_type, "app": _app_out(app)}


@router.post("/{app_id}/upload-zip")
def upload_site_app_zip(
    app_id: int,
    file: UploadFile = File(...),
    strip_top_dir: bool = Form(default=True),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Upload and safely extract a .zip source package directly into the application directory."""
    from app.services import storage_quota

    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    filename = (file.filename or "").strip().lower()
    if not filename.endswith(".zip"):
        raise HTTPException(status_code=400, detail="Only .zip archives are supported for application upload.")

    owner = db.query(User).filter(User.id == app.owner_id).first()

    def _check_quota(extra_bytes: int) -> None:
        if owner is not None and not is_admin_role(current_user.role):
            storage_quota.enforce_user_storage_quota(db, owner, incoming_bytes=extra_bytes)

    try:
        result = site_apps.upload_app_zip(
            app,
            file.file,
            strip_top_dir=bool(strip_top_dir),
            quota_check=_check_quota,
        )
    except storage_quota.StorageQuotaExceeded as exc:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)) from exc
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    if owner is not None:
        storage_quota.forget_user_storage(owner.id)

    log_action(
        db,
        current_user.id,
        "upload_site_app_zip",
        app.name,
        f"files={result.get('files_extracted', 0)} bytes={result.get('bytes_extracted', 0)}",
    )
    return result


@router.post("/{app_id}/install-deps")
def install_site_app_deps(
    app_id: int,
    payload: Optional[SiteAppInstallDepsRequest] = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Install production dependencies (npm ci --omit=dev) for Compose/Docker or Node/Python apps."""
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    try:
        if app.kind in {"compose", "docker"}:
            subdir = payload.subdir if payload and payload.subdir is not None else "backend"
            node_major = payload.node_major if payload else None
            res = site_apps.install_compose_dependencies(app, subdir=subdir, node_major=node_major)
        else:
            out = site_apps.install_dependencies(app)
            res = {"ok": True, "subdir": ".", "output": out}
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "install_site_app_deps", app.name, f"subdir={res.get('subdir', '.')}")
    return res


@router.post("/{app_id}/exec")
def exec_site_app_command(
    app_id: int,
    payload: SiteAppExecRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Run a one-shot command inside a running Docker / Docker Compose container (e.g. init.sql or DB migrations)."""
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    try:
        res = site_apps.exec_in_app(
            app,
            command=payload.command,
            service=payload.service,
            stdin_rel_path=payload.stdin_rel_path,
        )
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "exec_site_app", app.name, f"service={res['service']} rc={res['returncode']}")
    return res


@router.post("/{app_id}/git-deploy")
def trigger_git_deploy(
    app_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_role(current_user.role, Role.end_user)
    app = _owned_app(db, current_user, app_id)
    try:
        result = site_apps.git_auto_deploy(app)
    except (RuntimeError, ValueError) as exc:
        _record_status(db, app, "error", str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _record_status(db, app, result.get("status", "running"))
    log_action(db, current_user.id, "git_deploy_site_app", app.name, f":{app.port}")
    return {
        "ok": result.get("ok", True),
        "status": app.status,
        "git_output": result.get("git_output", ""),
        "deps_output": result.get("deps_output", ""),
        "message": f"Git auto-deploy completed for {app.name}.",
    }


@router.post("/webhook/{app_id}/{token}")
async def git_webhook_auto_deploy(
    app_id: int,
    token: str,
    request: Request,
    branch: Optional[str] = Query(default=None),
    db: Session = Depends(get_db),
):
    """Unauthenticated HMAC-verified webhook endpoint for GitHub / GitLab push auto-deploy."""
    from app.core.rate_limit import enforce_rate_limit
    from starlette.concurrency import run_in_threadpool

    enforce_rate_limit(request, "site_app_webhook", max_requests=20, window_seconds=60, key_suffix=str(app_id))
    app = db.query(SiteApp).filter(SiteApp.id == app_id).first()
    if not app:
        raise HTTPException(status_code=403, detail="Invalid or expired webhook token")
    app_owner = db.query(User).filter(User.id == app.owner_id).first()
    if app_owner is None or not app_owner.is_active:
        raise HTTPException(status_code=403, detail="Owner account is suspended")
    if not site_apps.verify_webhook_token(app, token):
        if site_apps.is_legacy_webhook_token(app, token):
            raise HTTPException(
                status_code=403,
                detail="Legacy pre-v1.0.7 webhook URL detected: please copy the updated domain-separated Webhook URL and Webhook Secret from the SPanel Applications page.",
            )
        raise HTTPException(status_code=403, detail="Invalid or expired webhook token")

    raw_body = await request.body()
    gh_sig = request.headers.get("X-Hub-Signature-256")
    gl_token = request.headers.get("X-Gitlab-Token")
    if gh_sig is None and gl_token is None:
        raise HTTPException(
            status_code=401,
            detail="Missing webhook signature header (X-Hub-Signature-256 or X-Gitlab-Token is required)",
        )
    if gh_sig is not None and not site_apps.verify_github_webhook_signature(app, raw_body, gh_sig):
        raise HTTPException(status_code=403, detail="Invalid X-Hub-Signature-256 HMAC signature")
    if gl_token is not None and not site_apps.verify_gitlab_webhook_token(app, gl_token):
        raise HTTPException(status_code=403, detail="Invalid X-Gitlab-Token header")

    gh_event = (request.headers.get("X-GitHub-Event") or "").strip().lower()
    if gh_event == "ping":
        return {"ok": True, "event": "ping", "app": app.name, "message": "Webhook ping acknowledged"}
    if gh_event and gh_event not in {"push", "release", "workflow_run"}:
        return {"ok": True, "skipped": True, "app": app.name, "reason": f"Ignored event {gh_event}"}

    pushed_branch = ""
    if raw_body:
        try:
            payload_json = json.loads(raw_body.decode("utf-8"))
            if isinstance(payload_json, dict):
                ref = str(payload_json.get("ref") or "")
                if ref.startswith("refs/heads/"):
                    pushed_branch = ref[len("refs/heads/"):]
        except Exception:
            pass
    if branch and pushed_branch and pushed_branch != branch.strip():
        return {
            "ok": True,
            "skipped": True,
            "app": app.name,
            "reason": f"Push to {pushed_branch} does not match target branch {branch.strip()}",
        }

    try:
        result = await run_in_threadpool(site_apps.git_auto_deploy, app)
    except (RuntimeError, ValueError) as exc:
        _record_status(db, app, "error", str(exc))
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _record_status(db, app, result.get("status", "running"))
    log_action(db, app.owner_id, "webhook_deploy_site_app", app.name, f":{app.port}")
    return {
        "ok": result.get("ok", True),
        "app": app.name,
        "branch": pushed_branch or branch or "default",
        "status": app.status,
        "git_output": result.get("git_output", ""),
    }


# --- server side runtimes ---------------------------------------------------

@runtime_router.get("")
@runtime_router.get("/status")
def runtime_status(current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.end_user)
    node_majors = site_apps.installed_node_majors()
    return {
        "docker": site_apps.docker_status(),
        "node_majors": node_majors,
        "node": {
            "installed": node_majors,
            "supported": [18, 20, 22],
        },
        "allowed_registries": list(site_apps.allowed_registries()),
    }


@runtime_router.post("/docker-install")
def runtime_install_docker(current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.admin)
    try:
        output = site_apps.install_docker()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": "Docker is ready.", "output": output, "docker": site_apps.docker_status()}


@runtime_router.post("/docker-prune")
def runtime_prune_docker(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Reclaim what pulling images left behind.

    Server-wide, so it is an administrator's button: images are shared between
    tenants and cannot be charged to one customer's quota.
    """
    ensure_role(current_user.role, Role.admin)
    try:
        output = site_apps.prune_docker()
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    log_action(db, current_user.id, "prune_docker", "docker", "")
    return {"message": "Unused layers and build cache pruned.", "output": output,
            "docker": site_apps.docker_status()}


@runtime_router.post("/node-install")
def runtime_install_node(payload: NodeInstallRequest, current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.admin)
    try:
        output = site_apps.install_node(payload.major)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"message": f"Node {payload.major} is ready.", "output": output, "node_majors": site_apps.installed_node_majors()}
