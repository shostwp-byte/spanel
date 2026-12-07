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
