"""Regression tests for Round 23 independent audit findings (F1, F2, U1, U2, F3-F9)."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "frontend" / "src"
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))


# --------------------------------------------------------------------------- F1


def test_f1_users_status_filter_uses_is_active_boolean():
    """Round 23 F1 (P2):
    UserOut exposes `is_active` (not `is_suspended`/`status`).
    Filtering for Suspended Only or `/suspend` MUST match `u.is_active === false`,
    and Active Only MUST exclude `u.is_active === false`.
    """
    users_src = (SRC / "pages" / "Users.jsx").read_text(encoding="utf-8")
    assert "u.is_suspended" not in users_src
    assert "u.status === 'suspended'" not in users_src
    assert "if (statusFilter === 'suspended' && u.is_active !== false) return false;" in users_src
    assert "if (statusFilter === 'active' && u.is_active === false) return false;" in users_src

    node_bin = shutil.which("node")
    if node_bin:
        script = r"""
const users = [
  { id: 1, username: 'active_u', role: 'end_user', is_active: true },
  { id: 2, username: 'susp_u', role: 'end_user', is_active: false },
];
function filterByStatus(list, statusFilter) {
  return list.filter(u => {
    if (statusFilter === 'suspended' && u.is_active !== false) return false;
    if (statusFilter === 'active' && u.is_active === false) return false;
    return true;
  });
}
const susp = filterByStatus(users, 'suspended');
const act = filterByStatus(users, 'active');
const all = filterByStatus(users, 'all');
if (susp.length !== 1 || susp[0].username !== 'susp_u') process.exit(1);
if (act.length !== 1 || act[0].username !== 'active_u') process.exit(2);
if (all.length !== 2) process.exit(3);
"""
        res = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr


# --------------------------------------------------------------------------- F2


def test_f2_nodejs_and_apps_redirect_waits_for_site_apps_loaded():
    """Round 23 F2 (P2):
    End Users reloading `/nodejs-manager`, `/docker-manager`, or `/applications`
    MUST NOT be redirected to Dashboard before `loadSiteApps()` completes.
    """
    ctx_src = (SRC / "contexts" / "AppContext.jsx").read_text(encoding="utf-8")
    app_src = (SRC / "App.jsx").read_text(encoding="utf-8")

    assert "loaded: false" in ctx_src
    assert "loaded: true" in app_src
    assert "const siteAppsReady = !applicationAddonInstalled || Boolean(siteApps?.loaded);" in app_src
    assert "(siteAppsReady && isAppsPage && !appsFeatureEnabled)" in app_src
    assert "(siteAppsReady && page === 'nodejs_manager' && !nodejsManagerEnabled)" in app_src
    assert "const siteAppsLoading = applicationAddonInstalled && !siteApps?.loaded && !isAdmin;" in app_src


# --------------------------------------------------------------------------- U1


def test_u1_reconcile_skips_healthy_sftp_accounts_with_real_chroot_path():
    """Round 23 U1 (P3):
    A healthy SFTP sub-account has `chroot_path == sftp_accounts.chroot_path_for(linux_user)`
    (under `/var/lib/spanel-sftp/`), NOT `site.root_path`.
    `reconcile_site_owned_records` MUST treat it as already converged and NEVER
    invoke `sftp_accounts.ensure_account` on healthy accounts.
    """
    from unittest.mock import patch
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.core.database import Base
    from app.core.permissions import Role
    from app.models.entities import SftpAccount, User, Website
    from app.services import sftp_accounts, teardown

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with SessionLocal() as db:
        owner = User(username="u1owner", email="u1@example.com", hashed_password="x", role=Role.end_user)
        db.add(owner)
        db.commit()
        db.refresh(owner)

        site = Website(
            domain="u1.example.com",
            root_path="/home/u1owner/u1.example.com",
            linux_user="u1owner",
            owner_id=owner.id,
            app_type="php",
            php_version="8.4",
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        expected_chroot = sftp_accounts.chroot_path_for("sftp_u1_ok")
        sftp_acc = SftpAccount(
            owner_id=owner.id,
            website_id=site.id,
            label="deploy",
            linux_user="sftp_u1_ok",
            chroot_path=expected_chroot,
        )
        db.add(sftp_acc)
        db.commit()

        ensure_calls = []
        with patch.object(
            sftp_accounts,
            "ensure_account",
            side_effect=lambda pu, su, rp: (ensure_calls.append((pu, su, rp)) or sftp_accounts.chroot_path_for(su)),
        ):
            counts = teardown.reconcile_site_owned_records(db)

        assert counts["sftp_accounts"] == 0, counts
        assert ensure_calls == [], f"Healthy SFTP account should not trigger ensure_account: {ensure_calls}"


# --------------------------------------------------------------------------- F3


def test_f3_impersonation_skips_prefs_sync_and_login_choices_are_preserved():
    """Round 23 F3 (P3):
    1. When impersonating (`currentUser.impersonated`), UI preferences MUST NOT be
       fetched from or PATCHed to the target customer's account.
    2. Theme/language toggled on LoginView before signing in MUST NOT be clobbered
       by stale server preferences right after login.
    """
    app_src = (SRC / "App.jsx").read_text(encoding="utf-8")

    assert "currentUser.impersonated" in app_src
    assert "currentUser?.impersonated" in app_src
    assert "if (!isAuthenticated || !currentUser || currentUser.demo || currentUser.impersonated || !patch) return;" in app_src
    assert "if (!isAuthenticated || !uid || currentUser?.impersonated || syncedPrefsUserIdRef.current === uid) return undefined;" in app_src
    assert "loginPrefTouchedRef.current.theme = true;" in app_src
    assert "loginPrefTouchedRef.current.lang = true;" in app_src
    assert "if (touched.theme)" in app_src
    assert "if (touched.lang)" in app_src


# --------------------------------------------------------------------------- F4


def test_f4_mobile_drawer_ignores_desktop_sidebar_collapsed():
    """Round 23 F4 (P3):
    When `drawerOpen` is true on mobile/tablet, `SidebarShell` MUST ignore desktop
    `sidebarCollapsed` so groups expand normally and clicking a group header does
    not call `onToggleCollapse()` (which would PATCH `sidebar_collapsed: false`).
    """
    src = (SRC / "components" / "shell" / "SidebarShell.jsx").read_text(encoding="utf-8")

    assert "const effectivelyCollapsed = Boolean(sidebarCollapsed) && !drawerOpen;" in src
    assert "${effectivelyCollapsed ? ' is-collapsed' : ''}" in src
    assert "!effectivelyCollapsed &&" in src
    assert "if (effectivelyCollapsed)" in src


