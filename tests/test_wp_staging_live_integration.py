"""Live end-to-end WordPress Staging integration test with REAL spanel-helper, REAL MariaDB,
REAL GNU tar, REAL Nginx `nginx -t`, and `command_dry_run=False` (Round 27 Section 6 #6).

Gated by SPANEL_LIVE_STAGING=1 and executed in the CI `wp-staging-live-integration` job.
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

LIVE_STAGING = bool(os.environ.get("SPANEL_LIVE_STAGING"))
pytestmark = pytest.mark.skipif(not LIVE_STAGING, reason="SPANEL_LIVE_STAGING=1 not set")


def _make_session():
    from app.core.database import Base

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)


def _query_db(db_name: str, sql: str) -> str:
    res = subprocess.run(
        ["mysql", "-N", "-B", db_name, "-e", sql],
        capture_output=True,
        text=True,
        check=True,
    )
    return (res.stdout or "").strip()


def test_r27_live_staging_create_push_delete_with_real_helper_mariadb_and_nginx(tmp_path, monkeypatch):
    """Execute the full WordPress staging lifecycle with command_dry_run=False:
    1. Create colocated staging (`/staging`) on a live site with Redis Object Cache enabled
       and a nested `wp-content/plugins/foo/staging/keep.php` directory.
       - Verifies Z2 (mkdir target_wp_dir before tar -xzf).
       - Verifies P3-1 (anchored tar excludes keep nested `staging/` while avoiding recursion).
       - Verifies Z1 (staging wp-config has all WP_REDIS_* / WP_CACHE_KEY_SALT stripped & drop-in removed).
       - Verifies Z7 (Nginx vhost renders `location /staging/` and passes live `nginx -t`).
    2. Push-to-Live (files-only: sync_files=True, sync_database=False):
       - Verifies Z3 (live wp-config retains live DB_NAME/DB_USER/DB_PASSWORD).
       - Verifies Z1 (live wp-config retains live Redis block & drop-in).
       - Verifies modified staging file lands on live.
    3. Push-to-Live (full: sync_files=True, sync_database=True):
       - Verifies staging DB change propagates to live MariaDB & siteurl rewrites back to live URL.
    4. Delete Staging:
       - Verifies staging dir removed via rm-site, staging DB dropped from MariaDB while live DB stays intact,
         and Nginx vhost removes `location /staging/`.
    """
    from app.api import wordpress_manager
    from app.core import config as core_config
    from app.core.secrets import encrypt
    from app.models.entities import DatabaseAccount, User, Website
    from app.services import mariadb, nginx, site_users, wordpress_live
    from app.services.shell import CommandResult, shell

    linux_user = os.environ.get("SPANEL_LIVE_STAGING_USER", "wpstageci")
    domain = "shop.ci.example"
    site_root = Path(f"/home/{linux_user}/{domain}")
    live_wp = site_root / "public_html"
    stg_wp = live_wp / "staging"

    monkeypatch.setattr(core_config.settings, "command_dry_run", False)
    monkeypatch.setattr(wordpress_live.settings, "command_dry_run", False)
    monkeypatch.setattr(mariadb.settings, "command_dry_run", False)
    monkeypatch.setattr(nginx.settings, "command_dry_run", False)

    # WP-CLI binary is not installed on the CI runner; stub only WP-CLI search-replace/cache flush
    # while keeping tar, mkdir, site-file-install, rm-site, and MariaDB 100% LIVE!
    monkeypatch.setattr(
        wordpress_live,
        "run_wp_cli",
        lambda *a, **kw: CommandResult("wp", 0, "Success", ""),
    )
    monkeypatch.setattr(site_users, "ensure_site_runtime", lambda d, r, pv, lu: lu)

    # Point Nginx vhost storage to a temp dir so we can verify real rendered vhosts with `nginx -t`
    nginx_dir = tmp_path / "nginx-sites"
    nginx_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(nginx.settings, "nginx_sites_available", str(nginx_dir))
    monkeypatch.setattr(nginx, "_write_custom_include", lambda dom, txt: "")
    monkeypatch.setattr(nginx, "_test_and_reload", lambda *a, **kw: None)

    SessionLocal = _make_session()
    db = SessionLocal()

    live_db_name = "wp_ci_r27_live"
    live_db_user = "u_ci_r27_live"
    live_db_pass = "LiveStg!Pass2026"
    stg_db_name = ""
    stg_db_user = ""

    try:
        # 0) Provision real MariaDB live database & wp_options table
        mariadb.drop_database(live_db_name, live_db_user)
        mariadb.create_database_credentials(live_db_name, live_db_user, live_db_pass, allow_existing_user=False)
        mariadb._run_sql(
            f"USE `{live_db_name}`;\n"
            "CREATE TABLE wp_options (\n"
            "  option_id BIGINT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,\n"
            "  option_name VARCHAR(191) NOT NULL UNIQUE,\n"
            "  option_value LONGTEXT NOT NULL,\n"
            "  autoload VARCHAR(20) NOT NULL DEFAULT 'yes'\n"
            ");\n"
            f"INSERT INTO wp_options (option_name, option_value) VALUES "
            f"('siteurl', 'http://{domain}'), ('home', 'http://{domain}'), ('blogname', 'Live CI Shop');\n"
        )

        owner = User(username=linux_user, email=f"{linux_user}@example.com", hashed_password="x", role="end_user")
        db.add(owner)
        db.commit()
        db.refresh(owner)

        site = Website(
            domain=domain,
            owner_id=owner.id,
            root_path=str(site_root),
            document_root="public_html",
            linux_user=linux_user,
            php_version="8.3",
            app_type="wordpress",
            nginx_rewrite_mode="front_controller",
            waf_enabled=False,
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        live_acc = DatabaseAccount(
            owner_id=owner.id,
            website_id=site.id,
            db_name=live_db_name,
            db_user=live_db_user,
            db_password=encrypt(live_db_pass),
        )
        db.add(live_acc)
        db.commit()

        # Plant live WordPress files via real spanel-helper (including Redis config + drop-in + nested staging/ dir)
        shell.privileged(
            "terminal-exec",
            helper_args=[linux_user, str(site_root), "mkdir", "-p", "public_html/wp-content/plugins/foo/staging"],
            check=True,
        )
        live_prefix = wordpress_live.wp_redis_prefix_for(site.id, domain)
        redis_block = wordpress_manager._render_wp_redis_block(
            {
                "WP_REDIS_SCHEME": "unix",
                "WP_REDIS_PATH": f"/home/{linux_user}/.redis/redis.sock",
                "WP_REDIS_PREFIX": live_prefix,
                "WP_CACHE_KEY_SALT": live_prefix,
                "WP_CACHE": True,
            }
        )
        live_wp_config = (
            "<?php\n"
            f"define('DB_NAME', '{live_db_name}');\n"
            f"define('DB_USER', '{live_db_user}');\n"
            f"define('DB_PASSWORD', '{live_db_pass}');\n"
            "define('DB_HOST', 'localhost');\n"
            "$table_prefix = 'wp_';\n"
            f"{redis_block}\n"
            "/* That's all, stop editing! */\n"
        )
        wordpress_live.write_wp_file_text(linux_user, site_root, live_wp, "wp-config.php", live_wp_config, "0640")
        wordpress_live.write_wp_file_text(linux_user, site_root, live_wp, "index.php", "<?php // live index", "0644")
        wordpress_live.write_wp_file_text(
            linux_user, site_root, live_wp, "wp-content/object-cache.php", "<?php // Redis Object Cache Drop-In", "0644"
        )
        wordpress_live.write_wp_file_text(
            linux_user, site_root, live_wp, "wp-content/plugins/foo/staging/keep.php", "<?php // nested staging file", "0644"
        )

        # 1) LIVE CREATE STAGING (Z1 + Z2 + Z7 + P3-1)
        state = {"instances": {str(site.id): {"installed": True, "subpath": "", "site_title": "Live CI Shop"}}}
        clone_res = wordpress_live.execute_live_clone_or_sync(
            act="clone",
            site=site,
            target_site=site,
            db=db,
            inst=state["instances"][str(site.id)],
            state=state,
            linux_user=linux_user,
            site_root=site_root,
            wp_dir=live_wp,
            php_ver="8.3",
            target_linux_user=linux_user,
            target_site_root=site_root,
            target_wp_dir=stg_wp,
            target_subpath="staging",
            sync_files=True,
            sync_database=True,
            src_cfg_text=live_wp_config,
            src_db_name=live_db_name,
            src_prefix="wp_",
            set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
            force_new_db=True,
            exclude_rel_paths=["staging"],
            update_target_instance=False,
        )
        stg_db_name = clone_res["db_name"]
        stg_db_user = clone_res["db_user"]
        assert stg_db_name and stg_db_name != live_db_name

        # Z2: Staging directory & files were created and extracted cleanly
        assert (stg_wp / "index.php").is_file()
        assert (stg_wp / "wp-config.php").is_file()
        # P3-1: Nested wp-content/plugins/foo/staging/keep.php MUST exist, while recursive staging/staging MUST NOT
        assert (stg_wp / "wp-content" / "plugins" / "foo" / "staging" / "keep.php").is_file()
        assert not (stg_wp / "staging").exists()
        # Z1: Staging wp-config stripped all Redis keys/salt and deleted object-cache.php
        stg_cfg_text = (stg_wp / "wp-config.php").read_text(encoding="utf-8")
        assert f"define('DB_NAME', '{stg_db_name}')" in stg_cfg_text
        assert "WP_REDIS_PREFIX" not in stg_cfg_text
        assert "WP_CACHE_KEY_SALT" not in stg_cfg_text
        assert live_prefix not in stg_cfg_text
        assert not (stg_wp / "wp-content" / "object-cache.php").exists()
        # Live MariaDB staging DB received cloned rows with updated staging siteurl
        assert _query_db(stg_db_name, "SELECT option_value FROM wp_options WHERE option_name='siteurl';") == f"http://{domain}/staging"

        # Z7: Rendered vhost contains /staging/ front-controller location and passes LIVE nginx -t
        vhost_file = nginx_dir / f"{domain}.conf"
        assert vhost_file.is_file()
        vhost_text = vhost_file.read_text(encoding="utf-8")
        assert "location /staging/ {" in vhost_text
        assert "try_files $uri $uri/ /staging/index.php?$query_string;" in vhost_text
        import shutil

        for inc in ("fastcgi_params", "proxy_params", "mime.types"):
            src_inc = Path("/etc/nginx") / inc
            if src_inc.is_file():
                shutil.copy(src_inc, tmp_path / inc)
        cache_dir = tmp_path / "nginx-cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        # Ensure custom include file exists for nginx -t
        custom_inc = Path(nginx.custom_include_path(domain))
        assert custom_inc.exists(), f"Expected CI setup to create {custom_inc}"
        # Unprivileged `spanel` user cannot bind port 80 during `nginx -t`; bind high port 18080
        # while validating the exact rendered vhost directives verbatim.
        vhost_test_file = tmp_path / f"{domain}.test.conf"
        vhost_test_file.write_text(
            vhost_text.replace("listen 80;", "listen 18080;").replace("listen [::]:80;", "listen [::]:18080;"),
            encoding="utf-8",
        )
        test_nginx_conf = tmp_path / "nginx-test.conf"
        test_nginx_conf.write_text(
            f"""
            worker_processes 1;
            pid {tmp_path}/nginx.pid;
            events {{ worker_connections 64; }}
            http {{
                include /etc/nginx/mime.types;
                default_type application/octet-stream;
                fastcgi_cache_path {cache_dir} levels=1:2 keys_zone=SPANEL_FASTCGI:16m inactive=1h max_size=256m use_temp_path=off;
                map $upstream_http_permissions_policy $spanel_pp_camera {{ default "camera=()"; ~*camera= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_microphone {{ default "microphone=()"; ~*microphone= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_geolocation {{ default "geolocation=()"; ~*geolocation= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_payment {{ default "payment=()"; ~*payment= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_usb {{ default "usb=()"; ~*usb= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_bluetooth {{ default "bluetooth=()"; ~*bluetooth= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_magnetometer {{ default "magnetometer=()"; ~*magnetometer= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_gyroscope {{ default "gyroscope=()"; ~*gyroscope= ""; }}
                map $upstream_http_permissions_policy $spanel_pp_accelerometer {{ default "accelerometer=()"; ~*accelerometer= ""; }}
                include {vhost_test_file};
            }}
            """,
            encoding="utf-8",
        )
        nt = subprocess.run(
            ["nginx", "-t", "-e", str(tmp_path / "nginx-err.log"), "-c", str(test_nginx_conf)],
            capture_output=True,
            text=True,
            check=False,
        )
        assert nt.returncode == 0, f"Live nginx -t failed:\n{nt.stdout}\n{nt.stderr}"

        # 2) LIVE PUSH-TO-LIVE (FILES-ONLY: Z3 + Z1)
        wordpress_live.write_wp_file_text(linux_user, site_root, stg_wp, "pushed-from-staging.txt", "v2-staging-file", "0644")
        wordpress_live.execute_live_clone_or_sync(
            act="sync",
            site=site,
            target_site=site,
            db=db,
            inst=state["instances"][str(site.id)],
            state=state,
            linux_user=linux_user,
            site_root=site_root,
            wp_dir=stg_wp,
            php_ver="8.3",
            target_linux_user=linux_user,
            target_site_root=site_root,
            target_wp_dir=live_wp,
            target_subpath="",
            sync_files=True,
            sync_database=False,
            src_cfg_text=stg_cfg_text,
            src_db_name=stg_db_name,
            src_prefix="wp_",
            set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
            target_db_name_override=live_db_name,
            source_url_override=f"http://{domain}/staging",
            update_target_instance=False,
        )
        assert (live_wp / "pushed-from-staging.txt").read_text(encoding="utf-8") == "v2-staging-file"
        live_cfg_after_files_push = (live_wp / "wp-config.php").read_text(encoding="utf-8")
        # Z3: Live DB credentials preserved
        assert f"define('DB_NAME', '{live_db_name}')" in live_cfg_after_files_push
        assert f"define('DB_USER', '{live_db_user}')" in live_cfg_after_files_push
        # Z1: Live Redis block & drop-in preserved
        assert live_prefix in live_cfg_after_files_push
        assert (live_wp / "wp-content" / "object-cache.php").is_file()

        # 3) LIVE PUSH-TO-LIVE (FULL FILES + DB)
        mariadb._run_sql(
            f"USE `{stg_db_name}`; UPDATE wp_options SET option_value='Staging Updated Shop' WHERE option_name='blogname';\n"
        )
        wordpress_live.execute_live_clone_or_sync(
            act="sync",
            site=site,
            target_site=site,
            db=db,
            inst=state["instances"][str(site.id)],
            state=state,
            linux_user=linux_user,
            site_root=site_root,
            wp_dir=stg_wp,
            php_ver="8.3",
            target_linux_user=linux_user,
            target_site_root=site_root,
            target_wp_dir=live_wp,
            target_subpath="",
            sync_files=True,
            sync_database=True,
            src_cfg_text=stg_cfg_text,
            src_db_name=stg_db_name,
            src_prefix="wp_",
            set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
            target_db_name_override=live_db_name,
            source_url_override=f"http://{domain}/staging",
            update_target_instance=False,
        )
        assert _query_db(live_db_name, "SELECT option_value FROM wp_options WHERE option_name='blogname';") == "Staging Updated Shop"
        assert _query_db(live_db_name, "SELECT option_value FROM wp_options WHERE option_name='siteurl';") == f"http://{domain}"

        # 4) LIVE DELETE STAGING (rm-site + drop staging DB + vhost cleanup)
        wordpress_live.purge_wp_directory(linux_user, site_root, stg_wp, recreate_empty_docroot=False)
        assert not stg_wp.exists()
        assert wordpress_live.drop_staging_database(
            db,
            owner_id=owner.id,
            staging_db_name=stg_db_name,
            live_db_name=live_db_name,
            fallback_db_user=stg_db_user,
        ) is True
        # Live DB MUST still exist and be intact; staging DB MUST be gone
        assert _query_db(live_db_name, "SELECT option_value FROM wp_options WHERE option_name='blogname';") == "Staging Updated Shop"
        dbs_out = subprocess.run(["mysql", "-N", "-B", "-e", "SHOW DATABASES;"], capture_output=True, text=True, check=True).stdout
        assert stg_db_name not in dbs_out.splitlines()
        stg_db_name = ""

        # Z7 cleanup: vhost rewrite with wp_staging_subpaths=[] removes location /staging/
        from app.api.websites import _rewrite_website_vhost

        _rewrite_website_vhost(site, wp_staging_subpaths=[])
        vhost_after_del = vhost_file.read_text(encoding="utf-8")
        assert "location /staging/" not in vhost_after_del
    finally:
        db.close()
        if stg_db_name:
            try:
                mariadb.drop_database(stg_db_name, stg_db_user or stg_db_name)
            except Exception:
                pass
        try:
            mariadb.drop_database(live_db_name, live_db_user)
        except Exception:
            pass
