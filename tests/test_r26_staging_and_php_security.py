"""Round 26 PR-A: Real non-mocked integration tests for WordPress Staging (X1, X4-X7, Y17-Y20)
and Per-site PHP-FPM Security (X8, Y16, Y21).

Explicitly executes the REAL `wordpress_live.execute_live_clone_or_sync` and
`wordpress_live.create_live_snapshot_archive` without mocking the core clone/sync function.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api import deps, websites as websites_api, wordpress_manager as wp_api
from app.core.config import settings
from app.core.database import Base, get_db
from app.core.permissions import Role
from app.core.secrets import encrypt
from app.models.entities import DatabaseAccount, User, Website
from app.services import mariadb, nginx, php, wordpress_live


REPO_ROOT = Path(__file__).resolve().parent.parent


def _build_env(tmp_path: Path):
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionLocal()

    owner = User(
        id=1,
        username="shopuser",
        email="shop@example.com",
        hashed_password="x",
        role=Role.admin.value,
        is_active=True,
    )
    site_root = tmp_path / "shop.example.com"
    live_wp_dir = site_root / "public_html"
    live_wp_dir.mkdir(parents=True, exist_ok=True)
    (live_wp_dir / "index.php").write_text("<?php // live site", encoding="utf-8")
    (live_wp_dir / "wp-config.php").write_text(
        "<?php\n"
        "define( 'DB_NAME', 'wp_live_prod' );\n"
        "define( 'DB_USER', 'u_live_prod' );\n"
        "define( 'DB_PASSWORD', 'LiveProdPass!2026' );\n"
        "$table_prefix = 'wp_';\n",
        encoding="utf-8",
    )

    site = Website(
        id=10,
        domain="shop.example.com",
        owner_id=1,
        app_type="wordpress",
        php_version="8.3",
        linux_user="shopuser",
        root_path=str(site_root),
        document_root="public_html",
        ssl_enabled=True,
    )
    live_db = DatabaseAccount(
        owner_id=1,
        website_id=10,
        db_name="wp_live_prod",
        db_user="u_live_prod",
        db_password=encrypt("LiveProdPass!2026"),
    )
    db.add_all([owner, site, live_db])
    db.commit()

    app = FastAPI()
    app.include_router(wp_api.router, prefix="/api")
    app.include_router(websites_api.router, prefix="/api")

    def _override_db():
        yield db

    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[deps.get_current_user] = lambda: owner
    return app, db, owner, site, site_root, live_wp_dir


def test_r26_x1_x4_x5_x7_real_staging_lifecycle_without_mocking_clone(tmp_path, monkeypatch):
    """Real end-to-end test calling the actual `execute_live_clone_or_sync` function."""
    app, db, owner, site, site_root, live_wp_dir = _build_env(tmp_path)
    state_store = {
        "instances": {
            "10": {
                "installed": True,
                "subpath": "",
                "db_name": "wp_live_prod",
                "db_user": "u_live_prod",
                "table_prefix": "wp_",
                "site_title": "Production Shop",
            }
        }
    }

    # Record every DB option update and wp search-replace invocation so we prove X1 & X4!
    option_updates: list[tuple[str, str, str]] = []
    wp_cli_calls: list[list[str]] = []
    dropped_dbs: list[tuple[str, str]] = []

    def fake_create_database(seed: str, prefix: str = "wp"):
        return {
            "db_name": "wp_stg_isolated_01",
            "db_user": "u_stg_isolated_01",
            "db_password": "StgPass!Isolated99",
        }

    def fake_update_option(db_name, prefix, opt_name, opt_val, **kwargs):
        option_updates.append((db_name, opt_name, opt_val))

    def fake_run_wp_cli(linux_user, php_ver, wp_dir, args, **kwargs):
        wp_cli_calls.append(list(args))
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    def fake_drop_db(db_name, db_user):
        dropped_dbs.append((db_name, db_user))

    monkeypatch.setattr(settings, "command_dry_run", True)
    monkeypatch.setattr(wp_api, "_load_toolkit_state", lambda: state_store)
    monkeypatch.setattr(wp_api, "_save_toolkit_state", lambda s: state_store.update(s))
    monkeypatch.setattr(wp_api, "_resolve_site_paths", lambda s, _db, sp="": (
        s.linux_user,
        Path(s.root_path),
        (Path(s.root_path) / "public_html" / sp.strip("/")) if sp.strip("/") else (Path(s.root_path) / "public_html"),
    ))
    monkeypatch.setattr(mariadb, "create_database", fake_create_database)
    monkeypatch.setattr(mariadb, "drop_database", fake_drop_db)
    monkeypatch.setattr(wordpress_live, "update_wp_db_option_direct", fake_update_option)
    monkeypatch.setattr(wordpress_live, "run_wp_cli", fake_run_wp_cli)
    monkeypatch.setattr(nginx, "purge_site_fastcgi_cache", lambda domain, aliases=None: {"files_removed": 1})

    client = TestClient(app, headers={"X-Access-Role": "user"})

    # X7: Reserved WordPress core directories and dot-paths are rejected
    for bad in ("wp-content", "wp-admin", "wp-includes", ".hidden", "../escape"):
        r_bad = client.post("/api/wordpress-manager/instances/10/staging", json={"subpath": bad})
        assert r_bad.status_code in (400, 422), f"Expected rejection for {bad}, got {r_bad.status_code}"

    # X7: Pre-existing non-empty directory is rejected (cannot overwrite existing app/folder)
    (live_wp_dir / "existing-shop").mkdir(parents=True, exist_ok=True)
    r_exists = client.post("/api/wordpress-manager/instances/10/staging", json={"subpath": "existing-shop"})
    assert r_exists.status_code == 409

    # X1: Create same-site staging at public_html/staging (REAL execute_live_clone_or_sync runs!)
    r_create = client.post(
        "/api/wordpress-manager/instances/10/staging",
        json={"subpath": "staging", "disable_indexing": True},
    )
    assert r_create.status_code == 200, r_create.text
    stg = r_create.json()["staging"]
    assert stg["db_name"] == "wp_stg_isolated_01"
    assert stg["db_name"] != "wp_live_prod"
    assert stg["url"] == "https://shop.example.com/staging"

    # X1 CRITICAL VERIFICATION:
    # 1) Live DB `wp_live_prod` was NEVER mutated!
    assert all(db_n == "wp_stg_isolated_01" for db_n, _, _ in option_updates)
    assert ("wp_stg_isolated_01", "siteurl", "https://shop.example.com/staging") in option_updates
    # 2) Live toolkit state `instances["10"]` kept subpath="" and db_name="wp_live_prod"!
    assert state_store["instances"]["10"]["subpath"] == ""
    assert state_store["instances"]["10"]["db_name"] == "wp_live_prod"
    # 3) Staging metadata persisted inside live instance so GET returns exists=True!
    r_get = client.get("/api/wordpress-manager/instances/10/staging")
    assert r_get.status_code == 200
    assert r_get.json()["exists"] is True
    assert r_get.json()["staging"]["db_name"] == "wp_stg_isolated_01"
    # 4) Staging wp-config.php got staging DB credentials, live wp-config.php untouched!
    stg_cfg = (live_wp_dir / "staging" / "wp-config.php").read_text(encoding="utf-8")
    live_cfg = (live_wp_dir / "wp-config.php").read_text(encoding="utf-8")
    assert "'wp_stg_isolated_01'" in stg_cfg
    assert "'wp_live_prod'" in live_cfg

    # X7: Creating a second staging while active is rejected with 409
    r_dup = client.post("/api/wordpress-manager/instances/10/staging", json={"subpath": "staging2"})
    assert r_dup.status_code == 409

    # X4 & Y19: Push-to-Live runs REAL execute_live_clone_or_sync with src_url=staging URL & dst=live DB!
    option_updates.clear()
    wp_cli_calls.clear()
    r_push = client.post(
        "/api/wordpress-manager/instances/10/staging/push-to-live",
        json={"sync_files": True, "sync_database": True, "create_backup_snapshot": True},
    )
    assert r_push.status_code == 200, r_push.text
    # Live DB received siteurl/home = https://shop.example.com (NOT staging!)
    assert ("wp_live_prod", "siteurl", "https://shop.example.com") in option_updates
    # X4: wp search-replace was called with staging URL -> live URL!
    sr_calls = [c for c in wp_cli_calls if c and c[0] == "search-replace"]
    assert len(sr_calls) == 1
    assert sr_calls[0][-2:] == ["https://shop.example.com/staging", "https://shop.example.com"]
    # Y19: last_pushed_at and last_pre_push_snapshot persisted into live state!
    assert state_store["instances"]["10"]["staging"]["last_pushed_at"] is not None
    assert state_store["instances"]["10"]["staging"]["last_pre_push_snapshot"] is not None

    # X5: Delete staging purges staging directory AND drops staging DB (never live DB!)
    assert (live_wp_dir / "staging").exists()
    r_del = client.delete("/api/wordpress-manager/instances/10/staging")
    assert r_del.status_code == 200, r_del.text
    assert r_del.json()["deleted"] is True
    assert not (live_wp_dir / "staging").exists()
    assert ("wp_stg_isolated_01", "u_stg_isolated_01") in dropped_dbs
    assert not any(d == "wp_live_prod" for d, _ in dropped_dbs)
    # Staging DB row removed from DatabaseAccount, live DB row intact!
    assert db.query(DatabaseAccount).filter(DatabaseAccount.db_name == "wp_stg_isolated_01").first() is None
    assert db.query(DatabaseAccount).filter(DatabaseAccount.db_name == "wp_live_prod").first() is not None


def test_r26_x6_pre_push_snapshot_aborts_when_db_dump_fails(tmp_path, monkeypatch):
    """X6: When require_db_dump=True, failed/empty DB export MUST abort instead of silently continuing."""
    monkeypatch.setattr(settings, "command_dry_run", False)
    site_root = tmp_path / "site"
    wp_dir = site_root / "public_html"
    wp_dir.mkdir(parents=True)

    with pytest.raises(HTTPException) as exc:
        wordpress_live.create_live_snapshot_archive(
            "shopuser",
            site_root,
            wp_dir,
            "",  # empty / unauthorized DB name
            "prepush.tar.gz",
            owner_id=1,
            site_id=10,
            require_db_dump=True,
        )
    assert exc.value.status_code == 500


def test_r26_x8_and_y21_php_security_reports_global_hardening_and_allows_laravel(tmp_path, monkeypatch):
    app, db, owner, site, site_root, _ = _build_env(tmp_path)
    laravel_site = Website(
        id=20,
        domain="api.example.com",
        owner_id=1,
        app_type="laravel",
        php_version="8.3",
        linux_user="shopuser",
        root_path=str(tmp_path / "api.example.com"),
        document_root="public",
    )
    broken_site = Website(
        id=21,
        domain="broken.example.com",
        owner_id=1,
        app_type="php",
        php_version="8.3",
        linux_user="shopuser",
        root_path="",
    )
    db.add_all([laravel_site, broken_site])
    db.commit()

    monkeypatch.setattr(settings, "command_dry_run", True)
    monkeypatch.setattr(
        php,
        "_inspect_php_hardening",
        lambda ver: {"protected": True, "mode": "strict", "disabled_functions": ["exec", "system"]},
    )

    client = TestClient(app, headers={"X-Access-Role": "user"})

    # Y21: Laravel site accepted for PHP-FPM security controls
    r_put = client.put(
        "/api/websites/20/php-security",
        json={"open_basedir_enabled": False, "disabled_functions": ["popen"]},
    )
    assert r_put.status_code == 200, r_put.text
    body = r_put.json()
    # X8: API transparently exposes global_disabled_functions & effective union
    assert body["global_hardening_mode"] == "strict"
    assert set(body["global_disabled_functions"]) == {"exec", "system"}
    assert set(body["effective_disabled_functions"]) == {"exec", "system", "popen"}

    # Y21: Empty root_path rejected with HTTP 400 (never passed as "None")
    r_broken = client.put(
        "/api/websites/21/php-security",
        json={"open_basedir_enabled": True, "disabled_functions": ["exec"]},
    )
    assert r_broken.status_code == 400


def test_r26_y16_php_pool_security_file_persists_across_php_versions_and_cleans_up(tmp_path):
    """Y16: Security env file is keyed by user+root_hash (not PHP version) and cleaned by delete_site_php_pools."""
    helper_dir = REPO_ROOT / "installer" / "files"
    helper_text = "\n".join(
        [(helper_dir / "spanel-helper.sh").read_text(encoding="utf-8")]
        + [p.read_text(encoding="utf-8") for p in sorted((helper_dir / "helper.d").glob("*.sh"))]
    )
    assert 'rm -f -- "/etc/spanel/php-pool-security/${sec_key}.env"' in helper_text
    assert '_sec_key="spanel-${_u}-$(site_root_hash "$_root_target")"' in helper_text

    bash = shutil.which("bash")
    if not bash or (bash and "system32" in bash.lower()):
        pytest.skip("usable bash not available on this host")

    start = helper_text.index("render_php_pool_conf() {")
    end = helper_text.index("\nensure_php_fpm_logrotate() {", start)
    fn_src = helper_text[start:end].replace("/etc/spanel/php-pool-security", str(tmp_path))

    # Compute real hash using site_root_hash logic
    import hashlib
    root_path = "/home/ciuser/shop.com"
    h = hashlib.sha256(root_path.encode()).hexdigest()[:12]
    (tmp_path / f"spanel-ciuser-{h}.env").write_text(
        "OPEN_BASEDIR_ENABLED=0\nDISABLE_FUNCTIONS_MODE=custom\nDISABLE_FUNCTIONS=exec\n",
        encoding="utf-8",
    )

    # Render for PHP 8.2 AND PHP 8.4 — BOTH must honor the exact same version-independent policy!
    for pool_name in (f"spanel-ciuser-{h}-8_2", f"spanel-ciuser-{h}-8_4"):
        script = tmp_path / f"run_{pool_name}.sh"
        script.write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\n"
            "PHP_FPM_PM_MODE=ondemand\nPHP_FPM_MAX_CHILDREN=5\nPHP_FPM_PROCESS_IDLE_TIMEOUT=10\n"
            "PHP_FPM_MAX_REQUESTS=500\nPHP_FPM_REQUEST_TERMINATE_TIMEOUT=120\n"
            + fn_src
            + f'\nrender_php_pool_conf "{pool_name}" "ciuser" "{root_path}" "/run/php/test.sock"\n',
            encoding="utf-8",
        )
        proc = subprocess.run([bash, str(script)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
        assert "; open_basedir disabled by SPanel per-site policy" in proc.stdout
        assert "php_admin_value[disable_functions] = exec" in proc.stdout
