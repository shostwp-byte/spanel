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
