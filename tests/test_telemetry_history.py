"""Tests for PR-11: SQLite telemetry history rollup, pruning, and RBAC API."""

import sys
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import deps, resources as resources_api
from app.core.database import get_db
from app.models.entities import User
from app.services import telemetry_history


def _fake_user(uid: int, username: str, role: str) -> User:
    u = User(username=username, email=f"{username}@example.com", hashed_password="x", role=role)
    u.id = uid
    return u


def test_telemetry_rollup_averages_tiers_and_pruning(tmp_path):
    db_file = tmp_path / "telemetry.sqlite3"
    telemetry_history.set_db_path_for_tests(db_file)
    try:
        now = 1_760_000_000  # aligned cleanly
        # Two samples within the same 1-minute bucket average cleanly
        telemetry_history.record_sample(scope="server", cpu=20.0, ram=40.0, disk=30.0, ts=now - 20)
        telemetry_history.record_sample(scope="server", cpu=40.0, ram=60.0, disk=30.0, ts=now - 10)
        # Old sample beyond 24h (pruned from 1m, retained in 15m and 1h)
        telemetry_history.record_sample(scope="server", cpu=15.0, ram=35.0, ts=now - 36 * 3600)
        # Very old sample beyond 30d (pruned from all tiers)
        telemetry_history.record_sample(scope="server", cpu=99.0, ram=99.0, ts=now - 40 * 24 * 3600)

        pruned = telemetry_history.prune_expired(now_ts=now, force=True)
        assert pruned >= 3

        h1 = telemetry_history.query_history(scope="server", range_key="1h", now_ts=now)
        assert h1["tier"] == "1m"
        assert len(h1["points"]) == 1
        assert h1["points"][0]["cpu"] == 30.0
        assert h1["points"][0]["ram"] == 50.0

        h7 = telemetry_history.query_history(scope="server", range_key="7d", now_ts=now)
        assert h7["tier"] == "15m"
        assert len(h7["points"]) == 2

        h30 = telemetry_history.query_history(scope="server", range_key="30d", now_ts=now)
        assert h30["tier"] == "1h"
        assert len(h30["points"]) == 2
        assert all(p["cpu"] != 99.0 for p in h30["points"])
    finally:
        telemetry_history.set_db_path_for_tests(None)


def test_telemetry_history_endpoint_rbac(tmp_path):
    db_file = tmp_path / "telemetry_api.sqlite3"
    telemetry_history.set_db_path_for_tests(db_file)
    try:
        now = int(time.time())
        telemetry_history.record_batch(
            [
                {"scope": "server", "cpu": 25.0, "ram": 45.0},
                {"scope": "user:10", "cpu": 12.0, "ram": 128.0},
                {"scope": "user:20", "cpu": 55.0, "ram": 512.0},
            ],
            ts=now,
        )

        app = FastAPI()
        app.include_router(resources_api.router, prefix="/api")
        app.dependency_overrides[get_db] = lambda: None

        # End user sees only their own scope and gets 403 for other users
        alice = _fake_user(10, "alice", "end_user")
        app.dependency_overrides[deps.get_current_user] = lambda: alice
        client = TestClient(app)

        r_self = client.get("/api/resources/telemetry/history?range=1h")
        assert r_self.status_code == 200
        assert r_self.json()["scope"] == "user:10"
        assert len(r_self.json()["points"]) == 1

        assert client.get("/api/resources/telemetry/history?range=1h&user_id=20").status_code == 403
        assert client.get("/api/resources/telemetry/history?range=invalid").status_code == 400

        # Admin sees server-wide scope by default and can inspect any user
        admin = _fake_user(1, "admin", "admin")
        app.dependency_overrides[deps.get_current_user] = lambda: admin
        r_srv = client.get("/api/resources/telemetry/history?range=30d")
        assert r_srv.status_code == 200
        assert r_srv.json()["scope"] == "server"
        assert r_srv.json()["tier"] == "1h"

        r_u20 = client.get("/api/resources/telemetry/history?range=7d&user_id=20")
        assert r_u20.status_code == 200
        assert r_u20.json()["scope"] == "user:20"
        assert r_u20.json()["points"][0]["cpu"] == 55.0
    finally:
        telemetry_history.set_db_path_for_tests(None)
