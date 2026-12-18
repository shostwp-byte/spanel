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


def test_purge_site_fastcgi_cache_isolates_by_domain(tmp_path, monkeypatch):
    assert nginx.FASTCGI_CACHE_DIR == Path("/var/cache/nginx/spanel-fastcgi")

    target_hit = tmp_path / "a1"
    alias_hit = tmp_path / "a2"
    suffix_other = tmp_path / "b1"
    other_site = tmp_path / "b2"
    target_hit.write_bytes(b"\x00\x01KEY: httpsGETshop.com/\nHTTP/1.1 200 OK\n")
    alias_hit.write_bytes(b"\x00\x01KEY: httpGETwww.shop.com/cart\nHTTP/1.1 200 OK\n")
    suffix_other.write_bytes(b"\x00\x01KEY: httpsGETshop.com.vn/\nHTTP/1.1 200 OK\n")
    other_site.write_bytes(b"\x00\x01KEY: httpsGETother.example.com/\nHTTP/1.1 200 OK\n")

    res = nginx.purge_site_fastcgi_cache("shop.com", aliases=["www.shop.com"], cache_dir=tmp_path)
    assert res["purged"] is True
    assert res["files_removed"] == 2
    assert not target_hit.exists()
    assert not alias_hit.exists()
    # V8: shop.com must NEVER purge shop.com.vn
    assert suffix_other.exists()
    assert other_site.exists()

    # Live mode invokes privileged root helper fastcgi-cache-purge-domain
    monkeypatch.setattr(nginx.settings, "command_dry_run", False)
    seen = {}

    def _fake_priv(cmd, helper_args=None, **kw):
        seen["cmd"] = cmd
        seen["args"] = list(helper_args or [])
        return type("R", (), {"returncode": 0, "stdout": "files_removed=4\n", "stderr": ""})()

    monkeypatch.setattr(nginx.shell, "privileged", _fake_priv)
    live_res = nginx.purge_site_fastcgi_cache("shop.com", aliases=["www.shop.com"])
    assert seen == {"cmd": "fastcgi-cache-purge-domain", "args": ["shop.com", "www.shop.com"]}
    assert live_res["purged"] is True
    assert live_res["files_removed"] == 4


def test_r25_v9_vhost_render_preserves_perf_settings_and_skips_auth_header(monkeypatch):
    monkeypatch.setenv("SPANEL_ENABLE_BROTLI", "1")
    monkeypatch.setattr(nginx, "_NGINX_BROTLI_CACHE", None)

    # V9: WordPress with fastcgi_cache_enabled=False omits cache blocks on render
    wp_no_cache = nginx.render_vhost(
        domain="wp.example.com",
        root_path="/home/u1/domains/wp.example.com",
        app_type="wordpress",
        php_version="8.3",
        waf_enabled=False,
        fastcgi_cache_enabled=False,
        brotli_enabled=True,
    )
    assert "fastcgi_cache SPANEL_FASTCGI;" not in wp_no_cache
    assert "brotli on;" in wp_no_cache

    # V9 + P3 #1: Laravel PHP site keeps FastCGI cache, Laravel bypass, Brotli, and skips Authorization header
    laravel_perf = nginx.render_vhost(
        domain="api.example.com",
        root_path="/home/u1/domains/api.example.com",
        app_type="php",
        rewrite_mode="laravel",
        php_version="8.3",
        waf_enabled=False,
        fastcgi_cache_enabled=True,
        fastcgi_cache_preset="laravel",
        brotli_enabled=True,
    )
    assert "brotli on;" in laravel_perf
    assert "fastcgi_cache SPANEL_FASTCGI;" in laravel_perf
    assert "laravel_session|XSRF-TOKEN" in laravel_perf
    assert 'if ($http_authorization != "") { set $spanel_skip_cache 1; }' in laravel_perf

    wp_tpl = (REPO_ROOT / "backend" / "app" / "templates" / "nginx" / "wordpress.conf.j2").read_text(encoding="utf-8")
    assert 'if ($http_authorization != "") { set $spanel_skip_cache 1; }' in wp_tpl


def test_r25_v10_ssl_collector_uses_helper_cert_info_and_p3_alerts_php(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    from unittest.mock import MagicMock

    from app.schemas.schemas import PhpConfigUpdate
    from app.services import alert_webhooks, php, resource_monitor, ssl as ssl_svc

    # V10: Let's Encrypt cert expiry resolved via ssl.cert_info helper when direct PEM unreadable
    exp_dt = datetime.now(timezone.utc) + timedelta(days=5, hours=12)
    not_after_str = exp_dt.strftime("%b %d %H:%M:%S %Y GMT")
    fake_site = MagicMock()
    fake_site.domain = "le.example.com"
    fake_site.ssl_cert_path = "/nonexistent/root-only/fullchain.pem"
    fake_site.ssl_source_domain = None
    fake_db = MagicMock()
    fake_db.query.return_value.filter.return_value.all.return_value = [fake_site]

    monkeypatch.setattr(ssl_svc, "cert_info", lambda name: {"not_after": not_after_str, "sans": [name]})
    items = resource_monitor._collect_expiring_ssl_domains(fake_db)
    assert len(items) == 1
    assert items[0]["domain"] == "le.example.com"
    assert 4 <= items[0]["days_remaining"] <= 6

    # P3 #2: update_php_ini does not pin OPcache keys matching 95-spanel-tune.ini
    conf_d = tmp_path / "8.4" / "fpm" / "conf.d"
    conf_d.mkdir(parents=True)
    (conf_d / "95-spanel-tune.ini").write_text(
        "opcache.memory_consumption = 256\nrealpath_cache_size = 4096K\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(php, "PHP_ETC_DIR", tmp_path)
    monkeypatch.setattr(php.settings, "command_dry_run", True)
    ini_text = php.update_php_ini(
        PhpConfigUpdate(
            php_version="8.4",
            memory_limit="512M",
            opcache_memory_consumption=256,  # matches 95-spanel-tune -> omitted
            opcache_interned_strings_buffer=32,  # custom -> written
            realpath_cache_size="4096K",  # matches 95-spanel-tune -> omitted
        )
    )
    assert "opcache.memory_consumption" not in ini_text
    assert "realpath_cache_size" not in ini_text
    assert "opcache.interned_strings_buffer = 32" in ini_text

    # P3 #5: Webhook URL blocks private/loopback literals
    for bad in ("https://127.0.0.1/hook", "https://10.0.0.5/hook", "https://169.254.169.254/latest", "https://localhost/hook"):
        try:
            alert_webhooks.validate_url(bad)
            raise AssertionError(f"Should reject internal webhook URL: {bad}")
        except ValueError:
            pass
    assert alert_webhooks.validate_url("https://hooks.slack.com/services/T00/B00/XXX").startswith("https://")
