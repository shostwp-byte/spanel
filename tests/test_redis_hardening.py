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
        assert r_acl.json()["prefix"] == "user:customer1:shop.example.com:"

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
