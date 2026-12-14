"""Executable regression tests for Round 23 & Round 24 independent audit findings.

Frontend UI logic (F1, F2, F3, F4, F5/N5, F6, F7, N1/N2 i18n coverage) is tested
directly against real exported JavaScript modules by Vitest (`frontend/npm test`,
see `frontend/src/utils/__tests__/round23_and_24.test.js`).

This pytest module tests real backend code paths (U1, U2) and the Python i18n
generator + coverage invariants (F8, N1).
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "frontend" / "src"
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))


# --------------------------------------------------------------------------- U1


def test_u1_reconcile_skips_healthy_sftp_accounts_with_real_chroot_path():
    """Round 23 U1 (P3):
    A healthy SFTP sub-account has `chroot_path == sftp_accounts.chroot_path_for(linux_user)`
    (under `/var/lib/spanel-sftp/`), NOT `site.root_path`.
    `reconcile_site_owned_records` MUST treat it as already converged and NEVER
    invoke `sftp_accounts.ensure_account` on healthy accounts.
    """
    from unittest.mock import patch
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.core.database import Base
    from app.core.permissions import Role
    from app.models.entities import SftpAccount, User, Website
    from app.services import sftp_accounts, teardown

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with SessionLocal() as db:
        owner = User(username="u1owner", email="u1@example.com", hashed_password="x", role=Role.end_user)
        db.add(owner)
        db.commit()
        db.refresh(owner)

        site = Website(
            domain="u1.example.com",
            root_path="/home/u1owner/u1.example.com",
            linux_user="u1owner",
            owner_id=owner.id,
            app_type="php",
            php_version="8.4",
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        expected_chroot = sftp_accounts.chroot_path_for("sftp_u1_ok")
        sftp_acc = SftpAccount(
            owner_id=owner.id,
            website_id=site.id,
            label="deploy",
            linux_user="sftp_u1_ok",
            chroot_path=expected_chroot,
        )
        db.add(sftp_acc)
        db.commit()

        ensure_calls = []
        with patch.object(
            sftp_accounts,
            "ensure_account",
            side_effect=lambda pu, su, rp: (ensure_calls.append((pu, su, rp)) or sftp_accounts.chroot_path_for(su)),
        ):
            counts = teardown.reconcile_site_owned_records(db)

        assert counts["sftp_accounts"] == 0, counts
        assert ensure_calls == [], f"Healthy SFTP account should not trigger ensure_account: {ensure_calls}"


# --------------------------------------------------------------------------- U2


def test_u2_patch_owner_id_rejects_mixed_fields_and_emits_transfer_audit(tmp_path):
    """Round 23 U2 (P3):
    1. PATCH /websites/{id} with `owner_id` combined with other fields MUST return
       400 before mutating anything (preventing half-committed updates).
    2. PATCH /websites/{id} changing `owner_id` alone MUST emit a dedicated
       `transfer_website_owner` audit record containing `new_owner=<username>`.
    """
    from unittest.mock import patch
    from fastapi import HTTPException
    from sqlalchemy import create_engine
    from sqlalchemy.orm import sessionmaker
    from sqlalchemy.pool import StaticPool
    from app.api import websites as websites_api
    from app.core.database import Base
    from app.core.permissions import Role
    from app.models.entities import AuditLog, User, Website
    from app.schemas.schemas import WebsiteUpdate

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    SessionLocal = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    with SessionLocal() as db:
        admin = User(username="u2admin", email="u2admin@example.com", hashed_password="x", role=Role.admin)
        alice = User(username="u2alice", email="u2alice@example.com", hashed_password="x", role=Role.end_user)
        bob = User(username="u2bob", email="u2bob@example.com", hashed_password="x", role=Role.end_user)
        db.add_all([admin, alice, bob])
        db.commit()
        db.refresh(admin)
        db.refresh(alice)
        db.refresh(bob)

        site_root = tmp_path / "u2alice" / "u2.example.com"
        site_root.mkdir(parents=True)
        site = Website(
            domain="u2.example.com",
            root_path=str(site_root),
            linux_user="u2alice",
            owner_id=alice.id,
            app_type="php",
            php_version="8.4",
            status="active",
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        # 1. Mixed fields with owner_id change -> 400 and status unchanged
        with pytest.raises(HTTPException) as exc:
            websites_api.update_website(
                site.id,
                WebsiteUpdate(owner_id=bob.id, status="suspended"),
                db=db,
                current_user=admin,
            )
        assert exc.value.status_code == 400
        db.refresh(site)
        assert site.owner_id == alice.id
        assert site.status == "active"

        # 2. Pure owner_id change -> succeeds AND writes transfer_website_owner audit with new_owner
        class _Ok:
            returncode = 0
            stdout = ""
            stderr = ""

        with patch.object(websites_api.storage_quota, "enforce_user_storage_quota"), \
             patch.object(websites_api.storage_quota, "website_storage_used_bytes", return_value=0), \
             patch.object(websites_api.storage_quota, "forget_user_storage"), \
             patch.object(websites_api.site_users, "move_site_runtime"), \
             patch.object(websites_api.waf, "sync_website_rules", return_value=_Ok()), \
             patch.object(websites_api, "_rewrite_website_vhost"), \
             patch.object(websites_api, "_resync_site_workers", return_value=[]):
            websites_api.update_website(
                site.id,
                WebsiteUpdate(owner_id=bob.id),
                db=db,
                current_user=admin,
            )

        logs = db.query(AuditLog).filter(AuditLog.action == "transfer_website_owner").all()
        assert len(logs) == 1
        assert "new_owner=u2bob" in (logs[0].detail or "")


# ---------------------------------------------------------------------- F8 / N1


def test_f8_and_n1_vi_locale_synced_with_generator_and_covers_restored_keys(tmp_path):
    """Round 23 F8 & Round 24 N1 (P3):
    1. `tools/i18n/gen_vi.py` MUST regenerate `frontend/src/locales/vi.js` byte-for-byte.
    2. All 11 restored Vietnamese keys flagged by Audit Round 24 (N1) MUST exist
       in the generated `vi` dictionary with non-English Vietnamese translations.
    """
    out_file = tmp_path / "vi_gen.js"
    res = subprocess.run(
        [sys.executable, str(REPO_ROOT / "tools" / "i18n" / "gen_vi.py"), str(out_file)],
        capture_output=True,
        text=True,
        cwd=str(REPO_ROOT),
    )
    assert res.returncode == 0, res.stderr
    actual = (SRC / "locales" / "vi.js").read_text(encoding="utf-8")
    generated = out_file.read_text(encoding="utf-8")
    assert actual == generated, "frontend/src/locales/vi.js is out of sync with tools/i18n/vi_part*.py"

    vi_body = generated.split("export const keptInEnglish", 1)[0]
    entries = {
        json.loads('"' + m.group(1) + '"'): json.loads('"' + m.group(2) + '"')
        for m in re.finditer(r'^\s*"((?:[^"\\]|\\.)*)"\s*:\s*"((?:[^"\\]|\\.)*)"\s*,?\s*$', vi_body, re.M)
    }
    n1_required = [
        "Add Domain",
        "Domain settings",
        "Search domain, alias, or path",
        "No domains match this search.",
        "Configure PHP version, domain pointers (aliases/redirects), and custom Nginx directives.",
        "Adding domain...",
        "Added domain {domain}. Root folder: /domains/{domain}/public_html",
        "File path",
        "Path:",
        "Root",
        "Shortcut",
    ]
    missing = [k for k in n1_required if not entries.get(k) or entries[k] == k]
    assert not missing, f"N1 Vietnamese translations missing from generated vi.js: {missing}"
