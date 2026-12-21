"""Round 26 PR-B: Unit & behavioral tests for X2, X3, Y1, Y2, Y3, Y4, Y5, Y7, Y8, Y15."""
from __future__ import annotations

import sqlite3
import tempfile
import time
from pathlib import Path

from app.services import job_queue, telemetry_history

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_r26_x2_x3_y1_y7_helper_and_systemd_contracts():
    unit = (REPO_ROOT / "installer" / "files" / "spanel-redis@.service").read_text(encoding="utf-8")
    mod = (REPO_ROOT / "installer" / "files" / "helper.d" / "60-pg-redis.sh").read_text(encoding="utf-8")
    upd = (REPO_ROOT / "installer" / "update.sh").read_text(encoding="utf-8")

    # X2: Type=notify & config outside 0750 /etc/spanel
    assert "Type=notify" in unit
    assert "/etc/spanel-redis/%i.conf" in unit
    assert "/etc/spanel/redis/" not in unit
    assert 'conf_dir="/etc/spanel-redis"' in mod
    assert "/etc/spanel-redis" in upd

    # X3: PG password NEVER passed on -v pw=... argv
    assert '-v "pw=' not in mod
    assert "\\set pw '${pw}'" in mod

    # Y1: Role rollback when CREATE DATABASE fails
    assert "DROP ROLE IF EXISTS %I" in mod
    assert "rolled back role" in mod

    # Y7: Redis 7 FUNCTION and SCRIPT FLUSH blocked
    assert "-function -script|flush" in mod


def test_r26_y2_y3_terminal_pty_wallclock_and_executor_reap():
    src = (REPO_ROOT / "backend" / "app" / "api" / "terminal.py").read_text(encoding="utf-8")
    assert "last_recheck = loop.time()" in src
    assert "await loop.run_in_executor(None, _reap_pty_process, proc)" in src
    # Ping must not reset last_activity
    ping_block = src.split('if msg_type == "ping":', 1)[1].split('elif msg_type in ("pty_input", "input"):', 1)[0]
    assert "last_activity" not in ping_block


def test_r26_y4_dismissed_malware_job_is_not_resurrected():
    job_queue.reset_for_tests(use_redis=False)
    rec = job_queue.sync_malware_scan_record(
        {"id": "scan-9001", "status": "completed", "infected": 0, "target": "server"},
        owner_id=1,
        owner_username="admin",
    )
    assert rec is not None and rec["id"] == "mlw-scan-9001"
    assert job_queue.dismiss_job("mlw-scan-9001", user_id=1, is_admin=True) == "deleted"
    assert job_queue.is_job_dismissed("mlw-scan-9001") is True

    # Re-syncing the same finished scan MUST return None and not re-create the job
    res = job_queue.sync_malware_scan_record(
        {"id": "scan-9001", "status": "completed", "infected": 0, "target": "server"},
        owner_id=1,
        owner_username="admin",
    )
    assert res is None
    assert job_queue.get_job("mlw-scan-9001", user_id=1, is_admin=True) is None


def test_r26_y5_reconcile_orphaned_jobs_on_startup():
    job_queue.reset_for_tests(use_redis=False)
    # Create an in-process job stuck in "running" and an external malware job still "running"
    j_local = job_queue.create_job(kind="php", title="Install PHP 8.4", owner_id=1, owner_username="admin")
    j_local["status"] = "running"
    job_queue._save_job(j_local)
    job_queue.sync_external_job(
        job_id="mlw-live-1",
        kind="malware",
        title="Malware Scan",
        owner_id=1,
        owner_username="admin",
        status="running",
    )

    marked = job_queue.reconcile_orphaned_jobs_on_startup()
    assert marked == 1
    after_local = job_queue.get_job(j_local["id"], user_id=1, is_admin=True)
    assert after_local is not None and after_local["status"] == "failed"
    assert "restart" in after_local["error"].lower()
    # External job remains active (managed by reconcile_active_malware_jobs)
    after_ext = job_queue.get_job("mlw-live-1", user_id=1, is_admin=True)
    assert after_ext is not None and after_ext["status"] == "running"


def test_r26_y8_legacy_user_telemetry_rows_preserve_ram_and_io():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "legacy_tel.sqlite3"
        now = int(time.time())
        bucket = (now // 60) * 60
        conn = sqlite3.connect(str(db_path))
        conn.execute(
            """
            CREATE TABLE telemetry_points (
                scope TEXT NOT NULL,
                tier TEXT NOT NULL,
                bucket_ts INTEGER NOT NULL,
                samples INTEGER NOT NULL DEFAULT 1,
                cpu_sum REAL NOT NULL DEFAULT 0,
                ram_sum REAL NOT NULL DEFAULT 0,
                disk_sum REAL NOT NULL DEFAULT 0,
                net_rx_sum REAL NOT NULL DEFAULT 0,
                net_tx_sum REAL NOT NULL DEFAULT 0,
                load1_sum REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (scope, tier, bucket_ts)
            )
            """
        )
        # Pre-v1.5.0 user row: MB stored in ram_sum, disk IO stored in net_rx_sum / net_tx_sum
        conn.execute(
            "INSERT INTO telemetry_points VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            ("user:42", "1m", bucket, 2, 30.0, 1024.0, 0.0, 2000.0, 4000.0, 0.0),
        )
        conn.commit()
        conn.close()

        telemetry_history.set_db_path_for_tests(db_path)
        try:
            out = telemetry_history.query_history(scope="user:42", range_key="1h", now_ts=now)
            assert len(out["points"]) == 1
            pt = out["points"][0]
            assert pt["ram_mb"] == 512.0
            assert pt["io_read"] == 1000.0
            assert pt["io_write"] == 2000.0
            assert pt["ram"] == 0.0
        finally:
            telemetry_history.set_db_path_for_tests(None)


def test_r26_y15_semgrep_rules_cover_aliases_and_async_shell():
    rules = (REPO_ROOT / ".github" / "semgrep-rules.yml").read_text(encoding="utf-8")
    assert "create_subprocess_shell" in rules
    assert "shell=True" in rules
    assert "Loader=yaml.UnsafeLoader" in rules
    assert "AutoAddPolicy" in rules
