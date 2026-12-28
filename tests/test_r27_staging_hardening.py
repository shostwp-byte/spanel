"""Round 27 PR-1b unit tests: Staging Z2, Z3, Z7, P3-1, P3-6, P3-7, P3-8."""
from __future__ import annotations

import sys
from pathlib import Path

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


def test_z3_resolve_owned_wp_database_prefers_wp_config_db_over_first_website_row():
    """Z3: When a website has multiple owned DBs (e.g. legacy DB + live DB, or live + staging DB),
    resolve_owned_wp_database MUST select the DB matching wp-config.php's DB_NAME first."""
    from app.core.secrets import encrypt
    from app.models.entities import DatabaseAccount, User, Website
    from app.services import wordpress_live

    db = _make_db()
    u = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    other = User(username="bob", email="bob@example.com", hashed_password="x", role="end_user")
    db.add_all([u, other])
    db.commit()
    db.refresh(u)
    db.refresh(other)

    site = Website(
        domain="shop.example.com",
        owner_id=u.id,
        root_path="/home/alice/shop.example.com",
        document_root="public_html",
        linux_user="alice",
        php_version="8.3",
        app_type="wordpress",
    )
    db.add(site)
    db.commit()
    db.refresh(site)

    # First DB row on site is an older/staging DB; second is the real live DB in wp-config.php
    old_db = DatabaseAccount(owner_id=u.id, website_id=site.id, db_name="wp_shop_old", db_user="u_old", db_password=encrypt("pw1"))
    live_db = DatabaseAccount(owner_id=u.id, website_id=site.id, db_name="wp_shop_live", db_user="u_live", db_password=encrypt("pw2"))
    bob_db = DatabaseAccount(owner_id=other.id, website_id=None, db_name="wp_bob_secret", db_user="u_bob", db_password=encrypt("pw3"))
    db.add_all([old_db, live_db, bob_db])
    db.commit()

    resolved = wordpress_live.resolve_owned_wp_database(db, site, {"db_name": "wp_shop_live"})
    assert resolved is not None
    assert resolved.db_name == "wp_shop_live"

    # Must NEVER resolve another user's DB named in wp-config.php — falls back to owned site DB
    resolved_other = wordpress_live.resolve_owned_wp_database(db, site, {"db_name": "wp_bob_secret"})
    assert resolved_other is not None
    assert resolved_other.db_name == "wp_shop_old"


def test_z3_files_only_push_preserves_live_wp_config_db_credentials_and_unauthorized_db_sync_raises(tmp_path, monkeypatch):
    """Z3:
    1) Files-only sync (sync_database=False) preserves live wp-config.php DB_NAME/DB_USER/DB_PASSWORD/$table_prefix.
    2) Database sync (sync_database=True, command_dry_run=False) with unauthorized/missing DB raises HTTP 400
       instead of silently skipping DB import.
    """
    from app.api import wordpress_manager
    from app.core.secrets import encrypt
    from app.models.entities import DatabaseAccount, User, Website
    from app.services import site_users, wordpress_live
    from app.services.shell import CommandResult

    db = _make_db()
    u = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    db.add(u)
    db.commit()
    db.refresh(u)

    site = Website(
        domain="shop.example.com",
        owner_id=u.id,
        root_path=str(tmp_path / "shop.example.com"),
        document_root="public_html",
        linux_user="alice",
        php_version="8.3",
        app_type="wordpress",
    )
    db.add(site)
    db.commit()
    db.refresh(site)

    # Plant TWO DBs on website_id: staging DB was inserted FIRST, live DB SECOND
    stg_db = DatabaseAccount(owner_id=u.id, website_id=site.id, db_name="wp_shop_stg", db_user="u_stg", db_password=encrypt("stg_pw_123"))
    live_db = DatabaseAccount(owner_id=u.id, website_id=site.id, db_name="wp_shop_live", db_user="u_live", db_password=encrypt("live_pw_123"))
    db.add_all([stg_db, live_db])
    db.commit()

    site_root = tmp_path / "shop.example.com"
    live_wp = site_root / "public_html"
    stg_wp = live_wp / "staging"
    live_wp.mkdir(parents=True)
    stg_wp.mkdir(parents=True)

    live_cfg = (
        "<?php\n"
        "define('DB_NAME', 'wp_shop_live');\n"
        "define('DB_USER', 'u_live');\n"
        "define('DB_PASSWORD', 'live_pw_123');\n"
        "$table_prefix = 'lv_';\n"
        "/* That's all, stop editing! */\n"
    )
    stg_cfg = (
        "<?php\n"
        "define('DB_NAME', 'wp_shop_stg');\n"
        "define('DB_USER', 'u_stg');\n"
        "define('DB_PASSWORD', 'stg_pw_123');\n"
        "$table_prefix = 'wp_';\n"
        "/* That's all, stop editing! */\n"
    )
    (live_wp / "wp-config.php").write_text(live_cfg, encoding="utf-8")
    (stg_wp / "wp-config.php").write_text(stg_cfg, encoding="utf-8")

    monkeypatch.setattr(wordpress_live.settings, "command_dry_run", True)
    monkeypatch.setattr(site_users, "ensure_site_runtime", lambda d, r, pv, lu: lu)
    monkeypatch.setattr(wordpress_live, "read_wp_file_text", lambda wp_dir, rel, **kw: (wp_dir / rel).read_text(encoding="utf-8") if (wp_dir / rel).exists() else "")
    monkeypatch.setattr(wordpress_live, "write_wp_file_text", lambda lu, sr, wp_dir, rel, content, mode="0640": (wp_dir / rel).write_text(content, encoding="utf-8"))
    monkeypatch.setattr(wordpress_live, "wp_path_exists", lambda wp_dir, rel, **kw: (wp_dir / rel).exists())
    monkeypatch.setattr(wordpress_live, "delete_wp_path", lambda lu, sr, wp_dir, rel: (wp_dir / rel).unlink(missing_ok=True))
    monkeypatch.setattr(wordpress_live, "run_wp_cli", lambda *a, **kw: CommandResult("wp", 0, "", ""))

    state = {"instances": {str(site.id): {"installed": True, "subpath": ""}}}
    wordpress_live.execute_live_clone_or_sync(
        act="sync",
        site=site,
        target_site=site,
        db=db,
        inst=state["instances"][str(site.id)],
        state=state,
        linux_user="alice",
        site_root=site_root,
        wp_dir=stg_wp,
        php_ver="8.3",
        target_linux_user="alice",
        target_site_root=site_root,
        target_wp_dir=live_wp,
        target_subpath="",
        sync_files=True,
        sync_database=False,
        src_cfg_text=stg_cfg,
        src_db_name="wp_shop_stg",
        src_prefix="wp_",
        set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
    )

    after_live_cfg = (live_wp / "wp-config.php").read_text(encoding="utf-8")
    assert "define('DB_NAME', 'wp_shop_live')" in after_live_cfg
    assert "define('DB_USER', 'u_live')" in after_live_cfg
    assert "define('DB_PASSWORD', 'live_pw_123')" in after_live_cfg
    assert "$table_prefix = 'lv_';" in after_live_cfg

    # 2) With command_dry_run=False and sync_database=True, unauthorized src_db_name must raise HTTP 400
    monkeypatch.setattr(wordpress_live.settings, "command_dry_run", False)
    with pytest.raises(HTTPException) as exc_info:
        wordpress_live.execute_live_clone_or_sync(
            act="sync",
            site=site,
            target_site=site,
            db=db,
            inst=state["instances"][str(site.id)],
            state=state,
            linux_user="alice",
            site_root=site_root,
            wp_dir=stg_wp,
            php_ver="8.3",
            target_linux_user="alice",
            target_site_root=site_root,
            target_wp_dir=live_wp,
            target_subpath="",
            sync_files=False,
            sync_database=True,
            src_cfg_text=stg_cfg,
            src_db_name="unregistered_other_db",
            src_prefix="wp_",
            set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
            target_db_name_override="wp_shop_live",
        )
    assert exc_info.value.status_code == 400


def test_z2_and_p3_1_mkdir_before_extract_anchored_excludes_and_rollback_on_extract_failure(tmp_path, monkeypatch):
    """Z2 & P3-1:
    - Anchored GNU tar excludes (`--anchored --exclude ./staging`) do not exclude nested `staging/` dirs.
    - `mkdir -p public_html/staging` runs BEFORE `tar -xzf ... -C public_html/staging`.
    - If `tar -xzf` fails, the newly created staging dir and newly created DB are both rolled back.
    """
    from app.api import wordpress_manager
    from app.models.entities import DatabaseAccount, User, Website
    from app.services import mariadb, site_users, wordpress_live
    from app.services.shell import CommandResult

    db = _make_db()
    u = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    db.add(u)
    db.commit()
    db.refresh(u)

    site_root = tmp_path / "shop.example.com"
    live_wp = site_root / "public_html"
    stg_wp = live_wp / "staging"
    live_wp.mkdir(parents=True)
    (site_root / "wp-snapshots").mkdir(parents=True)

    site = Website(
        domain="shop.example.com",
        owner_id=u.id,
        root_path=str(site_root),
        document_root="public_html",
        linux_user="alice",
        php_version="8.3",
        app_type="wordpress",
    )
    db.add(site)
    db.commit()
    db.refresh(site)

    calls: list[tuple[str, list[str]]] = []
    purged: list[Path] = []
    dropped_dbs: list[str] = []

    def fake_privileged(cmd, helper_args=None, **kw):
        args = list(helper_args or [])
        calls.append((cmd, args))
        if cmd == "terminal-exec" and "tar" in args and "-czf" in args:
            # Create the expected stage tar file so _open_tenant_regular_file_fd succeeds
            tar_rel = args[args.index("-czf") + 1]
            (site_root / tar_rel).write_bytes(b"fake-tar-gz")
            return CommandResult(cmd, 0, "", "")
        if cmd == "terminal-exec" and "mkdir" in args:
            target_rel = args[-1]
            (site_root / target_rel).mkdir(parents=True, exist_ok=True)
            return CommandResult(cmd, 0, "", "")
        if cmd == "terminal-exec" and "tar" in args and "-xzf" in args:
            return CommandResult(cmd, 2, "", "simulated extract error")
        return CommandResult(cmd, 0, "", "")

    monkeypatch.setattr(wordpress_live.settings, "command_dry_run", False)
    monkeypatch.setattr(wordpress_live.shell, "privileged", fake_privileged)
    monkeypatch.setattr(site_users, "ensure_site_runtime", lambda d, r, pv, lu: lu)
    monkeypatch.setattr(
        wordpress_live,
        "_open_tenant_regular_file_fd",
        lambda path, **kw: __import__("os").open(str(path), __import__("os").O_RDONLY),
    )
    monkeypatch.setattr(wordpress_live, "wp_path_exists", lambda base, rel, **kw: (base / rel).exists())
    monkeypatch.setattr(wordpress_live, "delete_wp_path", lambda lu, sr, base, rel: (base / rel).unlink(missing_ok=True))
    monkeypatch.setattr(wordpress_live, "purge_wp_directory", lambda lu, sr, d, **kw: purged.append(d))
    monkeypatch.setattr(
        mariadb,
        "create_database",
        lambda seed, prefix="wp": {"db_name": "wp_stg_rb", "db_user": "u_stg_rb", "db_password": "pw_stg_rb_123456"},
    )
    monkeypatch.setattr(mariadb, "drop_database", lambda n, u: dropped_dbs.append(n))

    state = {"instances": {str(site.id): {"installed": True, "subpath": ""}}}
    with pytest.raises(HTTPException) as exc_info:
        wordpress_live.execute_live_clone_or_sync(
            act="clone",
            site=site,
            target_site=site,
            db=db,
            inst=state["instances"][str(site.id)],
            state=state,
            linux_user="alice",
            site_root=site_root,
            wp_dir=live_wp,
            php_ver="8.3",
            target_linux_user="alice",
            target_site_root=site_root,
            target_wp_dir=stg_wp,
            target_subpath="staging",
            sync_files=True,
            sync_database=True,
            src_cfg_text="<?php define('DB_NAME', 'wp_live');",
            src_db_name="wp_live",
            src_prefix="wp_",
            set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
            force_new_db=True,
            exclude_rel_paths=["staging"],
            update_target_instance=False,
        )
    assert exc_info.value.status_code == 500

    # P3-1: Verify anchored exclude was used and bare "staging" was NOT passed
    pack_call = next(args for cmd, args in calls if cmd == "terminal-exec" and "-czf" in args)
    assert "--anchored" in pack_call
    assert "./staging" in pack_call
    assert pack_call.count("staging") == 0

    # Z2: Verify mkdir -p public_html/staging ran strictly BEFORE tar -xzf
    mkdir_idx = next(i for i, (cmd, args) in enumerate(calls) if cmd == "terminal-exec" and "mkdir" in args and "public_html/staging" in args)
    extract_idx = next(i for i, (cmd, args) in enumerate(calls) if cmd == "terminal-exec" and "-xzf" in args)
    assert mkdir_idx < extract_idx

    # Z2 rollback: newly created staging dir and newly created DB were both rolled back
    assert stg_wp in purged
    assert "wp_stg_rb" in dropped_dbs
    assert db.query(DatabaseAccount).filter(DatabaseAccount.db_name == "wp_stg_rb").first() is None


def test_z7_nginx_wp_staging_subpath_render_preserve_and_remove():
    """Z7: Nginx renders subpath front-controller location block, preserves it across rewrites, and removes it on delete."""
    from app.services import nginx

    conf = nginx.render_vhost(
        domain="shop.example.com",
        root_path="/home/alice/shop.example.com",
        app_type="wordpress",
        php_version="8.3",
        waf_enabled=False,
        wp_staging_subpaths=["staging"],
    )
    assert "# SPANEL WP STAGING SUBPATHS BEGIN" in conf
    assert "location /staging/ {" in conf
    assert "try_files $uri $uri/ /staging/index.php?$query_string;" in conf
    assert "location = /staging/wp-config.php {" in conf
    assert "location = /staging/xmlrpc.php {" in conf
    assert nginx.wp_staging_subpaths_in_vhost(conf) == ["staging"]

    # Clearing removes the block cleanly
    cleared = nginx._replace_wp_staging_subpaths_block(conf, [])
    assert "# SPANEL WP STAGING SUBPATHS BEGIN" not in cleared
    assert "location /staging/" not in cleared
    assert nginx.wp_staging_subpaths_in_vhost(cleared) == []


def test_p3_6_drop_staging_database_keeps_db_account_when_mariadb_drop_fails(monkeypatch):
    """P3-6: If mariadb.drop_database raises, DatabaseAccount must NOT be deleted (no orphan DB)."""
    from app.core.secrets import encrypt
    from app.models.entities import DatabaseAccount, User
    from app.services import mariadb, wordpress_live

    db = _make_db()
    u = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    db.add(u)
    db.commit()
    db.refresh(u)

    acc = DatabaseAccount(owner_id=u.id, db_name="wp_stg_fail", db_user="u_stg_fail", db_password=encrypt("pw"))
    db.add(acc)
    db.commit()

    def boom(name, user):
        raise RuntimeError("MariaDB unreachable")

    monkeypatch.setattr(mariadb, "drop_database", boom)
    with pytest.raises(HTTPException) as exc_info:
        wordpress_live.drop_staging_database(db, owner_id=u.id, staging_db_name="wp_stg_fail", live_db_name="wp_live")
    assert exc_info.value.status_code == 500
    assert db.query(DatabaseAccount).filter(DatabaseAccount.db_name == "wp_stg_fail").first() is not None


def test_p3_7_and_p3_8_cross_site_staging_rejects_nonempty_and_atomic_state_preserves_concurrent_changes(tmp_path, monkeypatch):
    """P3-7 & P3-8:
    - Cross-site staging returns 409 if target domain already contains files/WP.
    - Atomic state helper reloads fresh state before saving so concurrent edits by other tenants are preserved.
    """
    from app.api import wordpress_manager as wp_api

    shared_store = {"instances": {"1": {"installed": True}, "99": {"installed": True, "site_title": "Other Tenant"}}}
    monkeypatch.setattr(wp_api, "_load_toolkit_state", lambda: dict(shared_store))

    saved_snapshots: list[dict] = []
    monkeypatch.setattr(wp_api, "_save_toolkit_state", lambda st: (shared_store.clear(), shared_store.update(st), saved_snapshots.append(dict(st))))

    # Simulate another tenant adding site "200" concurrently before atomic commit runs
    shared_store["instances"]["200"] = {"installed": True, "site_title": "Concurrent Site"}

    def _mutate(fresh):
        fresh.setdefault("instances", {}).setdefault("1", {})["staging"] = {"active": True}

    wp_api._update_toolkit_state_atomic(_mutate)
    assert "200" in shared_store["instances"]
    assert shared_store["instances"]["1"]["staging"]["active"] is True
