"""Tests for PR-09: unified background job queue service & RBAC API."""

import sys
import time
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import deps, jobs as jobs_api
from app.models.entities import Role, User
from app.services import job_queue


def _fake_user(uid: int, username: str, role: Role) -> User:
    u = User(username=username, email=f"{username}@example.com", password_hash="x", role=role)
    u.id = uid
    return u


def test_job_queue_lifecycle_progress_logs_and_failure():
    job_queue.reset_for_tests(use_redis=False)

    def ok_work(reporter):
        reporter.update(35, "Downloading archive")
        reporter.log("step 1 ok")
        reporter.log("step 2 ok")
        return "Backup finished"

    job = job_queue.submit_job(
        kind="backup",
        title="Backup example.com",
        owner_id=10,
        owner_username="alice",
        fn=ok_work,
    )
    deadline = time.time() + 5
    while time.time() < deadline:
        cur = job_queue.get_job(job["id"], user_id=10, is_admin=False)
        if cur and cur["status"] == "succeeded":
            break
        time.sleep(0.03)

    cur = job_queue.get_job(job["id"], user_id=10, is_admin=False)
    assert cur is not None
    assert cur["status"] == "succeeded"
    assert cur["progress"] == 100
    assert cur["message"] == "Backup finished"
    assert cur["logs"] == ["step 1 ok", "step 2 ok"]

    def bad_work(reporter):
        reporter.log("starting...")
        raise RuntimeError("disk full")

    failed_job = job_queue.submit_job(
        kind="ssl",
        title="Issue SSL",
        owner_id=10,
        owner_username="alice",
        fn=bad_work,
    )
    deadline = time.time() + 5
    while time.time() < deadline:
        cur2 = job_queue.get_job(failed_job["id"], user_id=10, is_admin=False)
        if cur2 and cur2["status"] == "failed":
            break
        time.sleep(0.03)

    cur2 = job_queue.get_job(failed_job["id"], user_id=10, is_admin=False)
    assert cur2 is not None
    assert cur2["status"] == "failed"
    assert "disk full" in cur2["error"]


def test_job_queue_rbac_isolation_and_api_endpoints():
    job_queue.reset_for_tests(use_redis=False)

    j_alice = job_queue.create_job(kind="backup", title="Alice backup", owner_id=10, owner_username="alice")
    j_bob = job_queue.create_job(kind="ssl", title="Bob SSL", owner_id=20, owner_username="bob")

    # Mark Alice's job succeeded so she can dismiss it; leave Bob's queued (active)
    alice_rec = job_queue._load_job_raw(j_alice["id"])
    alice_rec["status"] = "succeeded"
    alice_rec["progress"] = 100
    job_queue._save_job(alice_rec)

    app = FastAPI()
    app.include_router(jobs_api.router, prefix="/api")

    # Bob cannot see or dismiss Alice's job, cannot dismiss his own queued job
    bob = _fake_user(20, "bob", Role.end_user)
    app.dependency_overrides[deps.get_current_user] = lambda: bob
    client = TestClient(app)

    resp = client.get("/api/jobs")
    assert resp.status_code == 200
    data = resp.json()
    assert [j["id"] for j in data["jobs"]] == [j_bob["id"]]
    assert data["active_count"] == 1

    assert client.get(f"/api/jobs/{j_alice['id']}").status_code == 404
    assert client.delete(f"/api/jobs/{j_alice['id']}").status_code == 404
    assert client.delete(f"/api/jobs/{j_bob['id']}").status_code == 409

    # Admin sees all jobs and can dismiss Alice's completed job
    admin = _fake_user(1, "admin", Role.admin)
    app.dependency_overrides[deps.get_current_user] = lambda: admin
    resp_admin = client.get("/api/jobs")
    assert resp_admin.status_code == 200
    assert len(resp_admin.json()["jobs"]) == 2
    assert client.delete(f"/api/jobs/{j_alice['id']}").status_code == 200
    assert client.get(f"/api/jobs/{j_alice['id']}").status_code == 404
