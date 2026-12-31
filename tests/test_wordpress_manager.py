"""Comprehensive regression & behavioral tests for the WordPress Manager overhaul (v1.0.8)."""
import asyncio
import io
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.api import wordpress_manager
from app.core.config import settings
from app.core.database import Base
from app.models.entities import DatabaseAccount, User, Website
from app.services import cron, mariadb, nginx, teardown, wordpress, wordpress_live


def _make_db():
    test_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=test_engine)
    SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    return SessionLocal(), test_engine


def _seed_wp_files(wp_dir: Path, db_name: str = "shostc_wp1", db_user: str = "shostc_u1", table_prefix: str = "wp_sp_"):
    (wp_dir / "wp-includes").mkdir(parents=True, exist_ok=True)
    (wp_dir / "wp-content" / "plugins").mkdir(parents=True, exist_ok=True)
    (wp_dir / "wp-content" / "themes" / "twentytwentyfive").mkdir(parents=True, exist_ok=True)
    (wp_dir / "wp-includes" / "version.php").write_text(
        "<?php\n$wp_version = '6.7.2';\n",
        encoding="utf-8",
    )
    (wp_dir / "wp-config.php").write_text(
        "<?php\n"
        f"define( 'DB_NAME', '{db_name}' );\n"
        f"define( 'DB_USER', '{db_user}' );\n"
        "define( 'DB_PASSWORD', 'SecretPass123!' );\n"
        "define( 'DB_HOST', 'localhost' );\n"
        f"$table_prefix = '{table_prefix}';\n"
        "require_once ABSPATH . 'wp-settings.php';\n",
        encoding="utf-8",
    )
    (wp_dir / "wp-content" / "themes" / "twentytwentyfive" / "style.css").write_text(
        "/*\nTheme Name: Twenty Twenty-Five\nVersion: 1.1\n*/\n",
        encoding="utf-8",
    )


def _make_fake_privileged(fastcgi_clears: list):
    """Simulate spanel-helper filesystem commands accurately on local disk."""

    def fake_privileged(command_key: str, *, helper_args=None, fallback=None, check=True, input=None, **kwargs):
        args = list(helper_args or [])
        if command_key == "site-file-write":
            # args: [linux_user, site_root, rel_path, mode]
            site_root = Path(args[1])
            rel_path = args[2]
            target = site_root / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(input if input is not None else "", encoding="utf-8")
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command_key == "site-file-read":
            site_root = Path(args[1])
            rel_path = args[2]
            target = site_root / rel_path
            if not target.is_file():
                return SimpleNamespace(returncode=1, stdout="", stderr="not found")
            return SimpleNamespace(returncode=0, stdout=target.read_text(encoding="utf-8"), stderr="")
        if command_key == "site-file-install":
            # args: [linux_user, site_root, rel_to_root, tmp_upload]
            site_root = Path(args[1])
            rel_path = args[2]
            src_tmp = Path(args[3])
            target = site_root / rel_path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(src_tmp.read_bytes())
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command_key == "rm-site":
            # args: [linux_user, site_root, target_path]
            target = Path(args[2] if len(args) >= 3 else args[0])
            if target.is_dir() and not target.is_symlink():
                shutil.rmtree(target)
            elif target.exists() or target.is_symlink():
                target.unlink(missing_ok=True)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command_key == "site-document-root-ensure":
            # args: [linux_user, site_root, rel_dir]
            site_root = Path(args[1])
            rel_dir = args[2]
            doc_root = site_root / rel_dir
            doc_root.mkdir(parents=True, exist_ok=True)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command_key == "fastcgi-cache-clear":
            fastcgi_clears.append(True)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if command_key == "terminal-exec":
            # args: [linux_user, site_root, subcmd, ...]
            if len(args) >= 4 and args[2] == "cat":
                target = Path(args[1]) / args[3]
                if not target.is_file():
                    return SimpleNamespace(returncode=1, stdout="", stderr="not found")
                return SimpleNamespace(returncode=0, stdout=target.read_text(encoding="utf-8"), stderr="")
            if len(args) >= 4 and args[2] == "stat":
                target = Path(args[1]) / args[-1]
                if not target.exists():
                    return SimpleNamespace(returncode=1, stdout="", stderr="not found")
                return SimpleNamespace(returncode=0, stdout="640\n", stderr="")
            return SimpleNamespace(returncode=0, stdout="640\n", stderr="")
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    return fake_privileged


def test_static_zero_panel_unlink_and_frontend_contract():
    api_src = (REPO_ROOT / "backend" / "app" / "api" / "wordpress_manager.py").read_text(encoding="utf-8")
    assert ".unlink(" not in api_src, "wordpress_manager.py must not call Path.unlink() directly on tenant files"

    fe_src = (REPO_ROOT / "frontend" / "src" / "pages" / "WordPressManager.jsx").read_text(encoding="utf-8")
    for required_token in (
        "useMemo",
        "openRemoveModal",
        "handleConfirmRemoveInstances",
        "removeDropDb",
        "openMaintenanceSetupModal",
        "handleUploadMaintenanceBackground",
        "/maintenance-background",
        "MAINTENANCE_PRESET_OPTIONS",
        "checksumResultModal",
        "applySetModal",
        "searchReplaceOutput",
    ):
        assert required_token in fe_src, f"Missing expected frontend symbol/feature in WordPressManager.jsx: {required_token}"


def test_detach_vs_remove_and_scan_no_resurrection_live_mode():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_file = tmp / "wordpress_toolkit.json"
        home_base = tmp / "home"
        site_root = home_base / "shostc" / "shost.com.vn"
        wp_dir = site_root / "public_html"
        snap_dir = site_root / "wp-snapshots"
        snap_dir.mkdir(parents=True, exist_ok=True)
        (snap_dir / "snap-old.tar.gz").write_bytes(b"dummy-snapshot")
        _seed_wp_files(wp_dir, db_name="shostc_wp_live", db_user="shostc_u_live")

        db, test_engine = _make_db()
        owner = User(
            username="shostc",
            email="shostc@shost.com.vn",
            hashed_password="x",
            role="user",
            is_active=True,
        )
        db.add(owner)
        db.commit()

        site = Website(
            domain="shost.com.vn",
            root_path=str(site_root),
            document_root="public_html",
            linux_user="shostc",
            php_version="8.4",
            app_type="wordpress",
            nginx_rewrite_mode="front_controller",
            ssl_enabled=True,
            owner_id=owner.id,
        )
        db.add(site)
        db.commit()

        db_acc = DatabaseAccount(
            db_name="shostc_wp_live",
            db_user="shostc_u_live",
            db_password="x",
            owner_id=owner.id,
            website_id=None,  # Even when scanned / not linked via website_id!
        )
        db.add(db_acc)
        db.commit()

        fastcgi_clears = []
        fake_priv = _make_fake_privileged(fastcgi_clears)
        dropped_dbs = []
        vhost_writes = []

        orig_dry = settings.command_dry_run
        settings.command_dry_run = False
        try:
            with (
                patch.object(wordpress_live, "engine", test_engine),
                patch.object(wordpress_live, "toolkit_state_path", return_value=state_file),
                patch.object(wordpress_manager.site_users, "HOME_ROOT", home_base),
                patch.object(wordpress_live.shell, "privileged", side_effect=fake_priv),
                patch.object(wordpress_manager.shell, "privileged", side_effect=fake_priv),
                patch.object(
                    wordpress_manager,
                    "_run_wp_cli",
                    return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
                ),
                patch.object(
                    wordpress_live,
                    "query_wp_db_live_meta",
                    return_value={"site_title": "SHOST Live", "admin_user": "wpadmin", "admin_email": "admin@shost.com.vn"},
                ),
                patch.object(mariadb, "drop_database", side_effect=lambda d, u: dropped_dbs.append((d, u))),
                patch("app.api.websites._rewrite_website_vhost", side_effect=lambda *a, **kw: vhost_writes.append((a, kw))),
            ):
                # 1. Initial Scan discovers the WordPress site on disk
                scan1 = wordpress_manager.scan_wp_instances(db=db, current_user=owner)
                assert scan1["discovered"] == 1
                listed1 = wordpress_manager.list_wp_instances(db=db, current_user=owner)
                assert len(listed1["instances"]) == 1

                # 2. Detach ONLY hides from WordPress Manager; files & DB stay intact, and Scan re-discovers it
                wordpress_manager.detach_wp_instance(website_id=site.id, db=db, current_user=owner)
                assert len(wordpress_manager.list_wp_instances(db=db, current_user=owner)["instances"]) == 0
                assert (wp_dir / "wp-config.php").is_file(), "Detach must NOT delete wp-config.php"
                assert db.query(DatabaseAccount).filter_by(db_name="shostc_wp_live").first() is not None

                scan2 = wordpress_manager.scan_wp_instances(db=db, current_user=owner)
                assert scan2["discovered"] == 1
                assert len(wordpress_manager.list_wp_instances(db=db, current_user=owner)["instances"]) == 1

                # 3. Remove (default drop_database=True) wipes public_html + wp-snapshots AND drops MySQL Database!
                rem_res = wordpress_manager.remove_wp_instance(
                    website_id=site.id,
                    drop_database=True,
                    db=db,
                    current_user=owner,
                )
                assert rem_res["dropped_database"] == "shostc_wp_live"
                assert dropped_dbs == [("shostc_wp_live", "shostc_u_live")]
                assert db.query(DatabaseAccount).filter_by(db_name="shostc_wp_live").first() is None
                assert not (wp_dir / "wp-config.php").exists(), "Remove must delete WordPress source files in public_html"
                assert not (wp_dir / "wp-includes").exists(), "Remove must delete wp-includes"
                assert wp_dir.is_dir(), "Empty public_html directory must be recreated cleanly for the domain"
                assert not snap_dir.exists(), "wp-snapshots directory must be purged on root WP removal"
                db.refresh(site)
                assert site.app_type == "php"
                assert site.nginx_rewrite_mode == "none"
                assert len(vhost_writes) >= 1
                assert len(fastcgi_clears) >= 1

                # 4. Subsequent Scan MUST NOT resurrect the deleted instance!
                scan3 = wordpress_manager.scan_wp_instances(db=db, current_user=owner)
                assert scan3["discovered"] == 0, f"Deleted instance resurrected on Scan: {scan3}"
                assert wordpress_manager.list_wp_instances(db=db, current_user=owner)["instances"] == []

                # 5. Subpath removal (/blog) with drop_database=False deletes ONLY public_html/blog, keeping root files & DB
                (wp_dir / "landing.html").write_text("<h1>Root Landing</h1>", encoding="utf-8")
                blog_dir = wp_dir / "blog"
                _seed_wp_files(blog_dir, db_name="shostc_wp_blog", db_user="shostc_u_blog")
                blog_db = DatabaseAccount(
                    db_name="shostc_wp_blog",
                    db_user="shostc_u_blog",
                    db_password="x",
                    owner_id=owner.id,
                )
                db.add(blog_db)
                db.commit()
                st = wordpress_live.load_toolkit_state_safe()
                st.setdefault("instances", {})[str(site.id)] = {"installed": True, "subpath": "/blog"}
                wordpress_live.save_toolkit_state_safe(st)

                rem_sub = wordpress_manager.remove_wp_instance(
                    website_id=site.id,
                    drop_database=False,
                    db=db,
                    current_user=owner,
                )
                assert rem_sub["dropped_database"] is None
                assert not blog_dir.exists(), "Subpath /blog directory must be completely removed"
                assert (wp_dir / "landing.html").is_file(), "Root landing.html outside /blog must remain intact"
                assert db.query(DatabaseAccount).filter_by(db_name="shostc_wp_blog").first() is not None
        finally:
            settings.command_dry_run = orig_dry
            db.close()
            test_engine.dispose()


def test_maintenance_mode_custom_message_background_upload_and_sso_bypass():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_file = tmp / "wordpress_toolkit.json"
        home_base = tmp / "home"
        site_root = home_base / "shostc" / "shost.com.vn"
        wp_dir = site_root / "public_html"
        _seed_wp_files(wp_dir)

        db, test_engine = _make_db()
        owner = User(
            username="shostc",
            email="shostc@shost.com.vn",
            hashed_password="x",
            role="user",
            is_active=True,
        )
        db.add(owner)
        db.commit()

        site = Website(
            domain="shost.com.vn",
            root_path=str(site_root),
            document_root="public_html",
            linux_user="shostc",
            php_version="8.4",
            app_type="wordpress",
            ssl_enabled=True,
            owner_id=owner.id,
        )
        db.add(site)
        db.commit()

        fastcgi_clears = []
        fake_priv = _make_fake_privileged(fastcgi_clears)

        orig_dry = settings.command_dry_run
        settings.command_dry_run = False
        try:
            with (
                patch.object(wordpress_live, "engine", test_engine),
                patch.object(wordpress_live, "toolkit_state_path", return_value=state_file),
                patch.object(wordpress_manager.site_users, "HOME_ROOT", home_base),
                patch.object(wordpress_live.shell, "privileged", side_effect=fake_priv),
                patch.object(wordpress_manager.shell, "privileged", side_effect=fake_priv),
                patch.object(
                    wordpress_manager,
                    "_run_wp_cli",
                    return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
                ),
                patch.object(
                    wordpress_live,
                    "query_wp_db_live_meta",
                    return_value={"site_title": "SHOST Portal", "admin_user": "wpadmin", "admin_email": "admin@shost.com.vn"},
                ),
            ):
                # 1. Enable Maintenance Mode with custom title, multi-line message + XSS attempt, and preset
                custom_title = "Nâng cấp hạ tầng Cloud NVMe"
                custom_msg = "Hệ thống đang nâng cấp máy chủ định kỳ.\nQuay lại lúc 22:00! <script>alert(1)</script>"
                res_on = wordpress_manager.update_wp_toggles(
                    website_id=site.id,
                    payload=wordpress_manager.WpTogglesPayload(
                        maintenance_mode=True,
                        maintenance_title=custom_title,
                        maintenance_message=custom_msg,
                        maintenance_bg_preset="midnight_nebula",
                        maintenance_bg_overlay=65,
                    ),
                    db=db,
                    current_user=owner,
                )
                assert res_on["instance"]["toggles"]["maintenance_mode"] is True
                assert res_on["instance"]["maintenance_title"] == custom_title
                assert res_on["instance"]["maintenance_message"] == custom_msg
                assert res_on["instance"]["maintenance_bg_preset"] == "midnight_nebula"
                assert res_on["instance"]["maintenance_bg_overlay"] == 65

                dropin_php = (wp_dir / "wp-content" / "maintenance.php").read_text(encoding="utf-8")
                assert "503 Service Unavailable" in dropin_php
                assert "Retry-After: 3600" in dropin_php
                assert "Nâng cấp hạ tầng Cloud NVMe" in dropin_php
                assert "Hệ thống đang nâng cấp máy chủ định kỳ.<br>" in dropin_php
                assert "&lt;script&gt;alert(1)&lt;/script&gt;" in dropin_php
                assert "<script>alert(1)</script>" not in dropin_php
                assert "#1e1b4b" in dropin_php and "#3b0764" in dropin_php  # midnight_nebula gradient

                dot_maint = (wp_dir / ".maintenance").read_text(encoding="utf-8")
                assert "$upgrading = $__spanel_bypass ? 0 : time();" in dot_maint
                assert "spanel_maint_bypass" in dot_maint
                assert (wp_dir / "wp-content" / "mu-plugins" / "spanel-maintenance-bypass.php").is_file()
                assert len(fastcgi_clears) >= 1

                # 2. Disguised PHP upload MUST be rejected with HTTP 400
                bad_upload = UploadFile(filename="evil.png", file=io.BytesIO(b"<?php system($_GET['x']); ?>"))
                try:
                    asyncio.run(
                        wordpress_manager.upload_wp_maintenance_background(
                            website_id=site.id,
                            file=bad_upload,
                            db=db,
                            current_user=owner,
                        )
                    )
                    raise AssertionError("Expected HTTPException(400) for disguised PHP upload")
                except HTTPException as exc:
                    assert exc.status_code == 400

                # 3. Valid PNG magic-byte upload succeeds, installs into wp-content/maintenance-assets/, and updates maintenance.php
                png_bytes = b"\x89PNG\r\n\x1a\n" + b"\x00" * 128
                good_upload = UploadFile(filename="banner.png", file=io.BytesIO(png_bytes))
                up_res = asyncio.run(
                    wordpress_manager.upload_wp_maintenance_background(
                        website_id=site.id,
                        file=good_upload,
                        db=db,
                        current_user=owner,
                    )
                )
                bg_url = up_res["bg_url"]
                assert bg_url.startswith("/wp-content/maintenance-assets/maintenance-bg-") and bg_url.endswith(".png")
                installed_asset = wp_dir / bg_url.lstrip("/")
                assert installed_asset.is_file()
                assert installed_asset.read_bytes() == png_bytes

                dropin_with_bg = (wp_dir / "wp-content" / "maintenance.php").read_text(encoding="utf-8")
                assert bg_url in dropin_with_bg
                assert "rgba(15, 23, 42, 0.65)" in dropin_with_bg

                # 4. 1-Click SSO login embeds matching spanel_maint_bypass HMAC cookie so Admin bypasses maintenance!
                sso_res = wordpress_manager.create_wp_sso_login(website_id=site.id, db=db, current_user=owner)
                assert "spanel_sso=" in sso_res["sso_url"]
                sso_php = (wp_dir / "wp-content" / "mu-plugins" / "spanel-sso-login.php").read_text(encoding="utf-8")
                st_now = wordpress_live.load_toolkit_state_safe()
                secret_hex = st_now["instances"][str(site.id)]["maintenance_bypass_secret"]
                expected_sig = wordpress_live.maintenance_bypass_token_for_secret(secret_hex)
                assert expected_sig in sso_php
                assert "spanel_maint_bypass" in sso_php

                # 5. Delete background image & turn OFF maintenance mode -> cleans .maintenance & bypass mu-plugin, preserves custom text
                wordpress_manager.delete_wp_maintenance_background(website_id=site.id, db=db, current_user=owner)
                assert not installed_asset.exists()

                res_off = wordpress_manager.update_wp_toggles(
                    website_id=site.id,
                    payload=wordpress_manager.WpTogglesPayload(maintenance_mode=False),
                    db=db,
                    current_user=owner,
                )
                assert res_off["instance"]["toggles"]["maintenance_mode"] is False
                assert not (wp_dir / ".maintenance").exists()
                assert not (wp_dir / "wp-content" / "mu-plugins" / "spanel-maintenance-bypass.php").exists()
                assert res_off["instance"]["maintenance_message"] == custom_msg
        finally:
            settings.command_dry_run = orig_dry
            db.close()
            test_engine.dispose()


def test_admin_password_reset_stdin_and_subpath_install():
    captured = []

    def fake_priv(command_key: str, *, helper_args=None, fallback=None, check=True, input=None, **kwargs):
        captured.append((command_key, list(helper_args or []), input))
        return SimpleNamespace(returncode=0, stdout="Success\n", stderr="")

    orig_dry = settings.command_dry_run
    settings.command_dry_run = False
    try:
        with patch.object(wordpress.shell, "privileged", side_effect=fake_priv):
            wordpress.reset_admin_password(
                "/home/shostc/shost.com.vn/public_html",
                "wpadmin",
                "NewSuperStrong#2026",
                linux_user="shostc",
                php_version="8.4",
            )
            assert len(captured) == 1
            cmd_key, cmd_args, stdin_text = captured[0]
            assert cmd_key == "wp-site"
            assert "--prompt=user_pass" in cmd_args
            assert not any("user_pass=/dev/stdin" in a for a in cmd_args), "Must NEVER pass literal /dev/stdin as password"
            assert not any("NewSuperStrong#2026" in a for a in cmd_args), "Password must NEVER leak in process argv"
            assert stdin_text == "NewSuperStrong#2026\n"

            # Reject newline injection or short password
            for bad_pw in ("short123", "ValidLength12\ninjected"):
                try:
                    wordpress.reset_admin_password(
                        "/home/shostc/shost.com.vn/public_html",
                        "wpadmin",
                        bad_pw,
                        linux_user="shostc",
                        php_version="8.4",
                    )
                    raise AssertionError(f"Expected ValueError for bad password {bad_pw!r}")
                except ValueError:
                    pass

            # Verify subpath install targets public_html/blog with https://domain/blog URL
            captured.clear()
            wordpress.install_wordpress(
                domain="shost.com.vn",
                db={
                    "db_name": "shostc_wp_blog",
                    "db_user": "shostc_u_blog",
                    "db_password": "StrongDbPass#2026",
                },
                title="SHOST Blog",
                admin_user="wpadmin",
                admin_password="StrongAdmin#2026",
                admin_email="admin@shost.com.vn",
                php_version="8.4",
                linux_user="shostc",
                root_path="/home/shostc/shost.com.vn",
                subpath="/blog",
                ssl_enabled=True,
            )
            core_install_calls = [c for c in captured if c[0] == "wp-site" and "install" in c[1] and "core" in c[1]]
            assert len(core_install_calls) == 1
            _, install_argv, install_stdin = core_install_calls[0]
            assert "--url=https://shost.com.vn/blog" in install_argv
            assert any("public_html/blog" in a.replace("\\", "/") for a in install_argv)
            assert "--prompt=admin_password" in install_argv
            assert not any("StrongAdmin#2026" in a for a in install_argv)
            assert install_stdin == "StrongAdmin#2026\n"
    finally:
        settings.command_dry_run = orig_dry


def test_wp_cron_sync_checksums_security_revert_and_clone_self_guard():
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_file = tmp / "wordpress_toolkit.json"
        home_base = tmp / "home"
        site_root = home_base / "shostc" / "shost.com.vn"
        wp_dir = site_root / "public_html"
        _seed_wp_files(wp_dir)

        db, test_engine = _make_db()
        owner = User(
            username="shostc",
            email="shostc@shost.com.vn",
            hashed_password="x",
            role="user",
            is_active=True,
        )
        db.add(owner)
        db.commit()

        site = Website(
            domain="shost.com.vn",
            root_path=str(site_root),
            document_root="public_html",
            linux_user="shostc",
            php_version="8.4",
            app_type="wordpress",
            ssl_enabled=True,
            owner_id=owner.id,
        )
        db.add(site)
        db.commit()

        fastcgi_clears = []
        fake_priv = _make_fake_privileged(fastcgi_clears)
        cron_store: list[dict] = []

        def fake_list_cron(domain, cron_user="www-data"):
            return [{"index": idx, **e} for idx, e in enumerate(cron_store) if e["domain"] == domain]

        def fake_add_cron(website, schedule, command):
            entry = {"domain": website.domain, "schedule": schedule, "command": command}
            cron_store.append(entry)
            return f"{schedule} {command}"

        def fake_delete_cron(domain, index, cron_user="www-data"):
            domain_items = [i for i, e in enumerate(cron_store) if e["domain"] == domain]
            if 0 <= index < len(domain_items):
                cron_store.pop(domain_items[index])

        orig_dry = settings.command_dry_run
        settings.command_dry_run = False
        try:
            with (
                patch.object(wordpress_live, "engine", test_engine),
                patch.object(wordpress_live, "toolkit_state_path", return_value=state_file),
                patch.object(wordpress_manager.site_users, "HOME_ROOT", home_base),
                patch.object(wordpress_live.shell, "privileged", side_effect=fake_priv),
                patch.object(wordpress_manager.shell, "privileged", side_effect=fake_priv),
                patch.object(cron, "list_cron_entries", side_effect=fake_list_cron),
                patch.object(cron, "add_cron", side_effect=fake_add_cron),
                patch.object(cron, "delete_cron", side_effect=fake_delete_cron),
                patch.object(
                    wordpress_live,
                    "query_wp_db_live_meta",
                    return_value={"site_title": "SHOST", "admin_user": "quangadmin", "admin_email": "q@shost.com.vn"},
                ),
            ):
                # 1. Toggling disable_wp_cron=True registers a real 15m system cron job; False removes it
                wordpress_manager.update_wp_toggles(
                    website_id=site.id,
                    payload=wordpress_manager.WpTogglesPayload(disable_wp_cron=True),
                    db=db,
                    current_user=owner,
                )
                assert len(cron_store) == 1
                assert cron_store[0]["schedule"] == "*/15 * * * *"
                assert "cron event run --due-now" in cron_store[0]["command"]

                wordpress_manager.update_wp_toggles(
                    website_id=site.id,
                    payload=wordpress_manager.WpTogglesPayload(disable_wp_cron=False),
                    db=db,
                    current_user=owner,
                )
                assert cron_store == []

                # 2. verify_checksums reports verified=False & ok=False when WP-CLI returns non-zero
                with patch.object(
                    wordpress_manager,
                    "_run_wp_cli",
                    return_value=SimpleNamespace(
                        returncode=1,
                        stdout="",
                        stderr="Warning: File doesn't verify against checksum: wp-login.php",
                    ),
                ):
                    chk_res = wordpress_manager.apply_wp_security(
                        website_id=site.id,
                        payload=wordpress_manager.WpSecurityActionPayload(action="verify_checksums"),
                        db=db,
                        current_user=owner,
                    )
                    assert chk_res["ok"] is False
                    assert chk_res["verified"] is False
                    assert "wp-login.php" in chk_res["output"]

                # 3. Reverting no_default_admin_user MUST NOT clobber custom username 'quangadmin' into 'admin'
                rename_calls = []
                with (
                    patch.object(
                        wordpress_manager,
                        "_run_wp_cli",
                        return_value=SimpleNamespace(returncode=0, stdout="", stderr=""),
                    ),
                    patch.object(
                        wordpress_live,
                        "rename_wp_admin_user_direct",
                        side_effect=lambda *a, **kw: rename_calls.append((a, kw)) or True,
                    ),
                ):
                    wordpress_manager.apply_wp_security(
                        website_id=site.id,
                        payload=wordpress_manager.WpSecurityActionPayload(
                            action="revert",
                            check_ids=["no_default_admin_user"],
                        ),
                        db=db,
                        current_user=owner,
                    )
                    assert rename_calls == [], "Must NOT rename custom admin 'quangadmin' back to weak 'admin'!"

                # 4. Clone/Sync onto identical website + subpath MUST be blocked with HTTP 400
                try:
                    wordpress_manager.execute_wp_tool(
                        website_id=site.id,
                        payload=wordpress_manager.WpToolsActionPayload(
                            action="clone",
                            target_website_id=site.id,
                            target_subpath="",
                            sync_files=True,
                            sync_database=True,
                        ),
                        db=db,
                        current_user=owner,
                    )
                    raise AssertionError("Expected HTTPException(400) for self-cloning onto identical path")
                except HTTPException as exc:
                    assert exc.status_code == 400
        finally:
            settings.command_dry_run = orig_dry
            db.close()
            test_engine.dispose()


class WordPressManagerOverhaulTests(unittest.TestCase):
    def test_1_static_zero_panel_unlink_and_frontend_contract(self):
        test_static_zero_panel_unlink_and_frontend_contract()

    def test_2_detach_vs_remove_and_scan_no_resurrection_live_mode(self):
        test_detach_vs_remove_and_scan_no_resurrection_live_mode()

    def test_3_maintenance_mode_custom_message_background_upload_and_sso_bypass(self):
        test_maintenance_mode_custom_message_background_upload_and_sso_bypass()

    def test_4_admin_password_reset_stdin_and_subpath_install(self):
        test_admin_password_reset_stdin_and_subpath_install()

    def test_5_wp_cron_sync_checksums_security_revert_and_clone_self_guard(self):
        test_wp_cron_sync_checksums_security_revert_and_clone_self_guard()

    def test_6_asgi_router_contextvar_lifecycle_no_500(self):
        import asyncio
        from unittest.mock import MagicMock
        from fastapi import FastAPI

        admin_user = SimpleNamespace(id=1, username="admin", role="admin")
        end_user = SimpleNamespace(id=2, username="shostc", role="end_user", package=None, website_limit=5, subdomain_limit=5, database_limit=5)
        active_user = [admin_user]

        db = MagicMock()
        db.query.return_value.filter.return_value.order_by.return_value.all.return_value = []
        db.query.return_value.filter.return_value.all.return_value = []
        db.query.return_value.filter.return_value.count.return_value = 0

        app = FastAPI()
        app.include_router(wordpress_manager.router, prefix="/api")
        app.dependency_overrides[wordpress_manager.get_current_user] = lambda: active_user[0]
        app.dependency_overrides[wordpress_manager.get_db] = lambda: db

        async def _call(headers=None):
            hdrs = [(k.lower().encode("latin-1"), v.encode("latin-1")) for k, v in (headers or {}).items()]
            scope = {
                "type": "http",
                "asgi": {"version": "3.0"},
                "http_version": "1.1",
                "method": "GET",
                "scheme": "http",
                "path": "/api/wordpress-manager/instances",
                "raw_path": b"/api/wordpress-manager/instances",
                "query_string": b"",
                "headers": hdrs,
                "client": ("127.0.0.1", 50000),
                "server": ("127.0.0.1", 8000),
            }
            sent = False
            status_holder = [0]

            async def _recv():
                nonlocal sent
                if not sent:
                    sent = True
                    return {"type": "http.request", "body": b"", "more_body": False}
                return {"type": "http.disconnect"}

            async def _send(msg):
                if msg["type"] == "http.response.start":
                    status_holder[0] = msg["status"]

            await app(scope, _recv, _send)
            return status_holder[0]

        with patch.object(wordpress_manager, "_load_toolkit_state", return_value={"instances": {}}), \
                patch.object(wordpress_manager, "_load_laravel_state_readonly", return_value={"instances": {}}):
            self.assertEqual(asyncio.run(_call()), 403)
            self.assertEqual(asyncio.run(_call({"X-Access-Role": "user"})), 200)
            active_user[0] = end_user
            self.assertEqual(asyncio.run(_call()), 200)

    def test_7_fast_instance_list_cache_and_no_missing_file_subprocesses(self):
        test_fast_instance_list_cache_and_no_missing_file_subprocesses()


def test_fast_instance_list_cache_and_no_missing_file_subprocesses():
    fe_src = (REPO_ROOT / "frontend" / "src" / "pages" / "WordPressManager.jsx").read_text(encoding="utf-8")
    for token in (
        "_wpToolkitSessionCache",
        "WP_TOOLKIT_CACHE_SOFT_TTL_MS",
        "buildWebsitesSignature",
        "invalidateWordPressToolkitCache",
        "/wordpress-manager/instances?refresh=1",
    ):
        assert token in fe_src, f"Missing {token} in WordPressManager.jsx"

    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        state_file = tmp / "wordpress_toolkit.json"
        home_base = tmp / "home"
        site_root = home_base / "shostc" / "shost.com.vn"
        wp_dir = site_root / "public_html"
        _seed_wp_files(wp_dir, db_name="shostc_wp_fast", db_user="shostc_u_fast")
        (wp_dir / "wp-content" / "plugins" / "classic-editor").mkdir(parents=True, exist_ok=True)
        (wp_dir / "wp-content" / "plugins" / "classic-editor" / "classic-editor.php").write_text(
            "<?php\n/*\nPlugin Name: Classic Editor\nVersion: 1.6.7\n*/\n",
            encoding="utf-8",
        )

        db, test_engine = _make_db()
        owner = User(
            username="shostc",
            email="shostc@shost.com.vn",
            hashed_password="x",
            role="user",
            is_active=True,
        )
        db.add(owner)
        db.commit()

        site = Website(
            domain="shost.com.vn",
            root_path=str(site_root),
            document_root="public_html",
            linux_user="shostc",
            php_version="8.4",
            app_type="wordpress",
            ssl_enabled=True,
            owner_id=owner.id,
        )
        db.add(site)
        db.commit()

        db_acc = DatabaseAccount(
            db_name="shostc_wp_fast",
            db_user="shostc_u_fast",
            db_password="x",
            owner_id=owner.id,
            website_id=site.id,
        )
        db.add(db_acc)
        db.commit()

        priv_calls: list[tuple[str, list[str]]] = []
        base_priv = _make_fake_privileged([])

        def tracking_priv(command_key: str, *, helper_args=None, **kwargs):
            args = list(helper_args or [])
            priv_calls.append((command_key, args))
            if command_key == "wp-site" and "plugin" in args and "list" in args:
                return SimpleNamespace(
                    returncode=0,
                    stdout='[{"name":"classic-editor","title":"Classic Editor","version":"1.6.7","update_version":"1.6.8","update":"available","status":"active","auto_update":"on"}]',
                    stderr="",
                )
            if command_key == "wp-site" and "theme" in args and "list" in args:
                return SimpleNamespace(
                    returncode=0,
                    stdout='[{"name":"twentytwentyfive","title":"Twenty Twenty-Five","version":"1.1","update_version":"1.1","update":"none","status":"active"}]',
                    stderr="",
                )
            return base_priv(command_key, helper_args=helper_args, **kwargs)

        orig_dry = settings.command_dry_run
        settings.command_dry_run = False
        try:
            with (
                patch.object(wordpress_live, "engine", test_engine),
                patch.object(wordpress_live, "toolkit_state_path", return_value=state_file),
                patch.object(wordpress_manager.site_users, "HOME_ROOT", home_base),
                patch.object(wordpress_live.shell, "privileged", side_effect=tracking_priv),
                patch.object(wordpress_manager.shell, "privileged", side_effect=tracking_priv),
                patch.object(
                    wordpress_live,
                    "query_wp_db_live_meta",
                    return_value={
                        "site_title": "Fast WP",
                        "admin_user": "wpadmin",
                        "admin_email": "admin@shost.com.vn",
                        "active_plugin_slugs": ["classic-editor"],
                        "auto_update_plugin_slugs": ["classic-editor"],
                        "stylesheet": "twentytwentyfive",
                    },
                ),
            ):
                # 1. Missing files must NEVER trigger terminal-exec stat/cat
                priv_calls.clear()
                assert wordpress_live.wp_path_exists(wp_dir, ".maintenance", "shostc", site_root) is False
                assert wordpress_live.wp_path_exists(wp_dir, ".htpasswd", "shostc", site_root) is False
                assert wordpress_live.read_wp_file_text(wp_dir, ".htaccess", "shostc", site_root) == ""
                assert priv_calls == [], f"Missing files must not spawn privileged subprocesses: {priv_calls}"

                # 2. Default list_wp_instances (refresh=False) must NOT spawn wp-site (wp-cli) processes
                wordpress_manager.scan_wp_instances(db=db, current_user=owner)
                priv_calls.clear()
                res_fast = wordpress_manager.list_wp_instances(db=db, current_user=owner)
                wp_cli_calls = [c for c in priv_calls if c[0] == "wp-site"]
                assert wp_cli_calls == [], f"Default list_wp_instances must not spawn wp-cli: {wp_cli_calls}"
                assert len(res_fast["instances"]) == 1
                inst_fast = res_fast["instances"][0]
                assert inst_fast["plugins_count"] == 1
                assert inst_fast["plugins"][0]["slug"] == "classic-editor"
                assert inst_fast["plugins"][0]["status"] == "active"
                assert inst_fast["themes_count"] == 1
                assert inst_fast["active_theme"] == "Twenty Twenty-Five"

                # 3. Explicit refresh=True runs wp-cli discovery and caches update_available metadata
                priv_calls.clear()
                res_refresh = wordpress_manager.list_wp_instances(refresh=True, db=db, current_user=owner)
                wp_cli_calls_refresh = [c for c in priv_calls if c[0] == "wp-site"]
                assert len(wp_cli_calls_refresh) == 2
                inst_ref = res_refresh["instances"][0]
                assert inst_ref["plugins"][0]["update_available"] is True
                assert inst_ref["plugins"][0]["latest_version"] == "1.6.8"

                # 4. Subsequent default list_wp_instances reuses cached plugins/themes & update flags without wp-cli
                priv_calls.clear()
                res_cached = wordpress_manager.list_wp_instances(db=db, current_user=owner)
                assert [c for c in priv_calls if c[0] == "wp-site"] == []
                assert res_cached["instances"][0]["plugins"][0]["update_available"] is True
        finally:
            settings.command_dry_run = orig_dry
            db.close()
            test_engine.dispose()

    def test_optimize_db_uses_native_backend_and_filters_open_basedir_warnings(self):
        from pathlib import Path
        from types import SimpleNamespace
        from fastapi import HTTPException
        from sqlalchemy import create_engine
        from sqlalchemy.orm import sessionmaker
        from app.api import wordpress_manager
        from app.core.config import settings
        from app.core.database import Base
        from app.models.entities import DatabaseAccount, User, Website
        from app.services import db_backends

        # 1. _require_wp_cli_ok skips noisy PHP Warning: open_basedir lines and surfaces real Error:
        orig_dry = settings.command_dry_run
        settings.command_dry_run = False
        try:
            noisy = SimpleNamespace(
                returncode=1,
                stdout="",
                stderr=(
                    "PHP Warning: is_readable(): open_basedir restriction in effect. "
                    "File(/home) is not within the allowed path(s): (/home/ftil286:/tmp)\n"
                    "Error: Failed to connect to database server.\n"
                ),
            )
            with self.assertRaises(HTTPException) as ctx:
                wordpress_manager._require_wp_cli_ok(noisy, "Tối ưu hóa cơ sở dữ liệu WordPress")
            self.assertIn("Error: Failed to connect to database server.", ctx.exception.detail)
            self.assertNotIn("open_basedir restriction", ctx.exception.detail)
        finally:
            settings.command_dry_run = orig_dry

        # 2. execute_wp_tool(action='optimize_db') uses native db_backends.backend_for().optimize()
        test_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
        Base.metadata.create_all(bind=test_engine)
        db = sessionmaker(bind=test_engine)()
        try:
            owner = User(username="ftil286", email="ftil286@example.com", hashed_password="x", role="end_user")
            db.add(owner)
            db.commit()
            db.refresh(owner)

            site = Website(
                domain="ftil.example.com",
                owner_id=owner.id,
                root_path="/home/ftil286/ftil.example.com",
                document_root="public_html",
                linux_user="ftil286",
                php_version="8.3",
                app_type="wordpress",
            )
            db.add(site)
            db.commit()
            db.refresh(site)

            db_acc = DatabaseAccount(
                owner_id=owner.id,
                website_id=site.id,
                db_name="ftil286_wp",
                db_user="ftil286_wp",
            )
            db.add(db_acc)
            db.commit()
            db.refresh(db_acc)

            optimized_dbs = []
            wp_cli_called = []

            class _FakeBackend:
                def optimize(self, db_name):
                    optimized_dbs.append(db_name)
                    return {"optimized_tables": 14, "db_name": db_name}

            with (
                patch.object(wordpress_manager, "_load_toolkit_state", return_value={"instances": {}}),
                patch.object(
                    wordpress_manager,
                    "_read_wp_file_text",
                    return_value="define('DB_NAME', 'ftil286_wp');",
                ),
                patch.object(db_backends, "backend_for", return_value=_FakeBackend()),
                patch.object(
                    wordpress_manager,
                    "_run_wp_cli",
                    side_effect=lambda *a, **kw: wp_cli_called.append(a),
                ),
            ):
                res = wordpress_manager.execute_wp_tool(
                    site.id,
                    wordpress_manager.WpToolsActionPayload(action="optimize_db"),
                    db=db,
                    current_user=owner,
                )
            self.assertEqual(optimized_dbs, ["ftil286_wp"])
            self.assertEqual(wp_cli_called, [])
            self.assertIn("14 bảng", res["message"])

            # 3. Helper wp-site keeps open_basedir confinement and silences log_errors stderr spam
            helper_text = (Path(__file__).resolve().parents[1] / "installer" / "files" / "spanel-helper.sh").read_text(
                encoding="utf-8"
            )
            self.assertIn(
                'WP_CLI_PHP_ARGS="-d pcre.jit=0 -d display_errors=0 -d log_errors=0 -d open_basedir=$wp_site_basedir"',
                helper_text,
            )
        finally:
            db.close()
            test_engine.dispose()


if __name__ == "__main__":
    unittest.main(verbosity=2)
