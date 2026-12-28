"""Tests for PR-15: System Redis hardening, Per-User Redis Unix Socket, and Laravel/WP integration."""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import laravel_manager, wordpress_manager
from app.services import pg_redis


def test_installer_and_updater_harden_system_redis():
    for script_name in ("install.sh", "update.sh"):
        text = (REPO_ROOT / "installer" / script_name).read_text(encoding="utf-8")
        assert "user default off" in text, f"{script_name} must disable unauthenticated default Redis user"
        assert "user spanel_panel on" in text, f"{script_name} must provision authenticated spanel_panel user"
        assert "aclfile /etc/redis/users.acl" in text
        assert "/etc/spanel/redis.pass" in text
        assert "spanel-redis@.service" in text

    unit = (REPO_ROOT / "installer" / "files" / "spanel-redis@.service").read_text(encoding="utf-8")
    assert "User=%i" in unit
    assert "MemorySwapMax=0" in unit
    assert "PrivateTmp=yes" in unit

    mod = (REPO_ROOT / "installer" / "files" / "helper.d" / "60-pg-redis.sh").read_text(encoding="utf-8")
    assert "redis_socket_enable()" in mod
    assert "redis_socket_disable()" in mod
    assert "Slice=user-${uid}.slice" in mod
    assert "--user \"$user\"" in mod


def test_laravel_env_never_emits_unauthenticated_redis_and_uses_isolated_config(tmp_path, monkeypatch):
    pg_redis.set_state_path_for_tests(tmp_path / "pg_redis.json")
    monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
    try:
        default_env = laravel_manager._render_default_env(
            app_name="Demo",
            app_url="https://demo.example.com",
            db_name="demo_db",
            db_user="demo_user",
            db_password="StrongPassword123!",
        )
        assert "REDIS_PASSWORD=null" not in default_env
        assert "REDIS_HOST=127.0.0.1" not in default_env

        # Unix socket mode
        sock = pg_redis.provision_user_redis_socket(owner_id=10, linux_user="alice", memory_mb=256)
        assert sock["socket_path"] == "/home/alice/.redis/redis.sock"
        assert sock["memory_mb"] == 256
        resolved_sock = pg_redis.resolve_app_redis_config(owner_id=10, owner_username="alice")
        assert resolved_sock["mode"] == "unix_socket"

        env_sock = laravel_manager._render_default_env(
            app_name="Demo",
            app_url="https://demo.example.com",
            db_name="demo_db",
            db_user="demo_user",
            db_password="StrongPassword123!",
            redis_config=resolved_sock,
        )
        assert "REDIS_SCHEME=unix" in env_sock
        assert "REDIS_PATH=/home/alice/.redis/redis.sock" in env_sock
        assert "REDIS_PREFIX=user:alice:" in env_sock

        # Fallback to authenticated ACL when socket is disabled
        assert pg_redis.disable_user_redis_socket(owner_id=10) is True
        resolved_acl = pg_redis.resolve_app_redis_config(owner_id=10, owner_username="alice")
        assert resolved_acl["mode"] == "acl"
        assert resolved_acl["username"] == "alice"
        assert len(resolved_acl["password"]) >= 12
        env_acl = laravel_manager._render_default_env(
            app_name="Demo",
            app_url="https://demo.example.com",
            db_name="demo_db",
            db_user="demo_user",
            db_password="StrongPassword123!",
            redis_config=resolved_acl,
        )
        assert "REDIS_USERNAME=alice" in env_acl
        assert "REDIS_PREFIX=user:alice:" in env_acl
        assert "REDIS_PASSWORD=null" not in env_acl

        # WordPress Redis Object Cache endpoint is registered
        paths = {getattr(r, "path", "") for r in wordpress_manager.router.routes}
        assert "/wordpress-manager/{website_id}/redis-object-cache" in paths
    finally:
        pg_redis.set_state_path_for_tests(None)


def test_wordpress_redis_object_cache_endpoint_dry_run_and_wp_config_block(tmp_path, monkeypatch):
    """V4/V5/V6: Call POST /api/wordpress-manager/{id}/redis-object-cache via TestClient."""
    from unittest.mock import MagicMock
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.api import deps
    from app.core.database import get_db
    from app.models.entities import User, Website

    pg_redis.set_state_path_for_tests(tmp_path / "wp_redis.json")
    monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
    monkeypatch.setattr(wordpress_manager.settings, "command_dry_run", True)
    try:
        owner = User(username="customer1", email="c1@example.com", hashed_password="x", role="end_user")
        owner.id = 42
        site = Website(
            domain="shop.example.com",
            root_path="/home/customer1/domains/shop.example.com",
            document_root="public_html",
            linux_user="customer1",
            php_version="8.3",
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
        app.include_router(wordpress_manager.router, prefix="/api")
        app.dependency_overrides[get_db] = lambda: fake_db
        app.dependency_overrides[deps.get_current_user] = lambda: owner
        client = TestClient(app)

        r_sock = client.post(
            "/api/wordpress-manager/7/redis-object-cache",
            json={"enabled": True, "use_unix_socket": True},
        )
        assert r_sock.status_code == 200, r_sock.text
        assert r_sock.json()["mode"] == "unix_socket"
        assert r_sock.json()["socket_path"] == "/home/customer1/.redis/redis.sock"

        r_get = client.get("/api/wordpress-manager/7/redis-object-cache")
        assert r_get.status_code == 200, r_get.text
        assert r_get.json()["user_socket_active"] is True
        assert r_get.json()["socket_path"] == "/home/customer1/.redis/redis.sock"

        r_acl = client.post(
            "/api/wordpress-manager/7/redis-object-cache",
            json={"enabled": True, "use_unix_socket": False},
        )
        assert r_acl.status_code == 200, r_acl.text
        assert r_acl.json()["mode"] == "acl"
        assert r_acl.json()["prefix"] == "user:customer1:shop.example.com:s7:"

        r_off = client.post(
            "/api/wordpress-manager/7/redis-object-cache",
            json={"enabled": False},
        )
        assert r_off.status_code == 200, r_off.text
        assert r_off.json()["enabled"] is False

        # V6 & v1.5.2: WP Redis config block renders valid PHP constants, parses status, and strips cleanly
        sample_wp = "<?php\ndefine('DB_NAME', 'wp');\n/* That's all, stop editing! */\nrequire_once ABSPATH . 'wp-settings.php';\n"
        sock_block = wordpress_manager._render_wp_redis_block(
            {
                "WP_REDIS_SCHEME": "unix",
                "WP_REDIS_PATH": "/home/customer1/.redis/redis.sock",
                "WP_REDIS_PREFIX": "shop.example.com:",
                "WP_CACHE": True,
            }
        )
        merged_sock = wordpress_manager._apply_wp_redis_block(sample_wp, sock_block)
        cfg_ok, mode, sock_p, pref = wordpress_manager._parse_wp_redis_status_from_config(merged_sock)
        assert (cfg_ok, mode, sock_p, pref) == (
            True,
            "unix_socket",
            "/home/customer1/.redis/redis.sock",
            "shop.example.com:",
        )

        block = wordpress_manager._render_wp_redis_block(
            {
                "WP_REDIS_SCHEME": "tcp",
                "WP_REDIS_PORT": 6379,
                "WP_REDIS_PASSWORD": ["customer1", "SafePass123456"],
                "WP_CACHE": True,
            }
        )
        merged = wordpress_manager._apply_wp_redis_block(sample_wp, block)
        assert "define('WP_REDIS_PASSWORD', ['customer1', 'SafePass123456'])" in merged
        assert merged.index("BEGIN SPANEL REDIS") < merged.index("That's all, stop editing")
        assert wordpress_manager._parse_wp_redis_status_from_config(merged)[1] == "acl"
        stripped = wordpress_manager._strip_wp_redis_block(merged)
        assert "WP_REDIS_PASSWORD" not in stripped
        assert wordpress_manager._parse_wp_redis_status_from_config(stripped)[0] is False
    finally:
        pg_redis.set_state_path_for_tests(None)


def test_run_wp_cli_respects_skip_plugins_flag_for_redis_command(tmp_path, monkeypatch):
    """v1.5.4: `wp redis enable/disable` must NOT pass `--skip-plugins` so redis-cache registers its command."""
    from app.services import wordpress_live
    from app.services.shell import CommandResult

    captured: list[list[str]] = []

    def _fake_privileged(verb, *, helper_args=None, **kwargs):
        captured.append(list(helper_args or []))
        return CommandResult(command=verb, returncode=0, stdout="OK", stderr="")

    monkeypatch.setattr(wordpress_live.shell, "privileged", _fake_privileged)

    wordpress_live.run_wp_cli("shostvn", "8.3", tmp_path, ["option", "get", "siteurl"])
    assert "--skip-plugins" in captured[-1]
    assert "--skip-themes" in captured[-1]

    wordpress_live.run_wp_cli("shostvn", "8.3", tmp_path, ["redis", "enable"], skip_plugins=False)
    assert "--skip-plugins" not in captured[-1]
    assert "--skip-themes" in captured[-1]
    assert "redis" in captured[-1] and "enable" in captured[-1]


def test_z1_clone_and_sync_isolate_wp_redis_prefix_salt_and_dropin(tmp_path, monkeypatch):
    """R27 Z1 (P1): Cloning a Redis-enabled WP site must strip source Redis config/salt & drop-in;
    syncing into a Redis-enabled live site must preserve the target site's own Redis block."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool

    from app.core.database import Base
    from app.core.secrets import encrypt
    from app.models.entities import DatabaseAccount, User, Website
    from app.services import mariadb, wordpress_live
    from app.services.shell import CommandResult

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=engine)
    db = sessionmaker(autocommit=False, autoflush=False, bind=engine)()

    owner = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    db.add(owner)
    db.commit()
    db.refresh(owner)

    src_root = tmp_path / "shop.example.com"
    src_wp = src_root / "public_html"
    (src_wp / "wp-content").mkdir(parents=True)
    dst_root = tmp_path / "dev.example.com"
    dst_wp = dst_root / "public_html"
    (dst_wp / "wp-content").mkdir(parents=True)

    src_redis_block = wordpress_manager._render_wp_redis_block(
        {
            "WP_REDIS_SCHEME": "unix",
            "WP_REDIS_PATH": "/home/alice/.redis/redis.sock",
            "WP_REDIS_PREFIX": "shop.example.com:s1:",
            "WP_CACHE_KEY_SALT": "shop.example.com:s1:",
            "WP_CACHE": True,
        }
    )
    src_cfg = (
        "<?php\n"
        "define('DB_NAME', 'wp_shop');\n"
        "define('DB_USER', 'u_shop');\n"
        "define('DB_PASSWORD', 'secret1');\n"
        "define('WP_CACHE_KEY_SALT', 'legacy-salt-shop');\n"
        f"{src_redis_block}\n"
        "/* That's all, stop editing! */\n"
    )
    (src_wp / "wp-config.php").write_text(src_cfg, encoding="utf-8")
    (src_wp / "wp-content" / "object-cache.php").write_text("<?php // redis drop-in", encoding="utf-8")

    src_site = Website(
        domain="shop.example.com",
        app_type="wordpress",
        php_version="8.3",
        root_path=str(src_root),
        document_root="public_html",
        linux_user="alice",
        owner_id=owner.id,
        ssl_enabled=True,
    )
    dst_site = Website(
        domain="dev.example.com",
        app_type="wordpress",
        php_version="8.3",
        root_path=str(dst_root),
        document_root="public_html",
        linux_user="alice",
        owner_id=owner.id,
        ssl_enabled=True,
    )
    db.add_all([src_site, dst_site])
    db.commit()
    db.refresh(src_site)
    db.refresh(dst_site)

    db.add(
        DatabaseAccount(
            owner_id=owner.id,
            website_id=src_site.id,
            db_name="wp_shop",
            db_user="u_shop",
            db_password=encrypt("secret1"),
        )
    )
    db.commit()

    # Simulate real file operations locally (without root sudo)
    monkeypatch.setattr(wordpress_live.settings, "command_dry_run", False)
    monkeypatch.setattr(
        wordpress_live,
        "read_wp_file_text",
        lambda wp_dir, rel, **kw: (wp_dir / rel).read_text(encoding="utf-8") if (wp_dir / rel).is_file() else "",
    )
    monkeypatch.setattr(
        wordpress_live,
        "write_wp_file_text",
        lambda lu, sr, wp_dir, rel, content, mode="0640": (wp_dir / rel).write_text(content, encoding="utf-8"),
    )
    monkeypatch.setattr(
        wordpress_live,
        "wp_path_exists",
        lambda wp_dir, rel, **kw: (wp_dir / rel).exists(),
    )
    deleted_paths: list[Path] = []
    monkeypatch.setattr(
        wordpress_live,
        "delete_wp_path",
        lambda lu, sr, wp_dir, rel: (
            deleted_paths.append(wp_dir / rel),
            (wp_dir / rel).unlink(missing_ok=True),
        ),
    )
    monkeypatch.setattr(
        mariadb,
        "create_database",
        lambda seed, prefix="wp": {
            "db_name": "wp_dev_clone",
            "db_user": "u_dev_clone",
            "db_password": "clonepass123",
        },
    )
    monkeypatch.setattr(mariadb, "export_database", lambda *a, **kw: None)
    monkeypatch.setattr(mariadb, "import_database_as_tenant", lambda *a, **kw: None)
    monkeypatch.setattr(wordpress_live, "update_wp_db_option_direct", lambda *a, **kw: None)
    monkeypatch.setattr(
        wordpress_live,
        "run_wp_cli",
        lambda *a, **kw: CommandResult(command="wp", returncode=0, stdout="", stderr=""),
    )

    # Pre-plant copied drop-in in dst_wp to verify clone removes it
    (dst_wp / "wp-content" / "object-cache.php").write_text("<?php // copied drop-in", encoding="utf-8")

    src_cfg = (src_wp / "wp-config.php").read_text(encoding="utf-8")
    state = {"instances": {str(src_site.id): {"installed": True, "subpath": "", "site_title": "Shop"}}}
    wordpress_live.execute_live_clone_or_sync(
        db=db,
        site=src_site,
        target_site=dst_site,
        inst=state["instances"][str(src_site.id)],
        state=state,
        act="clone",
        linux_user="alice",
        site_root=src_root,
        wp_dir=src_wp,
        php_ver="8.3",
        target_linux_user="alice",
        target_site_root=dst_root,
        target_wp_dir=dst_wp,
        target_subpath="",
        sync_files=False,
        sync_database=False,
        src_cfg_text=src_cfg,
        src_db_name="wp_shop_prod",
        src_prefix="wp_",
        set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
    )

    cloned_cfg = (dst_wp / "wp-config.php").read_text(encoding="utf-8")
    assert "WP_REDIS_PREFIX" not in cloned_cfg
    assert "WP_REDIS_PATH" not in cloned_cfg
    assert "shop.example.com:s1:" not in cloned_cfg
    assert "legacy-salt-shop" not in cloned_cfg
    assert "WP_CACHE_KEY_SALT" not in cloned_cfg
    assert not (dst_wp / "wp-content" / "object-cache.php").exists()

    # Now test sync (push) into a target that HAS its own Redis block: target's block must be preserved!
    live_redis_block = wordpress_manager._render_wp_redis_block(
        {
            "WP_REDIS_SCHEME": "unix",
            "WP_REDIS_PATH": "/home/alice/.redis/redis.sock",
            "WP_REDIS_PREFIX": "dev.example.com:s2:",
            "WP_CACHE_KEY_SALT": "dev.example.com:s2:",
            "WP_CACHE": True,
        }
    )
    (dst_wp / "wp-config.php").write_text(
        f"<?php\ndefine('DB_NAME', 'wp_dev_clone');\n{live_redis_block}\n/* That's all, stop editing! */\n",
        encoding="utf-8",
    )
    (dst_wp / "wp-content" / "object-cache.php").write_text("<?php // live drop-in", encoding="utf-8")

    wordpress_live.execute_live_clone_or_sync(
        db=db,
        site=src_site,
        target_site=dst_site,
        inst=state["instances"][str(src_site.id)],
        state=state,
        act="sync",
        linux_user="alice",
        site_root=src_root,
        wp_dir=src_wp,
        php_ver="8.3",
        target_linux_user="alice",
        target_site_root=dst_root,
        target_wp_dir=dst_wp,
        target_subpath="",
        sync_files=False,
        sync_database=False,
        src_cfg_text=src_cfg,
        src_db_name="wp_shop_prod",
        src_prefix="wp_",
        set_wp_config_constant_fn=wordpress_manager._set_wp_config_constant,
    )

    synced_cfg = (dst_wp / "wp-config.php").read_text(encoding="utf-8")
    assert "dev.example.com:s2:" in synced_cfg
    assert "shop.example.com:s1:" not in synced_cfg
    assert (dst_wp / "wp-content" / "object-cache.php").exists()
