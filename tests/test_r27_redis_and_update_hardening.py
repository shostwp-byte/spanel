"""Round 27 PR-2 unit tests: Z4, Z5, P3-2, P3-3, P3-12."""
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


def test_z4_disable_wp_redis_removes_dropin_even_when_redis_is_down_and_aborts_if_stuck(tmp_path, monkeypatch):
    """Z4:
    1) Even when `wp redis disable` fails (Redis already stopped), disable_wp_redis_object_cache_safe
       deletes the redis-cache drop-in directly and then strips wp-config.php.
    2) If drop-in belongs to another plugin (not redis-cache), raises 409 and preserves wp-config.php.
    3) If drop-in cannot be deleted, raises 500 and preserves wp-config.php (preventing 127.0.0.1:6379 NOAUTH).
    """
    from app.api import wordpress_manager
    from app.services import wordpress_live
    from app.services.shell import CommandResult

    site_root = tmp_path / "shop.example.com"
    wp_dir = site_root / "public_html"
    (wp_dir / "wp-content").mkdir(parents=True)

    redis_block = wordpress_manager._render_wp_redis_block(
        {
            "WP_REDIS_SCHEME": "unix",
            "WP_REDIS_PATH": "/home/alice/.redis/redis.sock",
            "WP_REDIS_PREFIX": "shop.example.com:s1:",
            "WP_CACHE_KEY_SALT": "shop.example.com:s1:",
            "WP_CACHE": True,
        }
    )
    orig_cfg = f"<?php\ndefine('DB_NAME', 'wp_shop');\n{redis_block}\n/* That's all, stop editing! */\n"
    (wp_dir / "wp-config.php").write_text(orig_cfg, encoding="utf-8")
    (wp_dir / "wp-content" / "object-cache.php").write_text(
        "<?php // Plugin Name: Redis Object Cache Drop-In\n// WP_REDIS_PATH\n", encoding="utf-8"
    )

    monkeypatch.setattr(wordpress_live.settings, "command_dry_run", False)
    # Simulate Redis already down: wp redis disable returns non-zero!
    monkeypatch.setattr(
        wordpress_live,
        "run_wp_cli",
        lambda *a, **kw: CommandResult("wp", 1, "", "Error: Connection refused"),
    )
    monkeypatch.setattr(
        wordpress_live,
        "read_wp_file_text",
        lambda d, rel, **kw: (d / rel).read_text(encoding="utf-8") if (d / rel).exists() else "",
    )
    monkeypatch.setattr(
        wordpress_live,
        "write_wp_file_text",
        lambda lu, sr, d, rel, content, mode="0640": (d / rel).write_text(content, encoding="utf-8"),
    )
    monkeypatch.setattr(wordpress_live, "wp_path_exists", lambda d, rel, **kw: (d / rel).exists())
    monkeypatch.setattr(
        wordpress_live,
        "delete_wp_path",
        lambda lu, sr, d, rel: (d / rel).unlink(missing_ok=True),
    )

    wordpress_live.disable_wp_redis_object_cache_safe("alice", site_root, wp_dir, "8.3")
    assert not (wp_dir / "wp-content" / "object-cache.php").exists()
    cleaned_cfg = (wp_dir / "wp-config.php").read_text(encoding="utf-8")
    assert "BEGIN SPANEL REDIS OBJECT CACHE" not in cleaned_cfg
    assert "WP_REDIS_PATH" not in cleaned_cfg

    # Case 2: Non-redis drop-in must raise 409 and leave wp-config.php untouched
    (wp_dir / "wp-config.php").write_text(orig_cfg, encoding="utf-8")
    (wp_dir / "wp-content" / "object-cache.php").write_text("<?php // LiteSpeed Cache Drop-In\n", encoding="utf-8")
    with pytest.raises(HTTPException) as exc_409:
        wordpress_live.disable_wp_redis_object_cache_safe("alice", site_root, wp_dir, "8.3")
    assert exc_409.value.status_code == 409
    assert "WP_REDIS_PATH" in (wp_dir / "wp-config.php").read_text(encoding="utf-8")

    # Case 3: Undeletable redis-cache drop-in must raise 500 and leave wp-config.php untouched
    (wp_dir / "wp-content" / "object-cache.php").write_text("<?php // Redis Object Cache Drop-In\n", encoding="utf-8")
    monkeypatch.setattr(wordpress_live, "delete_wp_path", lambda *a, **kw: None)
    with pytest.raises(HTTPException) as exc_500:
        wordpress_live.disable_wp_redis_object_cache_safe("alice", site_root, wp_dir, "8.3")
    assert exc_500.value.status_code == 500
    assert "WP_REDIS_PATH" in (wp_dir / "wp-config.php").read_text(encoding="utf-8")


def test_z4_stop_redis_socket_blocks_with_409_until_sites_disabled(tmp_path, monkeypatch):
    """Z4: DELETE /api/pg-redis/redis/socket refuses with 409 when WP sites still use the socket,
    and safely disables those WP sites first when disable_sites=True."""
    from starlette.requests import Request
    from app.api import pg_redis as pg_redis_api
    from app.api import wordpress_manager
    from app.models.entities import User, Website
    from app.services import pg_redis, wordpress_live
    from app.services.shell import CommandResult

    db = _make_db()
    pg_redis.set_state_path_for_tests(tmp_path / "pg_redis.json")
    try:
        u = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
        db.add(u)
        db.commit()
        db.refresh(u)

        site_root = tmp_path / "shop.example.com"
        wp_dir = site_root / "public_html"
        (wp_dir / "wp-content").mkdir(parents=True)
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

        sock_path = "/home/alice/.redis/redis.sock"
        monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
        pg_redis.provision_user_redis_socket(owner_id=u.id, linux_user="alice", owner_username="alice", memory_mb=256)

        block = wordpress_manager._render_wp_redis_block(
            {"WP_REDIS_SCHEME": "unix", "WP_REDIS_PATH": sock_path, "WP_REDIS_PREFIX": "shop.example.com:s1:", "WP_CACHE": True}
        )
        (wp_dir / "wp-config.php").write_text(f"<?php\n{block}\n", encoding="utf-8")
        (wp_dir / "wp-content" / "object-cache.php").write_text("<?php // Redis Object Cache Drop-In\n", encoding="utf-8")

        monkeypatch.setattr(wordpress_live.settings, "command_dry_run", False)
        monkeypatch.setattr(wordpress_live, "run_wp_cli", lambda *a, **kw: CommandResult("wp", 0, "", ""))
        monkeypatch.setattr(wordpress_live, "read_wp_file_text", lambda d, rel, **kw: (d / rel).read_text(encoding="utf-8") if (d / rel).exists() else "")
        monkeypatch.setattr(wordpress_live, "write_wp_file_text", lambda lu, sr, d, rel, content, mode="0640": (d / rel).write_text(content, encoding="utf-8"))
        monkeypatch.setattr(wordpress_live, "wp_path_exists", lambda d, rel, **kw: (d / rel).exists())
        monkeypatch.setattr(wordpress_live, "delete_wp_path", lambda lu, sr, d, rel: (d / rel).unlink(missing_ok=True))
        monkeypatch.setattr(pg_redis.shell, "privileged", lambda *a, **kw: CommandResult("helper", 0, "", ""))

        fake_req = Request({"type": "http", "method": "DELETE", "path": "/api/pg-redis/redis/socket", "headers": []})

        # Without disable_sites=True: MUST refuse with HTTP 409 listing shop.example.com
        with pytest.raises(HTTPException) as exc_409:
            pg_redis_api.disable_redis_socket(fake_req, disable_sites=False, db=db, current_user=u)
        assert exc_409.value.status_code == 409
        assert "shop.example.com" in str(exc_409.value.detail)
        assert pg_redis.get_user_redis_socket(u.id, owner_username="alice") is not None

        # With disable_sites=True: disables WP site FIRST, then stops socket
        res = pg_redis_api.disable_redis_socket(fake_req, disable_sites=True, db=db, current_user=u)
        assert res["status"] == "disabled"
        assert res["disabled_wordpress_sites"] == ["shop.example.com"]
        assert not (wp_dir / "wp-content" / "object-cache.php").exists()
        assert "WP_REDIS_PATH" not in (wp_dir / "wp-config.php").read_text(encoding="utf-8")
        assert pg_redis.get_user_redis_socket(u.id, owner_username="alice") is None
    finally:
        pg_redis.set_state_path_for_tests(None)


def test_p3_3_provision_user_redis_socket_preserves_existing_memory_limit_when_omitted(tmp_path, monkeypatch):
    """P3-3: Calling provision_user_redis_socket(memory_mb=None) preserves an existing 512 MB limit."""
    from app.services import pg_redis

    pg_redis.set_state_path_for_tests(tmp_path / "pg_redis.json")
    try:
        monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
        first = pg_redis.provision_user_redis_socket(owner_id=42, linux_user="alice", owner_username="alice", memory_mb=512)
        assert first["memory_mb"] == 512

        # WordPress 1-Click calls with memory_mb=None: MUST NOT downgrade to 128 MB
        second = pg_redis.provision_user_redis_socket(owner_id=42, linux_user="alice", owner_username="alice", memory_mb=None)
        assert second["memory_mb"] == 512
    finally:
        pg_redis.set_state_path_for_tests(None)


def test_z5_p3_2_p3_3_p3_12_helper_and_updater_scripts_hardened():
    """Verify Z5 (no TOCTOU copy of ~/.redis/redis.conf), P3-2 (stdin pipe to reload_php_pool_owners),
    P3-3 (restart active spanel-redis on limit change), and P3-12 (legacy php-pool-security env migration)."""
    update_sh = (REPO_ROOT / "installer" / "update.sh").read_text(encoding="utf-8")
    non_comment_lines = [ln for ln in update_sh.splitlines() if not ln.lstrip().startswith("#")]
    assert not any("/.redis/redis.conf" in ln for ln in non_comment_lines), (
        "Z5 regression: update.sh must never read/copy ~/.redis/redis.conf"
    )
    assert "/etc/spanel/php-pool-security" in update_sh, "P3-12: update.sh must migrate legacy php-pool-security env files"

    helper_pg = (REPO_ROOT / "installer" / "files" / "helper.d" / "60-pg-redis.sh").read_text(encoding="utf-8")
    assert 'printf \'%s\\n\' "${_updated_pools[@]}" | reload_php_pool_owners' in helper_pg, "P3-2: pipe pools via stdin"
    assert 'systemctl restart "spanel-redis@${linux_user}.service"' in helper_pg, "P3-3: restart active redis on limit update"
