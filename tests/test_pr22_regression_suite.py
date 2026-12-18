"""PR-22: Strict CI security gates & expanded real-code regression test suite.

Covers:
  - Helper module allowlist parity with installer/files/helper.d/, install.sh,
    update.sh, and panel-snapshot backup/restore.
  - PHP per-site security allowlist & INI value sanitization matrix.
  - SSH Direct Migration host/port, fingerprint, and multi-panel account parsing.
  - Google Drive backup credential & folder ID validation matrix.
  - Nginx vhost rendering matrix (app_type, SSL, Brotli, FastCGI presets,
    Permissions-Policy, HTTP flood config).
  - Site user, document root, PHP version, and domain root isolation boundaries.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.core import secrets
from app.services import backup_gdrive, nginx, php, site_users, ssh_migrate


REPO_ROOT = Path(__file__).resolve().parent.parent
HELPER_SH = REPO_ROOT / "installer" / "files" / "spanel-helper.sh"
HELPER_D = REPO_ROOT / "installer" / "files" / "helper.d"
INSTALL_SH = REPO_ROOT / "installer" / "install.sh"
UPDATE_SH = REPO_ROOT / "installer" / "update.sh"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"
SEMGREP_YML = REPO_ROOT / ".github" / "semgrep-rules.yml"


# ---------------------------------------------------------------------------
# 1. Helper module allowlist, strict root loader, and installer/updater parity
# ---------------------------------------------------------------------------


def _parse_allowed_helper_modules() -> list[str]:
    text = HELPER_SH.read_text(encoding="utf-8")
    m = re.search(r"HELPER_ALLOWED_MODULES=\((.*?)\)", text, re.S)
    assert m, "HELPER_ALLOWED_MODULES array missing in spanel-helper.sh"
    return re.findall(r'"([^"]+)"', m.group(1))


def test_helper_allowed_modules_match_helper_d_files_exactly():
    allowed = _parse_allowed_helper_modules()
    disk_files = sorted(p.name for p in HELPER_D.glob("*.sh"))
    assert sorted(allowed) == disk_files
    assert len(allowed) == len(set(allowed))


def test_helper_loader_enforces_strict_root_mode_for_installed_path():
    text = HELPER_SH.read_text(encoding="utf-8")
    assert 'if [[ "$script_real" == "/usr/local/sbin/spanel-helper" ]]; then' in text
    assert "/usr/local/lib/spanel-helper.d" in text
    assert "strict_root=1" in text


def test_install_and_update_scripts_deploy_helper_d_modules():
    install_text = INSTALL_SH.read_text(encoding="utf-8")
    update_text = UPDATE_SH.read_text(encoding="utf-8")
    assert "spanel-helper.d" in install_text
    assert "spanel-helper.d" in update_text


def test_panel_snapshot_preserves_helper_d_directory():
    text = HELPER_SH.read_text(encoding="utf-8")
    assert "/usr/local/lib/spanel-helper.d" in text
    assert "helper.d" in text


def test_ci_has_strict_pip_audit_and_semgrep_gates():
    ci_text = CI_YML.read_text(encoding="utf-8")
    assert "semgrep scan --config .github/semgrep-rules.yml --error" in ci_text
    assert 'echo "::warning::pip-audit' not in ci_text
    assert "pip-audit -r backend/requirements.txt" in ci_text
    assert SEMGREP_YML.is_file()


# ---------------------------------------------------------------------------
# 2. PHP per-site disable_functions allowlist & INI sanitization matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fn_name", sorted(php.PHP_CONTROLLABLE_DANGEROUS_FUNCTIONS))
def test_php_allowlisted_disable_function_accepted(fn_name: str):
    assert php.normalize_site_disabled_functions([fn_name]) == fn_name


@pytest.mark.parametrize(
    "bad_fn",
    [
        "eval",
        "exec;id",
        "shell_exec$(whoami)",
        "system|cat /etc/passwd",
        "../exec",
        "exec\nopen_basedir=/",
        "__default__",
        "__none__",
        "passthru`id`",
        "phpinfo",
        "curl_exec",
        "file_get_contents",
    ],
)
def test_php_non_allowlisted_or_injected_disable_function_rejected(bad_fn: str):
    with pytest.raises(ValueError):
        php.normalize_site_disabled_functions([bad_fn])


def test_php_normalize_site_disabled_functions_deduplicates_and_preserves_none():
    assert php.normalize_site_disabled_functions(None) is None
    assert php.normalize_site_disabled_functions([]) == ""
    res = php.normalize_site_disabled_functions(["exec", "system", "exec", "  popen  "])
    assert res == "exec,system,popen"


@pytest.mark.parametrize("good_val", ["256M", "64M", "300", "On", "Off", "1", "0", "UTC", "Asia/Ho_Chi_Minh"])
def test_php_safe_ini_value_accepts_valid(good_val: str):
    assert php._safe_ini_value(good_val) == good_val


@pytest.mark.parametrize(
    "bad_val",
    [
        "256M\nauto_prepend_file=/tmp/evil.php",
        "128M\r\nallow_url_include=On",
        "256M\x00null",
        "128M\rfoo",
    ],
)
def test_php_safe_ini_value_rejects_control_chars(bad_val: str):
    with pytest.raises(ValueError):
        php._safe_ini_value(bad_val)


# ---------------------------------------------------------------------------
# 3. SSH Direct Migration validation & multi-panel parser matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("198.51.100.10", 22),
        ("src-node.example.com", 2222),
        ("203.0.113.5", 65535),
        ("server-01.hosting.vn", 1),
    ],
)
def test_ssh_migrate_valid_host_port(host: str, port: int):
    h, p = ssh_migrate._validate_host_port(host, port)
    assert h == host
    assert p == port


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("", 22),
        ("   ", 22),
        ("-oProxyCommand=id", 22),
        ("host;id", 22),
        ("host$(whoami)", 22),
        ("host name", 22),
        ("198.51.100.10", -1),
        ("198.51.100.10", 65536),
    ],
)
def test_ssh_migrate_invalid_host_port_rejected(host: str, port: int):
    with pytest.raises(ValueError):
        ssh_migrate._validate_host_port(host, port)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("SHA256:abcDEF123456/+=", "SHA256:abcDEF123456/+"),
        ("  xyz789==  ", "SHA256:xyz789"),
        ("SHA256:a1b2c3d4e5f6", "SHA256:a1b2c3d4e5f6"),
        ("", ""),
    ],
)
def test_ssh_migrate_normalize_fingerprint(raw: str, expected: str):
    assert ssh_migrate.normalize_fingerprint(raw) == expected


@pytest.mark.parametrize(
    ("panel_type", "sample", "expected_users", "expected_domains"),
    [
        ("directadmin", "alice\talice.com\t1024\nbob\tbob.com,www.bob.com\t2048\n", ["alice", "bob"], [["alice.com"], ["bob.com", "www.bob.com"]]),
        ("cpanel", "blog2\tblog2.vn\t256\nshop1\tshop1.vn\t512\n", ["blog2", "shop1"], [["blog2.vn"], ["shop1.vn"]]),
        ("fastpanel", "fp_user1\tfp1.io\t4096\n", ["fp_user1"], [["fp1.io"]]),
        ("bpanel", "bpuser\tbp.example.com\t8192\n", ["bpuser"], [["bp.example.com"]]),
        ("spanel", "spuser1\tsp1.com\t100\nspuser2\tsp2.com\t200\n", ["spuser1", "spuser2"], [["sp1.com"], ["sp2.com"]]),
    ],
)
def test_ssh_migrate_parse_account_listing_panels(panel_type: str, sample: str, expected_users: list[str], expected_domains: list[list[str]]):
    accounts = ssh_migrate.parse_account_listing(panel_type, sample)
    assert [a["username"] for a in accounts] == expected_users
    assert [a["domains"] for a in accounts] == expected_domains
    assert all(a["panel_type"] == panel_type for a in accounts)


def test_ssh_migrate_parse_account_listing_ignores_unsafe_names():
    raw = "good_user\ta.com\t10\n../escape\tb.com\t10\nuser;rm\tc.com\t10\ngood_user2\td.com\t20\n"
    accounts = ssh_migrate.parse_account_listing("cpanel", raw)
    users = [a["username"] for a in accounts]
    assert users == ["good_user", "good_user2"]


# ---------------------------------------------------------------------------
# 4. Google Drive backup validation matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "valid_folder",
    [
        "1AbCdEfGhIjKlMnOpQrStUvWxYz012345",
        "folder_id-with_dash-1234",
        "0B_validFolderID987654321",
    ],
)
def test_gdrive_validate_folder_id_valid(valid_folder: str):
    assert backup_gdrive.validate_folder_id(valid_folder) == valid_folder


@pytest.mark.parametrize(
    "bad_folder",
    [
        "",
        None,
        "root",
        "short",
        "../secret",
        "folder with spaces",
        "id' or '1'='1",
        "id?fields=*",
        "a/b/c",
        "id\ninjected",
    ],
)
def test_gdrive_validate_folder_id_rejects_invalid_or_injection(bad_folder):
    with pytest.raises(ValueError):
        backup_gdrive.validate_folder_id(bad_folder)


def test_gdrive_parse_credentials_oauth_and_service_account():
    oauth_payload = json.dumps(
        {"client_id": "cid", "client_secret": "csec", "refresh_token": "rtok"}
    )
    t_oauth = SimpleNamespace(secret_key=secrets.encrypt(oauth_payload))
    parsed_oauth = backup_gdrive.parse_credentials(t_oauth)
    assert parsed_oauth["type"] == "oauth2"
    assert parsed_oauth["refresh_token"] == "rtok"

    sa_payload = json.dumps(
        {
            "type": "service_account",
            "client_email": "backup@demo.iam.gserviceaccount.com",
            "private_key": "-----BEGIN PRIVATE KEY-----\nTEST\n-----END PRIVATE KEY-----\n",
        }
    )
    t_sa = SimpleNamespace(secret_key=secrets.encrypt(sa_payload))
    parsed_sa = backup_gdrive.parse_credentials(t_sa)
    assert parsed_sa["type"] == "service_account"
    assert parsed_sa["client_email"] == "backup@demo.iam.gserviceaccount.com"


@pytest.mark.parametrize(
    "bad_json",
    [
        "",
        "not-json",
        "{}",
        json.dumps({"client_id": "only-id"}),
        json.dumps({"type": "service_account", "client_email": "x@y.com"}),
    ],
)
def test_gdrive_parse_credentials_rejects_incomplete_payloads(bad_json: str):
    t = SimpleNamespace(secret_key=secrets.encrypt(bad_json) if bad_json else "")
    with pytest.raises(backup_gdrive.GoogleDriveError):
        backup_gdrive.parse_credentials(t)


# ---------------------------------------------------------------------------
# 5. Nginx vhost rendering & security directives matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("app_type", "php_ver", "rewrite_mode", "app_port", "expected_snippet"),
    [
        ("wordpress", "8.3", None, None, "try_files $uri $uri/ /index.php?$query_string;"),
        ("php", "8.2", "laravel", None, "try_files $uri $uri/ /index.php?$query_string;"),
        ("php", "8.1", None, None, "fastcgi_pass unix:"),
        ("static", None, None, None, "try_files $uri $uri/ =404;"),
        ("application", None, None, 3000, "proxy_pass http://127.0.0.1:3000;"),
    ],
)
def test_nginx_render_vhost_matrix(app_type, php_ver, rewrite_mode, app_port, expected_snippet):
    conf = nginx.render_vhost(
        domain="matrix.example.com",
        root_path="/home/ciuser/matrix.example.com",
        app_type=app_type,
        php_version=php_ver,
        rewrite_mode=rewrite_mode,
        app_port=app_port,
        waf_enabled=False,
    )
    assert "server_name matrix.example.com" in conf
    assert expected_snippet in conf
    assert "Permissions-Policy" in conf


@pytest.mark.parametrize("preset", ["wordpress", "woocommerce", "laravel", "generic"])
def test_nginx_fastcgi_cache_presets_render_valid_directives(preset: str):
    conf = nginx.render_vhost(
        domain="cache.example.com",
        root_path="/home/ciuser/cache.example.com",
        app_type="wordpress",
        php_version="8.3",
        waf_enabled=False,
        fastcgi_cache_enabled=True,
        fastcgi_cache_preset=preset,
    )
    assert "fastcgi_cache SPANEL_FASTCGI;" in conf
    assert "X-FastCGI-Cache" in conf


@pytest.mark.parametrize("brotli", [True, False])
def test_nginx_brotli_toggle_renders_clean_vhost(brotli: bool):
    conf = nginx.render_vhost(
        domain="brotli.example.com",
        root_path="/home/ciuser/brotli.example.com",
        app_type="static",
        waf_enabled=False,
        brotli_enabled=brotli,
    )
    assert "server_name brotli.example.com" in conf
    if not brotli:
        assert "brotli on;" not in conf


@pytest.mark.parametrize(
    ("raw_cfg", "expected_req", "expected_win", "expected_burst"),
    [
        ({"access_limit_requests": 25, "access_limit_window": 10, "access_limit_burst": 50}, 25, 10, 50),
        ({"access_limit_requests": -5, "access_limit_window": 0, "access_limit_burst": -1}, 1, 1, 0),
        ({"access_limit_requests": 999999, "access_limit_window": 99999, "access_limit_burst": 999999}, 100000, 3600, 100000),
        ("invalid-json", nginx.HTTP_FLOOD_DEFAULTS["access_limit_requests"], nginx.HTTP_FLOOD_DEFAULTS["access_limit_window"], nginx.HTTP_FLOOD_DEFAULTS["access_limit_burst"]),
    ],
)
def test_nginx_http_flood_config_clamping(raw_cfg, expected_req: int, expected_win: int, expected_burst: int):
    out = nginx.validate_http_flood_config(raw_cfg)
    assert out["access_limit_requests"] == expected_req
    assert out["access_limit_window"] == expected_win
    assert out["access_limit_burst"] == expected_burst


def test_nginx_permissions_policy_normalization_preserves_safe_features():
    norm = nginx.normalize_permissions_policy(
        directives={"camera": "self", "microphone": "()", "geolocation": ""}
    )
    assert "camera=(self)" in norm
    assert "microphone=()" in norm
    assert "geolocation=()" in norm


@pytest.mark.parametrize("bad_val", ["self; add_header X-Pwn 1", "()\nreturn 200", "invalid-token"])
def test_nginx_permissions_policy_rejects_unsafe_values(bad_val: str):
    with pytest.raises(ValueError):
        nginx.normalize_permissions_policy(directives={"camera": bad_val})


# ---------------------------------------------------------------------------
# 6. Site user, PHP version, and document root isolation boundaries
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("good_user", ["alice", "user_01", "shop-prod", "web3user"])
def test_site_users_validate_linux_user_valid(good_user: str):
    assert site_users.validate_linux_user(good_user) == good_user


@pytest.mark.parametrize(
    "bad_user",
    [
        "",
        "ab",
        "root",
        "www-data",
        "spanel",
        "1startsdigit",
        "BadUpper",
        "user;id",
        "../etc",
        "a" * 33,
    ],
)
def test_site_users_validate_linux_user_rejected(bad_user: str):
    with pytest.raises(ValueError):
        site_users.validate_linux_user(bad_user)


@pytest.mark.parametrize("good_ver", ["5.6", "7.4", "8.0", "8.1", "8.2", "8.3", "8.4", "8.5"])
def test_site_users_validate_php_version_valid(good_ver: str):
    assert site_users.validate_php_version(good_ver) == good_ver


@pytest.mark.parametrize("bad_ver", ["", "4.0", "7.3", "9.9", "8.3;id", "../8.3", "none"])
def test_site_users_validate_php_version_rejected(bad_ver: str):
    with pytest.raises(ValueError):
        site_users.validate_php_version(bad_ver)


@pytest.mark.parametrize("good_docroot", ["public_html", "public", "public_html/web", "app/public"])
def test_site_users_validate_document_root_valid(good_docroot: str):
    assert site_users.validate_document_root(good_docroot) == good_docroot


@pytest.mark.parametrize(
    "bad_docroot",
    [
        "/etc/passwd",
        "../other",
        "public_html/../../etc",
        "public;id",
        "public$HOME",
    ],
)
def test_site_users_validate_document_root_rejected(bad_docroot: str):
    with pytest.raises(ValueError):
        site_users.validate_document_root(bad_docroot)


@pytest.mark.parametrize(
    ("path", "domain", "expected"),
    [
        ("/home/ciuser/example.com", "example.com", True),
        ("/home/ciuser/other.com", "example.com", False),
        ("/etc/example.com", "example.com", False),
    ],
)
def test_site_users_is_site_root_for_domain(path: str, domain: str, expected: bool):
    assert site_users.is_site_root_for_domain(path, domain) is expected
