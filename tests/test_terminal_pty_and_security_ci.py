"""Tests for PR-18: Interactive PTY Web Terminal isolation & Live Nginx/Security CI gates."""

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import terminal


def test_pty_helper_module_enforces_mount_namespace_isolation():
    helper_text = (REPO_ROOT / "installer" / "files" / "spanel-helper.sh").read_text(encoding="utf-8")
    mod_text = (REPO_ROOT / "installer" / "files" / "helper.d" / "70-terminal-pty.sh").read_text(encoding="utf-8")

    assert '"70-terminal-pty.sh"' in helper_text
    assert "terminal-pty)" in helper_text

    # Mandatory Linux namespace & privilege confinement flags
    for flag in (
        "systemd-run",
        "--pty",
        'Slice=user-${uid}.slice',
        "PrivateTmp=yes",
        "ProtectProc=invisible",
        "ProcSubset=pid",
        "NoNewPrivileges=yes",
        "InaccessiblePaths=/root /etc/spanel /opt/spanel",
        "TemporaryFileSystem=/home:ro",
        'BindPaths=${home_dir}',
        "TERM=xterm-256color",
    ):
        assert flag in mod_text, f"Missing isolation flag {flag} in 70-terminal-pty.sh"


def test_terminal_pty_api_frontend_and_ci_gates_wired():
    assert callable(terminal.pty_supported)
    assert callable(terminal.resize_pty)
    assert callable(terminal.spawn_pty_session)

    api_text = (REPO_ROOT / "backend" / "app" / "api" / "terminal.py").read_text(encoding="utf-8")
    assert "terminal.pty_supported()" in api_text
    assert '"pty_output"' in api_text
    assert '"pty_input"' in api_text
    assert "terminal.resize_pty(" in api_text

    fe_text = (REPO_ROOT / "frontend" / "src" / "components" / "Terminal.jsx").read_text(encoding="utf-8")
    assert "ptyModeRef" in fe_text
    assert "pty_output" in fe_text
    assert "pty_input" in fe_text

    ci_text = (REPO_ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    assert "nginx-validation:" in ci_text
    assert "sudo\", \"nginx\", \"-t\"" in ci_text
    assert "security-static:" in ci_text
    assert "shellcheck" in ci_text
    assert "bandit" in ci_text
    assert "pip-audit" in ci_text
