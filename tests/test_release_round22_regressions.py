"""Regression tests for Round 22 independent audit findings (T1, T2, T3)."""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "backend"))


def _make_session():
    from app.core.database import Base

    eng = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(bind=eng)
    return sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)


# --------------------------------------------------------------------------- T1


def test_t1_patch_owner_id_transfers_all_site_records_and_deleting_old_owner_preserves_new_owners_db(tmp_path, monkeypatch):
    """Round 22 T1 (P1):
    1) Reassigning a website via PATCH /websites/{id} (`owner_id`) MUST transfer
       not only Website + NodejsInstance, but also DatabaseAccount, SftpAccount
       (+ chroot_path), SiteApp, DnsZone, MailDomain, MailAccount, and move
       maildirs — and enforce target owner quotas (e.g. mailbox limit).
    2) Verified from a brand-new DB session, deleting the old owner account A
       afterward MUST NOT drop the transferred website's database or mail domain.
    """
    from app.api import nodejs_manager as nm
    from app.api import users as users_api
    from app.api import websites as websites_api
    from app.core.permissions import Role
    from app.models.entities import (
        DatabaseAccount,
        DnsZone,
        MailAccount,
        MailDomain,
        NodejsInstance,
        SftpAccount,
        SiteApp,
        User,
        Website,
    )
    from app.schemas.schemas import WebsiteUpdate
    from app.services import mail as mail_service
    from app.services import sftp_accounts, teardown

    monkeypatch.setattr(nm, "_deploy_locks_dir", lambda: tmp_path)
    SessionLocal = _make_session()

    with SessionLocal() as db:
        admin = User(username="t1admin", email="t1a@example.com", hashed_password="x", role=Role.admin)
        alice = User(username="t1alice", email="t1al@example.com", hashed_password="x", role=Role.end_user)
        bob = User(
            username="t1bob",
            email="t1bo@example.com",
            hashed_password="x",
            role=Role.end_user,
            mail_accounts_limit=5,
            database_limit=5,
            sftp_accounts_limit=5,
        )
        capped = User(
            username="t1cap",
            email="t1c@example.com",
            hashed_password="x",
            role=Role.end_user,
            mail_accounts_limit=1,
        )
        db.add_all([admin, alice, bob, capped])
        db.commit()
        for u in (admin, alice, bob, capped):
            db.refresh(u)

        app_row = SiteApp(
            owner_id=alice.id,
            name="shop-api",
            kind="node",
            port=3201,
        )
        db.add(app_row)
        db.commit()
        db.refresh(app_row)

        site = Website(
            domain="t1.example.com",
            root_path="/home/t1alice/t1.example.com",
            linux_user="t1alice",
            owner_id=alice.id,
            app_type="php",
            php_version="8.4",
            app_id=app_row.id,
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        site_db = DatabaseAccount(
            owner_id=alice.id,
            website_id=site.id,
            db_name="t1_site_db",
            db_user="t1_site_u",
            db_password="enc",
        )
        alice_own_db = DatabaseAccount(
            owner_id=alice.id,
            website_id=None,
            db_name="t1_alice_only_db",
            db_user="t1_alice_only_u",
            db_password="enc",
        )
        sftp_row = SftpAccount(
            owner_id=alice.id,
            website_id=site.id,
            label="deploy",
            linux_user="sftp_t1_deploy",
            chroot_path=sftp_accounts.chroot_path_for("sftp_t1_deploy"),
        )
        node_row = NodejsInstance(website_id=site.id, owner_id=alice.id, port=3202)
        zone = DnsZone(owner_id=alice.id, name="t1.example.com")
        mail_dom = MailDomain(owner_id=alice.id, domain="t1.example.com")
        mail_acc1 = MailAccount(
            owner_id=alice.id,
            domain="t1.example.com",
            local_part="info",
            password_hash="h",
        )
        mail_acc2 = MailAccount(
            owner_id=alice.id,
            domain="t1.example.com",
            local_part="sales",
            password_hash="h",
        )
        db.add_all([site_db, alice_own_db, sftp_row, node_row, zone, mail_dom, mail_acc1, mail_acc2])
        db.commit()
        site_id, alice_id, bob_id, capped_id = site.id, alice.id, bob.id, capped.id
        site_db_id, sftp_id, app_id = site_db.id, sftp_row.id, app_row.id

        # Quota check: capped user allows only 1 mailbox, site has 2 -> PATCH owner_id returns 403
        with pytest.raises(HTTPException) as exc_q:
            websites_api.update_website(site_id, WebsiteUpdate(owner_id=capped_id), db=db, current_user=admin)
        assert exc_q.value.status_code == 403
        assert "mailbox" in exc_q.value.detail.lower()

        moved_maildirs: list[tuple[str, str, str]] = []
        sftp_ensured: list[tuple[str, str, str]] = []

        def _fake_ensure_sftp(panel_user: str, sftp_user: str, root_path: str) -> str:
            sftp_ensured.append((panel_user, sftp_user, root_path))
            return sftp_accounts.chroot_path_for(sftp_user)

        with patch.object(websites_api.storage_quota, "enforce_user_storage_quota"), \
             patch.object(websites_api.storage_quota, "website_storage_used_bytes", return_value=0), \
             patch.object(websites_api.storage_quota, "forget_user_storage"), \
             patch.object(websites_api.site_users, "move_site_runtime"), \
             patch.object(websites_api.waf, "sync_website_rules", return_value=SimpleNamespace(returncode=0, stdout="", stderr="")), \
             patch.object(websites_api, "_rewrite_website_vhost"), \
             patch.object(websites_api, "_resync_site_workers", return_value=[]), \
             patch.object(sftp_accounts, "ensure_account", side_effect=_fake_ensure_sftp), \
             patch.object(mail_service, "move_domain_maildirs", side_effect=lambda o, n, d: moved_maildirs.append((o, n, d))), \
             patch.object(mail_service, "sync"), \
             patch.object(websites_api, "log_action"):
            out = websites_api.update_website(site_id, WebsiteUpdate(owner_id=bob_id), db=db, current_user=admin)
            assert out.owner_id == bob_id

    assert moved_maildirs == [("t1alice", "t1bob", "t1.example.com")]
    assert len(sftp_ensured) == 1
    assert sftp_ensured[0][0] == "t1bob"
    assert sftp_ensured[0][1] == "sftp_t1_deploy"
    assert sftp_ensured[0][2].replace("\\", "/").endswith("/t1bob/t1.example.com")

    # Verify EVERY related record from a brand-new DB session
    with SessionLocal() as verify_db:
        assert verify_db.query(Website).filter(Website.id == site_id).first().owner_id == bob_id
        assert verify_db.query(DatabaseAccount).filter(DatabaseAccount.id == site_db_id).first().owner_id == bob_id
        sftp_v = verify_db.query(SftpAccount).filter(SftpAccount.id == sftp_id).first()
        assert sftp_v.owner_id == bob_id
        assert sftp_v.chroot_path == sftp_accounts.chroot_path_for("sftp_t1_deploy")
        assert verify_db.query(NodejsInstance).filter(NodejsInstance.website_id == site_id).first().owner_id == bob_id
        assert verify_db.query(SiteApp).filter(SiteApp.id == app_id).first().owner_id == bob_id
        assert verify_db.query(DnsZone).filter(DnsZone.name == "t1.example.com").first().owner_id == bob_id
        assert verify_db.query(MailDomain).filter(MailDomain.domain == "t1.example.com").first().owner_id == bob_id
        assert all(
            m.owner_id == bob_id
            for m in verify_db.query(MailAccount).filter(MailAccount.domain == "t1.example.com").all()
        )

    # Now delete old owner Alice -> MUST drop ONLY Alice's own DB, NEVER Bob's transferred site DB or mail!
    dropped_dbs: list[str] = []

    def _spy_drop_db(sdb, db_item):
        dropped_dbs.append(db_item.db_name)
        sdb.delete(db_item)
        sdb.flush()

    with SessionLocal() as del_db:
        admin_row = del_db.query(User).filter(User.username == "t1admin").first()
        with patch.object(users_api, "enforce_rate_limit"), \
             patch.object(teardown, "drop_database_record", side_effect=_spy_drop_db), \
             patch.object(teardown.sftp_accounts, "delete_account"), \
             patch.object(users_api.mail, "sync_quietly"), \
             patch.object(users_api.site_users, "delete_panel_user"), \
             patch.object(users_api, "log_action"):
            res = users_api.delete_user(alice_id, SimpleNamespace(), db=del_db, current_user=admin_row)
            assert res["ok"] is True

    assert "t1_alice_only_db" in dropped_dbs
    assert "t1_site_db" not in dropped_dbs

    with SessionLocal() as after_db:
        still_db = after_db.query(DatabaseAccount).filter(DatabaseAccount.db_name == "t1_site_db").first()
        assert still_db is not None and still_db.owner_id == bob_id
        still_mail = after_db.query(MailDomain).filter(MailDomain.domain == "t1.example.com").first()
        assert still_mail is not None and still_mail.owner_id == bob_id
        assert after_db.query(MailAccount).filter(MailAccount.domain == "t1.example.com").count() == 2
        still_sftp = after_db.query(SftpAccount).filter(SftpAccount.id == sftp_id).first()
        assert still_sftp is not None and still_sftp.owner_id == bob_id


# --------------------------------------------------------------------------- T2


def test_t2_failed_reverse_move_rewrites_vhost_resyncs_workers_and_transfers_all_records(tmp_path, monkeypatch):
    """Round 22 T2:
    1) On PATCH owner_id, if waf.sync_website_rules fails right after moving
       files AND reverse move fails, the failed-rollback handler MUST rewrite
       the Nginx vhost to new_root_path/new_linux_user, resync workers at
       new_root_path, and persist ALL related records (DB, SFTP, Mail, DNS) to
       the new owner in DB.
    2) On POST /transfer-owner, if an error happens mid-transfer AND reverse
       move fails, after db.rollback() ALL related records (not just Website
       and NodejsInstance) MUST still be persisted to target_owner.
    """
    from app.api import nodejs_manager as nm
    from app.api import websites as websites_api
    from app.core.permissions import Role
    from app.models.entities import (
        DatabaseAccount,
        DnsZone,
        MailAccount,
        MailDomain,
        SftpAccount,
        User,
        Website,
    )
    from app.schemas.schemas import WebsiteUpdate
    from app.services import mail as mail_service
    from app.services import sftp_accounts

    monkeypatch.setattr(nm, "_deploy_locks_dir", lambda: tmp_path)
    SessionLocal = _make_session()

    with SessionLocal() as db:
        admin = User(username="t2admin", email="t2a@example.com", hashed_password="x", role=Role.admin)
        alice = User(username="t2alice", email="t2al@example.com", hashed_password="x", role=Role.end_user)
        bob = User(username="t2bob", email="t2bo@example.com", hashed_password="x", role=Role.end_user)
        db.add_all([admin, alice, bob])
        db.commit()
        for u in (admin, alice, bob):
            db.refresh(u)

        # Case 1: PATCH owner_id fails at waf.sync_website_rules (BEFORE vhost rewrite) + reverse move fails
        site1 = Website(
            domain="t2-waf.example.com",
            root_path="/home/t2alice/t2-waf.example.com",
            linux_user="t2alice",
            owner_id=alice.id,
            app_type="php",
            php_version="8.4",
        )
        db.add(site1)
        db.commit()
        db.refresh(site1)
        db1 = DatabaseAccount(owner_id=alice.id, website_id=site1.id, db_name="t2_db1", db_user="t2_u1", db_password="x")
        sftp1 = SftpAccount(owner_id=alice.id, website_id=site1.id, label="dev1", linux_user="sftp_t2_dev1", chroot_path=sftp_accounts.chroot_path_for("sftp_t2_dev1"))
        dns1 = DnsZone(owner_id=alice.id, name="t2-waf.example.com")
        md1 = MailDomain(owner_id=alice.id, domain="t2-waf.example.com")
        db.add_all([db1, sftp1, dns1, md1])
        db.commit()
        s1_id, bob_id = site1.id, bob.id

        vhost_written: list[tuple[str, str]] = []
        workers_resynced: list[tuple[str, str]] = []
        move_n = {"n": 0}

        def _move_fail_2(old_p, new_p, user, php_v=None):
            move_n["n"] += 1
            if move_n["n"] == 2:
                raise RuntimeError("reverse move failed")

        with patch.object(websites_api.storage_quota, "enforce_user_storage_quota"), \
             patch.object(websites_api.storage_quota, "website_storage_used_bytes", return_value=0), \
             patch.object(websites_api.storage_quota, "forget_user_storage"), \
             patch.object(websites_api.site_users, "move_site_runtime", side_effect=_move_fail_2), \
             patch.object(
                 websites_api.waf,
                 "sync_website_rules",
                 side_effect=[
                     SimpleNamespace(returncode=1, stdout="", stderr="waf sync broke"),
                     SimpleNamespace(returncode=0, stdout="", stderr=""),
                 ],
             ), \
             patch.object(
                 websites_api,
                 "_rewrite_website_vhost",
                 side_effect=lambda w, **kw: vhost_written.append((kw.get("root_path", ""), kw.get("linux_user", ""))),
             ), \
             patch.object(
                 websites_api,
                 "_resync_site_workers",
                 side_effect=lambda sdb, w: workers_resynced.append((w.root_path, w.linux_user)) or [],
             ), \
             patch.object(sftp_accounts, "ensure_account", side_effect=lambda pu, su, rp: sftp_accounts.chroot_path_for(su)), \
             patch.object(mail_service, "move_domain_maildirs"), \
             patch.object(mail_service, "sync_quietly"):
            with pytest.raises(HTTPException) as exc1:
                websites_api.update_website(s1_id, WebsiteUpdate(owner_id=bob_id), db=db, current_user=admin)
        assert "waf sync broke" in exc1.value.detail
        assert "reverse move failed" in exc1.value.detail

    # Vhost & workers MUST have been aligned to new_root_path / t2bob!
    assert len(vhost_written) == 1
    assert vhost_written[0][0].replace("\\", "/").endswith("/t2bob/t2-waf.example.com")
    assert vhost_written[0][1] == "t2bob"
    assert len(workers_resynced) == 1
    assert workers_resynced[0][0].replace("\\", "/").endswith("/t2bob/t2-waf.example.com")
    assert workers_resynced[0][1] == "t2bob"

    # Fresh session: ALL related records belong to bob
    with SessionLocal() as verify_db:
        assert verify_db.query(Website).filter(Website.id == s1_id).first().owner_id == bob_id
        assert verify_db.query(DatabaseAccount).filter(DatabaseAccount.website_id == s1_id).first().owner_id == bob_id
        assert verify_db.query(SftpAccount).filter(SftpAccount.website_id == s1_id).first().owner_id == bob_id
        assert verify_db.query(DnsZone).filter(DnsZone.name == "t2-waf.example.com").first().owner_id == bob_id
        assert verify_db.query(MailDomain).filter(MailDomain.domain == "t2-waf.example.com").first().owner_id == bob_id

    # Case 2: POST /transfer-owner fails after vhost rewrite + reverse move fails -> DB/SFTP/Mail/DNS persisted to bob
    with SessionLocal() as db:
        admin = db.query(User).filter(User.username == "t2admin").first()
        alice = db.query(User).filter(User.username == "t2alice").first()
        site2 = Website(
            domain="t2-tr.example.com",
            root_path="/home/t2alice/t2-tr.example.com",
            linux_user="t2alice",
            owner_id=alice.id,
            app_type="php",
            php_version="8.4",
        )
        db.add(site2)
        db.commit()
        db.refresh(site2)
        db2 = DatabaseAccount(owner_id=alice.id, website_id=site2.id, db_name="t2_db2", db_user="t2_u2", db_password="x")
        md2 = MailDomain(owner_id=alice.id, domain="t2-tr.example.com")
        ma2 = MailAccount(
            owner_id=alice.id,
            domain="t2-tr.example.com",
            local_part="hi",
            password_hash="h",
        )
        db.add_all([db2, md2, ma2])
        db.commit()
        s2_id = site2.id

        move2_n = {"n": 0}

        def _tr_move_fail_2(old_p, new_p, user, php_v=None):
            move2_n["n"] += 1
            if move2_n["n"] == 2:
                raise RuntimeError("tr reverse failed")

        with patch.object(websites_api.storage_quota, "enforce_user_storage_quota"), \
             patch.object(websites_api.storage_quota, "website_storage_used_bytes", return_value=0), \
             patch.object(websites_api.storage_quota, "forget_user_storage"), \
             patch.object(websites_api.site_users, "move_site_runtime", side_effect=_tr_move_fail_2), \
             patch.object(websites_api, "_ensure_default_waf_file"), \
             patch.object(websites_api, "_rewrite_website_vhost"), \
             patch.object(websites_api, "_resync_site_workers", return_value=[]), \
             patch.object(mail_service, "move_domain_maildirs", side_effect=[RuntimeError("maildir err"), None]), \
             patch.object(mail_service, "sync_quietly"):
            with pytest.raises(HTTPException) as exc2:
                websites_api.transfer_website_owner(
                    s2_id,
                    websites_api.WebsiteTransferOwnerPayload(target_owner_id=bob_id),
                    SimpleNamespace(),
                    db=db,
                    current_user=admin,
                )
        assert "tr reverse failed" in exc2.value.detail

    with SessionLocal() as verify_db:
        assert verify_db.query(Website).filter(Website.id == s2_id).first().owner_id == bob_id
        assert verify_db.query(DatabaseAccount).filter(DatabaseAccount.website_id == s2_id).first().owner_id == bob_id
        assert verify_db.query(MailDomain).filter(MailDomain.domain == "t2-tr.example.com").first().owner_id == bob_id
        assert verify_db.query(MailAccount).filter(MailAccount.domain == "t2-tr.example.com").first().owner_id == bob_id


def test_t1_reconcile_site_owned_records_repairs_drifted_data_and_is_idempotent():
    """Round 22 T1 upgrade cleanup:
    Simulates a live server where a website was previously reassigned via the
    old PATCH owner_id bug (Website belongs to Bob, while DB, SFTP, NodejsInstance,
    SiteApp, DnsZone, MailDomain, MailAccount still belong to Alice).
    Running reconcile_site_owned_records MUST fix every drifted row, move
    maildirs, sync mail, be idempotent on a 2nd run, and be wired into update.sh.
    """
    from app.core.permissions import Role
    from app.models.entities import (
        DatabaseAccount,
        DnsZone,
        MailAccount,
        MailDomain,
        NodejsInstance,
        SftpAccount,
        SiteApp,
        User,
        Website,
    )
    from app.services import mail as mail_service
    from app.services import sftp_accounts, teardown

    update_src = (REPO_ROOT / "installer" / "update.sh").read_text(encoding="utf-8")
    assert "migrate_reconcile_site_owned_records()" in update_src
    assert "\nmigrate_reconcile_site_owned_records\n" in update_src

    SessionLocal = _make_session()
    with SessionLocal() as db:
        alice = User(username="dr_alice", email="dra@example.com", hashed_password="x", role=Role.end_user)
        bob = User(username="dr_bob", email="drb@example.com", hashed_password="x", role=Role.end_user)
        db.add_all([alice, bob])
        db.commit()
        db.refresh(alice)
        db.refresh(bob)

        app_row = SiteApp(owner_id=alice.id, name="drifted-app", kind="node", port=3210)
        db.add(app_row)
        db.commit()
        db.refresh(app_row)

        # Website already owned by Bob (legacy PATCH bug), related records still owned by Alice
        site = Website(
            domain="drifted.example.com",
            root_path="/home/dr_bob/drifted.example.com",
            linux_user="dr_bob",
            owner_id=bob.id,
            app_type="php",
            php_version="8.4",
            app_id=app_row.id,
        )
        db.add(site)
        db.commit()
        db.refresh(site)

        db_acc = DatabaseAccount(owner_id=alice.id, website_id=site.id, db_name="dr_db", db_user="dr_u", db_password="x")
        sftp_acc = SftpAccount(
            owner_id=alice.id,
            website_id=site.id,
            label="deploy",
            linux_user="sftp_dr_deploy",
            chroot_path=sftp_accounts.chroot_path_for("sftp_dr_deploy"),
        )
        node_row = NodejsInstance(website_id=site.id, owner_id=alice.id, port=3211)
        zone = DnsZone(owner_id=alice.id, name="drifted.example.com")
        md = MailDomain(owner_id=alice.id, domain="drifted.example.com")
        ma = MailAccount(owner_id=alice.id, domain="drifted.example.com", local_part="hello", password_hash="h")
        db.add_all([db_acc, sftp_acc, node_row, zone, md, ma])
        db.commit()
        site_id, bob_id = site.id, bob.id

        moved_dirs: list[tuple[str, str, str]] = []
        synced_mail = {"n": 0}
        with patch.object(sftp_accounts, "ensure_account", side_effect=lambda pu, su, rp: sftp_accounts.chroot_path_for(su)), \
             patch.object(mail_service, "move_domain_maildirs", side_effect=lambda o, n, d: moved_dirs.append((o, n, d))), \
             patch.object(mail_service, "sync_quietly", side_effect=lambda sdb: synced_mail.__setitem__("n", synced_mail["n"] + 1)):
            counts = teardown.reconcile_site_owned_records(db)
            assert counts == {
                "nodejs_instances": 1,
                "databases": 1,
                "sftp_accounts": 1,
                "site_apps": 1,
                "dns_zones": 1,
                "mail_domains": 1,
                "mail_accounts": 1,
            }
            # 2nd run is a pure no-op (idempotent)
            counts2 = teardown.reconcile_site_owned_records(db)
            assert all(v == 0 for v in counts2.values()), counts2

    assert moved_dirs == [("dr_alice", "dr_bob", "drifted.example.com")]
    assert synced_mail["n"] == 1

    with SessionLocal() as verify_db:
        assert verify_db.query(DatabaseAccount).filter(DatabaseAccount.website_id == site_id).first().owner_id == bob_id
        sftp_v = verify_db.query(SftpAccount).filter(SftpAccount.website_id == site_id).first()
        assert sftp_v.owner_id == bob_id and sftp_v.chroot_path == sftp_accounts.chroot_path_for("sftp_dr_deploy")
        assert verify_db.query(NodejsInstance).filter(NodejsInstance.website_id == site_id).first().owner_id == bob_id
        assert verify_db.query(SiteApp).filter(SiteApp.name == "drifted-app").first().owner_id == bob_id
        assert verify_db.query(DnsZone).filter(DnsZone.name == "drifted.example.com").first().owner_id == bob_id
        assert verify_db.query(MailDomain).filter(MailDomain.domain == "drifted.example.com").first().owner_id == bob_id
        assert verify_db.query(MailAccount).filter(MailAccount.domain == "drifted.example.com").first().owner_id == bob_id

