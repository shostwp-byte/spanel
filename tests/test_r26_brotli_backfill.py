"""Round 26 Audit Remediation tests for PR-D (X14 + Y26):
- X14: Alembic migration backfills brotli_enabled and fastcgi_cache_preset from existing
  Nginx vhosts on disk and makes columns nullable so pre-v1.4.2 Brotli/Laravel markers
  are never wiped during upgrade or subsequent vhost rewrites.
- Y26: tools/i18n/gen_vi.py detects and rejects conflicting duplicate keys across vi_part*.py.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from sqlalchemy import create_engine, text

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))


def _run_alembic(target_rev: str, db_url: str, conf_dir: Path) -> None:
    env = {
        **os.environ,
        "DATABASE_URL": db_url,
        "SPANEL_NGINX_CONF_DIR": str(conf_dir),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", target_rev],
        cwd=str(BACKEND_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"alembic upgrade {target_rev} failed:\n{proc.stdout}\n{proc.stderr}"


def test_x14_alembic_backfill_preserves_existing_brotli_and_laravel_vhosts(tmp_path):
    db_file = tmp_path / "x14_upgrade.sqlite"
    conf_dir = tmp_path / "conf.d"
    conf_dir.mkdir()

    # Create pre-v1.4.2 Nginx vhost files on disk BEFORE running backfill migration
    (conf_dir / "brotli.example.com.conf").write_text(
        "server {\n    # SPANEL BROTLI BEGIN\n    brotli on;\n    # SPANEL BROTLI END\n}\n",
        encoding="utf-8",
    )
    (conf_dir / "laravel.example.com.conf").write_text(
        "server {\n    # SPANEL FASTCGI CACHE BEGIN\n    # SPANEL LARAVEL CACHE BYPASS BEGIN\n}\n",
        encoding="utf-8",
    )
    (conf_dir / "plain.example.com.conf").write_text(
        "server {\n    listen 80;\n}\n",
        encoding="utf-8",
    )

    db_url = f"sqlite:///{db_file.as_posix()}"

    # Upgrade to v1.5.0 schema (website_php_security_columns) where brotli_enabled=0, preset='wordpress'
    _run_alembic("website_php_security_columns", db_url, conf_dir)

    engine = create_engine(db_url)
    try:
        with engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, username, email, hashed_password, role, is_active, created_at) "
                    "VALUES (1, 'alice', 'alice@example.com', 'x', 'end_user', 1, '2026-01-01 00:00:00')"
                )
            )
            for idx, dom in enumerate(
                ("brotli.example.com", "laravel.example.com", "plain.example.com", "novhost.example.com"),
                start=1,
            ):
                conn.execute(
                    text(
                        "INSERT INTO websites (id, domain, app_type, php_version, root_path, document_root, "
                        "owner_id, ssl_enabled, ssl_mode, status, nginx_custom, nginx_config_mode, "
                        "nginx_rewrite_mode, permissions_policy, brotli_enabled, fastcgi_cache_enabled, "
                        "fastcgi_cache_preset, php_open_basedir_enabled, waf_enabled, waf_default_rules, "
                        "waf_custom_rules, crs_enabled, http_flood_enabled, http_flood_config, created_at) "
                        "VALUES (:id, :dom, 'php', '8.4', :rp, 'public_html', 1, 0, 'none', 'active', "
                        "'', 'managed', 'none', '', 0, NULL, 'wordpress', 1, 1, '', '', 0, 0, '', '2026-01-01 00:00:00')"
                    ),
                    {"id": idx, "dom": dom, "rp": f"/home/alice/{dom}"},
                )

        # Now run X14 migration to head in isolated subprocess
        _run_alembic("head", db_url, conf_dir)

        with engine.connect() as conn:
            rows = {
                r[0]: (r[1], r[2], r[3])
                for r in conn.execute(
                    text("SELECT domain, brotli_enabled, fastcgi_cache_enabled, fastcgi_cache_preset FROM websites")
                ).fetchall()
            }
    finally:
        engine.dispose()

    # Existing Brotli marker backfilled to True
    assert bool(rows["brotli.example.com"][0]) is True
    # Existing Laravel cache bypass + FastCGI markers backfilled
    assert bool(rows["laravel.example.com"][1]) is True
    assert rows["laravel.example.com"][2] == "laravel"
    # Plain vhost stays False / wordpress
    assert bool(rows["plain.example.com"][0]) is False
    assert rows["plain.example.com"][2] == "wordpress"
    # Unreadable/missing vhost reset to NULL so rewrite_vhost inspects disk instead of wiping
    assert rows["novhost.example.com"][0] is None
    assert rows["novhost.example.com"][2] is None


def test_y26_gen_vi_succeeds_cleanly_without_conflicts(tmp_path):
    out = tmp_path / "vi_check.js"
    proc = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "i18n" / "gen_vi.py"), str(out)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"gen_vi.py reported conflicts: {proc.stderr}\n{proc.stdout}"
    assert out.is_file() and out.stat().st_size > 1000
