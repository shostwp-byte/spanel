"""Tests for Docker & Compose UX upgrade: bind-domain, container services status, safe exec, and starter templates."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))


def _make_db():
    from app.core.database import Base

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)()


SAMPLE_COMPOSE = """services:
  postgres:
    image: pgvector/pgvector:pg16
    mem_limit: 512m
    environment:
      POSTGRES_USER: ${POSTGRES_USER:-app_user}
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD}
      POSTGRES_DB: ${POSTGRES_DB:-app_db}
    volumes:
      - pg_data:/var/lib/postgresql/data
  redis:
    image: redis:7-alpine
    mem_limit: 256m
    command: ["redis-server", "--requirepass", "${REDIS_PASSWORD}"]
    volumes:
      - redis_data:/data
  backend:
    image: node:22-alpine
    working_dir: /app
    command: ["node", "dist/index.js"]
    volumes:
      - ./backend:/app
    expose:
      - "4000"
  web:
    image: nginxinc/nginx-unprivileged:1.27-alpine
    depends_on:
      - backend
    volumes:
      - ./public_html:/usr/share/nginx/html:ro
      - ./nginx.conf:/etc/nginx/conf.d/default.conf:ro
    ports:
      - "8080:8080"
volumes:
  pg_data:
  redis_data:
"""


def test_fullstack_ai_compose_template_passes_spanel_sandbox_allowlist():
    """The curated Full-Stack AI Compose stack (pgvector + redis + node + nginx-unprivileged)
    must pass compose.analyse with enforce_registry=True and render cleanly."""
    from app.services import compose

    env_vars = compose.read_variables(
        "POSTGRES_USER=w2w_app\nPOSTGRES_DB=w2w_ai\nPOSTGRES_PASSWORD=StrongPass123!\nREDIS_PASSWORD=RedisPass123!\n"
    )
    plan = compose.analyse(SAMPLE_COMPOSE, "web", enforce_registry=True, variables=env_vars, web_port=8080)
    assert plan.ok, [i.as_dict() for i in plan.issues]
    assert plan.web_service == "web"
    assert [s.name for s in plan.services] == ["postgres", "redis", "backend", "web"]

    rendered = compose.render(
        plan,
        project="spanel-alice-w2w-ai",
        published_port=21050,
        uid=1001,
        gid=1001,
        memory_mb=1024,
        cpus="1",
    )
    assert "127.0.0.1:21050:8080" in rendered
    assert "pgvector/pgvector:pg16" in rendered
    assert "nginxinc/nginx-unprivileged:1.27-alpine" in rendered


def test_exec_stdin_path_and_exec_in_app_validation(monkeypatch):
    """site_apps.exec_in_app enforces safe service names, single-line commands, and relative stdin paths."""
    from app.models.entities import SiteApp, User
    from app.services import site_apps
    from app.services.shell import CommandResult

    assert site_apps.validate_exec_stdin_rel_path(None) == "-"
    assert site_apps.validate_exec_stdin_rel_path("./infra/postgres/init.sql") == "infra/postgres/init.sql"
    for bad in ("/etc/passwd", "../secret.env", "a/../../b.sql", "bad;file.sql"):
        with pytest.raises(ValueError):
            site_apps.validate_exec_stdin_rel_path(bad)

    db = _make_db()
    u = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    db.add(u)
    db.commit()
    db.refresh(u)

    app = SiteApp(
        owner_id=u.id,
        name="w2w-ai",
        kind="compose",
        port=21050,
        compose_source=SAMPLE_COMPOSE,
        web_service="web",
        container_port=8080,
        env="POSTGRES_PASSWORD=StrongPass123!\nREDIS_PASSWORD=RedisPass123!",
        status="running",
    )
    db.add(app)
    db.commit()
    db.refresh(app)

    seen = []
    monkeypatch.setattr(
        site_apps.shell,
        "privileged",
        lambda cmd, helper_args=None, **kw: (seen.append((cmd, helper_args)), CommandResult(cmd, 0, "INIT OK", ""))[1],
    )

    res = site_apps.exec_in_app(
        app,
        service="postgres",
        command='psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
        stdin_rel_path="infra/postgres/init.sql",
    )
    assert res["ok"] is True
    assert res["service"] == "postgres"
    assert res["output"] == "INIT OK"
    assert seen[0][0] == "site-app-exec"
    assert seen[0][1] == ["alice", "w2w-ai", "postgres", "infra/postgres/init.sql", 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"']

    # Reject unknown compose service and multiline command
    with pytest.raises(ValueError):
        site_apps.exec_in_app(app, service="nonexistent", command="id")
    with pytest.raises(ValueError):
        site_apps.exec_in_app(app, service="postgres", command="echo a\necho b")


def test_bind_unbind_domain_and_services_endpoints(monkeypatch):
    """Direct domain binding from Docker page enforces same-owner isolation and rewrites Nginx vhost."""
    from app.api import site_apps as site_apps_api
    from app.api import websites as websites_api
    from app.models.entities import SiteApp, User, Website
    from app.schemas.schemas import SiteAppBindDomainRequest

    db = _make_db()
    alice = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    bob = User(username="bob", email="bob@example.com", hashed_password="x", role="end_user")
    db.add_all([alice, bob])
    db.commit()
    db.refresh(alice)
    db.refresh(bob)

    alice_site = Website(
        domain="ai.alice.test",
        owner_id=alice.id,
        root_path="/home/alice/ai.alice.test",
        document_root="public_html",
        linux_user="alice",
        php_version="8.3",
        app_type="static",
    )
    bob_site = Website(
        domain="other.bob.test",
        owner_id=bob.id,
        root_path="/home/bob/other.bob.test",
        document_root="public_html",
        linux_user="bob",
        php_version="8.3",
        app_type="static",
    )
    db.add_all([alice_site, bob_site])
    db.commit()
    db.refresh(alice_site)
    db.refresh(bob_site)

    app = SiteApp(
        owner_id=alice.id,
        name="w2w-ai",
        kind="compose",
        port=21066,
        compose_source=SAMPLE_COMPOSE,
        web_service="web",
        container_port=8080,
        env="POSTGRES_PASSWORD=StrongPass123!\nREDIS_PASSWORD=RedisPass123!",
        status="running",
    )
    db.add(app)
    db.commit()
    db.refresh(app)

    rewrites = []
    monkeypatch.setattr(websites_api, "_rewrite_website_vhost", lambda site, **kw: rewrites.append((site.domain, kw)))
    monkeypatch.setattr(site_apps_api.site_apps, "compose_service_states", lambda a: [{"service": "web", "state": "running", "restarts": 0, "oom": False}])

    # Cross-tenant bind must fail with 403
    with pytest.raises(HTTPException) as exc_403:
        site_apps_api.bind_domain_to_site_app(
            app.id, SiteAppBindDomainRequest(website_id=bob_site.id), db=db, current_user=alice
        )
    assert exc_403.value.status_code == 403

    # Same-owner bind succeeds and points Nginx at app.port
    bound = site_apps_api.bind_domain_to_site_app(
        app.id, SiteAppBindDomainRequest(website_id=alice_site.id), db=db, current_user=alice
    )
    assert bound["bound"] == "ai.alice.test"
    db.refresh(alice_site)
    assert alice_site.app_type == "application"
    assert alice_site.app_id == app.id
    assert rewrites[-1] == ("ai.alice.test", {"app_type": "application", "app_port": 21066})

    # Services endpoint returns declared + live states
    svcs = site_apps_api.site_app_services(app.id, db=db, current_user=alice)
    assert svcs["kind"] == "compose"
    assert len(svcs["services"]) == 4
    web_svc = next(s for s in svcs["services"] if s["name"] == "web")
    assert web_svc["state"] == "running"
    assert web_svc["web"] is True

    # Unbind restores static mode
    unbound = site_apps_api.unbind_domain_from_site_app(app.id, alice_site.id, db=db, current_user=alice)
    assert unbound["unbound"] == "ai.alice.test"
    db.refresh(alice_site)
    assert alice_site.app_type == "static"
    assert alice_site.app_id is None

    # Helper script contains hardened site-app-exec and symlink-safe Compose file scaffolding
    helper_sh = (REPO_ROOT / "installer" / "files" / "spanel-helper.sh").read_text(encoding="utf-8")
    assert "site-app-exec)" in helper_sh
    assert "os.O_NOFOLLOW" in helper_sh
    assert "is_compose_file_mount()" in helper_sh
    assert "scaffold_compose_file_safe()" in helper_sh
    assert "os.O_EXCL" in helper_sh


def test_settled_state_waits_through_activating_for_compose(monkeypatch):
    """Compose stacks spend several seconds in 'activating' during ExecStartPre=down."""
    from types import SimpleNamespace
    from app.services import site_apps

    app = SimpleNamespace(kind="compose", name="ai-platform")
    states = iter(["activating", "activating", "active", "active", "active", "active"])
    monkeypatch.setattr(site_apps, "active_state", lambda _a: next(states))
    monkeypatch.setattr(site_apps.time, "sleep", lambda _s: None)

    assert site_apps.settled_state(app, checks=4, delay=0.01, activate_checks=5) == "active"


def test_settled_state_returns_activating_when_budget_exhausted(monkeypatch):
    from types import SimpleNamespace
    from app.services import site_apps

    app = SimpleNamespace(kind="compose", name="ai-platform")
    monkeypatch.setattr(site_apps, "active_state", lambda _a: "activating")
    monkeypatch.setattr(site_apps.time, "sleep", lambda _s: None)

    assert site_apps.settled_state(app, checks=2, delay=0.01, activate_checks=3) == "activating"


def test_site_app_status_and_list_reconcile_stale_error_when_live_healthy(monkeypatch):
    """If systemd recovered to active with no Compose trouble, clear stale 'error' & last_error."""
    from app.api import site_apps as site_apps_api
    from app.models.entities import SiteApp, User

    db = _make_db()
    alice = User(username="alice", email="alice@example.com", hashed_password="x", role="end_user")
    db.add(alice)
    db.commit()
    db.refresh(alice)
    app = SiteApp(
        owner_id=alice.id,
        name="ai-platform",
        kind="compose",
        port=21067,
        compose_source=SAMPLE_COMPOSE,
        web_service="web",
        container_port=8080,
        env="POSTGRES_PASSWORD=StrongPass123!\nREDIS_PASSWORD=RedisPass123!",
        status="error",
        last_error="The application did not stay running (systemd reports 'activating'). Check the log.",
    )
    db.add(app)
    db.commit()
    db.refresh(app)

    monkeypatch.setattr(site_apps_api.settings, "command_dry_run", False)
    monkeypatch.setattr(site_apps_api.site_apps, "active_state", lambda _a: "active")
    monkeypatch.setattr(site_apps_api.site_apps, "is_running", lambda _a: True)
    monkeypatch.setattr(site_apps_api.site_apps, "compose_trouble", lambda _a: "")

    listing = site_apps_api.list_site_apps(db=db, current_user=alice)
    item = listing["items"][0]
    assert item["status"] == "running"
    assert item["last_error"] == ""

    # Put stale error back and verify /status also self-heals
    app.status = "error"
    app.last_error = "stale failure"
    db.commit()
    status_out = site_apps_api.site_app_status(app.id, db=db, current_user=alice)
    assert status_out["running"] is True
    assert status_out["status"] == "running"
    assert status_out["last_error"] == ""
    db.refresh(app)
    assert app.status == "running"
    assert app.last_error == ""
