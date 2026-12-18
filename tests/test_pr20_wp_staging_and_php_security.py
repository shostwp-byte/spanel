"""Tests for PR-20: WordPress Staging & Push-to-Live and Per-Site PHP-FPM Security Controls."""

import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import deps, websites as websites_api, wordpress_manager as wp_api
from app.core.database import get_db
from app.models.entities import User, Website
from app.services import php


def test_php_disabled_functions_whitelist_and_apply(monkeypatch):
    assert len(php.PHP_CONTROLLABLE_DANGEROUS_FUNCTIONS) == 18
    assert php.normalize_site_disabled_functions(None) is None
    assert php.normalize_site_disabled_functions([]) == ""
    assert php.normalize_site_disabled_functions(["EXEC", "system", "exec"]) == "exec,system"

    for bad in ("phpinfo", "exec;rm", "../etc/passwd", "eval"):
        with pytest.raises(ValueError):
            php.normalize_site_disabled_functions([bad])

    seen = {}
    monkeypatch.setattr(php.settings, "command_dry_run", False)

    def _fake_priv(cmd, helper_args=None, **kw):
        seen["cmd"] = cmd
        seen["args"] = list(helper_args or [])
        return type("R", (), {"returncode": 0, "stdout": "php_pool_security_updated=ok\n", "stderr": ""})()

    monkeypatch.setattr(php.shell, "privileged", _fake_priv)
    res = php.apply_site_php_security(
        "8.4",
        "ciuser",
        "/home/ciuser/shop.example.com",
        open_basedir_enabled=False,
        disabled_functions=["exec", "system"],
    )
    assert seen == {
        "cmd": "php-pool-security-set",
        "args": ["8.4", "ciuser", "/home/ciuser/shop.example.com", "0", "exec,system"],
    }
    assert res["open_basedir_enabled"] is False
    assert res["disabled_functions"] == ["exec", "system"]
    assert res["stored_disabled_functions"] == "exec,system"


def test_website_php_security_api_rbac_and_persistence(monkeypatch):
    monkeypatch.setattr(php.settings, "command_dry_run", True)
    monkeypatch.setattr(websites_api, "log_action", lambda *a, **kw: None)

    end_user = User(username="alice", email="a@example.com", hashed_password="x", role="end_user")
    end_user.id = 10
    admin = User(username="admin", email="admin@example.com", hashed_password="x", role="admin")
    admin.id = 1
    site = Website(
        domain="shop.example.com",
        root_path="/home/alice/shop.example.com",
        document_root="public_html",
        linux_user="alice",
        php_version="8.4",
        app_type="wordpress",
        owner_id=10,
        php_open_basedir_enabled=True,
        php_disabled_functions=None,
    )
    site.id = 5

    fake_db = MagicMock()
    fake_db.query.return_value.filter.return_value.first.side_effect = lambda: site

    app = FastAPI()
    app.include_router(websites_api.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: fake_db
    monkeypatch.setattr(websites_api, "_get_authorized_website", lambda db, wid, user: site)

    # End user can inspect read-only, cannot weaken sandbox
    app.dependency_overrides[deps.get_current_user] = lambda: end_user
    client = TestClient(app)
    r_get = client.get("/api/websites/5/php-security")
    assert r_get.status_code == 200
    assert r_get.json()["can_edit"] is False
    assert r_get.json()["open_basedir_enabled"] is True

    r_denied = client.put(
        "/api/websites/5/php-security",
        json={"open_basedir_enabled": False, "disabled_functions": []},
    )
    assert r_denied.status_code == 403

    # Admin can update open_basedir and granular disabled functions
    app.dependency_overrides[deps.get_current_user] = lambda: admin
    r_put = client.put(
        "/api/websites/5/php-security",
        json={"open_basedir_enabled": False, "disabled_functions": ["exec", "passthru"]},
    )
    assert r_put.status_code == 200, r_put.text
    assert site.php_open_basedir_enabled is False
    assert site.php_disabled_functions == "exec,passthru"
    assert r_put.json()["disabled_functions"] == ["exec", "passthru"]


def test_wordpress_staging_create_push_to_live_and_delete(tmp_path, monkeypatch):
    monkeypatch.setattr(wp_api.settings, "command_dry_run", True)
    monkeypatch.setattr(wp_api, "log_action", lambda *a, **kw: None)
    monkeypatch.setattr("app.api.databases.enforce_user_database_limit", lambda *a, **kw: None)

    mem_state = {"instances": {"7": {"installed": True, "wp_version": "6.7.2", "snapshots": []}}}
    monkeypatch.setattr(wp_api, "_load_toolkit_state", lambda: mem_state)
    monkeypatch.setattr(wp_api, "_save_toolkit_state", lambda st: mem_state.update(st))
    monkeypatch.setattr(wp_api, "_read_wp_file_text", lambda *a, **kw: "<?php define('DB_NAME', 'wp_live'); $table_prefix = 'wp_';")

    clone_calls = []
    monkeypatch.setattr(
        wp_api.wordpress_live,
        "execute_live_clone_or_sync",
        lambda **kw: clone_calls.append(kw),
    )
    monkeypatch.setattr(wp_api.wordpress_live, "resolve_owned_wp_database", lambda *a, **kw: None)
    monkeypatch.setattr(wp_api.wordpress_live, "create_live_snapshot_archive", lambda *a, **kw: 12.5)

    purged = []
    from app.services import nginx as nginx_svc

    monkeypatch.setattr(
        nginx_svc,
        "purge_site_fastcgi_cache",
        lambda domain, aliases=None: purged.append((domain, aliases)) or {"purged": True, "files_removed": 1},
    )

    owner = User(username="customer1", email="c1@example.com", hashed_password="x", role="end_user")
    owner.id = 42
    site = Website(
        domain="blog.example.com",
        root_path="/home/customer1/blog.example.com",
        document_root="public_html",
        linux_user="customer1",
        php_version="8.4",
        app_type="wordpress",
        ssl_enabled=True,
        owner_id=42,
    )
    site.id = 7

    fake_db = MagicMock()

    def _query(model):
        q = MagicMock()
        if model is Website:
            q.filter.return_value.first.return_value = site
        elif model is User:
            q.filter.return_value.first.return_value = owner
        return q

    fake_db.query.side_effect = _query

    app = FastAPI()
    app.include_router(wp_api.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: fake_db
    app.dependency_overrides[deps.get_current_user] = lambda: owner
    client = TestClient(app)

    # Initial status: no staging
    r0 = client.get("/api/wordpress-manager/instances/7/staging")
    assert r0.status_code == 200
    assert r0.json()["exists"] is False

    # Invalid subpath rejected
    r_bad = client.post("/api/wordpress-manager/instances/7/staging", json={"subpath": "../evil"})
    assert r_bad.status_code == 400

    # Create staging
    r_create = client.post(
        "/api/wordpress-manager/instances/7/staging",
        json={"subpath": "staging", "disable_indexing": True},
    )
    assert r_create.status_code == 200, r_create.text
    assert r_create.json()["exists"] is True
    assert r_create.json()["staging"]["url"] == "https://blog.example.com/staging"
    assert clone_calls[-1]["act"] == "clone"

    # Push to live creates automatic pre-push snapshot, syncs Staging -> Live, and purges cache
    r_push = client.post(
        "/api/wordpress-manager/instances/7/staging/push-to-live",
        json={"sync_files": True, "sync_database": True, "create_backup_snapshot": True},
    )
    assert r_push.status_code == 200, r_push.text
    assert r_push.json()["pushed"] is True
    assert r_push.json()["pre_push_snapshot"].startswith("wp-prepush-blog-example-com-")
    assert clone_calls[-1]["act"] == "sync"
    assert purged and purged[-1][0] == "blog.example.com"

    # Delete staging
    r_del = client.delete("/api/wordpress-manager/instances/7/staging")
    assert r_del.status_code == 200
    assert r_del.json()["deleted"] is True
    assert client.get("/api/wordpress-manager/instances/7/staging").json()["exists"] is False


def test_helper_render_php_pool_conf_honors_security_override(tmp_path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash not available on this host")

    helper_dir = REPO_ROOT / "installer" / "files"
    helper_text = "\n".join(
        [(helper_dir / "spanel-helper.sh").read_text(encoding="utf-8")]
        + [p.read_text(encoding="utf-8") for p in sorted((helper_dir / "helper.d").glob("*.sh"))]
    )
    start = helper_text.index("render_php_pool_conf() {")
    end = helper_text.index("\nensure_php_fpm_logrotate() {", start)
    fn_src = helper_text[start:end].replace("/etc/spanel/php-pool-security", str(tmp_path))

    (tmp_path / "spanel-ci-pool.env").write_text(
        "OPEN_BASEDIR_ENABLED=0\nDISABLE_FUNCTIONS_MODE=custom\nDISABLE_FUNCTIONS=exec,system\n",
        encoding="utf-8",
    )
    script = tmp_path / "run_pool.sh"
    script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        "PHP_FPM_PM_MODE=ondemand\nPHP_FPM_MAX_CHILDREN=5\nPHP_FPM_PROCESS_IDLE_TIMEOUT=10\n"
        "PHP_FPM_MAX_REQUESTS=500\nPHP_FPM_REQUEST_TERMINATE_TIMEOUT=120\n"
        + fn_src
        + '\nrender_php_pool_conf "spanel-ci-pool" "ciuser" "/home/ciuser/shop.com" "/run/php/test.sock"\n',
        encoding="utf-8",
    )
    proc = subprocess.run([bash, str(script)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr
    assert "php_admin_value[open_basedir]" not in proc.stdout
    assert "; open_basedir disabled by SPanel per-site policy" in proc.stdout
    assert "php_admin_value[disable_functions] = exec,system" in proc.stdout
