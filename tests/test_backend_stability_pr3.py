"""Backend stability, event-loop, quota, Nginx & backup regression tests for PR-3 (v1.6.2)."""
from __future__ import annotations

import asyncio
import sys
import tarfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))


def _make_db():
    from app.core.database import Base

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)()


def test_tech_p0_01_mcp_batch_size_cap():
    """MCP handle_payload must reject batches larger than MAX_BATCH_SIZE."""
    from app.services import mcp

    oversized = [{"jsonrpc": "2.0", "id": i, "method": "ping"} for i in range(mcp.MAX_BATCH_SIZE + 1)]
    res = mcp.handle_payload(SimpleNamespace(), oversized)
    assert isinstance(res, dict)
    assert res["error"]["code"] == mcp.INVALID_REQUEST
    assert "maximum size" in res["error"]["message"]


def test_tech_p1_01_cached_storage_uses_monotonic_clock(monkeypatch):
    """cached_storage_used_bytes must compare against time.monotonic(), never time.time()."""
    from app.services import storage_quota

    now = storage_quota.time.monotonic()
    with storage_quota._user_usage_lock:
        storage_quota._user_usage_cache[9991] = (now, 123456)
    try:
        assert storage_quota.cached_storage_used_bytes(9991) == 123456
        with storage_quota._user_usage_lock:
            storage_quota._user_usage_cache[9991] = (now - storage_quota.USER_USAGE_TTL_SECONDS - 5, 123456)
        assert storage_quota.cached_storage_used_bytes(9991) is None
    finally:
        with storage_quota._user_usage_lock:
            storage_quota._user_usage_cache.pop(9991, None)


def test_tech_p1_02_nodejs_webhook_uses_application_slug_and_blocks_suspended_owner(monkeypatch):
    """Node.js Git webhook must check addons.APPLICATION (not 'applications') and reject suspended owners."""
    from app.api import nodejs_manager as nm_api
    from app.models.entities import User, Website
    from app.services import addons

    db = _make_db()
    suspended = User(username="susp", email="susp@example.com", hashed_password="x", role="end_user", is_active=False)
    db.add(suspended)
    db.commit()
    db.refresh(suspended)
    site = Website(
        domain="node.susp.test",
        owner_id=suspended.id,
        root_path="/home/susp/node.susp.test",
        document_root="public_html",
        linux_user="susp",
        php_version="8.3",
        app_type="application",
    )
    db.add(site)
    db.commit()
    db.refresh(site)

    seen_slugs = []
    monkeypatch.setattr(addons, "is_installed", lambda slug: (seen_slugs.append(slug), slug == addons.APPLICATION)[1])

    class _Req:
        headers = {"X-Gitlab-Token": "tok"}
        client = SimpleNamespace(host="127.0.0.1")

        async def body(self):
            return b"{}"

    from fastapi import BackgroundTasks

    with pytest.raises(HTTPException) as exc:
        asyncio.run(nm_api.public_nodejs_webhook_deploy(site.id, "tok", _Req(), BackgroundTasks(), db=db))
    assert seen_slugs == [addons.APPLICATION]
    assert exc.value.status_code == 403
    assert "suspended" in exc.value.detail.lower()


def test_tech_p1_03_custombuild_install_handles_str_return(monkeypatch):
    """CustomBuild install_docker / install_node must handle string returns from site_apps without 500."""
    from app.api import custombuild as cb_api
    from app.models.entities import User

    admin = User(username="adm", email="adm@example.com", hashed_password="x", role="admin")
    monkeypatch.setattr(cb_api.site_apps_service, "install_docker", lambda: "Docker 27 installed")
    monkeypatch.setattr(cb_api.site_apps_service, "install_node", lambda major: f"Node {major} installed")
    monkeypatch.setattr(cb_api, "_append_log", lambda title, out, st: {"title": title, "output": out, "status": st})

    r1 = cb_api.run_custombuild_action(cb_api.CustomBuildActionPayload(action="install_docker", target="docker"), db=None, current_user=admin)
    assert r1["log"]["output"] == "Docker 27 installed"

    r2 = cb_api.run_custombuild_action(cb_api.CustomBuildActionPayload(action="install_node", target="22"), db=None, current_user=admin)
    assert r2["log"]["output"] == "Node 22 installed"


def test_tech_p1_04_nginx_deferred_reload_uses_contextvar_and_atomic_write(tmp_path, monkeypatch):
    """Nginx deferred_reload must isolate state via ContextVar and write files atomically."""
    from app.services import nginx

    target = tmp_path / "example.com.conf"
    nginx._atomic_write_text(target, "server { server_name example.com; }\n")
    assert target.read_text(encoding="utf-8") == "server { server_name example.com; }\n"
    assert nginx._DEFERRED_WRITES_VAR.get() is None

    reloads = []
    monkeypatch.setattr(nginx.shell, "privileged", lambda cmd, **kw: (reloads.append(cmd), SimpleNamespace(returncode=0, stdout="", stderr=""))[1])
    with nginx.deferred_reload():
        nginx._test_and_reload(target, None)
        assert len(reloads) == 0
    assert reloads == ["nginx-test", "nginx-reload"]
    assert nginx._DEFERRED_WRITES_VAR.get() is None


def test_tech_p1_05_restore_website_backup_preserves_encrypted_archive(tmp_path, monkeypatch):
    """Restoring an encrypted website backup must decrypt into a temp dir and NEVER overwrite the archive."""
    from app.services import backup

    monkeypatch.setattr(backup.settings, "backup_root", str(tmp_path))
    site_dir = tmp_path / "enc.test"
    site_dir.mkdir()
    plain_tar = site_dir / "site-enc.test-20270101.tar.gz"
    with tarfile.open(plain_tar, "w:gz") as tf:
        sample = tmp_path / "index.html"
        sample.write_text("<h1>hello</h1>", encoding="utf-8")
        tf.add(sample, arcname="public_html/index.html")
    backup.encrypt_backup_archive(plain_tar, "StrongBackupPass!123")
    original_bytes = plain_tar.read_bytes()
    assert backup.is_encrypted_backup(plain_tar)

    dest_root = tmp_path / "dest_site"
    (dest_root / "public_html").mkdir(parents=True)
    fake_site = SimpleNamespace(domain="enc.test", root_path=str(dest_root), linux_user="alice")
    monkeypatch.setattr(backup, "_restore_website_backup_inner", lambda w, arc, db, mode, **kw: str(arc))

    used_arc_path = backup.restore_backup(fake_site, str(plain_tar), passphrase="StrongBackupPass!123")
    # Original archive MUST remain encrypted and byte-identical on disk
    assert plain_tar.read_bytes() == original_bytes
    assert backup.is_encrypted_backup(plain_tar)
    # Decrypted temp file must already be cleaned up after restore returns
    assert not Path(used_arc_path).exists()


def test_tech_p1_06_combined_mysql_and_postgres_database_limit(tmp_path, monkeypatch):
    """enforce_user_database_limit must count both MySQL and PostgreSQL databases against database_limit."""
    from app.api import databases as db_api
    from app.models.entities import DatabaseAccount, User, UserPackage
    from app.services import pg_redis

    pg_redis.set_state_path_for_tests(tmp_path / "pg_combined.json")
    monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
    try:
        db = _make_db()
        pkg = UserPackage(name="Db2", database_limit=2)
        db.add(pkg)
        db.commit()
        db.refresh(pkg)
        owner = User(username="dbuser", email="db@example.com", hashed_password="x", role="end_user", package_id=pkg.id, database_limit=2)
        db.add(owner)
        db.commit()
        db.refresh(owner)

        # 1 MySQL DB + 1 PG DB = 2 total -> creating a 3rd must raise 403
        db.add(DatabaseAccount(owner_id=owner.id, db_name="dbuser_m1", db_user="dbuser_m1", db_password="enc"))
        db.commit()
        pg_redis.create_postgres_database(
            owner_id=owner.id,
            owner_username=owner.username,
            raw_name="p1",
            database_limit=5,
        )
        with pytest.raises(HTTPException) as exc:
            db_api.enforce_user_database_limit(db, owner)
        assert exc.value.status_code == 403
    finally:
        pg_redis.set_state_path_for_tests(None)


def test_tech_p1_07_admin_private_registry_allowed_in_site_apps():
    """Admin-owned container/compose apps must bypass public registry restriction in compose_plan & pull."""
    from app.services import site_apps

    admin = SimpleNamespace(role="admin", username="admin")
    end_user = SimpleNamespace(role="end_user", username="alice")
    admin_app = SimpleNamespace(owner=admin, compose_source="services:\n  web:\n    image: registry.corp.internal/app:1\n    ports:\n      - '8080:8080'\n", web_service="web", container_port=8080, env="", websites=[])
    user_app = SimpleNamespace(owner=end_user, compose_source=admin_app.compose_source, web_service="web", container_port=8080, env="", websites=[])

    assert site_apps._should_enforce_registry(admin_app) is False
    assert site_apps._should_enforce_registry(user_app) is True
    plan_admin = site_apps.compose_plan(admin_app)
    assert plan_admin.ok, [i.as_dict() for i in plan_admin.issues]
    plan_user = site_apps.compose_plan(user_app)
    assert not plan_user.ok
