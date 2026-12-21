"""Tests for PR-14: PostgreSQL provisioning, Per-User Redis ACL isolation, and RBAC API."""

import sys
from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_DIR = REPO_ROOT / "backend"
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.api import deps, pg_redis as pg_redis_api
from app.core.database import get_db
from app.models.entities import User
from app.services import pg_redis


def _fake_user(uid: int, username: str, role: str) -> User:
    u = User(username=username, email=f"{username}@example.com", hashed_password="x", role=role)
    u.id = uid
    return u


def test_pg_ident_and_redis_acl_prefix_isolation(tmp_path, monkeypatch):
    pg_redis.set_state_path_for_tests(tmp_path / "pg_redis.json")
    monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
    try:
        assert pg_redis.normalize_pg_ident("alice", "shop") == "alice_shop"
        assert pg_redis.redis_key_prefix_for("alice") == "user:alice:*"

        db_a = pg_redis.create_postgres_database(
            owner_id=10,
            owner_username="alice",
            raw_name="laravel",
            database_limit=2,
        )
        assert db_a["db_name"] == "alice_laravel"
        assert db_a["connection_uri"].startswith("postgresql://alice_laravel:")

        # User B (20) cannot see, rotate, or delete Alice's PostgreSQL database
        assert pg_redis.list_postgres_databases(20, is_admin=False) == []
        try:
            pg_redis.delete_postgres_database(db_name="alice_laravel", owner_id=20, is_admin=False)
            raise AssertionError("Bob should not be able to delete Alice's PostgreSQL DB")
        except LookupError:
            pass

        # Per-user Redis ACL is strictly scoped to user:alice:* and never stores plaintext password
        acl = pg_redis.provision_user_redis_acl(owner_id=10, owner_username="alice")
        assert acl["redis_username"] == "alice"
        assert acl["key_prefix"] == "user:alice:*"
        assert "-@dangerous" in acl["restrictions"]
        assert "-@admin" in acl["restrictions"]
        assert acl["connection_uri"].startswith("redis://alice:")

        stored = pg_redis.get_user_redis_acl(10)
        assert stored is not None
        assert "password" not in stored
        assert "password_enc" not in stored
        assert "-scan" in stored["restrictions"]
        assert "-randomkey" in stored["restrictions"]
        assert pg_redis.get_user_redis_acl(20) is None
        # Mismatched username on reused owner_id must not leak old tenant's ACL (V12)
        assert pg_redis.get_user_redis_acl(10, owner_username="new_owner") is None

        # V3: Stable ACL password reuse when rotate=False
        acl_again = pg_redis.resolve_app_redis_config(owner_id=10, owner_username="alice")
        assert acl_again["mode"] == "acl"
        assert acl_again["password"] == acl["password"]

        # Explicit rotate=True issues a new password
        acl_rotated = pg_redis.provision_user_redis_acl(owner_id=10, owner_username="alice", rotate=True)
        assert acl_rotated["password"] != acl["password"]

        # V1: Reject dangerous password characters ($, \, quotes, spaces)
        for bad_pw in (
            "aaaaaaaaaaaa$$ \\! id >/tmp/x #",
            "PasswordWith$Dollar123",
            "PasswordWith\\Slash123",
            "PasswordWith'Quote123",
            'PasswordWith"Quote123',
            "Password With Spaces 123",
        ):
            try:
                pg_redis.create_postgres_database(
                    owner_id=10,
                    owner_username="alice",
                    raw_name="badpw",
                    password=bad_pw,
                    database_limit=5,
                )
                raise AssertionError(f"Should have rejected unsafe password: {bad_pw!r}")
            except ValueError:
                pass

        # P3 #12: Combined MySQL + PG database limit enforcement
        try:
            pg_redis.create_postgres_database(
                owner_id=10,
                owner_username="alice",
                raw_name="overlimit",
                database_limit=2,
                existing_mysql_count=1,
            )
            raise AssertionError("Combined MySQL + PG count should hit database_limit=2")
        except ValueError:
            pass

        # P3 #12: Long usernames (>16 chars) do not collide in PG identifier prefix
        id_a = pg_redis.normalize_pg_ident("company_customer_alpha", "app")
        id_b = pg_redis.normalize_pg_ident("company_customer_beta", "app")
        assert id_a != id_b

        # V12: Teardown drops PG DBs, revokes ACL, and disables Redis socket
        pg_redis.provision_user_redis_socket(owner_id=10, linux_user="alice", owner_username="alice")
        cleaned = pg_redis.teardown_owner_resources(10)
        assert "alice_laravel" in cleaned["postgres_dbs"]
        assert cleaned["redis_acl_revoked"] is True
        assert cleaned["redis_socket_disabled"] is True
        assert pg_redis.list_postgres_databases(10, is_admin=False) == []
        assert pg_redis.get_user_redis_acl(10) is None
        assert pg_redis.get_user_redis_socket(10) is None
    finally:
        pg_redis.set_state_path_for_tests(None)


def test_pg_redis_api_rbac_and_helper_module_registered(tmp_path, monkeypatch):
    pg_redis.set_state_path_for_tests(tmp_path / "pg_redis_api.json")
    monkeypatch.setattr(pg_redis.settings, "command_dry_run", True)
    try:
        helper_text = (REPO_ROOT / "installer" / "files" / "spanel-helper.sh").read_text(encoding="utf-8")
        mod_text = (REPO_ROOT / "installer" / "files" / "helper.d" / "60-pg-redis.sh").read_text(encoding="utf-8")
        assert '"60-pg-redis.sh"' in helper_text
        assert "pg-db-create)" in helper_text
        assert "redis-acl-set)" in helper_text
        assert "-@dangerous -@admin -@blocking -scan -randomkey -function -script|flush" in mod_text
        assert "DO \\$\\$" not in mod_text
        assert '-v "pw=' not in mod_text
        assert "/etc/spanel-redis" in mod_text
        assert "os.O_NOFOLLOW" in mod_text
        assert "os.fchown(fd, uid, gid)" in mod_text

        app = FastAPI()
        app.include_router(pg_redis_api.router, prefix="/api")
        app.dependency_overrides[get_db] = lambda: None

        # Stub audit log_action to avoid DB writes in pure API unit test
        monkeypatch.setattr(pg_redis_api, "log_action", lambda *a, **kw: None)
        monkeypatch.setattr(pg_redis_api.quota, "effective_limit", lambda *a, **kw: 5)

        alice = _fake_user(10, "alice", "end_user")
        bob = _fake_user(20, "bob", "end_user")
        app.dependency_overrides[deps.get_current_user] = lambda: alice
        client = TestClient(app)

        r_create = client.post("/api/pg-redis/postgres/databases", json={"name": "crm"})
        assert r_create.status_code == 200
        assert r_create.json()["db_name"] == "alice_crm"

        r_redis = client.post("/api/pg-redis/redis/acl", json={})
        assert r_redis.status_code == 200
        assert r_redis.json()["key_prefix"] == "user:alice:*"

        # Switch to Bob: must not see or delete Alice's DB
        app.dependency_overrides[deps.get_current_user] = lambda: bob
        r_bob_status = client.get("/api/pg-redis/status")
        assert r_bob_status.status_code == 200
        assert r_bob_status.json()["postgres_databases"] == []
        assert r_bob_status.json()["redis_acl"] is None
        assert client.delete("/api/pg-redis/postgres/databases/alice_crm").status_code == 404
    finally:
        pg_redis.set_state_path_for_tests(None)
