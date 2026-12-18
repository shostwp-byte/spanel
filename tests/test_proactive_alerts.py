"""Tests for PR-12: proactive operational threshold alerts, cooldown, and history."""

import sys
from pathlib import Path
from unittest.mock import patch

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.services import alert_webhooks


def test_proactive_thresholds_cooldown_and_history(tmp_path, monkeypatch):
    monkeypatch.setattr(alert_webhooks, "DATA_DIR", tmp_path)
    monkeypatch.setattr(alert_webhooks, "CONFIG_FILE", tmp_path / "alert-webhooks.json")

    saved = alert_webhooks.save_config(
        {
            "enabled": True,
            "url": "https://hooks.slack.com/services/T000/B000/XXXX",
            "format": "slack",
            "endpoints_enabled": False,
            "cooldown_minutes": 60,
            "thresholds": {
                "disk_warn_percent": 80,
                "disk_crit_percent": 92,
                "ssl_expiry_days": 14,
                "brute_force_bans_per_hour": 15,
            },
        }
    )
    assert saved["thresholds"]["disk_warn_percent"] == 80
    assert saved["thresholds"]["disk_crit_percent"] == 92
    for ev in ("disk_usage_high", "ssl_expiring_soon", "malware_detected", "brute_force_spike", "backup_failed"):
        assert ev in saved["all_events"]

    delivered_payloads = []

    def fake_post(url, payload):
        delivered_payloads.append((url, payload))
        return 200

    with patch.object(alert_webhooks, "_post_json", side_effect=fake_post):
        fired = alert_webhooks.evaluate_proactive_thresholds(
            disk_percent=94.5,
            expiring_ssl_domains=[{"domain": "example.com", "days_remaining": 5}],
            malware_infected=2,
            brute_force_bans=25,
            backup_failed_label="nightly-sftp",
        )
        assert set(fired) == {
            "disk_usage_high",
            "ssl_expiring_soon",
            "malware_detected",
            "brute_force_spike",
            "backup_failed",
        }
        assert len(delivered_payloads) == 5

        # Second immediate run must be suppressed by cooldown (0 new HTTP posts)
        alert_webhooks.evaluate_proactive_thresholds(
            disk_percent=95.0,
            expiring_ssl_domains=[{"domain": "example.com", "days_remaining": 5}],
            malware_infected=2,
            brute_force_bans=30,
            backup_failed_label="nightly-sftp",
        )
        assert len(delivered_payloads) == 5

    history = alert_webhooks.get_history(limit=10)
    assert len(history) == 5
    assert all(item["status"] == "delivered" for item in history)
    # Secret webhook URL must never leak into history entries
    assert all("hooks.slack.com" not in str(item) for item in history)
