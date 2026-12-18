"""Tests for PR-18 & Round 25 V11/V13/V14/P3 #8/#10/#11: Interactive PTY, snapshots, and malware jobs."""

import asyncio
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import MagicMock

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import jobs as jobs_api, terminal as terminal_api
from app.services import job_queue, terminal


def test_pty_helper_module_enforces_mount_namespace_isolation_and_blocks_system_users():
    helper_dir = REPO_ROOT / "installer" / "files"
    helper_text = "\n".join(
        [(helper_dir / "spanel-helper.sh").read_text(encoding="utf-8")]
        + [p.read_text(encoding="utf-8") for p in sorted((helper_dir / "helper.d").glob("*.sh"))]
    )
    mod_text = (helper_dir / "helper.d" / "70-terminal-pty.sh").read_text(encoding="utf-8")

    assert '"70-terminal-pty.sh"' in helper_text
    assert "terminal-pty)" in helper_text
    # V13: snapshots include helper.d
    assert 'work/lib/spanel-helper.d' in helper_text

    # Mandatory Linux namespace, privilege confinement, and P3 #11 system-user & -prefix flags
    for flag in (
        "systemd-run",
        "--pty",
        "Slice=user-${uid}.slice",
        "PrivateTmp=yes",
        "ProtectProc=invisible",
        "ProcSubset=pid",
        "NoNewPrivileges=yes",
        "InaccessiblePaths=-/root -/etc/spanel -/opt/spanel",
        "TemporaryFileSystem=/home:ro",
        "BindPaths=${home_dir}",
        "TERM=xterm-256color",
        "_pty_is_reserved_user",
        "uid >= 1000",
    ):
        assert flag in mod_text, f"Missing isolation flag {flag} in 70-terminal-pty.sh"


def test_pty_session_limits_nonblocking_write_and_zombie_reaping():
    assert callable(terminal.pty_supported)
    assert callable(terminal.resize_pty)
    assert callable(terminal.spawn_pty_session)

    # V11: Per-user concurrent PTY slot cap enforced & released cleanly
    uid = 99991
    try:
        for _ in range(terminal_api.MAX_PTY_SESSIONS_PER_USER):
            assert terminal_api._acquire_pty_slot(uid) is True
        assert terminal_api._acquire_pty_slot(uid) is False
    finally:
        for _ in range(terminal_api.MAX_PTY_SESSIONS_PER_USER):
            terminal_api._release_pty_slot(uid)
    assert terminal_api._acquire_pty_slot(uid) is True
    terminal_api._release_pty_slot(uid)

    # V11: _reap_pty_process calls terminate() AND wait() so no zombies remain
    proc = MagicMock()
    proc.poll.return_value = None
    terminal_api._reap_pty_process(proc)
    proc.terminate.assert_called_once()
    proc.wait.assert_called()

    # V11: non-blocking write handles empty payload without blocking
    loop = asyncio.new_event_loop()
    try:
        assert loop.run_until_complete(terminal_api._write_pty_nonblocking(loop, -1, b"")) == 0
    finally:
        loop.close()


def test_v14_malware_job_reconciliation_stale_dismiss_and_super_admin_jobs(monkeypatch):
    # P3 #8: jobs API recognizes super_admin via is_admin_role()
    assert jobs_api.is_admin_role("super_admin") is True
    assert jobs_api.is_admin_role("admin") is True
    assert jobs_api.is_admin_role("end_user") is False

    # V14: mirrored mlw-* job starts running, then reconciles to succeeded when scan finishes
    job_queue.sync_external_job(
        job_id="mlw-scan123",
        kind="malware",
        title="Malware Scan (server)",
        owner_id=1,
        owner_username="admin",
        status="running",
        progress=20,
        message="Target: server",
    )
    assert job_queue.dismiss_job("mlw-scan123", 1, is_admin=True) == "running"

    from app.services import alert_webhooks, panel_settings

    fired = []
    monkeypatch.setattr(
        panel_settings,
        "get_malware_scan_job",
        lambda sid: {"id": sid, "status": "completed", "infected": 2, "target": "server"},
    )
    monkeypatch.setattr(
        alert_webhooks,
        "evaluate_proactive_thresholds",
        lambda **kw: fired.append(kw) or ["malware_detected"],
    )

    job_queue.reconcile_active_malware_jobs()
    updated = job_queue.get_job("mlw-scan123", 1, is_admin=True)
    assert updated is not None
    assert updated["status"] == "succeeded"
    assert updated["progress"] == 100
    assert fired and fired[0]["malware_infected"] == 2
    assert fired[0]["malware_scan_id"] == "scan123"
    assert job_queue.dismiss_job("mlw-scan123", 1, is_admin=True) == "deleted"

    # V14: stale external mlw-* job past TTL can be dismissed cleanly (no permanent 409)
    job_queue.sync_external_job(
        job_id="mlw-stale999",
        kind="malware",
        title="Stale Scan",
        owner_id=1,
        owner_username="admin",
        status="running",
        progress=20,
    )
    stale = job_queue._load_job_raw("mlw-stale999")
    stale["updated_at"] = (datetime.now(timezone.utc) - timedelta(hours=2)).isoformat()
    job_queue._save_job(stale)
    assert job_queue.dismiss_job("mlw-stale999", 1, is_admin=True) == "deleted"
