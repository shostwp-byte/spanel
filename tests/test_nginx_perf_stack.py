"""Tests for PR-13: Nginx Modern Performance Stack (HTTP/3, Brotli, FastCGI Page Cache & Purge)."""

import sys
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import nginx


def test_brotli_and_laravel_fastcgi_cache_blocks_and_rollback(tmp_path, monkeypatch):
    vhost = tmp_path / "shop.example.com.conf"
    original = (
        "server {\n"
        "    listen 443 ssl http2;\n"
        "    listen 443 quic reuseport;\n"
        "    server_name shop.example.com;\n"
        "    client_max_body_size 1100M;\n"
        "    location ~ \\.php$ {\n"
        "        fastcgi_pass unix:/run/php/php8.3-fpm.sock;\n"
        "        fastcgi_read_timeout 300;\n"
        "    }\n"
        "}\n"
    )
    vhost.write_text(original, encoding="utf-8")

    monkeypatch.setattr(nginx.settings, "command_dry_run", False)
    monkeypatch.setattr(nginx.settings, "nginx_sites_available", str(tmp_path))
    monkeypatch.setenv("SPANEL_ENABLE_HTTP3", "1")
    monkeypatch.setenv("SPANEL_ENABLE_BROTLI", "1")

    with patch.object(nginx, "_write_backup"), patch.object(nginx, "_test_and_reload") as reload_mock:
        res = nginx.update_site_performance_stack(
            "shop.example.com",
            brotli_enabled=True,
            fastcgi_cache_enabled=True,
            cache_preset="laravel",
            ssl_enabled=True,
        )
        assert reload_mock.called
        assert res["http3_enabled"] is True
        assert res["brotli_enabled"] is True
        assert res["fastcgi_cache_enabled"] is True
        assert res["cache_preset"] == "laravel"

        written = vhost.read_text(encoding="utf-8")
        assert "brotli on;" in written
        assert "fastcgi_cache SPANEL_FASTCGI;" in written
        assert "laravel_session|XSRF-TOKEN" in written

        # Disable both cleanly
        res2 = nginx.update_site_performance_stack(
            "shop.example.com",
            brotli_enabled=False,
            fastcgi_cache_enabled=False,
            ssl_enabled=True,
        )
        assert res2["brotli_enabled"] is False
        assert res2["fastcgi_cache_enabled"] is False
        written2 = vhost.read_text(encoding="utf-8")
        assert "brotli on;" not in written2
        assert "SPANEL FASTCGI CACHE" not in written2
        assert "SPANEL LARAVEL CACHE BYPASS" not in written2


def test_purge_site_fastcgi_cache_isolates_by_domain(tmp_path):
    target_hit = tmp_path / "a1"
    other_site = tmp_path / "b2"
    target_hit.write_bytes(b"\x00\x01KEY: httpsGETshop.example.com/\nHTTP/1.1 200 OK\n")
    other_site.write_bytes(b"\x00\x01KEY: httpsGETother.example.com/\nHTTP/1.1 200 OK\n")

    res = nginx.purge_site_fastcgi_cache("shop.example.com", cache_dir=tmp_path)
    assert res["purged"] is True
    assert res["files_removed"] == 1
    assert not target_hit.exists()
    assert other_site.exists()
