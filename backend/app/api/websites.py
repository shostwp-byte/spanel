import json
import logging
import re
from datetime import datetime
from pathlib import Path, PurePosixPath

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Request, Response, UploadFile
from jinja2 import Environment, FileSystemLoader
from pydantic import BaseModel, Field
from sqlalchemy import or_
from sqlalchemy.orm import Session
from typing import List, Optional

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.database import get_db
from app.core.permissions import Role, ensure_role, is_admin_role, normalize_role
from app.core.secrets import encrypt
from app.models.entities import AuditLog, CloudflareCredential, DatabaseAccount, NodejsInstance, SiteApp, User, Website, WebsiteAlias
from app.schemas.schemas import (
    CloudflareZoneOut,
    SharedSslRequest,
    SslSourceOut,
    WebsiteAliasCreate,
    WebsiteAliasOut,
    WebsiteCreate,
    WebsiteHttpFloodUpdate,
    WebsiteLogOut,
    WebsiteNginxConfig,
    WebsiteNginxCustom,
    WebsiteOut,
    WebsitePermissionsPolicyUpdate,
    WebsiteUpdate,
    WebsiteWafUpdate,
    WebsiteWordPressInstall,
    WildcardSslRequest,
)
from app.services import addons, cloudflare, cron, db_backends, dns, file_manager, mariadb, nginx, quota, site_apps, site_users, ssl, storage_quota, teardown, waf, wordpress
from app.services.audit import log_action
from app.services.shell import shell

_PLACEHOLDER_TEMPLATE_DIR = Path(__file__).resolve().parent.parent / "templates" / "nginx"

logger = logging.getLogger("spanel.websites")
router = APIRouter(prefix="/websites", tags=["websites"])


def _command_error(result):
    return (result.stderr or result.stdout or f"Command failed with code {result.returncode}").strip()


def _cleanup_failed_site(root_path: str, linux_user: str | None, delete_files: bool = True, domain: str | None = None) -> None:
    if domain:
        try:
            nginx.delete_wordpress_vhost(domain)
        except Exception:
            pass
    if delete_files:
        try:
            if linux_user:
                site_users.delete_site_runtime(root_path, linux_user)
            else:
                wordpress.delete_wordpress(root_path)
        except Exception:
            pass


def _ensure_default_waf_file(domain: str) -> None:
    # No CRS: a website starts with crs_enabled off, and the rule file has to
    # agree with the flag or the opt-in means nothing.
    result = waf.sync_site_rules(domain, [rule["id"] for rule in waf.DEFAULT_RULES], "", crs_mode="off")
    if result.returncode != 0:
        raise HTTPException(status_code=400, detail=_command_error(result))


def _sync_http_flood_zones(db: Session) -> None:
    db.flush()
    result = nginx.sync_http_flood_zones(db.query(Website).all())
    if result.returncode != 0:
        raise RuntimeError(_command_error(result))


def _write_placeholder_page(domain: str, root_path: str, linux_user: str | None, php_version: str) -> None:
    placeholder = site_users.document_root(root_path) / "index.html"
    try:
        if placeholder.exists():
            return
    except OSError:
        pass
    # This one renders HTML, so it escapes - unlike the vhost templates, where
    # escaping would corrupt the config. The only variable is `domain`, already
    # constrained to [a-z0-9-.] by DOMAIN_RE, so escaping is a no-op for every
    # value that can reach here today; it is here so that stops being load-bearing.
    env = Environment(loader=FileSystemLoader(_PLACEHOLDER_TEMPLATE_DIR), autoescape=True)
    tmpl = env.get_template("placeholder.html.j2")
    placeholder_site = Website(
        domain=domain,
        owner_id=0,
        root_path=root_path,
        document_root="public_html",
        linux_user=linux_user,
        php_version=php_version,
        app_type="php",
    )
    file_manager.write_text_file(
        placeholder_site,
        "public_html/index.html",
        tmpl.render(domain=domain),
        allow_executable=True,
    )


def _refresh_placeholder_page_if_unchanged(
    old_domain: str,
    new_domain: str,
    root_path: str,
    linux_user: str | None,
    php_version: str,
) -> None:
    if settings.command_dry_run:
        return
    try:
        placeholder = site_users.document_root(root_path) / "index.html"
        if not placeholder.is_file():
            return
        env = Environment(loader=FileSystemLoader(_PLACEHOLDER_TEMPLATE_DIR), autoescape=True)
        tmpl = env.get_template("placeholder.html.j2")
        old_rendered = tmpl.render(domain=old_domain)
        current_text = placeholder.read_text(encoding="utf-8", errors="ignore")
        if current_text.strip() != old_rendered.strip():
            return
        placeholder_site = Website(
            domain=new_domain,
            owner_id=0,
            root_path=root_path,
            document_root="public_html",
            linux_user=linux_user,
            php_version=php_version,
            app_type="php",
        )
        file_manager.write_text_file(
            placeholder_site,
            "public_html/index.html",
            tmpl.render(domain=new_domain),
            allow_executable=True,
        )
    except Exception:
        pass


def _website_http_flood_config(website: Website) -> dict:
    return nginx.http_flood_config_for_website(website)


def _borrowed_ssl_paths(source_domain: str) -> dict:
    """Cert file paths for ``source_domain``.

    Prefers its manual dir (group-readable by the panel). Otherwise its certbot
    lineage — ``/etc/letsencrypt/live`` is root-only, so the path is returned
    unchecked; whoever puts a site into shared/cloudflare mode has already
    verified the certificate with ``ssl.cert_info`` (the helper).
    """
    manual = ssl.manual_ssl_paths(source_domain)
    try:
        if Path(manual["cert"]).is_file() and Path(manual["key"]).is_file():
            has_ca = bool(manual["ca"]) and Path(manual["ca"]).is_file()
            return {
                "ssl_cert_path": manual["cert"],
                "ssl_key_path": manual["key"],
                "ssl_ca_path": manual["ca"] if has_ca else None,
            }
    except OSError:
        pass
    live = Path("/etc/letsencrypt/live") / source_domain
    return {
        "ssl_cert_path": str(live / "fullchain.pem"),
        "ssl_key_path": str(live / "privkey.pem"),
        "ssl_ca_path": None,
    }


def _rewrite_ssl_kwargs(website: Website) -> dict:
    mode = getattr(website, "ssl_mode", "none")
    if mode == "manual" and website.ssl_cert_path and website.ssl_key_path:
        return {
            "ssl_cert_path": website.ssl_cert_path,
            "ssl_key_path": website.ssl_key_path,
            "ssl_ca_path": website.ssl_ca_path,
        }
    if mode in {"cloudflare", "shared"} and website.ssl_source_domain:
        borrowed = _borrowed_ssl_paths(website.ssl_source_domain)
        if borrowed:
            return borrowed
    return {}


def _website_rewrite_mode(website: Website) -> str:
    return getattr(website, "nginx_rewrite_mode", "none") or "none"


def effective_website_limit(user: User | None) -> int:
    """Return the effective website quota for ``user`` (-1 = unlimited, 0 = disabled, >0 = max sites)."""
    return quota.effective_limit(user, "website_limit")


def effective_subdomain_limit(user: User | None) -> int:
    """Return the effective subdomain quota for ``user`` (-1 = unlimited, 0 = disabled, >0 = max subdomains)."""
    return quota.effective_limit(user, "subdomain_limit")


def _is_authorized_for_website(db: Session, website: Website, current_user: User) -> bool:
    if website.owner_id == current_user.id or is_admin_role(current_user.role):
        return True
    if normalize_role(current_user.role) == Role.reseller:
        owner = db.query(User).filter(User.id == website.owner_id).first()
        if owner and owner.reseller_id == current_user.id:
            return True
    return False


def _get_authorized_website(db: Session, website_id: int, current_user: User) -> Website:
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    return website


def _alias_domains(website: Website) -> list[str]:
    return [
        alias.domain
        for alias in sorted(getattr(website, "aliases", []) or [], key=lambda item: item.domain)
        if getattr(alias, "mode", "alias") == "alias"
    ]


def _redirect_domains(website: Website) -> list[str]:
    return [
        alias.domain
        for alias in sorted(getattr(website, "aliases", []) or [], key=lambda item: item.domain)
        if getattr(alias, "mode", "alias") == "redirect"
    ]


def _ssl_domains(website: Website) -> list[str]:
    return [*_alias_domains(website), *_redirect_domains(website)]


def _sync_alias_ssl_flags(website: Website) -> None:
    """Mark each alias/redirect as covered or not by the certificate that
    exists right now.

    issue_ssl() can succeed overall while dropping one requested name (bad or
    not-yet-pointed DNS - see --allow-subset-of-names): a plain "Added alias"
    toast then told the admin nothing went wrong for that name, even though
    it still has no working SSL. WebsiteAlias.ssl_enabled already existed for
    this and was never read or written anywhere.
    """
    if getattr(website, "ssl_mode", "none") != "letsencrypt":
        return
    sans = ssl.cert_info(website.domain).get("sans") or []
    for alias in website.aliases or []:
        alias.ssl_enabled = bool(sans) and ssl.cert_covers(sans, alias.domain)


def _unique_domains(domains: list[str] | tuple[str, ...]) -> list[str]:
    unique: list[str] = []
    seen: set[str] = set()
    for domain in domains:
        value = (domain or "").strip().lower()
        if value and value not in seen:
            unique.append(value)
            seen.add(value)
    return unique


def _reserved_hostnames(db: Session, exclude_website_id: int | None = None, exclude_alias_id: int | None = None) -> set[str]:
    names: set[str] = set()
    for website in db.query(Website).all():
        if exclude_website_id is not None and website.id == exclude_website_id:
            continue
        domain = (website.domain or "").strip().lower()
        if not domain:
            continue
        names.add(domain)
        names.add(f"www.{domain}")
    for alias in db.query(WebsiteAlias).all():
        if exclude_alias_id is not None and alias.id == exclude_alias_id:
            continue
        domain = (alias.domain or "").strip().lower()
        if domain:
            names.add(domain)
    return names


def _hostname_conflicts(db: Session, domain: str, *, exclude_website_id: int | None = None, exclude_alias_id: int | None = None) -> bool:
    safe_domain = (domain or "").strip().lower()
    if not safe_domain:
        return True
    local_conflict = bool({safe_domain, f"www.{safe_domain}"} & _reserved_hostnames(db, exclude_website_id=exclude_website_id, exclude_alias_id=exclude_alias_id))
    if exclude_website_id is None and exclude_alias_id is None:
        local_conflict = local_conflict or nginx.vhost_exists(safe_domain)
    if local_conflict:
        return True
    if exclude_website_id is None and exclude_alias_id is None:
        from app.services import multi_server

        cluster_check = multi_server.check_cluster_conflict(domain=safe_domain)
        if cluster_check.get("conflict"):
            raise HTTPException(
                status_code=multi_server.conflict_http_status(cluster_check),
                detail=cluster_check.get("message") or f"Domain '{safe_domain}' already exists on a peer server in the Multi-Server Cluster.",
            )
    return False


def _resolve_app_for_owner(db: Session, owner_id: int, app_id: int | None, current_user: User) -> SiteApp:
    """The app a website may serve: one its owner owns.

    Without the ownership check a customer could aim their domain at another
    tenant's application by guessing an id.
    """
    # Application mode belongs to the addon; without it a website cannot be
    # pointed at one, whichever route the request arrived on.
    addons.require(addons.APPLICATION)
    if app_id is None:
        raise HTTPException(
            status_code=400,
            detail="Pick an installed application for this website, or choose a different website mode.",
        )
    app = db.query(SiteApp).filter(SiteApp.id == app_id).first()
    if not app:
        raise HTTPException(status_code=404, detail="Application not found")
    if app.owner_id != owner_id:
        ensure_role(current_user.role, Role.admin)
    return app


def _rewrite_website_vhost(website: Website, **overrides) -> str:
    app_type = overrides.pop("app_type", website.app_type or "wordpress")
    php_version = overrides.pop("php_version", website.php_version)
    root_path = overrides.pop("root_path", website.root_path)
    linux_user = overrides.pop("linux_user", website.linux_user)
    runtime_php_version = php_version if app_type in {"wordpress", "php"} else None
    if "php_fpm_socket_override" in overrides:
        php_fpm_socket_override = overrides.pop("php_fpm_socket_override")
    elif runtime_php_version:
        php_fpm_socket_override = site_users.site_php_fpm_socket(linux_user, root_path, runtime_php_version)
    else:
        php_fpm_socket_override = None
    rewrite_kwargs = {
        "app_type": app_type,
        "php_version": php_version,
        "custom_directives": overrides.pop("custom_directives", website.nginx_custom or ""),
        "php_fpm_socket_override": php_fpm_socket_override,
        "waf_enabled": overrides.pop("waf_enabled", website.waf_enabled),
        "http_flood_enabled": overrides.pop("http_flood_enabled", website.http_flood_enabled),
        "http_flood_config": overrides.pop("http_flood_config", website.http_flood_config or ""),
        "document_root": overrides.pop("document_root", website.document_root or "public_html"),
        "rewrite_mode": overrides.pop("rewrite_mode", _website_rewrite_mode(website)),
        "aliases": overrides.pop("aliases", _alias_domains(website)),
        "redirects": overrides.pop("redirects", _redirect_domains(website)),
        "app_port": overrides.pop("app_port", site_apps.app_port_for_website(website)),
        "permissions_policy": overrides.pop(
            "permissions_policy",
            getattr(website, "permissions_policy", None) or "",
        ),
        "brotli_enabled": overrides.pop(
            "brotli_enabled",
            getattr(website, "brotli_enabled", None),
        ),
        "fastcgi_cache_enabled": overrides.pop(
            "fastcgi_cache_enabled",
            getattr(website, "fastcgi_cache_enabled", None),
        ),
        "fastcgi_cache_preset": overrides.pop(
            "fastcgi_cache_preset",
            getattr(website, "fastcgi_cache_preset", None),
        ),
    }
    if overrides.pop("include_ssl", True):
        rewrite_kwargs.update(_rewrite_ssl_kwargs(website))
    rewrite_kwargs.update(overrides)
    return nginx.rewrite_vhost(
        website.domain,
        root_path,
        **rewrite_kwargs,
    )


def _has_live_certificate(website: Website) -> bool:
    domain = website.domain
    mode = getattr(website, "ssl_mode", "none")
    if mode == "manual" and website.ssl_cert_path and website.ssl_key_path:
        try:
            return Path(website.ssl_cert_path).is_file() and Path(website.ssl_key_path).is_file()
        except OSError:
            return False
    if mode in {"cloudflare", "shared"}:
        # The lineage lives under root-only /etc/letsencrypt/live and the daily
        # renew keeps it alive; trust the mode rather than stat what we can't.
        return bool(website.ssl_source_domain)
    live_dir = Path("/etc/letsencrypt/live") / domain
    try:
        return (live_dir / "fullchain.pem").is_file() and (live_dir / "privkey.pem").is_file()
    except OSError:
        return False


def _has_wordpress_install(website: Website) -> bool:
    try:
        public = site_users.document_root(website.root_path, website.document_root or "public_html")
        return (public / "wp-config.php").is_file() and (public / "wp-admin").is_dir()
    except (OSError, ValueError):
        return False


def _sync_live_ssl_flags(db: Session, websites: list[Website]) -> list[Website]:
    changed = False
    for website in websites:
        if not website.ssl_enabled and _has_live_certificate(website):
            website.ssl_enabled = True
            changed = True
    if changed:
        db.commit()
        for website in websites:
            db.refresh(website)
    # Read the server-wide switch once rather than per site: it is a file read.
    crs_live = waf.active_crs_mode() != "off"
    for website in websites:
        website.wordpress_installed = _has_wordpress_install(website)
        # Transient, like wordpress_installed above - WebsiteOut reads it and
        # nothing persists it. crs_enabled is a real column and needs no help.
        website.crs_active = bool(getattr(website, "crs_enabled", False)) and crs_live
    return websites


def _http_flood_payload_config(payload: WebsiteHttpFloodUpdate) -> dict:
    return nginx.validate_http_flood_config({
        "access_limit_requests": payload.access_limit_requests,
        "access_limit_window": payload.access_limit_window,
        "access_limit_burst": payload.access_limit_burst,
        "connection_limit": payload.connection_limit,
    })


def _read_ssl_input(upload: UploadFile | None, text: str | None, label: str, required: bool = True) -> bytes:
    if upload is not None and upload.filename:
        return ssl.read_ssl_part(upload, label=label, required=required)
    return ssl.read_ssl_part(text or "", label=label, required=required)


_VHOST_ROOT_FROM_RE = re.compile(r"disable_symlinks\s+if_not_owner\s+from=([^;\s]+);")
_VHOST_DOCROOT_RE = re.compile(r"^\s*root\s+([^;\s]+);", re.MULTILINE)
_VHOST_PHP_VER_RE = re.compile(r"php(\d+\.\d+)-fpm")


def _was_vhost_deleted(db: Session, stem: str, vhost_user: str = "") -> bool:
    last_create = (
        db.query(AuditLog.id)
        .filter(AuditLog.target == stem, AuditLog.action == "create_website")
        .order_by(AuditLog.id.desc())
        .first()
    )
    created_id = last_create[0] if last_create else 0

    last_target_audit = (
        db.query(AuditLog)
        .filter(AuditLog.target == stem)
        .order_by(AuditLog.id.desc())
        .first()
    )
    if (
        last_target_audit
        and last_target_audit.id > created_id
        and last_target_audit.action in {"delete_website", "delete_user", "provisioning_terminate", "rename_website"}
    ):
        return True

    if vhost_user:
        last_user_delete = (
            db.query(AuditLog)
            .filter(AuditLog.target == vhost_user, AuditLog.action == "delete_user")
            .order_by(AuditLog.id.desc())
            .first()
        )
        if last_user_delete and last_user_delete.id > created_id:
            return True

    for row in (
        db.query(AuditLog)
        .filter(
            AuditLog.action.in_(("delete_user", "provisioning_terminate")),
            AuditLog.id > created_id,
        )
        .order_by(AuditLog.id.desc())
        .all()
    ):
        domains_part = (row.detail or "").split(" +", 1)[0]
        deleted_set = {d.strip().lower() for d in domains_part.split(",") if d.strip()}
        if stem in deleted_set:
            return True

    return False


def reconcile_websites_from_disk(db: Session) -> None:
    """Restore missing Website rows from managed Nginx vhosts on disk without
    ever reassigning ownership or moving files across accounts.
    """
    if settings.command_dry_run:
        return

    try:
        all_users = db.query(User).order_by(User.id.asc()).all()
        if not all_users:
            return
        users_by_name = {(u.username or "").strip().lower(): u for u in all_users if u.username}

        known_websites = db.query(Website).all()
        known_domains = {(w.domain or "").strip().lower() for w in known_websites if w.domain}
        known_domains |= {(a.domain or "").strip().lower() for a in db.query(WebsiteAlias).all() if a.domain}

        # 1. Recover missing Website rows from /etc/nginx/conf.d/*.conf
        conf_dir = Path("/etc/nginx/conf.d")
        if conf_dir.is_dir():
            for conf_file in sorted(conf_dir.glob("*.conf")):
                stem = conf_file.stem.strip().lower()
                if (
                    not stem
                    or stem in known_domains
                    or stem.startswith(("00-", "spanel-", "default", "http-flood"))
                    or not site_users.DOMAIN_RE.match(stem)
                ):
                    continue
                if _was_vhost_deleted(db, stem):
                    try:
                        nginx.delete_wordpress_vhost(stem)
                    except Exception:
                        pass
                    continue
                try:
                    text = conf_file.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue
                if (
                    "disable_symlinks if_not_owner from=" not in text
                    and "# SPANEL ACME CHALLENGE" not in text
                    and "# SPANEL CUSTOM INCLUDE" not in text
                ):
                    continue

                m_root = _VHOST_ROOT_FROM_RE.search(text)
                root_path = m_root.group(1).strip() if m_root else ""
                document_root = "public_html"
                for m_doc in _VHOST_DOCROOT_RE.finditer(text):
                    candidate = m_doc.group(1).strip()
                    if candidate in {"/var/www/spanel-acme", "/usr/share/phpmyadmin"}:
                        continue
                    if not root_path:
                        p_cand = PurePosixPath(candidate)
                        if p_cand.name == "public_html":
                            root_path = p_cand.parent.as_posix()
                        else:
                            root_path = candidate
                    elif candidate.startswith(root_path.rstrip("/") + "/"):
                        rel = candidate[len(root_path.rstrip("/")) + 1:].strip("/")
                        if rel:
                            document_root = rel
                    break

                if not root_path or not root_path.startswith("/home/"):
                    continue

                m_php = _VHOST_PHP_VER_RE.search(text)
                php_version = m_php.group(1) if m_php else "8.4"
                if "# SPANEL FASTCGI CACHE SERVER BEGIN" in text:
                    app_type = "wordpress"
                elif "proxy_pass " in text:
                    app_type = "application"
                elif "fastcgi_pass " in text:
                    app_type = "php"
                else:
                    app_type = "static"

                parts = PurePosixPath(root_path).parts
                vhost_user = parts[2].lower() if len(parts) > 2 else ""
                if _was_vhost_deleted(db, stem, vhost_user):
                    try:
                        nginx.delete_wordpress_vhost(stem)
                    except Exception:
                        pass
                    continue

                owner = users_by_name.get(vhost_user)
                if owner is None:
                    continue

                target_linux_user = site_users.linux_user_for_panel_username(owner.username)
                ssl_live = Path("/etc/letsencrypt/live") / stem
                has_le = False
                try:
                    has_le = (ssl_live / "fullchain.pem").is_file() and (ssl_live / "privkey.pem").is_file()
                except OSError:
                    has_le = False
                has_ssl = bool(has_le or "listen 443 ssl" in text)

                recovered = Website(
                    domain=stem,
                    owner_id=owner.id,
                    root_path=root_path,
                    document_root=document_root,
                    linux_user=target_linux_user,
                    php_version=php_version,
                    app_type=app_type,
                    nginx_rewrite_mode="front_controller" if app_type == "wordpress" else "none",
                    ssl_enabled=has_ssl,
                    ssl_mode="letsencrypt" if has_le else ("manual" if has_ssl else "none"),
                    status="active",
                )
                db.add(recovered)
                db.commit()
                db.refresh(recovered)
                known_domains.add(stem)
                known_websites.append(recovered)
                try:
                    _ensure_default_waf_file(recovered.domain)
                except Exception:
                    pass
    except Exception:
        db.rollback()


@router.post("", response_model=WebsiteOut)
def create_website(payload: WebsiteCreate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Create a website. If install_wordpress is False, only creates the domain
    folder + Nginx vhost (no DB, no WordPress files)."""
    requested_owner_id = payload.owner_id
    access_role = (request.headers.get("x-access-role") or "").strip().lower() if (request is not None and getattr(request, "headers", None)) else ""
    if (is_admin_role(current_user.role) or normalize_role(current_user.role) == Role.reseller) and requested_owner_id is None:
        if access_role not in {"user", "end_user"}:
            raise HTTPException(
                status_code=403,
                detail="Switch Access Role to User or use 'Login as' on an End User account to create websites.",
            )
    if requested_owner_id is not None and requested_owner_id != current_user.id:
        ensure_role(current_user.role, Role.admin)

    if requested_owner_id is not None:
        owner = db.query(User).filter(User.id == requested_owner_id).first()
        if not owner:
            raise HTTPException(status_code=404, detail="Owner not found")
        if is_admin_role(owner.role) or normalize_role(owner.role) == Role.reseller:
            raise HTTPException(
                status_code=403,
                detail="Websites can only be assigned to End User accounts.",
            )
    else:
        owner = current_user

    if _hostname_conflicts(db, payload.domain):
        raise HTTPException(status_code=409, detail="Domain already exists")
    from app.services import mail

    if mail.webmail_host_taken(db, payload.domain):
        # The Email addon serves webmail.<domain> for that mail domain already.
        raise HTTPException(status_code=409, detail="That name is the webmail address of a mail domain here.")

    owner_id = owner.id
    existing_sites = db.query(Website).filter(Website.owner_id == owner_id).all()
    existing_domains = {(s.domain or "").strip().lower() for s in existing_sites if s.domain}
    new_domain_lower = (payload.domain or "").strip().lower()
    is_subdomain_create = any(new_domain_lower != d and new_domain_lower.endswith("." + d) for d in existing_domains)
    existing_subdomains_count = sum(
        1 for d in existing_domains if any(d != parent and d.endswith("." + parent) for parent in existing_domains)
    )
    existing_root_domains_count = len(existing_domains) - existing_subdomains_count
    if is_subdomain_create:
        eff_subdomain_limit = effective_subdomain_limit(owner)
        if not is_admin_role(owner.role) and quota.is_quota_reached(existing_subdomains_count, eff_subdomain_limit):
            raise HTTPException(status_code=403, detail="Subdomain limit reached")
    else:
        eff_site_limit = effective_website_limit(owner)
        if not is_admin_role(owner.role) and quota.is_quota_reached(existing_root_domains_count, eff_site_limit):
            raise HTTPException(status_code=403, detail="Website limit reached")

    install_wp = payload.install_wordpress and payload.app_type == "wordpress"
    if install_wp:
        from app.api.databases import enforce_user_database_limit
        enforce_user_database_limit(db, owner)
    create_estimate_bytes = storage_quota.WORDPRESS_SITE_ESTIMATE_BYTES if install_wp else storage_quota.STATIC_SITE_ESTIMATE_BYTES
    try:
        storage_quota.enforce_user_storage_quota(db, owner, incoming_bytes=create_estimate_bytes)
    except storage_quota.StorageQuotaExceeded as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc

    linux_user = site_users.linux_user_for_panel_username(owner.username)
    root_path = site_users.site_root_for_panel_user(owner.username, payload.domain)
    if install_wp and (not payload.admin_email or not payload.admin_password):
        raise HTTPException(status_code=400, detail="admin_email and admin_password are required when install_wordpress is true")

    if install_wp:
        db_info = mariadb.create_database(payload.domain)
        try:
            linux_user = site_users.ensure_site_runtime(payload.domain, root_path, payload.php_version, linux_user)
            root_path = wordpress.install_wordpress(
                payload.domain,
                db_info,
                payload.title,
                payload.admin_user,
                payload.admin_password,
                str(payload.admin_email),
                payload.php_version,
                linux_user,
                root_path=root_path,
            )
        except HTTPException:
            teardown.rollback_uncommitted_database(db_info)
            _cleanup_failed_site(root_path, linux_user, domain=payload.domain)
            raise
        except Exception as exc:
            teardown.rollback_uncommitted_database(db_info)
            _cleanup_failed_site(root_path, linux_user, domain=payload.domain)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        try:
            _ensure_default_waf_file(payload.domain)
            nginx.write_vhost(
                payload.domain,
                root_path,
                app_type="wordpress",
                php_version=payload.php_version,
                php_fpm_socket_override=site_users.site_php_fpm_socket(linux_user, root_path, payload.php_version),
                document_root="public_html",
                rewrite_mode="front_controller",
                permissions_policy=payload.permissions_policy or "",
            )
        except HTTPException:
            teardown.rollback_uncommitted_database(db_info)
            _cleanup_failed_site(root_path, linux_user, domain=payload.domain)
            raise
        except Exception as exc:
            teardown.rollback_uncommitted_database(db_info)
            _cleanup_failed_site(root_path, linux_user, domain=payload.domain)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        app_type_value = "wordpress"
    else:
        app_type_value = "php" if payload.app_type == "wordpress" else payload.app_type
        runtime_php_version = payload.php_version if app_type_value in {"wordpress", "php"} else None
        selected_app = (
            _resolve_app_for_owner(db, owner_id, payload.app_id, current_user)
            if app_type_value in nginx.PROXIED_APP_TYPES
            else None
        )
        try:
            linux_user = site_users.ensure_site_runtime(payload.domain, root_path, runtime_php_version, linux_user)
            # Just create the public_html/ folder skeleton and write a vhost.
            public = site_users.document_root(root_path)
            if not settings.command_dry_run:
                _write_placeholder_page(payload.domain, root_path, linux_user, payload.php_version)
                site_users.fix_site_path(str(public), linux_user)
            _ensure_default_waf_file(payload.domain)
            nginx.write_vhost(
                payload.domain,
                root_path,
                app_type=app_type_value,
                php_version=payload.php_version,
                php_fpm_socket_override=site_users.site_php_fpm_socket(linux_user, root_path, runtime_php_version),
                document_root="public_html",
                rewrite_mode="none",
                app_port=selected_app.port if selected_app else None,
                permissions_policy=payload.permissions_policy or "",
            )
        except HTTPException:
            _cleanup_failed_site(root_path, linux_user, domain=payload.domain)
            raise
        except Exception as exc:
            _cleanup_failed_site(root_path, linux_user, domain=payload.domain)
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        db_info = None

    website = Website(
        domain=payload.domain,
        owner_id=owner_id,
        root_path=root_path,
        document_root="public_html",
        linux_user=linux_user,
        php_version=payload.php_version,
        app_type=app_type_value,
        nginx_rewrite_mode="front_controller" if app_type_value == "wordpress" else "none",
        permissions_policy=payload.permissions_policy or "",
        app_id=selected_app.id if (not install_wp and selected_app) else None,
        status="active",
    )
    db.add(website)
    db.commit()
    db.refresh(website)
    if db_info:
        # Store password encrypted; phpMyAdmin SSO decrypts on demand.
        db.add(DatabaseAccount(
            owner_id=owner_id,
            website_id=website.id,
            db_name=db_info["db_name"],
            db_user=db_info["db_user"],
            db_password=encrypt(db_info["db_password"]),
        ))
        db.commit()
    log_action(
        db,
        current_user.id,
        "create_wordpress" if install_wp else "create_site",
        payload.domain,
        request=request,
    )
    storage_quota.forget_user_storage(owner_id)
    # DNS Manager (operator, 2026-09-29): the new website gets its zone. Quiet
    # when the addon is off, and never the reason a website is not created.
    try:
        dns.zone_for_new_website(db, website)
    except Exception:
        db.rollback()
    db.refresh(website)
    website.wordpress_installed = install_wp
    return website


@router.post("/wordpress", response_model=WebsiteOut)
def create_wordpress(payload: WebsiteCreate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Legacy endpoint for backwards compatibility. Forces install_wordpress=True."""
    payload = payload.model_copy(update={"install_wordpress": True, "app_type": "wordpress"})
    return create_website(payload, request, db, current_user)


@router.post("/{website_id}/wordpress", response_model=WebsiteOut)
def install_wordpress_on_website(
    website_id: int,
    payload: WebsiteWordPressInstall,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    if _has_wordpress_install(website):
        raise HTTPException(status_code=400, detail="WordPress is already installed for this website")

    owner = db.query(User).filter(User.id == website.owner_id).first()
    if not owner:
        raise HTTPException(status_code=404, detail="Owner not found")
    try:
        storage_quota.enforce_user_storage_quota(
            db,
            owner,
            incoming_bytes=storage_quota.WORDPRESS_SITE_ESTIMATE_BYTES,
        )
    except storage_quota.StorageQuotaExceeded as exc:
        raise HTTPException(status_code=413, detail=str(exc)) from exc

    from app.api.databases import enforce_user_database_limit
    enforce_user_database_limit(db, owner)

    try:
        db_info = mariadb.create_database(website.domain, if_not_exists=False)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        root_path = wordpress.install_wordpress(
            website.domain,
            db_info,
            payload.title.strip() or website.domain,
            payload.admin_user,
            payload.admin_password,
            str(payload.admin_email),
            website.php_version,
            website.linux_user,
            root_path=website.root_path,
        )
        _ensure_default_waf_file(website.domain)
        _rewrite_website_vhost(
            website,
            app_type="wordpress",
            php_version=website.php_version,
            root_path=root_path,
            rewrite_mode="front_controller",
        )
    except (RuntimeError, ValueError, OSError) as exc:
        teardown.rollback_uncommitted_database(db_info)
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    website.root_path = root_path
    website.app_type = "wordpress"
    website.nginx_rewrite_mode = "front_controller"
    db_account = db.query(DatabaseAccount).filter(DatabaseAccount.db_name == db_info["db_name"]).first()
    if db_account and db_account.owner_id == website.owner_id:
        db_account.owner_id = website.owner_id
        db_account.website_id = website.id
        db_account.db_user = db_info["db_user"]
        db_account.db_password = encrypt(db_info["db_password"])
    elif not db_account:
        db.add(DatabaseAccount(
            owner_id=website.owner_id,
            website_id=website.id,
            db_name=db_info["db_name"],
            db_user=db_info["db_user"],
            db_password=encrypt(db_info["db_password"]),
        ))
    db.commit()
    db.refresh(website)
    website.wordpress_installed = True
    log_action(db, current_user.id, "install_wordpress", website.domain, request=request)
    return website


@router.get("", response_model=List[WebsiteOut])
def list_websites(
    q: str = Query(default="", max_length=255),
    scope: str = Query(default="", max_length=32),
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    search = (q or "").strip().lower()
    access_role = (request.headers.get("x-access-role") or "").strip().lower() if (request is not None and getattr(request, "headers", None)) else ""
    if scope == "own" or access_role in {"user", "end_user"}:
        query = db.query(Website).filter(Website.owner_id == current_user.id)
    elif is_admin_role(current_user.role) and access_role != "reseller":
        query = db.query(Website)
    elif normalize_role(current_user.role) == Role.reseller or (is_admin_role(current_user.role) and access_role == "reseller"):
        sub_ids = db.query(User.id).filter(User.reseller_id == current_user.id)
        query = db.query(Website).filter(or_(Website.owner_id == current_user.id, Website.owner_id.in_(sub_ids)))
    else:
        query = db.query(Website).filter(Website.owner_id == current_user.id)
    if search:
        pattern = f"%{search}%"
        query = query.outerjoin(WebsiteAlias).filter(or_(
            Website.domain.ilike(pattern),
            Website.root_path.ilike(pattern),
            Website.linux_user.ilike(pattern),
            WebsiteAlias.domain.ilike(pattern),
        )).distinct()
    websites = query.order_by(Website.id.desc()).all()
    return _sync_live_ssl_flags(db, websites)


@router.get("/{website_id}/aliases", response_model=List[WebsiteAliasOut])
def list_website_aliases(website_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = _get_authorized_website(db, website_id, current_user)
    return sorted(website.aliases or [], key=lambda alias: alias.domain)


@router.post("/{website_id}/aliases", response_model=WebsiteAliasOut)
def create_website_alias(
    website_id: int,
    payload: WebsiteAliasCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)
    if payload.domain == website.domain or _hostname_conflicts(db, payload.domain):
        raise HTTPException(status_code=409, detail="Domain alias already exists")
    alias = WebsiteAlias(website_id=website.id, domain=payload.domain, mode=payload.mode)
    db.add(alias)
    db.flush()
    try:
        aliases = _alias_domains(website)
        redirects = _redirect_domains(website)
        if payload.mode == "alias" and payload.domain not in aliases:
            aliases.append(payload.domain)
        if payload.mode == "redirect" and payload.domain not in redirects:
            redirects.append(payload.domain)
        aliases = _unique_domains(aliases)
        redirects = _unique_domains(redirects)
        _rewrite_website_vhost(website, aliases=aliases, redirects=redirects)
        # No SSL attempt here on purpose - same split DirectAdmin uses:
        # adding a domain wires it into Nginx immediately, but a certificate
        # covering it is a separate, explicit step on the SSL page. Trying to
        # issue one right here meant this request's success or failure hinged
        # on that domain's DNS being ready *this second*, and a partial
        # success (--allow-subset-of-names dropping just this domain) was
        # easy to miss in a one-line toast. ssl_enabled below still reflects
        # whatever the certificate already covers, so the Domains list is
        # honest about it without this call ever trying to change that.
        _sync_alias_ssl_flags(website)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Cannot write Nginx config: {exc}") from exc
    db.commit()
    db.refresh(alias)
    log_action(db, current_user.id, "create_website_alias", website.domain, payload.domain, request=request)
    # DNS Manager: every domain on the server gets its DNS (operator, 2026-09-29).
    dns.zone_for_new_domain(db, payload.domain, website.owner_id)
    return alias


@router.delete("/{website_id}/aliases/{alias_id}")
def delete_website_alias(
    website_id: int,
    alias_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)
    alias = db.query(WebsiteAlias).filter(
        WebsiteAlias.id == alias_id,
        WebsiteAlias.website_id == website.id,
    ).first()
    if not alias:
        raise HTTPException(status_code=404, detail="Alias not found")
    domain = alias.domain
    db.delete(alias)
    db.flush()
    try:
        aliases = [item for item in _alias_domains(website) if item != domain]
        redirects = [item for item in _redirect_domains(website) if item != domain]
        _rewrite_website_vhost(website, aliases=aliases, redirects=redirects)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        db.rollback()
        raise HTTPException(status_code=400, detail=f"Cannot write Nginx config: {exc}") from exc
    db.commit()
    log_action(db, current_user.id, "delete_website_alias", website.domain, domain, request=request)
    return {"ok": True}


def _resync_site_workers(db: Session, website: Website) -> list[str]:
    """Recreate the Node.js and Laravel queue worker units of ``website``.

    ``site-runtime-move`` deletes them before moving the site directory,
    because their units name the old path; nothing else brings them back.
    Failures are logged and returned, never raised: the rename itself has
    already happened and the owner can restart the process from the manager.
    """
    problems: list[str] = []
    node_inst = (
        db.query(NodejsInstance)
        .filter(NodejsInstance.website_id == website.id, NodejsInstance.detached.is_(False))
        .first()
    )
    if node_inst is not None and node_inst.port is not None:
        try:
            from app.api import nodejs_manager as nm

            inst = nm._row_to_instance_dict(node_inst)
            linux_user, site_root, app_dir = nm._resolve_nodejs_paths(website, db, inst.get("subpath") or "")
            res = nm._sync_nodejs_worker_unit(
                linux_user,
                site_root,
                app_dir,
                node_major=str(inst.get("node_major") or "22"),
                start_mode=str(inst.get("start_mode") or "node"),
                start_arg=str(inst.get("start_arg") or "server.js"),
                port=int(inst["port"]),
                memory_mb=int(inst.get("memory_mb") or 512),
                node_env=str(inst.get("node_env") or "production"),
                enabled=bool(inst.get("process_enabled")),
                strict=False,
            )
            if res.get("status") == "error":
                problems.append("nodejs")
        except Exception:
            logger.exception("could not recreate the Node.js unit of %s", website.domain)
            problems.append("nodejs")
    try:
        from app.api import laravel_manager as lm

        saved = (lm._load_toolkit_state().get("instances") or {}).get(str(website.id)) or {}
        q_cfg = saved.get("queue_worker") or {}
        if saved and q_cfg.get("enabled"):
            linux_user, site_root, app_dir = lm._resolve_laravel_paths(website, db, saved.get("subpath") or "")
            res = lm._sync_laravel_worker_unit(
                linux_user,
                site_root,
                app_dir,
                (website.php_version or "8.3"),
                q_cfg,
                strict=False,
            )
            if res.get("status") == "error":
                problems.append("laravel-queue")
    except Exception:
        logger.exception("could not recreate the Laravel queue worker of %s", website.domain)
        problems.append("laravel-queue")
    if problems:
        logger.warning("after moving %s, these workers are not running: %s", website.domain, ", ".join(problems))
    return problems


def _format_worker_warning(domain: str, problems: list[str]) -> Optional[str]:
    if not problems:
        return None
    return f"Website {domain} moved, but background worker(s) could not be restarted: {', '.join(problems)}"


def _rename_single_website(
    db: Session,
    website: Website,
    new_domain: str,
    owner: User | None,
    current_user_id: int | None = None,
) -> list[str]:
    from app.api.nodejs_manager import site_operation_lock

    with site_operation_lock(website.id, "website:rename"):
        return _rename_single_website_locked(db, website, new_domain, owner, current_user_id)


def _rename_single_website_locked(
    db: Session,
    website: Website,
    new_domain: str,
    owner: User | None,
    current_user_id: int | None = None,
) -> list[str]:
    old_domain = website.domain
    old_root_path = website.root_path
    old_linux_user = website.linux_user
    if owner is not None:
        new_linux_user = website.linux_user or site_users.linux_user_for_panel_username(owner.username)
        new_root_path = site_users.site_root_for_panel_user(owner.username, new_domain)
    elif website.linux_user:
        new_linux_user = site_users.validate_linux_user(website.linux_user)
        new_root_path = site_users.site_root_for_panel_user(new_linux_user, new_domain)
    else:
        new_linux_user = None
        new_root_path = str(site_users.legacy_site_root_for_domain(new_domain))

    old_ssl_enabled = website.ssl_enabled
    old_ssl_mode = getattr(website, "ssl_mode", "none") or "none"
    old_ssl_source_domain = getattr(website, "ssl_source_domain", None)
    old_ssl_cert_path = website.ssl_cert_path
    old_ssl_key_path = website.ssl_key_path
    old_ssl_ca_path = website.ssl_ca_path
    old_alias_ssl = [(alias_row, bool(alias_row.ssl_enabled)) for alias_row in (getattr(website, "aliases", []) or [])]
    runtime_php = website.php_version if (website.app_type or "wordpress") in {"wordpress", "php"} else None
    moved_runtime = False
    new_waf_synced = False
    new_vhost_written = False
    old_waf_removed = False
    rename_warnings: list[str] = []

    try:
        if new_linux_user and old_root_path != new_root_path:
            site_users.move_site_runtime(old_root_path, new_root_path, new_linux_user, runtime_php)
            moved_runtime = True
        elif not new_linux_user and old_root_path != new_root_path and not settings.command_dry_run:
            old_p = Path(old_root_path)
            new_p = Path(new_root_path)
            if old_p.exists() and not new_p.exists():
                new_p.parent.mkdir(parents=True, exist_ok=True)
                old_p.rename(new_p)
                moved_runtime = True

        website.domain = new_domain
        website.root_path = new_root_path
        if new_linux_user:
            website.linux_user = new_linux_user

        # Preserve HTTPS on the site and its unchanged aliases whenever the
        # existing wildcard/shared/manual/LE SAN certificate (or an existing LE
        # certificate for new_domain queried via helper) already covers new_domain
        # (P2-3 + Round 18 M4).
        preserved_ssl = False
        if old_ssl_enabled and old_ssl_mode in {"letsencrypt", "cloudflare", "shared", "manual"}:
            cert_lookup_domain = (
                (old_ssl_source_domain or old_domain)
                if old_ssl_mode in {"cloudflare", "shared"}
                else old_domain
            )
            try:
                sans = ssl.cert_info(cert_lookup_domain).get("sans") or []
            except Exception:
                sans = []
            if sans and ssl.cert_covers(sans, new_domain):
                preserved_ssl = True
                website.ssl_enabled = True
                if old_ssl_mode == "letsencrypt" and old_domain != new_domain:
                    # Reuse old_domain's Let's Encrypt lineage via shared mode so
                    # Nginx resolves /etc/letsencrypt/live/<old_domain> and
                    # release_site_certificates retains the lineage.
                    website.ssl_mode = "shared"
                    website.ssl_source_domain = old_domain
                    website.ssl_cert_path = None
                    website.ssl_key_path = None
                    website.ssl_ca_path = None
                    rename_warnings.append(
                        f"SSL for {new_domain} is temporarily inherited from {old_domain}'s Let's Encrypt certificate. "
                        f"Automatic renewal requires {old_domain} to remain pointed to this server; issue a dedicated "
                        f"Let's Encrypt certificate for {new_domain} if {old_domain} will be retired."
                    )
                else:
                    website.ssl_mode = old_ssl_mode
                    website.ssl_source_domain = old_ssl_source_domain
                    website.ssl_cert_path = old_ssl_cert_path
                    website.ssl_key_path = old_ssl_key_path
                    website.ssl_ca_path = old_ssl_ca_path
                for alias_row, _ in old_alias_ssl:
                    alias_row.ssl_enabled = bool(ssl.cert_covers(sans, alias_row.domain))

        if not preserved_ssl:
            try:
                new_sans = ssl.cert_info(new_domain).get("sans") or []
            except Exception:
                new_sans = []
            if new_sans and ssl.cert_covers(new_sans, new_domain):
                preserved_ssl = True
                website.ssl_enabled = True
                website.ssl_mode = "letsencrypt"
                website.ssl_source_domain = None
                website.ssl_cert_path = None
                website.ssl_key_path = None
                website.ssl_ca_path = None
                for alias_row, _ in old_alias_ssl:
                    alias_row.ssl_enabled = bool(ssl.cert_covers(new_sans, alias_row.domain))
            else:
                website.ssl_enabled = False
                website.ssl_mode = "none"
                website.ssl_source_domain = None
                website.ssl_cert_path = None
                website.ssl_key_path = None
                website.ssl_ca_path = None
                for alias_row, _ in old_alias_ssl:
                    alias_row.ssl_enabled = False

        _ensure_default_waf_file(website.domain)
        waf_res = waf.sync_website_rules(website)
        if waf_res.returncode != 0:
            raise RuntimeError(_command_error(waf_res))
        new_waf_synced = True
        if website.http_flood_enabled:
            _sync_http_flood_zones(db)
        _rewrite_website_vhost(
            website,
            root_path=new_root_path,
            linux_user=new_linux_user,
            preserve_existing_ssl=preserved_ssl,
        )
        new_vhost_written = True
        nginx.delete_wordpress_vhost(old_domain)
        waf.remove_site_rules(old_domain)
        old_waf_removed = True
        if website.http_flood_enabled:
            _sync_http_flood_zones(db)

        _refresh_placeholder_page_if_unchanged(
            old_domain,
            new_domain,
            new_root_path,
            new_linux_user,
            website.php_version or "8.4",
        )

        if new_linux_user:
            from app.models.entities import SftpAccount
            from app.services import sftp_accounts

            for sftp_acc in db.query(SftpAccount).filter(SftpAccount.website_id == website.id).all():
                try:
                    sftp_acc.chroot_path = sftp_accounts.ensure_account(
                        new_linux_user, sftp_acc.linux_user, new_root_path
                    )
                except Exception as exc:
                    logger.warning("could not update SFTP chroot for %s on %s: %s", sftp_acc.linux_user, new_domain, exc)

        if moved_runtime:
            worker_msg = _format_worker_warning(new_domain, _resync_site_workers(db, website))
            if worker_msg:
                rename_warnings.append(worker_msg)

        try:
            # Do NOT pass exclude_website_id=website.id here: website.domain is
            # already new_domain, and we want release_site_certificates to keep
            # the old certificate if it still covers new_domain or any of this
            # website's own kept aliases.
            ssl.release_site_certificates(db, old_domain)
        except Exception as exc:
            logger.warning("could not release old SSL certificates for %s: %s", old_domain, exc)
        try:
            dns.zone_for_new_website(db, website)
        except Exception as exc:
            logger.warning("could not create DNS zone for %s: %s", new_domain, exc)
        if current_user_id is not None:
            log_action(db, current_user_id, "rename_website", old_domain, new_domain)
        return rename_warnings
    except Exception as exc:
        website.domain = old_domain
        website.root_path = old_root_path
        website.linux_user = old_linux_user
        website.ssl_enabled = old_ssl_enabled
        website.ssl_mode = old_ssl_mode
        website.ssl_source_domain = old_ssl_source_domain
        website.ssl_cert_path = old_ssl_cert_path
        website.ssl_key_path = old_ssl_key_path
        website.ssl_ca_path = old_ssl_ca_path
        for alias_row, prev_flag in old_alias_ssl:
            alias_row.ssl_enabled = prev_flag
        restored_runtime = False
        rollback_notes: list[str] = []
        if moved_runtime:
            try:
                if new_linux_user:
                    site_users.move_site_runtime(
                        new_root_path, old_root_path, old_linux_user or new_linux_user, runtime_php
                    )
                    restored_runtime = True
                elif not settings.command_dry_run and Path(new_root_path).exists() and not Path(old_root_path).exists():
                    Path(new_root_path).rename(old_root_path)
                    restored_runtime = True
                else:
                    restored_runtime = True
            except Exception as rb_exc:
                logger.exception("rename rollback of %s could not restore the site runtime", old_domain)
                rollback_notes.append(f"rollback could not move runtime back to {old_root_path}: {rb_exc}")
        if old_waf_removed or new_waf_synced or new_vhost_written or moved_runtime:
            try:
                _ensure_default_waf_file(old_domain)
                waf.sync_website_rules(website)
            except Exception:
                logger.exception("rename rollback of %s could not restore old WAF rules", old_domain)
            try:
                _rewrite_website_vhost(website, root_path=old_root_path, linux_user=old_linux_user)
            except Exception:
                logger.exception("rename rollback of %s could not restore old Nginx vhost", old_domain)
            if new_vhost_written:
                try:
                    nginx.delete_wordpress_vhost(new_domain)
                except Exception:
                    pass
            if new_waf_synced:
                try:
                    waf.remove_site_rules(new_domain)
                except Exception:
                    pass
            if website.http_flood_enabled:
                try:
                    _sync_http_flood_zones(db)
                except Exception:
                    pass
        if moved_runtime and restored_runtime:
            # The move back deleted the workers' units again (they pointed at
            # the new path); recreate them at the old one and surface failures.
            rb_worker_msg = _format_worker_warning(old_domain, _resync_site_workers(db, website))
            if rb_worker_msg:
                rollback_notes.append(rb_worker_msg)
        if isinstance(exc, HTTPException):
            if rollback_notes:
                raise HTTPException(
                    status_code=exc.status_code,
                    detail=f"{exc.detail} ({'; '.join(rollback_notes)})",
                ) from exc
            raise
        suffix = f" ({'; '.join(rollback_notes)})" if rollback_notes else ""
        raise HTTPException(status_code=400, detail=f"Cannot rename domain: {exc}{suffix}") from exc


def switch_website_app_type(
    db: Session,
    website: Website,
    next_app_type: str,
    *,
    next_app=None,
    rewrite_mode: Optional[str] = None,
) -> tuple[str, str]:
    """Unified website app_type transition shared by PATCH /websites/{id} and SiteApp bind/unbind.

    Ensures PHP-FPM runtime exists when entering wordpress/php, syncs WAF rules
    and HTTP flood zones, updates nginx_rewrite_mode, and rewrites the Nginx
    vhost atomically — rolling back ORM state if any step fails.
    """
    prev_type = website.app_type
    prev_rewrite = website.nginx_rewrite_mode
    prev_app_id = website.app_id
    next_rewrite_mode = (
        rewrite_mode
        if rewrite_mode in {"none", "front_controller", "laravel", "custom"}
        else (
            "front_controller"
            if next_app_type == "wordpress"
            else "none"
            if next_app_type == "static"
            else _website_rewrite_mode(website)
        )
    )
    website.app_type = next_app_type
    website.nginx_rewrite_mode = next_rewrite_mode
    website.app_id = next_app.id if next_app else None
    try:
        runtime_php_version = website.php_version if next_app_type in {"wordpress", "php"} else None
        if website.linux_user and runtime_php_version:
            site_users.ensure_site_runtime(
                website.domain,
                website.root_path,
                website.php_version,
                website.linux_user,
            )
        result = waf.sync_website_rules(website)
        if result.returncode != 0:
            raise RuntimeError(_command_error(result))
        if website.http_flood_enabled:
            _sync_http_flood_zones(db)
        _rewrite_website_vhost(
            website,
            app_type=next_app_type,
            app_port=next_app.port if next_app else None,
        )
    except Exception:
        website.app_type = prev_type
        website.nginx_rewrite_mode = prev_rewrite
        website.app_id = prev_app_id
        raise
    return next_app_type, next_rewrite_mode


@router.patch("/{website_id}", response_model=WebsiteOut)
def update_website(
    website_id: int,
    payload: WebsiteUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    response: Response = None,
):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    accumulated_warnings: list[str] = []
    if payload.owner_id is not None and payload.owner_id != website.owner_id:
        extra_fields = {
            k
            for k, v in payload.model_dump(exclude_unset=True).items()
            if k != "owner_id" and v is not None
        }
        if extra_fields:
            raise HTTPException(
                status_code=400,
                detail="Owner change must be submitted separately from other website updates",
            )
    if payload.domain is not None and payload.domain != website.domain:
        if _hostname_conflicts(db, payload.domain):
            raise HTTPException(status_code=409, detail="Domain already exists")
        from app.services import mail as mail_service

        if mail_service.webmail_host_taken(db, payload.domain):
            raise HTTPException(status_code=409, detail="That name is the webmail address of a mail domain here.")
        old_domain = website.domain
        owner = db.query(User).filter(User.id == website.owner_id).first() if website.owner_id else None
        child_sites = (
            [
                s
                for s in db.query(Website).filter(Website.owner_id == website.owner_id, Website.id != website.id).all()
                if (s.domain or "").strip().lower().endswith("." + old_domain.lower())
            ]
            if payload.rename_children
            else []
        )
        accumulated_warnings.extend(_rename_single_website(db, website, payload.domain, owner, current_user.id))
        for child in child_sites:
            old_child_domain = child.domain
            prefix = child.domain[: -(len(old_domain) + 1)]
            new_child_domain = f"{prefix}.{payload.domain}".lower()
            if site_users.DOMAIN_RE.match(new_child_domain) and not _hostname_conflicts(db, new_child_domain):
                try:
                    accumulated_warnings.extend(
                        _rename_single_website(db, child, new_child_domain, owner, current_user.id)
                    )
                except Exception as exc:
                    detail = getattr(exc, "detail", None) or str(exc)
                    logger.warning("could not rename child website %s -> %s: %s", old_child_domain, new_child_domain, detail)
                    accumulated_warnings.append(
                        f"Child website {old_child_domain} could not be renamed to {new_child_domain}: {detail}"
                    )
        if website.owner_id:
            storage_quota.forget_user_storage(website.owner_id)
    if payload.php_version is not None:
        try:
            runtime_php_version = payload.php_version if (website.app_type or "wordpress") in {"wordpress", "php"} else None
            if website.linux_user and runtime_php_version:
                site_users.ensure_site_runtime(website.domain, website.root_path, payload.php_version, website.linux_user)
            result = waf.sync_website_rules(website)
            if result.returncode != 0:
                raise RuntimeError(_command_error(result))
            if website.http_flood_enabled:
                _sync_http_flood_zones(db)
            app_type = website.app_type or "wordpress"
            _rewrite_website_vhost(
                website,
                app_type=app_type,
                php_version=payload.php_version,
            )
        except (RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"Cannot write Nginx config: {exc}") from exc
        website.php_version = payload.php_version
        try:
            # Existing cron lines carry the previous PHP CLI path; leaving them
            # behind would keep running the site on a version it no longer uses.
            cron.retarget_php_binary(website)
        except (RuntimeError, ValueError):
            pass
    if payload.app_type is not None and payload.app_type != (website.app_type or "wordpress"):
        try:
            next_app_type = payload.app_type
            next_app = (
                _resolve_app_for_owner(db, website.owner_id, payload.app_id, current_user)
                if next_app_type in nginx.PROXIED_APP_TYPES
                else None
            )
            requested_rewrite = (
                "front_controller" if next_app_type == "wordpress"
                else "none" if next_app_type == "static"
                else payload.nginx_rewrite_mode or _website_rewrite_mode(website)
            )
            switch_website_app_type(
                db,
                website,
                next_app_type,
                next_app=next_app,
                rewrite_mode=requested_rewrite,
            )
            if next_app_type not in nginx.PROXIED_APP_TYPES:
                website.prev_app_type = None
                website.prev_nginx_rewrite_mode = None
        except (RuntimeError, ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=f"Cannot change website mode: {exc}") from exc
    elif payload.app_id is not None and (website.app_type or "") in nginx.PROXIED_APP_TYPES:
        # Same mode, different application behind it.
        next_app = _resolve_app_for_owner(db, website.owner_id, payload.app_id, current_user)
        try:
            _rewrite_website_vhost(website, app_port=next_app.port)
        except (RuntimeError, ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=f"Cannot point this website at {next_app.name}: {exc}") from exc
        website.app_id = next_app.id
    if payload.status is not None:
        website.status = payload.status
    if payload.document_root is not None and payload.document_root != (website.document_root or "public_html"):
        try:
            next_document_root = site_users.validate_document_root(payload.document_root)
            site_users.ensure_document_root(website.root_path, next_document_root, website.linux_user)
            app_type = website.app_type or "wordpress"
            runtime_php_version = website.php_version if app_type in {"wordpress", "php"} else None
            result = waf.sync_website_rules(website)
            if result.returncode != 0:
                raise RuntimeError(_command_error(result))
            if website.http_flood_enabled:
                _sync_http_flood_zones(db)
            _rewrite_website_vhost(
                website,
                app_type=app_type,
                php_version=website.php_version,
                document_root=next_document_root,
            )
        except (RuntimeError, ValueError, OSError) as exc:
            raise HTTPException(status_code=400, detail=f"Cannot change document root: {exc}") from exc
        website.document_root = next_document_root
    if payload.owner_id is not None:
        ensure_role(current_user.role, Role.reseller)
        owner = db.query(User).filter(User.id == payload.owner_id).first()
        if not owner:
            raise HTTPException(status_code=404, detail="Owner not found")
        if is_admin_role(owner.role) or normalize_role(owner.role) == Role.reseller:
            raise HTTPException(status_code=403, detail="Domains can only be assigned to End User accounts")
        if not is_admin_role(current_user.role) and owner.reseller_id != current_user.id:
            raise HTTPException(status_code=403, detail="Cannot assign domain to a user outside your reseller pool")
        if payload.owner_id != website.owner_id:
            from app.api.nodejs_manager import site_operation_lock

            # Delegate to the single unified owner-transfer implementation so
            # PATCH owner_id transfers DB, SFTP (+ chroot), SiteApp, DNS,
            # MailDomain/MailAccount (+ maildirs), and checks all target quotas
            # identically to POST /transfer-owner (Round 22 T1/T2).
            with site_operation_lock(website.id, "website:owner-change"):
                _transfer_website_owner_locked(
                    website,
                    WebsiteTransferOwnerPayload(target_owner_id=payload.owner_id),
                    None,
                    db,
                    current_user,
                    response=None,
                    sync_waf_rules=True,
                    error_status=400,
                    error_prefix="",
                    emit_audit=True,
                    warnings_out=accumulated_warnings,
                )
        website.owner_id = payload.owner_id
    if payload.nginx_custom is not None:
        try:
            nginx.update_custom_block(
                website.domain,
                payload.nginx_custom,
                permissions_policy=getattr(website, "permissions_policy", None) or "",
            )
        except (RuntimeError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        website.nginx_custom = payload.nginx_custom
        website.nginx_config_mode = "managed"
    if payload.permissions_policy is not None and payload.permissions_policy != (getattr(website, "permissions_policy", None) or ""):
        previous_pp = getattr(website, "permissions_policy", None) or ""
        try:
            _rewrite_website_vhost(website, permissions_policy=payload.permissions_policy)
        except (RuntimeError, ValueError, OSError, FileNotFoundError) as exc:
            website.permissions_policy = previous_pp
            raise HTTPException(status_code=400, detail=f"Cannot update Permissions-Policy: {exc}") from exc
        website.permissions_policy = payload.permissions_policy
        website.nginx_config_mode = "managed"
        try:
            from app.api.nodejs_manager import invalidate_nodejs_inspect_cache
            invalidate_nodejs_inspect_cache(website.id)
        except Exception:
            pass
    if payload.nginx_rewrite_mode is not None and payload.nginx_rewrite_mode != _website_rewrite_mode(website):
        app_type = website.app_type or "wordpress"
        next_rewrite_mode = "front_controller" if app_type == "wordpress" else "none" if app_type == "static" else payload.nginx_rewrite_mode
        runtime_php_version = website.php_version if app_type in {"wordpress", "php"} else None
        try:
            result = waf.sync_website_rules(website)
            if result.returncode != 0:
                raise RuntimeError(_command_error(result))
            if website.http_flood_enabled:
                _sync_http_flood_zones(db)
            _rewrite_website_vhost(
                website,
                app_type=app_type,
                php_version=website.php_version,
                rewrite_mode=next_rewrite_mode,
            )
        except (RuntimeError, ValueError, OSError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=f"Cannot change Nginx rewrite: {exc}") from exc
        website.nginx_rewrite_mode = next_rewrite_mode
        website.nginx_config_mode = "managed"
    if payload.waf_enabled is not None:
        from app.api.waf import may_manage_waf

        # This endpoint already restricts the website itself to its owner, so
        # the only extra question is whether their package includes the WAF.
        if not may_manage_waf(current_user):
            raise HTTPException(status_code=403, detail="Your hosting package does not include WAF settings")
        # Set before the rule file is rendered: the renderer reads it to
        # decide whether the site's own CRS opt-in loads, and rendering first
        # wrote the old state - turning the WAF back on left CRS out.
        previous = website.waf_enabled
        website.waf_enabled = bool(payload.waf_enabled)
        try:
            result = waf.sync_website_rules(website)
            if result.returncode != 0:
                raise RuntimeError(_command_error(result))
            nginx.update_waf_block(website.domain, payload.waf_enabled)
        except (RuntimeError, ValueError, FileNotFoundError) as exc:
            website.waf_enabled = previous
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    if payload.http_flood_enabled is not None:
        ensure_role(current_user.role, Role.admin)
        next_enabled = bool(payload.http_flood_enabled)
        try:
            website.http_flood_enabled = next_enabled
            if next_enabled:
                _sync_http_flood_zones(db)
                nginx.update_http_flood_block(website.domain, True, _website_http_flood_config(website))
            else:
                nginx.update_http_flood_block(website.domain, False, _website_http_flood_config(website))
                _sync_http_flood_zones(db)
        except (RuntimeError, ValueError, FileNotFoundError) as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(website)
    if accumulated_warnings:
        website.warnings = accumulated_warnings
        joined = " ".join(accumulated_warnings)
        website.transfer_warning = joined
        if response is not None:
            response.headers["X-SPanel-Warning"] = " ".join(joined.splitlines())
    log_action(db, current_user.id, "update_website", website.domain)
    return website


@router.get("/{website_id}/nginx-custom", response_model=WebsiteNginxCustom)
def get_website_nginx_custom(website_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    return WebsiteNginxCustom(nginx_custom=website.nginx_custom or "")


@router.get("/{website_id}/nginx-config", response_model=WebsiteNginxConfig)
def get_website_nginx_config(website_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.admin)
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    try:
        return WebsiteNginxConfig(nginx_config=nginx.read_vhost_config(website.domain))
    except (FileNotFoundError, ValueError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.put("/{website_id}/nginx-config", response_model=WebsiteOut)
def set_website_nginx_config(website_id: int, payload: WebsiteNginxConfig, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    raise HTTPException(
        status_code=405,
        detail="The main Nginx vhost is managed by spanel. Use Custom Nginx instead.",
    )


@router.post("/{website_id}/nginx-config/reset", response_model=WebsiteOut)
def reset_website_nginx_config(website_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.admin)
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    try:
        result = waf.sync_website_rules(website)
        if result.returncode != 0:
            raise RuntimeError(_command_error(result))
        if website.http_flood_enabled:
            _sync_http_flood_zones(db)
        _rewrite_website_vhost(
            website,
            custom_directives="",
        )
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    website.nginx_custom = ""
    website.nginx_config_mode = "managed"
    db.commit()
    db.refresh(website)
    log_action(db, current_user.id, "reset_nginx_config", website.domain, request=request)
    return website


@router.patch("/{website_id}/waf", response_model=WebsiteOut)
def set_website_waf(website_id: int, payload: WebsiteWafUpdate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    # A customer may turn the WAF on and off for a site they own, gated on the
    # same package flag as the rest of the WAF screens.
    from app.api.waf import may_manage_waf

    website = _get_authorized_website(db, website_id, current_user)
    if not may_manage_waf(current_user):
        raise HTTPException(status_code=403, detail="Your hosting package does not include WAF settings")
    # Before the render, for the reason given in update_website.
    previous = website.waf_enabled
    website.waf_enabled = bool(payload.waf_enabled)
    try:
        result = waf.sync_website_rules(website)
        if result.returncode != 0:
            raise RuntimeError(_command_error(result))
        nginx.update_waf_block(website.domain, payload.waf_enabled)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        website.waf_enabled = previous
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(website)
    log_action(db, current_user.id, "update_waf", website.domain, "enabled" if payload.waf_enabled else "disabled", request=request)
    return website


@router.patch("/{website_id}/http-flood", response_model=WebsiteOut)
def set_website_http_flood(website_id: int, payload: WebsiteHttpFloodUpdate, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_role(current_user.role, Role.admin)
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    config = _http_flood_payload_config(payload)
    next_enabled = bool(payload.http_flood_enabled)
    try:
        website.http_flood_enabled = next_enabled
        website.http_flood_config = json.dumps(config, ensure_ascii=True)
        if next_enabled:
            _sync_http_flood_zones(db)
            nginx.update_http_flood_block(website.domain, True, config)
        else:
            nginx.update_http_flood_block(website.domain, False, config)
            _sync_http_flood_zones(db)
    except (RuntimeError, ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(website)
    log_action(db, current_user.id, "update_http_flood", website.domain, "enabled" if next_enabled else "disabled", request=request)
    return website


@router.get("/{website_id}/logs", response_model=WebsiteLogOut)
def get_website_log(
    website_id: int,
    kind: str = Query(default="access", pattern="^(access|error)$"),
    lines: int = Query(default=200, ge=1, le=5000),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    try:
        return nginx.read_site_log(website.domain, kind, lines)
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/{website_id}/permissions-policy", response_model=WebsiteOut)
def set_website_permissions_policy(
    website_id: int,
    payload: WebsitePermissionsPolicyUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)
    try:
        next_policy = payload.normalized_policy()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    previous = getattr(website, "permissions_policy", None) or ""
    website.permissions_policy = next_policy
    try:
        _rewrite_website_vhost(website, permissions_policy=next_policy)
    except (RuntimeError, ValueError, OSError, FileNotFoundError) as exc:
        website.permissions_policy = previous
        raise HTTPException(status_code=400, detail=f"Cannot update Permissions-Policy: {exc}") from exc

    website.nginx_config_mode = "managed"
    db.commit()
    db.refresh(website)
    try:
        from app.api.nodejs_manager import invalidate_nodejs_inspect_cache
        invalidate_nodejs_inspect_cache(website.id)
    except Exception:
        pass
    log_action(
        db,
        current_user.id,
        "update_permissions_policy",
        website.domain,
        next_policy or "default",
        request=request,
    )
    return website


@router.put("/{website_id}/nginx-custom", response_model=WebsiteOut)
def set_website_nginx_custom(website_id: int, payload: WebsiteNginxCustom, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    try:
        nginx.update_custom_block(
            website.domain,
            payload.nginx_custom,
            permissions_policy=getattr(website, "permissions_policy", None) or "",
        )
    except (RuntimeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    website.nginx_custom = payload.nginx_custom
    website.nginx_config_mode = "managed"
    db.commit()
    db.refresh(website)
    try:
        from app.api.nodejs_manager import invalidate_nodejs_inspect_cache
        invalidate_nodejs_inspect_cache(website.id)
    except Exception:
        pass
    log_action(db, current_user.id, "update_nginx_custom", website.domain, request=request)
    return website


@router.delete("/{website_id}")
def delete_website(website_id: int, request: Request, delete_files: bool = True, delete_database: bool = True, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = _get_authorized_website(db, website_id, current_user)
    _block_if_source(db, website)
    from app.api.nodejs_manager import site_operation_lock

    with site_operation_lock(website.id, "website:delete"):
        return _delete_website_locked(website, request, delete_files, delete_database, db, current_user)


def _delete_website_locked(website: Website, request: Request, delete_files: bool, delete_database: bool, db: Session, current_user: User):
    domain = website.domain
    db_item = db.query(DatabaseAccount).filter(DatabaseAccount.website_id == website.id).first()
    if delete_database and db_item:
        db_backends.backend_for(db_item).drop_database(db_item.db_name, db_item.db_user)
    db.query(WebsiteAlias).filter(WebsiteAlias.website_id == website.id).delete(synchronize_session=False)
    had_nodejs_instance = (
        db.query(NodejsInstance)
        .filter(NodejsInstance.website_id == website.id)
        .delete(synchronize_session=False)
        > 0
    )
    if had_nodejs_instance and website.linux_user and website.root_path:
        shell.privileged(
            "nodejs-worker-delete",
            helper_args=[site_users.validate_linux_user(website.linux_user), str(website.root_path)],
            check=False,
            fallback=["true"],
        )
    nginx.delete_wordpress_vhost(website.domain)
    # The vhost is gone, so nothing reads the certificate or the rule file any
    # more: retire both before the row disappears and we no longer know which
    # names were ours.
    ssl_note = ssl.release_site_certificates(db, website.domain, exclude_website_id=website.id)
    waf.remove_site_rules(website.domain)
    if delete_files:
        if website.linux_user:
            site_users.delete_site_runtime(website.root_path, website.linux_user)
        else:
            wordpress.delete_wordpress(website.root_path)
    if db_item:
        db.delete(db_item)
    # Real Linux logins scoped to this site. Leaving one behind would leave a
    # working credential pointing at a chroot whose bind mount source is about
    # to be deleted or handed to another customer.
    teardown.purge_website_sftp_accounts(db, website.id)
    had_http_flood = bool(website.http_flood_enabled)
    owner_id = website.owner_id
    db.delete(website)
    if had_http_flood:
        try:
            _sync_http_flood_zones(db)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    storage_quota.forget_user_storage(owner_id)
    log_action(db, current_user.id, "delete_website", domain, ssl_note, request=request)
    # Say what happened to the certificate: "kept" is the surprising outcome and
    # the admin needs to know the lineage is still on the machine.
    message = f"Deleted {domain}."
    if ssl_note:
        message = f"{message} {ssl_note[0].upper()}{ssl_note[1:]}"
    return {"ok": True, "message": message}


@router.post("/{website_id}/fix-nginx-security")
def fix_nginx_security(website_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    result = waf.sync_website_rules(website)
    if result.returncode != 0:
        raise HTTPException(status_code=400, detail=_command_error(result))
    if website.http_flood_enabled:
        try:
            _sync_http_flood_zones(db)
        except RuntimeError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
    target = _rewrite_website_vhost(website)
    log_action(db, current_user.id, "fix_nginx_security", website.domain)
    return {"message": f"Rewrote Nginx security template for {website.domain}", "path": target}


@router.post("/{website_id}/ssl", response_model=WebsiteOut)
def enable_ssl(website_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    _block_if_source(db, website)
    previous_manual_paths = (website.ssl_cert_path, website.ssl_key_path, website.ssl_ca_path)
    previous_snapshot = ssl.snapshot_manual_ssl_domain(website.domain)
    from app.services import job_queue

    with job_queue.track_job(
        "ssl",
        f"Issue SSL {website.domain}",
        owner_id=current_user.id,
        owner_username=current_user.username,
        start_message=f"Requesting Let's Encrypt certificate for {website.domain}...",
        success_message=f"SSL issued for {website.domain}",
    ) as reporter:
        if getattr(website, "ssl_mode", "none") == "manual":
            try:
                _rewrite_website_vhost(
                    website,
                    preserve_existing_ssl=False,
                    include_ssl=False,
                )
            except (RuntimeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"Cannot prepare Nginx config for Let's Encrypt: {exc}") from exc
        reporter.update(45, "Running Certbot challenge...")
        result = ssl.issue_ssl(website.domain, _ssl_domains(website))
        if result.returncode != 0:
            if getattr(website, "ssl_mode", "none") == "manual":
                ssl.restore_manual_ssl(previous_snapshot)
                try:
                    _rewrite_website_vhost(website)
                except (RuntimeError, ValueError):
                    pass
            raise HTTPException(status_code=500, detail=_command_error(result))
        reporter.update(85, "Applying SSL certificate and reloading Nginx...")
        website.ssl_enabled = True
        website.ssl_mode = "letsencrypt"
        website.ssl_updated_at = datetime.utcnow()
        website.ssl_cert_path = None
        website.ssl_key_path = None
        website.ssl_ca_path = None
        website.ssl_source_domain = None
        ssl.remove_manual_ssl_files(*previous_manual_paths)
        if _redirect_domains(website):
            try:
                _rewrite_website_vhost(website)
            except (RuntimeError, ValueError):
                pass
        _sync_alias_ssl_flags(website)
        _resync_shared_dependents(db, website.domain)
        db.commit()
        db.refresh(website)
        log_action(db, current_user.id, "enable_ssl", website.domain)
        return website


@router.post("/{website_id}/ssl/manual", response_model=WebsiteOut)
async def install_manual_ssl(
    website_id: int,
    request: Request,
    certificate: UploadFile | None = File(default=None),
    private_key: UploadFile | None = File(default=None),
    ca_bundle: UploadFile | None = File(default=None),
    certificate_text: str | None = Form(default=None),
    private_key_text: str | None = Form(default=None),
    ca_bundle_text: str | None = Form(default=None),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    if not _is_authorized_for_website(db, website, current_user):
        ensure_role(current_user.role, Role.admin)
    _block_if_source(db, website)

    try:
        cert_raw = _read_ssl_input(certificate, certificate_text, "certificate")
        key_raw = _read_ssl_input(private_key, private_key_text, "private_key")
        ca_raw = _read_ssl_input(ca_bundle, ca_bundle_text, "ca_bundle", required=False)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    try:
        previous_snapshot = ssl.snapshot_manual_ssl_domain(website.domain)
        written = ssl.install_manual_ssl(website.domain, cert_raw, key_raw, ca_raw, aliases=_ssl_domains(website))
        website.ssl_enabled = True
        website.ssl_mode = "manual"
        website.ssl_cert_path = written["cert"]
        website.ssl_key_path = written["key"]
        website.ssl_ca_path = written["ca"]
        website.ssl_updated_at = datetime.utcnow()
        result = waf.sync_website_rules(website)
        if result.returncode != 0:
            raise RuntimeError(_command_error(result))
        if website.http_flood_enabled:
            _sync_http_flood_zones(db)
        _rewrite_website_vhost(website)
    except (RuntimeError, ValueError) as exc:
        ssl.restore_manual_ssl(previous_snapshot)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        ssl.restore_manual_ssl(previous_snapshot)
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _resync_shared_dependents(db, website.domain)
    db.commit()
    db.refresh(website)
    log_action(db, current_user.id, "install_manual_ssl", website.domain, request=request)
    return website


# --- shared / wildcard SSL ------------------------------------------------------


def _shared_dependents(db: Session, source_domain: str) -> list[Website]:
    return (
        db.query(Website)
        .filter(Website.ssl_mode == "shared", Website.ssl_source_domain == source_domain)
        .all()
    )


def _block_if_source(db: Session, website: Website) -> None:
    dependents = _shared_dependents(db, website.domain)
    if dependents:
        names = ", ".join(sorted(d.domain for d in dependents))
        raise HTTPException(
            status_code=409,
            detail=f"{len(dependents)} website(s) borrow this certificate ({names}). "
            "Change their SSL first.",
        )


def _resync_shared_dependents(db: Session, source_domain: str) -> None:
    """A source's cert just changed — repoint every borrower's vhost at it."""
    for dependent in _shared_dependents(db, source_domain):
        try:
            _rewrite_website_vhost(dependent)
        except (RuntimeError, ValueError):
            pass


def _cloudflare_zone_for(db: Session, domain: str) -> tuple[str | None, str | None]:
    """(zone, token) for ``domain``, resolved from a saved Cloudflare credential.
    Tries each saved zone that is a suffix of the domain, longest first."""
    domain = domain.strip().lower()
    rows = db.query(CloudflareCredential).all()
    matches = [
        r for r in rows
        if domain == r.zone or domain.endswith("." + r.zone)
    ]
    if not matches:
        return None, None
    best = max(matches, key=lambda r: len(r.zone))
    return best.zone, cloudflare.get_token(db, best.zone)


@router.get("/{website_id}/ssl/cloudflare-zone", response_model=CloudflareZoneOut)
def cloudflare_zone(website_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = _get_authorized_website(db, website_id, current_user)
    zone, _token = _cloudflare_zone_for(db, website.domain)
    return CloudflareZoneOut(zone=zone, has_token=zone is not None)


@router.post("/{website_id}/ssl/wildcard", response_model=WebsiteOut)
def install_wildcard_ssl(
    website_id: int,
    payload: WildcardSslRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)

    token = payload.cloudflare_api_token
    if token:
        try:
            cloudflare.verify_token(token)
            zone = cloudflare.zone_for_domain(token, website.domain)
        except cloudflare.CloudflareError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        cloudflare.save_credential(db, zone, token)
    else:
        zone, token = _cloudflare_zone_for(db, website.domain)
        if not token:
            raise HTTPException(
                status_code=409,
                detail="No Cloudflare API token saved for this domain's zone. Provide one.",
            )

    plugin = ssl.ensure_cloudflare_plugin()
    if plugin.returncode != 0:
        raise HTTPException(status_code=500, detail=_command_error(plugin))

    previous = (website.ssl_mode, website.ssl_source_domain, website.ssl_cert_path, website.ssl_key_path, website.ssl_ca_path)
    result = ssl.issue_wildcard_ssl(zone, token, settings.ssl_email or "")
    if result.returncode != 0:
        raise HTTPException(status_code=500, detail=_command_error(result))

    website.ssl_enabled = True
    website.ssl_mode = "cloudflare"
    website.ssl_source_domain = zone
    website.ssl_cert_path = None
    website.ssl_key_path = None
    website.ssl_ca_path = None
    website.ssl_updated_at = datetime.utcnow()
    try:
        waf_result = waf.sync_website_rules(website)
        if waf_result.returncode != 0:
            raise RuntimeError(_command_error(waf_result))
        if website.http_flood_enabled:
            _sync_http_flood_zones(db)
        _rewrite_website_vhost(website)
    except Exception as exc:  # noqa: BLE001 - roll the row back on any wiring failure
        (
            website.ssl_mode,
            website.ssl_source_domain,
            website.ssl_cert_path,
            website.ssl_key_path,
            website.ssl_ca_path,
        ) = previous
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    _resync_shared_dependents(db, website.domain)
    db.commit()
    db.refresh(website)
    log_action(db, current_user.id, "install_wildcard_ssl", website.domain, detail=zone, request=request)
    return website


@router.get("/{website_id}/ssl/sources", response_model=List[SslSourceOut])
def ssl_sources(website_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    website = _get_authorized_website(db, website_id, current_user)
    candidates = db.query(Website).filter(Website.id != website.id, Website.ssl_enabled.is_(True)).all()
    if not is_admin_role(current_user.role):
        candidates = [c for c in candidates if c.owner_id == current_user.id]
    out: list[SslSourceOut] = []
    for candidate in candidates:
        info = ssl.cert_info(candidate.ssl_source_domain or candidate.domain)
        sans = info.get("sans") or []
        if not sans or not ssl.cert_covers(sans, website.domain):
            continue
        out.append(
            SslSourceOut(
                domain=candidate.domain,
                ssl_mode=candidate.ssl_mode,
                wildcard=any(name.startswith("*.") for name in sans),
                not_after=info.get("not_after", ""),
            )
        )
    return out


@router.post("/{website_id}/ssl/shared", response_model=WebsiteOut)
def install_shared_ssl(
    website_id: int,
    payload: SharedSslRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)
    _block_if_source(db, website)
    if payload.source_domain == website.domain:
        raise HTTPException(status_code=400, detail="A website cannot borrow its own certificate")

    source = db.query(Website).filter(Website.domain == payload.source_domain).first()
    if not source:
        raise HTTPException(status_code=404, detail="Source website not found")
    if source.owner_id != current_user.id:
        ensure_role(current_user.role, Role.admin)

    cert_name = source.ssl_source_domain or source.domain
    info = ssl.cert_info(cert_name)
    if not info.get("sans"):
        raise HTTPException(status_code=400, detail=f"No usable certificate found for {source.domain}")
    if not ssl.cert_covers(info["sans"], website.domain):
        raise HTTPException(
            status_code=400,
            detail=f"{source.domain}'s certificate does not cover {website.domain}",
        )

    previous = (website.ssl_enabled, website.ssl_mode, website.ssl_source_domain)
    website.ssl_enabled = True
    website.ssl_mode = "shared"
    website.ssl_source_domain = cert_name
    website.ssl_cert_path = None
    website.ssl_key_path = None
    website.ssl_ca_path = None
    website.ssl_updated_at = datetime.utcnow()
    try:
        waf_result = waf.sync_website_rules(website)
        if waf_result.returncode != 0:
            raise RuntimeError(_command_error(waf_result))
        if website.http_flood_enabled:
            _sync_http_flood_zones(db)
        _rewrite_website_vhost(website)
    except Exception as exc:  # noqa: BLE001 - roll the row back on any wiring failure
        website.ssl_enabled, website.ssl_mode, website.ssl_source_domain = previous
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    db.refresh(website)
    log_action(db, current_user.id, "install_shared_ssl", website.domain, detail=cert_name, request=request)
    return website


from pydantic import BaseModel as _PydanticBaseModel


class WebsiteTransferOwnerPayload(_PydanticBaseModel):
    target_owner_id: int


def audit_privileged_role_owned_resources(db: Session) -> dict:
    """List existing Website and DatabaseAccount rows whose owner has role Admin or Reseller."""
    users_by_id = {u.id: u for u in db.query(User).all()}
    privileged_websites = []
    privileged_databases = []
    warnings: list[str] = []

    for site in db.query(Website).order_by(Website.id.asc()).all():
        owner = users_by_id.get(site.owner_id)
        if owner and (is_admin_role(owner.role) or normalize_role(owner.role) == Role.reseller):
            entry = {
                "id": site.id,
                "domain": site.domain,
                "owner_id": site.owner_id,
                "owner_username": owner.username,
                "owner_role": owner.role,
            }
            privileged_websites.append(entry)
            warnings.append(
                f"WARNING: Website '{site.domain}' (id={site.id}) is owned by {owner.role} account '{owner.username}'. "
                "Switch Access Role to 'User' or transfer ownership to an End User account via POST /api/websites/{id}/transfer-owner."
            )

    for acc in db.query(DatabaseAccount).order_by(DatabaseAccount.id.asc()).all():
        owner = users_by_id.get(acc.owner_id)
        if owner and (is_admin_role(owner.role) or normalize_role(owner.role) == Role.reseller):
            entry = {
                "id": acc.id,
                "db_name": acc.db_name,
                "website_id": acc.website_id,
                "owner_id": acc.owner_id,
                "owner_username": owner.username,
                "owner_role": owner.role,
            }
            privileged_databases.append(entry)
            warnings.append(
                f"WARNING: Database '{acc.db_name}' (id={acc.id}) is owned by {owner.role} account '{owner.username}'. "
                "Switch Access Role to 'User' or transfer ownership to an End User account."
            )

    return {
        "websites": privileged_websites,
        "databases": privileged_databases,
        "warnings": warnings,
    }


@router.get("/legacy-privileged-owned")
def list_legacy_privileged_owned_resources(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_role(current_user.role, Role.admin)
    return audit_privileged_role_owned_resources(db)


@router.post("/{website_id}/transfer-owner", response_model=WebsiteOut)
def transfer_website_owner(
    website_id: int,
    payload: WebsiteTransferOwnerPayload,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
    response: Response = None,
):
    ensure_role(current_user.role, Role.admin)
    website = db.query(Website).filter(Website.id == website_id).first()
    if not website:
        raise HTTPException(status_code=404, detail="Website not found")
    from app.api.nodejs_manager import site_operation_lock

    with site_operation_lock(website.id, "website:transfer"):
        return _transfer_website_owner_locked(website, payload, request, db, current_user, response)


def _transfer_website_owner_locked(
    website: Website,
    payload: WebsiteTransferOwnerPayload,
    request: Request | None,
    db: Session,
    current_user: User,
    response: Response = None,
    *,
    sync_waf_rules: bool = False,
    error_status: int = 500,
    error_prefix: str = "Failed to transfer website ownership: ",
    emit_audit: bool = True,
    warnings_out: list[str] | None = None,
):
    target_owner = db.query(User).filter(User.id == payload.target_owner_id).first()
    if not target_owner:
        raise HTTPException(status_code=404, detail="Target owner not found")
    if is_admin_role(target_owner.role) or normalize_role(target_owner.role) == Role.reseller:
        raise HTTPException(
            status_code=403,
            detail="Websites can only be assigned to End User accounts.",
        )

    from app.models.entities import DnsZone, MailAccount, MailDomain, SftpAccount
    from app.services import sftp_accounts

    old_owner_id = website.owner_id
    site_domains = {(website.domain or "").strip().lower()}
    for alias in getattr(website, "aliases", None) or []:
        if getattr(alias, "domain", None):
            site_domains.add(alias.domain.strip().lower())
    site_domains.discard("")

    if website.owner_id != target_owner.id:
        existing_sites = (
            db.query(Website)
            .filter(Website.owner_id == target_owner.id, Website.id != website.id)
            .all()
        )
        existing_domains = {(s.domain or "").strip().lower() for s in existing_sites if s.domain}
        domain_lower = (website.domain or "").strip().lower()
        is_subdomain = any(domain_lower != d and domain_lower.endswith("." + d) for d in existing_domains)
        existing_subdomains_count = sum(
            1 for d in existing_domains if any(d != parent and d.endswith("." + parent) for parent in existing_domains)
        )
        existing_root_domains_count = len(existing_domains) - existing_subdomains_count
        if is_subdomain:
            eff_subdomain_limit = effective_subdomain_limit(target_owner)
            if quota.is_quota_reached(existing_subdomains_count, eff_subdomain_limit):
                raise HTTPException(status_code=403, detail="Target owner has reached their subdomain limit")
        else:
            eff_site_limit = effective_website_limit(target_owner)
            if quota.is_quota_reached(existing_root_domains_count, eff_site_limit):
                raise HTTPException(status_code=403, detail="Target owner has reached their website limit")

        moving_dbs = (
            db.query(DatabaseAccount)
            .filter(DatabaseAccount.website_id == website.id, DatabaseAccount.owner_id != target_owner.id)
            .count()
        )
        if moving_dbs > 0:
            from app.api.databases import effective_database_limit

            eff_db_limit = effective_database_limit(target_owner)
            current_dbs = db.query(DatabaseAccount).filter(DatabaseAccount.owner_id == target_owner.id).count()
            if quota.is_quota_reached(current_dbs, eff_db_limit, adding=moving_dbs):
                raise HTTPException(status_code=403, detail="Target owner has reached their database limit")

        moving_sftps = (
            db.query(SftpAccount)
            .filter(SftpAccount.website_id == website.id, SftpAccount.owner_id != target_owner.id)
            .count()
        )
        if moving_sftps > 0:
            from app.api.sftp_accounts import effective_sftp_limit

            eff_sftp_limit = effective_sftp_limit(target_owner)
            current_sftps = db.query(SftpAccount).filter(SftpAccount.owner_id == target_owner.id).count()
            if quota.is_quota_reached(current_sftps, eff_sftp_limit, adding=moving_sftps):
                raise HTTPException(status_code=403, detail="Target owner has reached their SFTP account limit")

        moving_mailboxes = (
            db.query(MailAccount)
            .filter(MailAccount.domain.in_(list(site_domains)), MailAccount.owner_id != target_owner.id)
            .count()
        )
        if moving_mailboxes > 0:
            eff_mail_limit = quota.effective_limit(target_owner, "mail_accounts_limit")
            current_mailboxes = db.query(MailAccount).filter(MailAccount.owner_id == target_owner.id).count()
            if quota.is_quota_reached(current_mailboxes, eff_mail_limit, adding=moving_mailboxes):
                raise HTTPException(status_code=403, detail="Target owner has reached their mailbox limit")

        site_bytes = storage_quota.website_storage_used_bytes(website)
        try:
            storage_quota.enforce_user_storage_quota(db, target_owner, incoming_bytes=site_bytes)
        except storage_quota.StorageQuotaExceeded as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc

    old_root_path = website.root_path
    old_linux_user = website.linux_user
    new_linux_user = site_users.linux_user_for_panel_username(target_owner.username)
    new_root_path = site_users.site_root_for_panel_user(target_owner.username, website.domain)
    runtime_php = website.php_version if (website.app_type or "wordpress") in {"wordpress", "php"} else None
    moved_runtime = False
    new_vhost_written = False
    moved_mail_domains: list[str] = []
    mail_changed = False

    try:
        if website.root_path != new_root_path or website.linux_user != new_linux_user:
            site_users.move_site_runtime(website.root_path, new_root_path, new_linux_user, runtime_php)
            moved_runtime = True
            website.root_path = new_root_path
            website.linux_user = new_linux_user
            if sync_waf_rules:
                waf_res = waf.sync_website_rules(website)
                if waf_res.returncode != 0:
                    raise RuntimeError(_command_error(waf_res))
                if website.http_flood_enabled:
                    _sync_http_flood_zones(db)
            else:
                _ensure_default_waf_file(website.domain)
            _rewrite_website_vhost(
                website,
                root_path=new_root_path,
                linux_user=new_linux_user,
                app_type=website.app_type or "wordpress",
                php_version=website.php_version,
            )
            new_vhost_written = True

        website.owner_id = target_owner.id
        for node_row in db.query(NodejsInstance).filter(NodejsInstance.website_id == website.id).all():
            node_row.owner_id = target_owner.id
        for db_acc in db.query(DatabaseAccount).filter(DatabaseAccount.website_id == website.id).all():
            db_acc.owner_id = target_owner.id

        for sftp_acc in db.query(SftpAccount).filter(SftpAccount.website_id == website.id).all():
            sftp_acc.owner_id = target_owner.id
            sftp_acc.chroot_path = sftp_accounts.ensure_account(
                new_linux_user, sftp_acc.linux_user, new_root_path
            )

        if website.app_id:
            app_row = db.query(SiteApp).filter(SiteApp.id == website.app_id).first()
            if app_row and app_row.owner_id != target_owner.id:
                other_site = (
                    db.query(Website)
                    .filter(Website.app_id == app_row.id, Website.id != website.id)
                    .first()
                )
                if not other_site:
                    conflict = (
                        db.query(SiteApp)
                        .filter(SiteApp.owner_id == target_owner.id, SiteApp.name == app_row.name, SiteApp.id != app_row.id)
                        .first()
                    )
                    if conflict:
                        app_row.name = f"{app_row.name[:50]}-{app_row.id}"
                    app_row.owner_id = target_owner.id

        for z in db.query(DnsZone).filter(DnsZone.name.in_(list(site_domains))).all():
            z.owner_id = target_owner.id

        mail_domains_for_site: set[str] = set()
        for md in db.query(MailDomain).filter(MailDomain.domain.in_(list(site_domains))).all():
            if md.owner_id != target_owner.id:
                md.owner_id = target_owner.id
                mail_changed = True
                mail_domains_for_site.add(md.domain)

        for ma in db.query(MailAccount).filter(MailAccount.domain.in_(list(site_domains))).all():
            if ma.owner_id != target_owner.id:
                ma.owner_id = target_owner.id
                mail_changed = True
                mail_domains_for_site.add(ma.domain)

        if mail_domains_for_site and old_linux_user and new_linux_user and old_linux_user != new_linux_user:
            from app.services import mail as mail_service

            for dom in sorted(mail_domains_for_site):
                mail_service.move_domain_maildirs(old_linux_user, new_linux_user, dom)
                moved_mail_domains.append(dom)

        db.commit()
    except Exception as exc:
        db.rollback()
        if moved_mail_domains and old_linux_user and new_linux_user and old_linux_user != new_linux_user:
            try:
                from app.services import mail as mail_service

                for dom in reversed(moved_mail_domains):
                    mail_service.move_domain_maildirs(new_linux_user, old_linux_user, dom)
            except Exception:
                pass
        rollback_notes: list[str] = []
        if moved_runtime:
            restored_runtime = False
            if old_linux_user:
                try:
                    site_users.move_site_runtime(new_root_path, old_root_path, old_linux_user, runtime_php)
                    restored_runtime = True
                    website.root_path = old_root_path
                    website.linux_user = old_linux_user
                    try:
                        _ensure_default_waf_file(website.domain)
                        if sync_waf_rules:
                            waf.sync_website_rules(website)
                    except Exception:
                        logger.exception("transfer rollback of %s could not restore WAF rules", website.domain)
                    _rewrite_website_vhost(
                        website,
                        root_path=old_root_path,
                        linux_user=old_linux_user,
                        app_type=website.app_type or "wordpress",
                        php_version=website.php_version,
                    )
                except Exception as rb_exc:
                    logger.exception("transfer rollback of %s could not restore the site runtime", website.domain)
                    rollback_notes.append(f"rollback could not move runtime back: {rb_exc}")
            else:
                rollback_notes.append(
                    f"rollback skipped moving runtime from {new_root_path}: previous linux_user was empty"
                )
            if restored_runtime:
                rb_worker_msg = _format_worker_warning(website.domain, _resync_site_workers(db, website))
                if rb_worker_msg:
                    rollback_notes.append(rb_worker_msg)
                db.rollback()
            else:
                # Files remain at new_root_path under new_linux_user; align
                # Website + ALL related site records (DB, SFTP, SiteApp, DNS,
                # Mail, NodejsInstance), ensure vhost & workers point at
                # new_root_path, and commit so disk, Nginx, and DB never split
                # across tenants (Round 21 R1 / Round 22 T1 & T2).
                website.owner_id = target_owner.id
                website.root_path = new_root_path
                website.linux_user = new_linux_user
                reconciled = teardown.reconcile_site_owned_records(
                    db,
                    website_ids=[website.id],
                    move_maildirs=True,
                    sync_mail=False,
                    commit=False,
                    best_effort=True,
                )
                if not new_vhost_written:
                    try:
                        if sync_waf_rules:
                            waf.sync_website_rules(website)
                        else:
                            _ensure_default_waf_file(website.domain)
                    except Exception as waf_rb_exc:
                        logger.exception("transfer rollback of %s could not align WAF rules at new path", website.domain)
                        rollback_notes.append(f"could not align WAF rules at {new_root_path}: {waf_rb_exc}")
                    try:
                        _rewrite_website_vhost(
                            website,
                            root_path=new_root_path,
                            linux_user=new_linux_user,
                            app_type=website.app_type or "wordpress",
                            php_version=website.php_version,
                        )
                    except Exception as vhost_rb_exc:
                        logger.exception("transfer rollback of %s could not align vhost at new path", website.domain)
                        rollback_notes.append(f"could not align vhost at {new_root_path}: {vhost_rb_exc}")
                try:
                    new_worker_msg = _format_worker_warning(website.domain, _resync_site_workers(db, website))
                    if new_worker_msg:
                        rollback_notes.append(new_worker_msg)
                except Exception as wk_rb_exc:
                    logger.exception("transfer rollback of %s could not resync workers at new path", website.domain)
                    rollback_notes.append(f"could not resync workers at {new_root_path}: {wk_rb_exc}")
                try:
                    db.commit()
                    rollback_notes.append(
                        f"database updated to keep ownership/path aligned with moved files at {new_root_path}"
                    )
                    storage_quota.forget_user_storage(old_owner_id)
                    storage_quota.forget_user_storage(target_owner.id)
                    if reconciled.get("mail_domains") or reconciled.get("mail_accounts"):
                        from app.services import mail as mail_service

                        mail_service.sync_quietly(db)
                except Exception as commit_exc:
                    db.rollback()
                    logger.exception("transfer rollback of %s could not persist moved state", website.domain)
                    rollback_notes.append(f"could not persist moved runtime state: {commit_exc}")
        suffix = f" ({'; '.join(rollback_notes)})" if rollback_notes else ""
        if isinstance(exc, HTTPException):
            raise HTTPException(status_code=exc.status_code, detail=f"{exc.detail}{suffix}") from exc
        raise HTTPException(status_code=error_status, detail=f"{error_prefix}{exc}{suffix}") from exc

    transfer_warnings: list[str] = []
    if moved_runtime:
        worker_msg = _format_worker_warning(website.domain, _resync_site_workers(db, website))
        if worker_msg:
            transfer_warnings.append(worker_msg)

    storage_quota.forget_user_storage(old_owner_id)
    storage_quota.forget_user_storage(target_owner.id)
    if mail_changed:
        try:
            from app.services import mail

            mail.sync(db)
        except Exception as exc:
            transfer_warnings.append(f"Website ownership transferred, but mail server sync failed: {exc}")
            logger.warning(
                "Mail sync failed after transferring website %s (id=%s) to %s: %s",
                website.domain,
                website.id,
                target_owner.username,
                exc,
            )

    db.refresh(website)
    transfer_warning: Optional[str] = " ".join(transfer_warnings) if transfer_warnings else None
    if warnings_out is not None:
        warnings_out.extend(transfer_warnings)
    elif transfer_warnings:
        website.warnings = transfer_warnings
        website.transfer_warning = transfer_warning
        if response is not None and transfer_warning:
            response.headers["X-SPanel-Warning"] = " ".join(transfer_warning.splitlines())

    if not emit_audit:
        return website
    audit_detail = f"new_owner={target_owner.username}"
    if transfer_warning:
        audit_detail = f"{audit_detail}; warning={transfer_warning}"
    log_action(
        db,
        current_user.id,
        "transfer_website_owner",
        website.domain,
        detail=audit_detail,
        request=request,
    )
    return website


class SitePerformanceUpdate(BaseModel):
    brotli_enabled: Optional[bool] = None
    fastcgi_cache_enabled: Optional[bool] = None
    cache_preset: str = Field(default="wordpress", pattern="^(wordpress|laravel)$")


@router.get("/{website_id}/performance")
def get_website_performance_stack(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)
    return nginx.get_site_performance_stack(
        website.domain,
        ssl_enabled=bool(website.ssl_enabled),
        db_brotli_enabled=getattr(website, "brotli_enabled", False),
        db_fastcgi_cache_enabled=getattr(website, "fastcgi_cache_enabled", None),
        db_cache_preset=getattr(website, "fastcgi_cache_preset", "wordpress"),
    )


@router.put("/{website_id}/performance")
def update_website_performance_stack(
    website_id: int,
    payload: SitePerformanceUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)
    try:
        res = nginx.update_site_performance_stack(
            website.domain,
            brotli_enabled=payload.brotli_enabled,
            fastcgi_cache_enabled=payload.fastcgi_cache_enabled,
            cache_preset=payload.cache_preset,
            ssl_enabled=bool(website.ssl_enabled),
        )
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    website.brotli_enabled = bool(res["brotli_enabled"])
    website.fastcgi_cache_enabled = bool(res["fastcgi_cache_enabled"])
    website.fastcgi_cache_preset = str(res["cache_preset"] or "wordpress")
    db.commit()
    log_action(
        db,
        current_user.id,
        "update_site_performance",
        website.domain,
        detail=f"brotli={res['brotli_enabled']} fastcgi_cache={res['fastcgi_cache_enabled']} preset={res['cache_preset']}",
        request=request,
    )
    return res


@router.post("/{website_id}/performance/purge-cache")
def purge_website_fastcgi_cache(
    website_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    website = _get_authorized_website(db, website_id, current_user)
    res = nginx.purge_site_fastcgi_cache(website.domain, aliases=_alias_domains(website))
    log_action(
        db,
        current_user.id,
        "purge_site_fastcgi_cache",
        website.domain,
        detail=f"files_removed={res['files_removed']}",
        request=request,
    )
    return res


class SitePhpSecurityUpdate(BaseModel):
    open_basedir_enabled: bool = True
    disabled_functions: Optional[list[str]] = None
    use_server_default_disabled_functions: bool = False


@router.get("/{website_id}/php-security")
def get_website_php_security(
    website_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PR-20 / R26: Return per-site PHP-FPM open_basedir and disable_functions policy with global hardening awareness (X8)."""
    from app.services import php

    website = _get_authorized_website(db, website_id, current_user)
    default_list = [f for f in php.PHP2SHELL_STRICT_DISABLED_FUNCTIONS.split(",") if f]
    stored = getattr(website, "php_disabled_functions", None)
    site_list = default_list if stored is None else [f for f in stored.split(",") if f]
    hardening = php._inspect_php_hardening(website.php_version) if website.php_version and website.php_version != "none" else {}
    global_disabled = [f for f in (hardening.get("disabled_functions") or []) if f]
    effective_disabled = sorted(set(site_list) | set(global_disabled))
    return {
        "domain": website.domain,
        "php_version": website.php_version,
        "open_basedir_enabled": bool(getattr(website, "php_open_basedir_enabled", True)),
        "disabled_functions": site_list,
        "global_disabled_functions": global_disabled,
        "global_hardening_mode": hardening.get("mode", "off"),
        "effective_disabled_functions": effective_disabled,
        "using_default_disabled_functions": stored is None,
        "default_disabled_functions": default_list,
        "controllable_functions": list(php.PHP_CONTROLLABLE_DANGEROUS_FUNCTIONS),
        "can_edit": is_admin_role(current_user.role),
    }


@router.put("/{website_id}/php-security")
def update_website_php_security(
    website_id: int,
    payload: SitePhpSecurityUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """PR-20 / R26: Update per-site PHP-FPM open_basedir and granular disable_functions (Admin only)."""
    from app.services import php

    ensure_role(current_user.role, Role.admin)
    website = _get_authorized_website(db, website_id, current_user)
    if website.app_type not in ("wordpress", "php", "laravel") or not website.php_version or website.php_version == "none":
        raise HTTPException(status_code=400, detail="PHP-FPM security controls apply only to PHP, WordPress, or Laravel websites.")
    if not website.root_path or not str(website.root_path).strip():
        raise HTTPException(status_code=400, detail="Website root_path is not configured.")
    owner = db.query(User).filter(User.id == website.owner_id).first()
    linux_user = website.linux_user or (
        site_users.linux_user_for_panel_username(owner.username)
        if owner
        else site_users.linux_user_for_domain(website.domain)
    )
    df_arg = None if payload.use_server_default_disabled_functions else (payload.disabled_functions or [])
    try:
        res = php.apply_site_php_security(
            website.php_version,
            linux_user,
            website.root_path,
            open_basedir_enabled=payload.open_basedir_enabled,
            disabled_functions=df_arg,
        )
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    website.php_open_basedir_enabled = bool(res["open_basedir_enabled"])
    website.php_disabled_functions = res["stored_disabled_functions"]
    db.commit()
    hardening = php._inspect_php_hardening(website.php_version)
    global_disabled = [f for f in (hardening.get("disabled_functions") or []) if f]
    effective_disabled = sorted(set(res["disabled_functions"]) | set(global_disabled))
    log_action(
        db,
        current_user.id,
        "update_site_php_security",
        website.domain,
        detail=f"open_basedir={website.php_open_basedir_enabled} disabled_count={len(effective_disabled)}",
        request=request,
    )
    return {
        "domain": website.domain,
        "php_version": website.php_version,
        "open_basedir_enabled": res["open_basedir_enabled"],
        "disabled_functions": res["disabled_functions"],
        "global_disabled_functions": global_disabled,
        "global_hardening_mode": hardening.get("mode", "off"),
        "effective_disabled_functions": effective_disabled,
        "using_default_disabled_functions": res["using_default_disabled_functions"],
        "default_disabled_functions": res["default_disabled_functions"],
        "controllable_functions": res["controllable_functions"],
        "can_edit": True,
    }
