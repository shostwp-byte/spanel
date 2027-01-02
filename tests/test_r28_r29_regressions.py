"""Regression tests for Round 28 (A1, P3-1, P3-8) and Round 29 (B1, B2, P3-1..P3-5)."""

import sys
import threading
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "backend"))

from app.api import wordpress_manager
from app.core.config import settings
from app.core.database import Base
from app.models.entities import DatabaseAccount, User, Website
from app.services import db_backends, mariadb, remote_mysql, resource_monitor, site_apps, storage_quota
from app.services.remote_mysql import RemoteDatabaseError, RemoteMySQLBackend
from app.services.shell import CommandResult, ShellRunner


# ---------------------------------------------------------------------------
# R28 A1 + P3-8 + P3-1: Bounded exec output, concurrency lock, FIFO hardening
# ---------------------------------------------------------------------------


def test_shell_runner_max_output_bytes_caps_memory_and_kills_process():
    runner = ShellRunner()
    orig_dry = settings.command_dry_run
    settings.command_dry_run = False
    try:
        # Emit ~5 MB to stdout; cap at 32 KB so process must be killed quickly and output bounded.
        cmd = [sys.executable, "-c", "import sys; sys.stdout.write('A' * (5 * 1024 * 1024)); sys.stdout.flush()"]
        res = runner.run(cmd, check=False, timeout=15, max_output_bytes=32768)
        assert res.returncode == 137
        assert "truncated" in res.stderr.lower()
        assert len(res.stdout.encode("utf-8")) <= 32768
    finally:
        settings.command_dry_run = orig_dry


def test_exec_in_app_enforces_single_concurrent_command_per_app():
    owner = SimpleNamespace(username="tenant1")
    app = SimpleNamespace(id=9911, name="demo-app", kind="docker", owner=owner)
    entered = threading.Event()
    release = threading.Event()

    def _slow_priv(*args, **kwargs):
        assert kwargs.get("max_output_bytes") == site_apps.EXEC_MAX_OUTPUT_BYTES
        entered.set()
        release.wait(timeout=5)
        return CommandResult(command="site-app-exec", returncode=0, stdout="ok\n", stderr="")

    results = []

    def _first():
        results.append(site_apps.exec_in_app(app, command="echo hi"))

    with patch.object(site_apps.shell, "privileged", side_effect=_slow_priv):
        t = threading.Thread(target=_first)
        t.start()
        assert entered.wait(timeout=3)
        try:
            with pytest.raises(ValueError, match="already running"):
                site_apps.exec_in_app(app, command="echo second")
        finally:
            release.set()
            t.join(timeout=5)

    assert len(results) == 1
    assert results[0]["ok"] is True


def test_helper_exec_and_upload_zip_hardening_markers():
    helper_text = (REPO_ROOT / "installer" / "files" / "spanel-helper.sh").read_text(encoding="utf-8")
    # R28 P3-8: container-side timeout stops hung commands inside container
    assert 'exec timeout -k 5 120 sh -c "$1"' in helper_text
    # R28 P3-1: FIFO protection (O_NONBLOCK on stdin & non-regular file rejection + atomic rename in upload-zip)
    assert "os.O_NONBLOCK" in helper_text
    assert "Refusing to overwrite non-regular file in application directory" in helper_text
    assert "os.replace(tmp_leaf, leaf, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)" in helper_text


# ---------------------------------------------------------------------------
# R29 B1 + P3-1 + P3-2: mariadb.optimize_database & RemoteMySQLBackend.optimize
# ---------------------------------------------------------------------------


def test_mariadb_optimize_raises_on_sql_failure_and_msg_type_error():
    orig_dry = settings.command_dry_run
    settings.command_dry_run = False
    try:
        # 1. Listing tables fails -> must raise, NOT silently return 0
        with patch.object(
            mariadb,
            "_run_sql",
            return_value=CommandResult(command="mariadb", returncode=1, stdout="", stderr="ERROR 1045 Access denied"),
        ):
            with pytest.raises(RuntimeError, match="Access denied"):
                mariadb.optimize_database("app_db")

        # 2. OPTIMIZE TABLE returns non-zero rc -> must raise
        calls = []

        def _fail_optimize(sql, **_kw):
            calls.append(sql)
            if len(calls) == 1:
                return CommandResult(command="mariadb", returncode=0, stdout="wp_posts\tInnoDB\n", stderr="")
            return CommandResult(command="mariadb", returncode=1, stdout="", stderr="ERROR 1205 Lock wait timeout")

        with patch.object(mariadb, "_run_sql", side_effect=_fail_optimize):
            with pytest.raises(RuntimeError, match="Lock wait timeout"):
                mariadb.optimize_database("app_db")

        # 3. OPTIMIZE TABLE exits 0 but reports Msg_type=error (e.g. crashed table) -> must raise
        calls.clear()

        def _row_error(sql, **_kw):
            calls.append(sql)
            if len(calls) == 1:
                return CommandResult(command="mariadb", returncode=0, stdout="wp_posts\tMyISAM\n", stderr="")
            return CommandResult(
                command="mariadb",
                returncode=0,
                stdout="app_db.wp_posts\toptimize\terror\tTable is marked as crashed\n",
                stderr="",
            )

        with patch.object(mariadb, "_run_sql", side_effect=_row_error):
            with pytest.raises(RuntimeError, match="marked as crashed"):
                mariadb.optimize_database("app_db")
    finally:
        settings.command_dry_run = orig_dry


def test_mariadb_optimize_handles_over_40_tables_and_repairs_myisam():
    orig_dry = settings.command_dry_run
    settings.command_dry_run = False
    try:
        # 120 tables (100 InnoDB + 20 MyISAM) -> exceeds old LIMIT 40 cap
        listing = "\n".join(
            [f"t_inno_{i}\tInnoDB" for i in range(100)] + [f"t_myisam_{i}\tMyISAM" for i in range(20)]
        ) + "\n"
        sql_log = []

        def _fake_sql(sql, **_kw):
            sql_log.append(sql)
            if "INFORMATION_SCHEMA.TABLES" in sql:
                assert "LIMIT 200" in sql
                return CommandResult(command="mariadb", returncode=0, stdout=listing, stderr="")
            if "REPAIR TABLE" in sql:
                rows = "\n".join(f"big_db.t_myisam_{i}\trepair\tstatus\tOK" for i in range(20)) + "\n"
                return CommandResult(command="mariadb", returncode=0, stdout=rows, stderr="")
            rows = "\n".join(
                [
                    f"big_db.t_inno_{i}\toptimize\tnote\tTable does not support optimize, doing recreate + analyze instead"
                    for i in range(100)
                ]
                + [f"big_db.t_inno_{i}\toptimize\tstatus\tOK" for i in range(100)]
                + [f"big_db.t_myisam_{i}\toptimize\tstatus\tOK" for i in range(20)]
            ) + "\n"
            return CommandResult(command="mariadb", returncode=0, stdout=rows, stderr="")

        with patch.object(mariadb, "_run_sql", side_effect=_fake_sql):
            res = mariadb.optimize_database("big_db", repair_non_innodb=True)

        assert res["optimized_tables"] == 120
        assert res["repaired_tables"] == 20
        assert any("REPAIR TABLE" in s for s in sql_log)
    finally:
        settings.command_dry_run = orig_dry


def test_remote_mysql_optimize_checks_msg_type_and_handles_over_30_tables():
    from contextlib import contextmanager

    backend = RemoteMySQLBackend(SimpleNamespace(id=1, name="rm1"))
    fake_tables = [(f"tbl_{i}", "MyISAM" if i < 5 else "InnoDB") for i in range(60)]
    executed = []

    class _FakeCursor:
        def __init__(self):
            self._rows = []

        def execute(self, sql, params=None):
            executed.append((sql, params))
            if "information_schema.TABLES" in sql:
                self._rows = list(fake_tables)
            elif sql.startswith("REPAIR TABLE"):
                self._rows = [(f"rem.{t}", "repair", "status", "OK") for t, eng in fake_tables if eng == "MyISAM"]
            elif sql.startswith("OPTIMIZE TABLE"):
                self._rows = [(f"rem.{t}", "optimize", "status", "OK") for t, _ in fake_tables]

        def fetchall(self):
            return self._rows

    @contextmanager
    def _ok_cursor(_host, **_kw):
        yield _FakeCursor()

    with patch.object(remote_mysql, "admin_cursor", side_effect=_ok_cursor):
        res = backend.optimize("rem_db", repair_non_innodb=True)

    assert res["optimized_tables"] == 60
    assert res["repaired_tables"] == 5

    # Error row in OPTIMIZE must raise RemoteDatabaseError
    class _ErrCursor(_FakeCursor):
        def execute(self, sql, params=None):
            if "information_schema.TABLES" in sql:
                self._rows = [("broken_tbl", "MyISAM")]
            elif sql.startswith("OPTIMIZE TABLE"):
                self._rows = [("rem.broken_tbl", "optimize", "error", "Corrupt index")]

    @contextmanager
    def _err_cursor(_host, **_kw):
        yield _ErrCursor()

    with patch.object(remote_mysql, "admin_cursor", side_effect=_err_cursor):
        with pytest.raises(RemoteDatabaseError, match="Corrupt index"):
            backend.optimize("rem_db", repair_non_innodb=False)


# ---------------------------------------------------------------------------
# R29 B1 + P3-4 + P3-5: WP optimize_db DB_NAME match, hooks, & WP-CLI filter
# ---------------------------------------------------------------------------


def test_wp_cli_error_filter_strips_only_php_warnings_and_keeps_wp_cli_warnings():
    orig_dry = settings.command_dry_run
    settings.command_dry_run = False
    try:
        res = SimpleNamespace(
            returncode=1,
            stdout="",
            stderr=(
                "PHP Warning: is_readable(): open_basedir restriction in effect.\n"
                "PHP Notice: Undefined index: foo\n"
                "PHP Deprecated: Creation of dynamic property\n"
                "Warning: nosuch: Couldn't find 'nosuch'.\n"
                "Error: No plugins installed.\n"
            ),
        )
        with pytest.raises(HTTPException) as exc:
            wordpress_manager._require_wp_cli_ok(res, "Install plugin")
        detail = exc.value.detail
        assert "open_basedir" not in detail
        assert "Undefined index" not in detail
        assert "Deprecated" not in detail
        assert "Warning: nosuch: Couldn't find 'nosuch'." in detail
        assert "Error: No plugins installed." in detail
    finally:
        settings.command_dry_run = orig_dry


def test_wp_optimize_db_skips_native_when_db_name_mismatches_and_runs_hooks_on_match():
    test_engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=test_engine)
    db = sessionmaker(bind=test_engine)()
    try:
        owner = User(username="ftil9", email="ftil9@example.com", hashed_password="x", role="end_user")
        db.add(owner)
        db.commit()
        db.refresh(owner)

        site = Website(
            domain="ftil9.example.com",
            owner_id=owner.id,
            root_path="/home/ftil9/ftil9.example.com",
            document_root="public_html",
            linux_user="ftil9",
            php_version="8.3",
            app_type="wordpress",
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        db_acc = DatabaseAccount(
            owner_id=owner.id,
            website_id=site.id,
            db_name="ftil9_old",
            db_user="ftil9_old",
            db_password="x",
        )
        db.add(db_acc)
        db.commit()
        db.refresh(db_acc)

        native_called = []
        wp_cli_called = []

        class _FakeBackend:
            def optimize(self, db_name, *, repair_non_innodb=False):
                native_called.append((db_name, repair_non_innodb))
                return {"optimized_tables": 8, "repaired_tables": 1, "db_name": db_name}

        # Case 1: wp-config.php points to an external DB not matching db_acc -> MUST fall back to WP-CLI
        with (
            patch.object(wordpress_manager, "_load_toolkit_state", return_value={"instances": {}}),
            patch.object(
                wordpress_manager,
                "_read_wp_file_text",
                return_value="define('DB_NAME', 'external_other_db');",
            ),
            patch.object(db_backends, "backend_for", return_value=_FakeBackend()),
            patch.object(
                wordpress_manager,
                "_run_wp_cli",
                side_effect=lambda *a, **kw: (wp_cli_called.append(a), CommandResult("wp", 0, "ok", ""))[1],
            ),
        ):
            wordpress_manager.execute_wp_tool(
                site.id,
                wordpress_manager.WpToolsActionPayload(action="optimize_db"),
                db=db,
                current_user=owner,
            )
        assert native_called == []
        assert len(wp_cli_called) == 2  # db repair + db optimize

        # Case 2: wp-config.php matches db_acc -> native optimize + quota/storage/audit hooks
        quota_calls = []
        storage_calls = []
        audit_calls = []
        with (
            patch.object(wordpress_manager, "_load_toolkit_state", return_value={"instances": {}}),
            patch.object(
                wordpress_manager,
                "_read_wp_file_text",
                return_value="define('DB_NAME', 'ftil9_old');",
            ),
            patch.object(db_backends, "backend_for", return_value=_FakeBackend()),
            patch.object(resource_monitor, "collect_and_enforce_mysql_quotas", side_effect=lambda _d: quota_calls.append(1)),
            patch.object(storage_quota, "forget_user_storage", side_effect=lambda uid: storage_calls.append(uid)),
            patch.object(wordpress_manager, "log_action", side_effect=lambda *a, **kw: audit_calls.append(kw.get("action") or a[2])),
        ):
            res = wordpress_manager.execute_wp_tool(
                site.id,
                wordpress_manager.WpToolsActionPayload(action="optimize_db"),
                db=db,
                current_user=owner,
            )
        assert native_called == [("ftil9_old", True)]
        assert quota_calls == [1]
        assert storage_calls == [owner.id]
        assert len(audit_calls) == 1
        assert "8 bảng" in res["message"]
        assert "1 bảng được sửa chữa" in res["message"]
    finally:
        db.close()
        test_engine.dispose()
