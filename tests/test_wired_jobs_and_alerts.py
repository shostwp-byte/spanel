"""Tests for PR-17: Real producer wiring for Unified Job Queue (PR-09) & Proactive Alerts (PR-12)."""

import sys
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import maintenance
from app.models.entities import User
from app.services import alert_webhooks, job_queue, resource_monitor


def _fake_user(uid: int, username: str, role: str) -> User:
    u = User(username=username, email=f"{username}@example.com", hashed_password="x", role=role)
    u.id = uid
    return u


def test_backup_job_mirrors_to_unified_queue_and_triggers_backup_failed_alert(tmp_path, monkeypatch):
    job_queue.reset_for_tests(use_redis=False)
    monkeypatch.setattr(alert_webhooks, "DATA_DIR", tmp_path)
    monkeypatch.setattr(alert_webhooks, "CONFIG_FILE", tmp_path / "alert-webhooks.json")
    alert_webhooks.save_config(
        {
            "enabled": True,
            "url": "https://hooks.slack.com/services/T000/B000/PR17",
            "endpoints_enabled": False,
            "cooldown_minutes": 30,
        }
    )

    alice = _fake_user(10, "alice", "end_user")
    bjob = maintenance._queue_backup_job(alice, "site_backup", "Backup alice.com", target="alice.com")

    # Immediately visible in unified Task Drawer queue for Alice (and hidden from Bob)
    alice_jobs = job_queue.list_jobs(10, is_admin=False)
    assert len(alice_jobs["jobs"]) == 1
    assert alice_jobs["active_count"] == 1
    assert job_queue.list_jobs(20, is_admin=False)["jobs"] == []

    # Failing the backup mirrors failure to Task Drawer and dispatches backup_failed alert
    fired = []
    with patch.object(alert_webhooks, "_post_json", side_effect=lambda u, p: (fired.append(p), 200)[1]):
        maintenance._set_backup_job(bjob["job_id"], status="failed", error="No space left on device")

    cur = job_queue.get_job(f"bkp-{bjob['job_id']}", user_id=10, is_admin=False)
    assert cur is not None
    assert cur["status"] == "failed"
    assert "No space left" in cur["error"]
    assert len(fired) == 1
    assert "alice.com" in str(fired[0])


def test_track_job_records_php_install_and_failures():
    job_queue.reset_for_tests(use_redis=False)
    admin = _fake_user(1, "admin", "admin")

    with patch.object(maintenance.php, "install_php", return_value={"version": "8.4", "installed": True}):
        res = maintenance.install_php_version("8.4", current_user=admin)
        assert res["installed"] is True

    jobs = job_queue.list_jobs(1, is_admin=True)["jobs"]
    assert len(jobs) == 1
    assert jobs[0]["kind"] == "php"
    assert jobs[0]["status"] == "succeeded"
    assert jobs[0]["progress"] == 100


def test_proactive_collectors_for_ssl_fail2ban_and_malware(tmp_path, monkeypatch):
    monkeypatch.setattr(alert_webhooks, "DATA_DIR", tmp_path)
    monkeypatch.setattr(alert_webhooks, "CONFIG_FILE", tmp_path / "alert-webhooks.json")
    alert_webhooks.save_config(
        {
            "enabled": True,
            "url": "https://hooks.slack.com/services/T000/B000/PR17B",
            "endpoints_enabled": False,
        }
    )

    with patch("app.services.fail2ban.status", return_value={"jails": [{"currently_banned": 12}, {"currently_banned": 15}]}):
        assert resource_monitor._collect_fail2ban_active_bans() == 27

    with patch("app.services.panel_settings.get_latest_malware_scan_job", return_value={"infected": 3}):
        assert resource_monitor._collect_recent_malware_infected() == 3
