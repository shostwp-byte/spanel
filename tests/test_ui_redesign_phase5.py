from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api import users as users_api
from app.core.database import Base, SessionLocal, engine
from app.core.security import create_access_token, hash_password
from app.models.entities import User

ROOT = Path(__file__).resolve().parents[1]
APP_JSX = ROOT / "frontend" / "src" / "App.jsx"
REDESIGN_CSS = ROOT / "frontend" / "src" / "redesign-shell.css"


def _build_users_app() -> FastAPI:
    Base.metadata.create_all(bind=engine)
    test_app = FastAPI()
    test_app.include_router(users_api.router, prefix="/api")
    return test_app


def _make_user(db, username: str, role: str = "end_user") -> User:
    existing = db.query(User).filter(User.username == username).first()
    if existing:
        existing.ui_preferences = None
        db.commit()
        db.refresh(existing)
        return existing
    user = User(
        username=username,
        email=f"{username}@example.test",
        hashed_password=hash_password("StrongPass123!"),
        role=role,
        is_active=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def _auth_headers(user: User) -> dict[str, str]:
    token = create_access_token(
        user.username,
        extra={"tv": user.token_version},
    )
    return {"Authorization": f"Bearer {token}"}


def test_user_preferences_requires_authentication():
    client = TestClient(_build_users_app())
    assert client.get("/api/users/me/preferences").status_code == 401
    assert client.patch("/api/users/me/preferences", json={"theme": "dark"}).status_code == 401


def test_user_preferences_crud_partial_merge_validation_and_isolation():
    client = TestClient(_build_users_app())
    db = SessionLocal()
    try:
        alice = _make_user(db, "prefs_alice_p5", role="end_user")
        bob = _make_user(db, "prefs_bob_p5", role="admin")
        h_alice = _auth_headers(alice)
        h_bob = _auth_headers(bob)

        # Initial empty state
        r0 = client.get("/api/users/me/preferences", headers=h_alice)
        assert r0.status_code == 200
        assert r0.json() == {
            "pinned": None,
            "theme": None,
            "lang": None,
            "sidebar_collapsed": None,
        }

        # Full patch with duplicate shortcut keys -> deduplicated preserving order
        r1 = client.patch(
            "/api/users/me/preferences",
            headers=h_alice,
            json={
                "pinned": ["websites", "ssl", "websites", "files"],
                "theme": "dark",
                "lang": "vi",
                "sidebar_collapsed": True,
            },
        )
        assert r1.status_code == 200
        assert r1.json() == {
            "pinned": ["websites", "ssl", "files"],
            "theme": "dark",
            "lang": "vi",
            "sidebar_collapsed": True,
        }

        # Partial patch preserves untouched fields
        r2 = client.patch(
            "/api/users/me/preferences",
            headers=h_alice,
            json={"theme": "light"},
        )
        assert r2.status_code == 200
        assert r2.json() == {
            "pinned": ["websites", "ssl", "files"],
            "theme": "light",
            "lang": "vi",
            "sidebar_collapsed": True,
        }

        # Subsequent GET reflects persisted state
        r3 = client.get("/api/users/me/preferences", headers=h_alice)
        assert r3.status_code == 200
        assert r3.json() == r2.json()

        # Tenant isolation: Bob is completely unaffected by Alice
        rb = client.get("/api/users/me/preferences", headers=h_bob)
        assert rb.status_code == 200
        assert rb.json() == {
            "pinned": None,
            "theme": None,
            "lang": None,
            "sidebar_collapsed": None,
        }

        # Validation rejects invalid theme, lang, bad shortcut keys, and > 50 items
        assert client.patch("/api/users/me/preferences", headers=h_alice, json={"theme": "neon"}).status_code == 422
        assert client.patch("/api/users/me/preferences", headers=h_alice, json={"lang": "fr"}).status_code == 422
        assert client.patch("/api/users/me/preferences", headers=h_alice, json={"pinned": ["../etc"]}).status_code == 422
        assert client.patch("/api/users/me/preferences", headers=h_alice, json={"pinned": [f"k{i}" for i in range(51)]}).status_code == 422
    finally:
        db.close()


def test_frontend_preferences_sync_and_51_page_responsive_guards():
    app_src = APP_JSX.read_text(encoding="utf-8")
    guards_src = (APP_JSX.parent / "utils" / "uiGuards.js").read_text(encoding="utf-8")
    assert "persistUiPreferences" in app_src
    assert "'/users/me/preferences'" in app_src
    assert "shouldPersistPreferences" in app_src
    assert "currentUser.demo" in guards_src
    assert "syncedPrefsUserIdRef" in app_src

    css = REDESIGN_CSS.read_text(encoding="utf-8")
    assert ".sp2-content-scroll .section," in css
    assert ".sp2-shell .chmod-backdrop," in css
    assert ".sp2-shell .app-toast-stack" in css
