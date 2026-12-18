"""Tests for customizable PHP Settings (OPcache, realpath cache, limits, timezone)."""

import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from pydantic import ValidationError

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.schemas.schemas import PhpConfigUpdate
from app.services import php

HELPER_SH = REPO_ROOT / "installer" / "files" / "spanel-helper.sh"
PHP_CONFIG_JSX = REPO_ROOT / "frontend" / "src" / "pages" / "PhpConfig.jsx"


def test_php_config_update_schema_backward_compatible_and_full():
    legacy = PhpConfigUpdate(
        php_version="8.4",
        display_errors="Off",
        memory_limit="512m",
        upload_max_filesize="256M",
        post_max_size="256M",
        max_execution_time=120,
        max_input_time=120,
        max_input_vars=5000,
    )
    assert legacy.memory_limit == "512M"
    assert legacy.opcache_memory_consumption is None
    assert legacy.date_timezone is None

    full = PhpConfigUpdate(
        php_version="8.4",
        display_errors="Off",
        memory_limit="1024M",
        upload_max_filesize="512M",
        post_max_size="512M",
        max_execution_time=300,
        max_input_time=600,
        max_input_vars=10000,
        max_file_uploads=50,
        opcache_memory_consumption=512,
        opcache_interned_strings_buffer=32,
        opcache_max_accelerated_files=65407,
        opcache_revalidate_freq=30,
        opcache_validate_timestamps=0,
        realpath_cache_size="8192k",
        realpath_cache_ttl=1200,
        expose_php="Off",
        date_timezone="Asia/Ho_Chi_Minh",
    )
    assert full.realpath_cache_size == "8192K"
    assert full.opcache_memory_consumption == 512
    assert full.date_timezone == "Asia/Ho_Chi_Minh"


@pytest.mark.parametrize(
    "bad_kwargs",
    [
        {"opcache_memory_consumption": 8},
        {"opcache_memory_consumption": 8192},
        {"opcache_memory_consumption": 64, "opcache_interned_strings_buffer": 64},
        {"opcache_memory_consumption": 64, "opcache_interned_strings_buffer": 128},
        {"opcache_interned_strings_buffer": 2},
        {"opcache_max_accelerated_files": 50},
        {"opcache_validate_timestamps": 2},
        {"max_file_uploads": 0},
        {"realpath_cache_size": "invalid"},
        {"date_timezone": "../etc/passwd"},
        {"date_timezone": "Asia/Ho Chi Minh"},
        {"date_timezone": '"UTC"'},
    ],
)
def test_php_config_update_rejects_invalid_values(bad_kwargs):
    with pytest.raises(ValidationError):
        PhpConfigUpdate(php_version="8.4", **bad_kwargs)


def test_update_php_ini_renders_only_specified_optional_directives():
    with patch.object(settings, "command_dry_run", True):
        legacy_ini = php.update_php_ini(PhpConfigUpdate(php_version="8.4"))
        assert "memory_limit = 1024M" in legacy_ini
        assert "opcache.memory_consumption" not in legacy_ini
        assert "date.timezone" not in legacy_ini

        custom_ini = php.update_php_ini(
            PhpConfigUpdate(
                php_version="8.4",
                max_file_uploads=40,
                opcache_memory_consumption=512,
                opcache_interned_strings_buffer=32,
                opcache_max_accelerated_files=65407,
                opcache_revalidate_freq=15,
                opcache_validate_timestamps=0,
                realpath_cache_size="8M",
                realpath_cache_ttl=900,
                expose_php="Off",
                date_timezone="Asia/Ho_Chi_Minh",
            )
        )
        for expected in (
            "max_file_uploads = 40",
            "opcache.memory_consumption = 512",
            "opcache.interned_strings_buffer = 32",
            "opcache.max_accelerated_files = 65407",
            "opcache.revalidate_freq = 15",
            "opcache.validate_timestamps = 0",
            "realpath_cache_size = 8M",
            "realpath_cache_ttl = 900",
            "expose_php = Off",
            "date.timezone = Asia/Ho_Chi_Minh",
        ):
            assert expected in custom_ini

        restored_ini = php.restore_default_php_ini("8.4")
        assert "memory_limit = 1024M" in restored_ini
        assert "opcache.memory_consumption" not in restored_ini
        assert "date.timezone" not in restored_ini


def test_read_php_ini_respects_load_order_and_normalizes_values(tmp_path):
    fpm_dir = tmp_path / "8.4" / "fpm"
    conf_d = fpm_dir / "conf.d"
    conf_d.mkdir(parents=True)

    (fpm_dir / "php.ini").write_text(
        "\n".join(
            [
                "display_errors = On ; debug",
                "max_input_time = -1",
                "max_file_uploads = 35",
                'date.timezone = "UTC" ; default tz',
                "opcache.memory_consumption = 128",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (conf_d / "95-spanel-tune.ini").write_text(
        "\n".join(
            [
                "opcache.memory_consumption = 256",
                "opcache.interned_strings_buffer = 24",
                "opcache.max_accelerated_files = 65407",
                "realpath_cache_size = 4096k",
                "realpath_cache_ttl = 600",
                "expose_php = Off",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    (conf_d / "99-spanel.ini").write_text(
        "\n".join(
            [
                "display_errors = Off",
                "memory_limit = 2048M",
                "opcache.memory_consumption = 512",
                "opcache.validate_timestamps = 0",
                "date.timezone = Asia/Ho_Chi_Minh",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    with patch.object(php, "PHP_ETC_DIR", tmp_path):
        cfg = php.read_php_ini("8.4")

    assert cfg["display_errors"] == "Off"
    assert cfg["memory_limit"] == "2048M"
    assert cfg["max_input_time"] == 600  # -1 in php.ini safely ignored
    assert cfg["max_file_uploads"] == 35
    assert cfg["opcache_memory_consumption"] == 512  # 99-spanel overrides 95-spanel-tune
    assert cfg["opcache_interned_strings_buffer"] == 24  # inherited from 95-spanel-tune
    assert cfg["opcache_max_accelerated_files"] == 65407
    assert cfg["opcache_validate_timestamps"] == 0
    assert cfg["realpath_cache_size"] == "4096K"
    assert cfg["realpath_cache_ttl"] == 600
    assert cfg["expose_php"] == "Off"
    assert cfg["date_timezone"] == "Asia/Ho_Chi_Minh"


def test_helper_validate_php_config_file_rules(tmp_path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash not available on this host")

    helper_parts = [HELPER_SH.read_text(encoding="utf-8")]
    helper_parts.extend(p.read_text(encoding="utf-8") for p in sorted((HELPER_SH.parent / "helper.d").glob("*.sh")))
    helper_text = "\n".join(helper_parts)
    start = helper_text.index("validate_php_config_file() {")
    end = helper_text.index("\nvalidate_php_tune_file() {", start)
    fn_src = helper_text[start:end]

    script_file = tmp_path / "run_validate.sh"
    script_file.write_text(
        "#!/usr/bin/env bash\n"
        "set -euo pipefail\n"
        "deny() { echo \"DENY: $*\" >&2; exit 1; }\n"
        + fn_src
        + '\nvalidate_php_config_file "$1"\n',
        encoding="utf-8",
    )

    valid_ini = tmp_path / "valid.ini"
    valid_ini.write_text(
        "\n".join(
            [
                "display_errors = Off",
                "memory_limit = 1024M",
                "upload_max_filesize = 512M",
                "post_max_size = 512M",
                "max_execution_time = 300",
                "max_input_time = 600",
                "max_input_vars = 10000",
                "max_file_uploads = 50",
                "opcache.memory_consumption = 512",
                "opcache.interned_strings_buffer = 32",
                "opcache.max_accelerated_files = 65407",
                "opcache.revalidate_freq = 30",
                "opcache.validate_timestamps = 1",
                "realpath_cache_size = 4096K",
                "realpath_cache_ttl = 600",
                "expose_php = Off",
                "date.timezone = Asia/Ho_Chi_Minh",
            ]
        )
        + "\n",
        encoding="utf-8",
    )
    res_ok = subprocess.run([bash, str(script_file), str(valid_ini)], capture_output=True, text=True)
    assert res_ok.returncode == 0, res_ok.stderr

    for bad_line in (
        "auto_prepend_file = /tmp/evil.php",
        "opcache.memory_consumption = 99999",
        "opcache.validate_timestamps = 2",
        'date.timezone = "Asia/Ho_Chi_Minh"',
        "date.timezone = ../etc/passwd",
    ):
        bad_ini = tmp_path / "bad.ini"
        bad_ini.write_text(bad_line + "\n", encoding="utf-8")
        res_bad = subprocess.run([bash, str(script_file), str(bad_ini)], capture_output=True, text=True)
        assert res_bad.returncode != 0, f"Helper should reject: {bad_line}"


def test_php_config_page_exposes_customizable_fields():
    src = PHP_CONFIG_JSX.read_text(encoding="utf-8")
    for label in (
        "opcache.memory_consumption",
        "opcache.interned_strings_buffer",
        "opcache.max_accelerated_files",
        "opcache.revalidate_freq",
        "opcache.validate_timestamps",
        "max_file_uploads",
        "realpath_cache_size",
        "realpath_cache_ttl",
        "expose_php",
        "date.timezone",
    ):
        assert label in src, f"Missing {label} in PhpConfig.jsx"
