"""Security & 3-tier RBAC regression tests for PR-2 (v1.6.2 audit remediation).

Covers:
- SEC-P0-03 & SEC-P2-06: Migration admin-only gate, privileged user deletion block, no plaintext creds persisted
- SEC-P1-02 & SEC-P2-02: /users/{id}/impersonate TOTP step-up, SSO imp_by claim enforcement, passkey delete step-up
- SEC-P1-03: Reseller package import quota/cgroup ceiling enforcement
- SEC-P1-04: Shared net_safety SSRF blocking (loopback, RFC1918, metadata, IPv4-mapped IPv6, redirect)
- SEC-P2-01: Terminal WebSocket _origin_allowed fail-closed check
- SEC-P2-04: Redis entitlement & memory cap enforcement
- SEC-P2-05: Reseller white-label primary panel domain hijack block
"""
from __future__ import annotations

import json
import sys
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


def test_sec_p0_03_migration_locked_to_admin_and_refuses_privileged_delete():
    """Resellers must be denied access to /api/migration/* and _delete_existing_user must refuse admin/reseller."""
    from app.api import migration as migration_api
    from app.models.entities import User
    from app.services import da_import

    db = _make_db()
    admin = User(username="admin", email="admin@example.com", hashed_password="x", role="admin")
    reseller = User(username="res1", email="res1@example.com", hashed_password="x", role="reseller")
    db.add_all([admin, reseller])
    db.commit()

    with pytest.raises(HTTPException) as exc_list:
        migration_api.list_migration_backups(current_user=reseller)
    assert exc_list.value.status_code == 403

    with pytest.raises(HTTPException) as exc_start:
        migration_api.start_migration(
            migration_api.MigrationRequest(panel_type="cpanel", method="local", archive_path="x.tar.gz", force=True),
            db=db,
            current_user=reseller,
        )
    assert exc_start.value.status_code == 403

    with pytest.raises(HTTPException) as exc_jobs:
        migration_api.list_migration_jobs(current_user=reseller)
    assert exc_jobs.value.status_code == 403

    # Even if invoked directly, _delete_existing_user must refuse admin and reseller rows
    with pytest.raises(ValueError, match="privileged account"):
        da_import._delete_existing_user(db, "admin")
    with pytest.raises(ValueError, match="privileged account"):
        da_import._delete_existing_user(db, "res1")


def test_sec_p2_06_migration_jobs_state_strips_credentials_and_drops_tmp_fallback(tmp_path, monkeypatch):
    """Persisted migration-jobs.json must never store plaintext credentials and has no /tmp fallback."""
    from app.api import migration as migration_api

    assert not hasattr(migration_api, "FALLBACK_JOBS_STATE_FILE")
    state_file = tmp_path / "migration-jobs.json"
    monkeypatch.setattr(migration_api, "JOBS_STATE_FILE", state_file)
    with migration_api._jobs_lock:
        migration_api._jobs.clear()
        migration_api._jobs["job-1"] = {
            "id": "job-1",
            "status": "completed",
            "created_at": "2027-01-01T00:00:00+00:00",
            "credentials": ["alice:SuperSecretPanelPass!"],
            "logs": ["ok"],
        }
    migration_api._save_persisted_jobs()
    persisted = json.loads(state_file.read_text(encoding="utf-8"))
    assert persisted["job-1"]["credentials"] == []


def test_sec_p1_02_users_impersonate_requires_totp_and_deps_requires_imp_by(monkeypatch):
    """Legacy /users/{id}/impersonate must enforce TOTP step-up and deps.py must require imp_by for suspended users."""
    from app.api import deps, users as users_api
    from app.core.security import create_access_token
    from app.models.entities import User

    db = _make_db()
    admin = User(
        username="admin2fa",
        email="admin2fa@example.com",
        hashed_password="x",
        role="admin",
        totp_enabled=True,
        totp_secret="encrypted",
    )
    victim = User(
        username="victim",
        email="victim@example.com",
        hashed_password="x",
        role="end_user",
        is_active=False,
    )
    db.add_all([admin, victim])
    db.commit()
    db.refresh(admin)
    db.refresh(victim)

    fake_req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
    monkeypatch.setattr(users_api, "enforce_rate_limit", lambda *a, **kw: None)

    # Missing OTP must fail 401
    with pytest.raises(HTTPException) as exc_401:
        users_api.impersonate_user(victim.id, fake_req, otp="", db=db, current_user=admin)
    assert exc_401.value.status_code == 401

    # Token with imp=True but WITHOUT imp_by must NOT bypass is_active=False in deps._user_from_token
    tok_no_actor = create_access_token(victim.username, extra={"tv": 0, "imp": True})
    with pytest.raises(HTTPException) as exc_susp:
        deps._user_from_token(tok_no_actor, db)
    assert exc_susp.value.status_code == 401

    # Token with imp=True AND imp_by succeeds
    tok_with_actor = create_access_token(victim.username, extra={"tv": 0, "imp": True, "imp_by": admin.id})
    resolved_user, _ = deps._user_from_token(tok_with_actor, db)
    assert resolved_user.username == "victim"


def test_sec_p2_02_passkey_delete_requires_step_up_and_bumps_token_version(monkeypatch):
    """DELETE /auth/passkey/credentials/{id} must enforce step-up auth and increment token_version."""
    from fastapi import Response
    from app.api import auth as auth_api
    from app.core.security import hash_password
    from app.models.entities import User, WebauthnCredential
    from app.schemas.schemas import TwoFactorDisableRequest

    db = _make_db()
    user = User(
        username="pkuser",
        email="pk@example.com",
        hashed_password=hash_password("CorrectPass123!"),
        role="end_user",
        token_version=1,
    )
    db.add(user)
    db.commit()
    db.refresh(user)

    cred = WebauthnCredential(
        user_id=user.id,
        name="YubiKey",
        rp_id="panel.example.com",
        credential_id="cred-1",
        public_key="pk-1",
        sign_count=0,
    )
    db.add(cred)
    db.commit()
    db.refresh(cred)

    fake_req = SimpleNamespace(
        client=SimpleNamespace(host="127.0.0.1"),
        headers={},
        url=SimpleNamespace(scheme="https"),
    )
    # No password -> must reject
    with pytest.raises(HTTPException) as exc_no_pw:
        auth_api.passkey_delete(cred.id, fake_req, Response(), payload=None, db=db, current_user=user)
    assert exc_no_pw.value.status_code in (400, 401)

    # Valid password -> deletes passkey and bumps token_version
    monkeypatch.setattr(auth_api, "_issue_login_session", lambda *a, **kw: "new-tok")
    res = auth_api.passkey_delete(
        cred.id,
        fake_req,
        Response(),
        payload=TwoFactorDisableRequest(current_password="CorrectPass123!"),
        db=db,
        current_user=user,
    )
    assert res["message"] == "Passkey removed"
    db.refresh(user)
    assert user.token_version == 2


def test_sec_p1_03_reseller_package_import_enforces_pool_and_cgroup_ceilings():
    """Reseller calling POST /packages/import cannot exceed their own package ceilings."""
    from app.api import packages as packages_api
    from app.models.entities import User, UserPackage

    db = _make_db()
    rpkg = UserPackage(
        name="ResellerSmall",
        website_limit=5,
        storage_limit_mb=5000,
        database_limit=5,
        memory_max_mb=1024,
        cpu_quota_percent=100,
        tasks_max=100,
        is_reseller_package=True,
        reseller_user_limit=5,
    )
    db.add(rpkg)
    db.commit()
    db.refresh(rpkg)

    reseller = User(
        username="res_import",
        email="res_import@example.com",
        hashed_password="x",
        role="reseller",
        reseller_package_id=rpkg.id,
        website_limit=5,
        storage_limit_mb=5000,
        database_limit=5,
        memory_max_mb=1024,
        cpu_quota_percent=100,
        tasks_max=100,
    )
    db.add(reseller)
    db.commit()
    db.refresh(reseller)

    from app.schemas.schemas import UserPackageCreate

    req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
    payload = packages_api.PackageBatchImportIn(
        source_panel="directadmin",
        conflict_mode="overwrite",
        packages=[
            UserPackageCreate(
                name="ResellerUnlimitedHack",
                website_limit=500,
                storage_limit_mb=50000,
                database_limit=100,
                memory_max_mb=4096,
                cpu_quota_percent=400,
            )
        ],
    )
    with pytest.raises(HTTPException) as exc:
        packages_api.batch_import_packages(payload, req, db=db, current_user=reseller)
    assert exc.value.status_code in (400, 403)


def test_sec_p1_04_net_safety_blocks_loopback_private_metadata_and_v4_mapped():
    """Shared SSRF validator must reject loopback, RFC1918 private, metadata, and IPv4-mapped IPv6."""
    from app.services import net_safety

    for bad in (
        "127.0.0.1",
        "localhost",
        "169.254.169.254",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.10",
        "::1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "metadata.google.internal",
        "0.0.0.0",
    ):
        with pytest.raises(ValueError):
            net_safety.validate_public_host(bad)

    assert net_safety.validate_public_host("93.184.216.34") == "93.184.216.34"


def test_sec_p2_01_terminal_origin_allowed_fails_closed(monkeypatch):
    """Terminal WebSocket _origin_allowed must fail closed when ALLOWED_ORIGINS / PANEL_URL are empty."""
    from app.api import terminal as terminal_api

    monkeypatch.setattr(terminal_api.settings, "allowed_origins", "")
    monkeypatch.setattr(terminal_api.settings, "panel_url", "")

    ws_evil = SimpleNamespace(
        headers={"origin": "https://evil.example.com", "host": "panel.example.com:8443"},
        url=SimpleNamespace(scheme="wss"),
    )
    assert terminal_api._origin_allowed(ws_evil) is False

    ws_downgrade = SimpleNamespace(
        headers={"origin": "http://panel.example.com:8443", "host": "panel.example.com:8443"},
        url=SimpleNamespace(scheme="wss"),
    )
    assert terminal_api._origin_allowed(ws_downgrade) is False

    ws_missing = SimpleNamespace(
        headers={"host": "panel.example.com:8443"},
        url=SimpleNamespace(scheme="wss"),
    )
    assert terminal_api._origin_allowed(ws_missing) is False

    ws_ok = SimpleNamespace(
        headers={"origin": "https://panel.example.com:8443", "host": "panel.example.com:8443"},
        url=SimpleNamespace(scheme="wss"),
    )
    assert terminal_api._origin_allowed(ws_ok) is True


def test_sec_p2_04_redis_entitlement_and_memory_cap(tmp_path, monkeypatch):
    """End users on packages with redis_access=False are blocked; Redis socket memory_mb is capped."""
    from app.api import pg_redis as pg_redis_api
    from app.models.entities import User, UserPackage
    from app.services import pg_redis

    pg_redis.set_state_path_for_tests(tmp_path / "pg_redis_ent.json")
    monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
    try:
        db = _make_db()
        pkg_no_redis = UserPackage(name="NoRedis", redis_access=False, memory_max_mb=512)
        pkg_with_redis = UserPackage(name="WithRedis", redis_access=True, memory_max_mb=512)
        db.add_all([pkg_no_redis, pkg_with_redis])
        db.commit()
        db.refresh(pkg_no_redis)
        db.refresh(pkg_with_redis)

        u_no = User(username="u_no", email="uno@example.com", hashed_password="x", role="end_user", package_id=pkg_no_redis.id)
        u_yes = User(username="u_yes", email="uyes@example.com", hashed_password="x", role="end_user", package_id=pkg_with_redis.id)
        db.add_all([u_no, u_yes])
        db.commit()
        db.refresh(u_no)
        db.refresh(u_yes)

        req = SimpleNamespace(client=SimpleNamespace(host="127.0.0.1"), headers={})
        with pytest.raises(HTTPException) as exc_acl:
            pg_redis_api.provision_redis_acl(pg_redis_api.PasswordRotatePayload(), req, db=db, current_user=u_no)
        assert exc_acl.value.status_code == 403

        with pytest.raises(HTTPException) as exc_sock:
            pg_redis_api.enable_redis_socket(pg_redis_api.RedisSocketPayload(memory_mb=128), req, db=db, current_user=u_no)
        assert exc_sock.value.status_code == 403

        # User WITH redis_access cannot request 4096 MB when package memory_max_mb=512 (cap 256 MB)
        with pytest.raises(HTTPException) as exc_cap:
            pg_redis_api.enable_redis_socket(pg_redis_api.RedisSocketPayload(memory_mb=4096), req, db=db, current_user=u_yes)
        assert exc_cap.value.status_code == 400
    finally:
        pg_redis.set_state_path_for_tests(None)


def test_sec_p2_05_reseller_cannot_hijack_primary_panel_domain_whitelabel(monkeypatch):
    """PUT /resellers/whitelabel must reject non-admin attempts to claim the primary panel hostname."""
    from app.api import resellers as resellers_api
    from app.core import config
    from app.models.entities import User

    db = _make_db()
    reseller = User(username="res_wl", email="res_wl@example.com", hashed_password="x", role="reseller")
    db.add(reseller)
    db.commit()
    db.refresh(reseller)

    monkeypatch.setattr(config.settings, "panel_domain", "panel.shost.vn")
    monkeypatch.setattr(config.settings, "panel_url", "https://panel.shost.vn:8443")

    payload = resellers_api.WhiteLabelConfigSchema(
        company_name="PhishHost",
        panel_domain="panel.shost.vn",
        primary_color="#4f46e5",
    )
    with pytest.raises(HTTPException) as exc:
        resellers_api.update_whitelabel(payload, db=db, current_user=reseller)
    assert exc.value.status_code == 403
