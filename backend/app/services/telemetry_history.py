"""PR-11: Lightweight SQLite-backed Telemetry History (1h / 24h / 7d / 30d).

Stores rolled-up time-series metrics in a dedicated WAL-mode SQLite file so
periodic metric writes never contend with the primary SPanel operational DB.
Retention tiers:
  - 1m  buckets: kept for 24 hours  (max 1,440 rows/scope)
  - 15m buckets: kept for 7 days    (max   672 rows/scope)
  - 1h  buckets: kept for 30 days   (max   720 rows/scope)
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

logger = logging.getLogger("spanel.telemetry_history")

_DEFAULT_DB_PATH = Path("/var/lib/spanel/telemetry_history.sqlite3")
_FALLBACK_DB_PATH = Path(__file__).resolve().parent.parent.parent / ".spanel_telemetry_history.sqlite3"

_lock = threading.Lock()
_custom_db_path: Path | None = None
_initialized_path: Path | None = None
_last_prune_ts: float = 0.0

TIERS: dict[str, tuple[int, int]] = {
    # tier_name: (bucket_seconds, retention_seconds)
    "1m": (60, 24 * 3600),
    "15m": (15 * 60, 7 * 24 * 3600),
    "1h": (3600, 30 * 24 * 3600),
}

RANGE_CONFIG: dict[str, tuple[str, int]] = {
    # range_key: (tier_name, window_seconds)
    "1h": ("1m", 3600),
    "24h": ("1m", 24 * 3600),
    "7d": ("15m", 7 * 24 * 3600),
    "30d": ("1h", 30 * 24 * 3600),
}


def set_db_path_for_tests(path: Path | None) -> None:
    """Override telemetry SQLite file path in tests."""
    global _custom_db_path, _initialized_path, _last_prune_ts
    with _lock:
        _custom_db_path = Path(path) if path is not None else None
        _initialized_path = None
        _last_prune_ts = 0.0


def _db_path() -> Path:
    if _custom_db_path is not None:
        return _custom_db_path
    try:
        if _DEFAULT_DB_PATH.parent.exists() and os.access(_DEFAULT_DB_PATH.parent, os.W_OK):
            return _DEFAULT_DB_PATH
    except OSError:
        pass
    return _FALLBACK_DB_PATH


def _connect() -> sqlite3.Connection:
    global _initialized_path
    path = _db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=5.0)
    conn.row_factory = sqlite3.Row
    if _initialized_path != path:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS telemetry_points (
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
                ram_mb_sum REAL NOT NULL DEFAULT 0,
                io_read_sum REAL NOT NULL DEFAULT 0,
                io_write_sum REAL NOT NULL DEFAULT 0,
                PRIMARY KEY (scope, tier, bucket_ts)
            )
            """
        )
        # Idempotent schema upgrade for existing pre-v1.5.0 SQLite telemetry stores (PR-23).
        existing_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(telemetry_points)").fetchall()
        }
        for col_name in ("ram_mb_sum", "io_read_sum", "io_write_sum"):
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE telemetry_points ADD COLUMN {col_name} REAL NOT NULL DEFAULT 0")
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_telemetry_lookup ON telemetry_points (scope, tier, bucket_ts)"
        )
        conn.commit()
        _initialized_path = path
    return conn


def _upsert_sample(
    conn: sqlite3.Connection,
    *,
    scope: str,
    ts: int,
    cpu: float,
    ram: float = 0.0,
    disk: float = 0.0,
    net_rx: float = 0.0,
    net_tx: float = 0.0,
    load1: float = 0.0,
    ram_mb: float = 0.0,
    io_read: float = 0.0,
    io_write: float = 0.0,
) -> None:
    for tier, (bucket_sec, _) in TIERS.items():
        bucket_ts = (ts // bucket_sec) * bucket_sec
        conn.execute(
            """
            INSERT INTO telemetry_points
                (scope, tier, bucket_ts, samples, cpu_sum, ram_sum, disk_sum,
                 net_rx_sum, net_tx_sum, load1_sum, ram_mb_sum, io_read_sum, io_write_sum)
            VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(scope, tier, bucket_ts) DO UPDATE SET
                samples      = samples + 1,
                cpu_sum      = cpu_sum + excluded.cpu_sum,
                ram_sum      = ram_sum + excluded.ram_sum,
                disk_sum     = disk_sum + excluded.disk_sum,
                net_rx_sum   = net_rx_sum + excluded.net_rx_sum,
                net_tx_sum   = net_tx_sum + excluded.net_tx_sum,
                load1_sum    = load1_sum + excluded.load1_sum,
                ram_mb_sum   = ram_mb_sum + excluded.ram_mb_sum,
                io_read_sum  = io_read_sum + excluded.io_read_sum,
                io_write_sum = io_write_sum + excluded.io_write_sum
            """,
            (scope, tier, bucket_ts, cpu, ram, disk, net_rx, net_tx, load1, ram_mb, io_read, io_write),
        )


def prune_expired(now_ts: int | None = None, *, force: bool = False) -> int:
    """Remove expired buckets beyond each tier's retention window."""
    global _last_prune_ts
    now = int(now_ts if now_ts is not None else time.time())
    if not force and (now - _last_prune_ts) < 600:
        return 0
    deleted = 0
    with _lock:
        try:
            conn = _connect()
            try:
                for tier, (_, retention_sec) in TIERS.items():
                    cutoff = now - retention_sec
                    cur = conn.execute(
                        "DELETE FROM telemetry_points WHERE tier = ? AND bucket_ts < ?",
                        (tier, cutoff),
                    )
                    deleted += max(0, cur.rowcount or 0)
                conn.commit()
                _last_prune_ts = float(now)
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to prune telemetry history", exc_info=True)
    return deleted


def record_sample(
    *,
    scope: str = "server",
    cpu: float = 0.0,
    ram: float = 0.0,
    disk: float = 0.0,
    net_rx: float = 0.0,
    net_tx: float = 0.0,
    load1: float = 0.0,
    ram_mb: float = 0.0,
    io_read: float = 0.0,
    io_write: float = 0.0,
    ts: int | None = None,
) -> None:
    """Record a single telemetry sample into all rollup tiers."""
    now = int(ts if ts is not None else time.time())
    with _lock:
        try:
            conn = _connect()
            try:
                _upsert_sample(
                    conn,
                    scope=scope,
                    ts=now,
                    cpu=max(0.0, float(cpu or 0.0)),
                    ram=max(0.0, float(ram or 0.0)),
                    disk=max(0.0, float(disk or 0.0)),
                    net_rx=max(0.0, float(net_rx or 0.0)),
                    net_tx=max(0.0, float(net_tx or 0.0)),
                    load1=max(0.0, float(load1 or 0.0)),
                    ram_mb=max(0.0, float(ram_mb or 0.0)),
                    io_read=max(0.0, float(io_read or 0.0)),
                    io_write=max(0.0, float(io_write or 0.0)),
                )
                conn.commit()
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to record telemetry sample for %s", scope, exc_info=True)
    prune_expired(now)


def record_batch(samples: list[dict[str, Any]], *, ts: int | None = None) -> None:
    """Record multiple scoped samples in one atomic SQLite transaction."""
    if not samples:
        return
    now = int(ts if ts is not None else time.time())
    with _lock:
        try:
            conn = _connect()
            try:
                for item in samples:
                    _upsert_sample(
                        conn,
                        scope=str(item.get("scope") or "server"),
                        ts=int(item.get("ts") or now),
                        cpu=max(0.0, float(item.get("cpu") or 0.0)),
                        ram=max(0.0, float(item.get("ram") or 0.0)),
                        disk=max(0.0, float(item.get("disk") or 0.0)),
                        net_rx=max(0.0, float(item.get("net_rx") or 0.0)),
                        net_tx=max(0.0, float(item.get("net_tx") or 0.0)),
                        load1=max(0.0, float(item.get("load1") or 0.0)),
                        ram_mb=max(0.0, float(item.get("ram_mb") or 0.0)),
                        io_read=max(0.0, float(item.get("io_read") or 0.0)),
                        io_write=max(0.0, float(item.get("io_write") or 0.0)),
                    )
                conn.commit()
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to record telemetry batch", exc_info=True)
    prune_expired(now)


def units_for_scope(scope: str) -> dict[str, str]:
    """Return explicit metric unit labels so callers never conflate % with MB or net with disk I/O."""
    if str(scope or "").startswith("user:"):
        return {
            "cpu": "%",
            "ram_mb": "MB",
            "io_read": "B/s",
            "io_write": "B/s",
        }
    return {
        "cpu": "%",
        "ram": "%",
        "disk": "%",
        "net_rx": "B/s",
        "net_tx": "B/s",
        "load1": "load",
    }


def query_history(
    *,
    scope: str = "server",
    range_key: str = "24h",
    now_ts: int | None = None,
) -> dict[str, Any]:
    """Query rolled-up telemetry points for the requested time range."""
    key = range_key if range_key in RANGE_CONFIG else "24h"
    tier, window_sec = RANGE_CONFIG[key]
    bucket_sec = TIERS[tier][0]
    now = int(now_ts if now_ts is not None else time.time())
    since = now - window_sec
    is_user_scope = str(scope or "").startswith("user:")

    points: list[dict[str, Any]] = []
    with _lock:
        try:
            conn = _connect()
            try:
                rows = conn.execute(
                    """
                    SELECT bucket_ts, samples, cpu_sum, ram_sum, disk_sum,
                           net_rx_sum, net_tx_sum, load1_sum,
                           ram_mb_sum, io_read_sum, io_write_sum
                    FROM telemetry_points
                    WHERE scope = ? AND tier = ? AND bucket_ts >= ?
                    ORDER BY bucket_ts ASC
                    """,
                    (scope, tier, since),
                ).fetchall()
                for row in rows:
                    n = max(1, int(row["samples"] or 1))
                    # Y8: Legacy pre-v1.5.0 user:* rows stored MB in ram_sum and disk I/O in net_rx/tx_sum.
                    # Fall back cleanly when the new explicit columns are 0 so 30d history never zeroes out.
                    raw_ram_mb = float(row["ram_mb_sum"])
                    raw_io_r = float(row["io_read_sum"])
                    raw_io_w = float(row["io_write_sum"])
                    if is_user_scope:
                        if raw_ram_mb == 0.0 and float(row["ram_sum"]) > 0.0:
                            raw_ram_mb = float(row["ram_sum"])
                        if raw_io_r == 0.0 and float(row["net_rx_sum"]) > 0.0:
                            raw_io_r = float(row["net_rx_sum"])
                        if raw_io_w == 0.0 and float(row["net_tx_sum"]) > 0.0:
                            raw_io_w = float(row["net_tx_sum"])
                    point: dict[str, Any] = {
                        "ts": int(row["bucket_ts"]),
                        "cpu": round(float(row["cpu_sum"]) / n, 1),
                        "ram": 0.0 if is_user_scope else round(float(row["ram_sum"]) / n, 1),
                        "ram_mb": round(raw_ram_mb / n, 1),
                        "disk": round(float(row["disk_sum"]) / n, 1),
                        "net_rx": 0.0 if is_user_scope else round(float(row["net_rx_sum"]) / n, 1),
                        "net_tx": 0.0 if is_user_scope else round(float(row["net_tx_sum"]) / n, 1),
                        "io_read": round(raw_io_r / n, 1),
                        "io_write": round(raw_io_w / n, 1),
                        "load1": round(float(row["load1_sum"]) / n, 2),
                    }
                    points.append(point)
            finally:
                conn.close()
        except Exception:  # noqa: BLE001
            logger.debug("Failed to query telemetry history for %s", scope, exc_info=True)

    return {
        "scope": scope,
        "range": key,
        "tier": tier,
        "bucket_seconds": bucket_sec,
        "units": units_for_scope(scope),
        "points": points,
    }
