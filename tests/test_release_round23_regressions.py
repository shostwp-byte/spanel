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


# --------------------------------------------------------------------------- U2


def test_u2_patch_owner_id_rejects_mixed_fields_and_emits_transfer_audit(tmp_path):
    """Round 23 U2 (P3):
    1. PATCH /websites/{id} with `owner_id` combined with other fields MUST return
       400 before mutating anything (preventing half-committed updates).
    2. PATCH /websites/{id} changing `owner_id` alone MUST emit a dedicated
       `transfer_website_owner` audit record containing `new_owner=<username>`.
    """
    from unittest.mock import patch
    from fastapi import HTTPException
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.api import websites as websites_api
    from app.core.database import Base
    from app.core.permissions import Role
    from app.models.entities import AuditLog, User, Website
    from app.schemas.schemas import WebsiteUpdate
    from app.services import nginx, site_users, waf

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with SessionLocal() as db:
        admin = User(username="u2admin", email="u2admin@example.com", hashed_password="x", role=Role.admin)
        alice = User(username="u2alice", email="u2alice@example.com", hashed_password="x", role=Role.end_user)
        bob = User(username="u2bob", email="u2bob@example.com", hashed_password="x", role=Role.end_user)
        db.add_all([admin, alice, bob])
        db.commit()
        db.refresh(admin)
        db.refresh(alice)
        db.refresh(bob)

        site_root = tmp_path / "u2alice" / "u2.example.com"
        site_root.mkdir(parents=True)
        site = Website(
            domain="u2.example.com",
            root_path=str(site_root),
            linux_user="u2alice",
            owner_id=alice.id,
            app_type="php",
            php_version="8.4",
            status="active",
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        # 1. Mixed fields with owner_id change -> 400 and status unchanged
        with pytest.raises(HTTPException) as exc:
            websites_api.update_website(
                site.id,
                WebsiteUpdate(owner_id=bob.id, status="suspended"),
                db=db,
                current_user=admin,
            )
        assert exc.value.status_code == 400
        db.refresh(site)
        assert site.owner_id == alice.id
        assert site.status == "active"

        # 2. Pure owner_id change -> succeeds AND writes transfer_website_owner audit with new_owner
        class _Ok:
            returncode = 0
            stdout = ""
            stderr = ""

        with patch.object(websites_api.storage_quota, "enforce_user_storage_quota"), \
             patch.object(websites_api.storage_quota, "website_storage_used_bytes", return_value=0), \
             patch.object(websites_api.storage_quota, "forget_user_storage"), \
             patch.object(websites_api.site_users, "move_site_runtime"), \
             patch.object(websites_api.waf, "sync_website_rules", return_value=_Ok()), \
             patch.object(websites_api, "_rewrite_website_vhost"), \
             patch.object(websites_api, "_resync_site_workers", return_value=[]):
            websites_api.update_website(
                site.id,
                WebsiteUpdate(owner_id=bob.id),
                db=db,
                current_user=admin,
            )

        logs = db.query(AuditLog).filter(AuditLog.action == "transfer_website_owner").all()
        assert len(logs) == 1
        assert "new_owner=u2bob" in (logs[0].detail or "")


# --------------------------------------------------------------------------- F5


def test_f5_login_otp_uses_fixed_six_slots_and_maxlength_one():
    """Round 23 F5 (P3):
    2FA OTP boxes MUST use `maxLength={1}`, fixed 6-slot array state so editing
    a middle box or typing into box 3 with empty box 1-2 never corrupts/shifts
    digits, and handle multi-digit paste strictly in `onPaste`.
    """
    src = (SRC / "components" / "auth" / "LoginView.jsx").read_text(encoding="utf-8")

    assert "maxLength={1}" in src
    assert "maxLength={6}" not in src
    assert "const [otpSlots, setOtpSlots] = useState(['', '', '', '', '', '']);" in src
    assert "const otpComplete = otpSlots.every(d => d.length === 1);" in src

    node_bin = shutil.which("node")
    if node_bin:
        script = r"""
function editSlot(slots, index, rawVal) {
  const cleaned = String(rawVal || '').replace(/\D/g, '');
  const digit = cleaned ? cleaned.slice(-1) : '';
  const next = [...slots];
  next[index] = digit;
  return next;
}
// Typing into box 3 when boxes 1-2 are empty keeps slot 2 at index 2
let s = editSlot(['', '', '', '', '', ''], 2, '7');
if (s[0] !== '' || s[1] !== '' || s[2] !== '7') process.exit(1);
// Replacing box 3 in a full 6-digit code preserves all other 5 digits
s = editSlot(['1', '2', '3', '4', '5', '6'], 2, '9');
if (s.join('') !== '129456') process.exit(2);
"""
        res = subprocess.run([node_bin, "-e", script], capture_output=True, text=True)
        assert res.returncode == 0, res.stderr


# --------------------------------------------------------------------------- F6


def test_f6_login_view_suppresses_duplicate_error_toast():
    """Round 23 F6 (P3):
    LoginView already displays `errorMessage` inline in `.sp2-login-alert`, so
    the notification toast stack on LoginView MUST suppress error toasts.
    """
    app_src = (SRC / "App.jsx").read_text(encoding="utf-8")
    assert "function renderNotifications({ suppressError = false } = {})" in app_src
    assert "notificationsNode={renderNotifications({ suppressError: true })}" in app_src


# --------------------------------------------------------------------------- F7


def test_f7_feature_card_keydown_ignores_nested_pin_button():
    """Round 23 F7 (P3):
    Pressing Enter/Space on the nested Pin button inside a feature card MUST NOT
    bubble into the card's `onKeyDown` and trigger `onSelectNav`.
    """
    src = (SRC / "components" / "dashboard" / "FeatureGroupsGrid.jsx").read_text(encoding="utf-8")
    assert "if (e.target !== e.currentTarget) return;" in src


# --------------------------------------------------------------------------- F8


def test_f8_vi_locale_is_fully_synced_with_tools_i18n_generator(tmp_path):
    """Round 23 F8 (P3):
    All Vietnamese translations (including UI Redesign v2 + LoginView) MUST live
    in `tools/i18n/vi_part*.py` so regenerating `frontend/src/locales/vi.js` via
    `tools/i18n/gen_vi.py` produces byte-for-byte identical output.
    """
    out_file = tmp_path / "vi_gen.js"
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "i18n" / "gen_vi.py"), str(out_file)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert res.returncode == 0, res.stderr
    actual = (SRC / "locales" / "vi.js").read_text(encoding="utf-8")
    generated = out_file.read_text(encoding="utf-8")
    assert actual == generated, "frontend/src/locales/vi.js is out of sync with tools/i18n/vi_part*.py"


# --------------------------------------------------------------------------- F9


def test_f9_reseller_menu_includes_suspend_unsuspend_entry():
    """Round 23 F9 (P3):
    Reseller's `account_manager` section MUST include the `suspend` item so
    resellers have a direct sidebar/dashboard entry to Suspend / Unsuspend users.
    """
    app_src = (SRC / "App.jsx").read_text(encoding="utf-8")
    reseller_block = app_src.split("} else if (isReseller) {", 1)[1].split("} else {", 1)[0]
    assert "['suspend', 'Suspend / Unsuspend', AlertTriangle]" in reseller_block



