"""PR-23: Per-owner job queue isolation, async PHP install, and telemetry unit separation."""
from __future__ import annotations

import sqlite3
import tempfile
import time
from pathlib import Path

from app.services import job_queue, telemetry_history


class _FakeRedisPipeline:
    def __init__(self, store: "_FakeRedis") -> None:
        self._store = store
        self._ops: list = []

    def setex(self, key: str, ttl: int, val: str):
        self._ops.append(("setex", key, ttl, val))
        return self

    def zadd(self, key: str, mapping: dict[str, float]):
        self._ops.append(("zadd", key, mapping))
        return self

    def zremrangebyrank(self, key: str, start: int, stop: int):
        self._ops.append(("zremrangebyrank", key, start, stop))
        return self

    def expire(self, key: str, ttl: int):
        self._ops.append(("expire", key, ttl))
        return self

    def delete(self, key: str):
        self._ops.append(("delete", key))
        return self

    def zrem(self, key: str, member: str):
        self._ops.append(("zrem", key, member))
        return self

    def execute(self):
        for op in self._ops:
            name = op[0]
            if name == "setex":
                self._store.kv[op[1]] = op[3]
            elif name == "zadd":
                z = self._store.zsets.setdefault(op[1], {})
                z.update(op[2])
            elif name == "zremrangebyrank":
                key, start, stop = op[1], op[2], op[3]
                z = self._store.zsets.get(key, {})
                ordered = sorted(z.items(), key=lambda kv: kv[1])
                n = len(ordered)
                s = start if start >= 0 else max(0, n + start)
                e = stop if stop >= 0 else n + stop
                if s <= e and e >= 0:
                    for member, _ in ordered[s : e + 1]:
                        z.pop(member, None)
            elif name == "delete":
                self._store.kv.pop(op[1], None)
            elif name == "zrem":
                self._store.zsets.get(op[1], {}).pop(op[2], None)
        return []


class _FakeRedis:
    def __init__(self) -> None:
        self.kv: dict[str, str] = {}
        self.zsets: dict[str, dict[str, float]] = {}

    def pipeline(self) -> _FakeRedisPipeline:
        return _FakeRedisPipeline(self)

    def get(self, key: str):
        return self.kv.get(key)

    def mget(self, keys: list[str]):
        return [self.kv.get(k) for k in keys]

    def zrevrange(self, key: str, start: int, stop: int) -> list[str]:
        z = self.zsets.get(key, {})
        ordered = [m for m, _ in sorted(z.items(), key=lambda kv: kv[1], reverse=True)]
        return ordered[start : stop + 1]


def test_job_queue_per_owner_index_prevents_cross_tenant_eviction_in_memory():
    job_queue.reset_for_tests(use_redis=False)
    # Tenant B creates a job first
    job_b = job_queue.sync_external_job(
        job_id="bkp-tenant-b-1",
        kind="backup",
        title="Tenant B backup",
        owner_id=202,
        owner_username="tenant_b",
        status="succeeded",
        progress=100,
    )
    # Tenant A floods 220 terminal jobs (> global MAX_RETAINED_JOBS=200)
    for idx in range(220):
        job_queue.sync_external_job(
            job_id=f"bkp-tenant-a-{idx}",
            kind="backup",
            title=f"Tenant A #{idx}",
            owner_id=101,
            owner_username="tenant_a",
            status="succeeded",
            progress=100,
        )
    # Tenant B's job MUST still be listed and accessible
    res_b = job_queue.list_jobs(user_id=202, is_admin=False, limit=50)
    ids_b = [j["id"] for j in res_b["jobs"]]
    assert job_b["id"] in ids_b
    # Tenant A's own retention stays capped at MAX_RETAINED_JOBS_PER_OWNER
    res_a = job_queue.list_jobs(user_id=101, is_admin=False, limit=100)
    assert len(res_a["jobs"]) <= job_queue.MAX_RETAINED_JOBS_PER_OWNER


def test_job_queue_per_owner_redis_index_isolation_and_dismiss():
    job_queue.reset_for_tests(use_redis=False)
    fake = _FakeRedis()
    job_queue._redis_client = fake
    job_queue._redis_checked = True
    try:
        job_queue.sync_external_job(
            job_id="bkp-redis-b",
            kind="backup",
            title="Tenant B Redis backup",
            owner_id=303,
            owner_username="tenant_b",
            status="succeeded",
            progress=100,
        )
        # Flood global index with 210 jobs from Tenant A
        for idx in range(210):
            job_queue.sync_external_job(
                job_id=f"bkp-redis-a-{idx}",
                kind="backup",
                title=f"Tenant A #{idx}",
                owner_id=404,
                owner_username="tenant_a",
                status="succeeded",
                progress=100,
            )
        # Even after clearing in-memory cache (simulating multi-worker restart),
        # Tenant B's per-owner Redis sorted set still serves Tenant B's job!
        job_queue._mem_jobs.clear()
        assert "bkp-redis-b" not in fake.zsets.get(job_queue.JOB_INDEX_KEY, {})
        assert "bkp-redis-b" in fake.zsets.get(job_queue._user_index_key(303), {})
        res_b = job_queue.list_jobs(user_id=303, is_admin=False)
        assert [j["id"] for j in res_b["jobs"]] == ["bkp-redis-b"]

        # Dismissing removes from both global and per-owner Redis indices
        assert job_queue.dismiss_job("bkp-redis-b", user_id=303, is_admin=False) == "deleted"
        assert "bkp-redis-b" not in fake.zsets.get(job_queue._user_index_key(303), {})
    finally:
        job_queue.reset_for_tests(use_redis=False)


def test_telemetry_history_explicit_unit_separation_and_legacy_migration():
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "telemetry.sqlite3"
        # Seed a legacy pre-v1.5.0 schema WITHOUT ram_mb_sum / io_read_sum / io_write_sum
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
        conn.commit()
        conn.close()

        telemetry_history.set_db_path_for_tests(db_path)
        try:
            now = int(time.time())
            telemetry_history.record_batch(
                [
                    {
                        "scope": "server",
                        "cpu": 42.5,
                        "ram": 61.0,
                        "disk": 33.2,
                        "net_rx": 12000.0,
                        "net_tx": 8000.0,
                        "load1": 1.25,
                    },
                    {
                        "scope": "user:7",
                        "cpu": 18.0,
                        "ram_mb": 512.5,
                        "io_read": 4096.0,
                        "io_write": 2048.0,
                    },
                ],
                ts=now,
            )

            srv = telemetry_history.query_history(scope="server", range_key="1h", now_ts=now)
            assert srv["units"]["ram"] == "%"
            assert srv["units"]["net_rx"] == "B/s"
            assert len(srv["points"]) == 1
            assert srv["points"][0]["ram"] == 61.0
            assert srv["points"][0]["net_rx"] == 12000.0

            usr = telemetry_history.query_history(scope="user:7", range_key="1h", now_ts=now)
            assert usr["units"] == {"cpu": "%", "ram_mb": "MB", "io_read": "B/s", "io_write": "B/s"}
            assert len(usr["points"]) == 1
            pt = usr["points"][0]
            assert pt["cpu"] == 18.0
            assert pt["ram_mb"] == 512.5
            assert pt["io_read"] == 4096.0
            assert pt["io_write"] == 2048.0
            # Never conflate MB into ram (%) or disk I/O into network rx/tx
            assert pt["ram"] == 0.0
            assert pt["net_rx"] == 0.0
            assert pt["net_tx"] == 0.0
        finally:
            telemetry_history.set_db_path_for_tests(None)


def test_submit_job_runs_and_succeeds_asynchronously():
    job_queue.reset_for_tests(use_redis=False)
    job = job_queue.submit_job(
        kind="php",
        title="Install PHP 8.4",
        owner_id=1,
        owner_username="admin",
        fn=lambda r: (r.update(50, "Installing"), "PHP 8.4 installed")[1],
    )
    for _ in range(40):
        cur = job_queue.get_job(job["id"], user_id=1, is_admin=True)
        if cur and cur["status"] == "succeeded":
            break
        time.sleep(0.05)
    final = job_queue.get_job(job["id"], user_id=1, is_admin=True)
    assert final is not None
    assert final["status"] == "succeeded"
    assert final["progress"] == 100
    assert final["message"] == "PHP 8.4 installed"
