"""Tests for PR-06: secure allowlisted spanel-helper.d module loader & atomic deploy."""

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HELPER_SH = REPO_ROOT / "installer" / "files" / "spanel-helper.sh"
HELPER_D = REPO_ROOT / "installer" / "files" / "helper.d"
INSTALL_SH = REPO_ROOT / "installer" / "install.sh"
UPDATE_SH = REPO_ROOT / "installer" / "update.sh"
CI_YML = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def test_helper_modular_deploy_and_ci_wiring():
    assert (HELPER_D / "00-common.sh").is_file()
    helper_src = HELPER_SH.read_text(encoding="utf-8")
    assert "HELPER_ALLOWED_MODULES=(" in helper_src
    assert "/usr/local/lib/spanel-helper.d" in helper_src
    assert "load_helper_modules" in helper_src

    for script in (INSTALL_SH, UPDATE_SH):
        src = script.read_text(encoding="utf-8")
        assert "/usr/local/lib/spanel-helper.d" in src
        assert "0644 -o root -g root" in src

    ci_src = CI_YML.read_text(encoding="utf-8")
    assert "installer/files/helper.d/*.sh" in ci_src


def test_load_helper_modules_enforces_allowlist_and_rejects_symlinks(tmp_path):
    bash = shutil.which("bash")
    if not bash:
        pytest.skip("bash not available on this host")

    helper_src = HELPER_SH.read_text(encoding="utf-8")
    start = helper_src.index("load_helper_modules() {")
    end = helper_src.index("\nload_helper_modules\n", start)
    fn_src = helper_src[start:end]

    mod_dir = tmp_path / "helper.d"
    mod_dir.mkdir()
    (mod_dir / "00-common.sh").write_text('LOADED_MARKER="yes"\n', encoding="utf-8")

    # 1. Valid allowlisted regular file loads cleanly
    ok_script = tmp_path / "ok.sh"
    ok_script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        'HELPER_ALLOWED_MODULES=("00-common.sh")\n'
        + fn_src
        + f'\nload_helper_modules "{mod_dir}"\n'
        'echo "MARKER=$LOADED_MARKER"\n',
        encoding="utf-8",
    )
    res_ok = subprocess.run([bash, str(ok_script)], capture_output=True, text=True)
    assert res_ok.returncode == 0, res_ok.stderr
    assert "MARKER=yes" in res_ok.stdout

    # 2. Symlinked module is rejected
    evil_target = tmp_path / "evil.sh"
    evil_target.write_text("echo PWNED\n", encoding="utf-8")
    sym_dir = tmp_path / "sym.d"
    sym_dir.mkdir()
    (sym_dir / "00-common.sh").symlink_to(evil_target)

    sym_script = tmp_path / "sym.sh"
    sym_script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        'HELPER_ALLOWED_MODULES=("00-common.sh")\n'
        + fn_src
        + f'\nload_helper_modules "{sym_dir}"\n',
        encoding="utf-8",
    )
    res_sym = subprocess.run([bash, str(sym_script)], capture_output=True, text=True)
    assert res_sym.returncode != 0
    assert "PWNED" not in res_sym.stdout

    # 3. Path traversal in allowlist is rejected
    bad_name_script = tmp_path / "bad_name.sh"
    bad_name_script.write_text(
        "#!/usr/bin/env bash\nset -euo pipefail\n"
        'HELPER_ALLOWED_MODULES=("../evil.sh")\n'
        + fn_src
        + f'\nload_helper_modules "{mod_dir}"\n',
        encoding="utf-8",
    )
    res_bad = subprocess.run([bash, str(bad_name_script)], capture_output=True, text=True)
    assert res_bad.returncode != 0
