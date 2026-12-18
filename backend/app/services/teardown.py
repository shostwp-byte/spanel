"""What has to go when a panel account goes.

Three code paths delete a user: DELETE /api/users/{id}, the billing-driven
terminate_account, and the DirectAdmin importer's replace-existing step. They
drifted, and the drift was invisible because the panel database does not
enforce the cleanup it declares.

Two tables were re-parented onto users by later migrations and neither
deletion path followed:

  database_accounts   Migration 0014 added owner_id and 0015 made website_id
                      nullable, so a database can belong to a user and to no
                      website - which is the only kind the UI now creates
                      (api/databases.py). Both paths looked for databases by
                      website_id, so those rows survived their owner with a
                      dangling owner_id, and their MariaDB accounts were never
                      dropped. 0014 creates the owner foreign key only on the
                      non-SQLite branch, and the shipped backend is SQLite, so
                      nothing at the database layer noticed.

  site_apps           Migration 0025 declared ON DELETE CASCADE on owner_id and
                      the deletion paths were written as though it would run.
                      It does not: core/database.py never issues
                      PRAGMA foreign_keys=ON, so SQLite ignores it. What
                      actually happened was worse than an orphan - User.apps is
                      a plain one-to-many, so SQLAlchemy tried to null the
                      child's owner_id, the NOT NULL column rejected it, and
                      the whole delete raised IntegrityError *after* the Linux
                      account and the websites' files were already gone.

da_import._delete_existing_user has always swept databases by owner_id. This
module is that sweep, extracted so the three paths cannot drift again.
"""

from __future__ import annotations

import logging

from app.models.entities import DatabaseAccount, NodejsInstance, SftpAccount, SiteApp, WebauthnCredential
from app.services import db_backends, mariadb, pg_redis, sftp_accounts, site_apps

logger = logging.getLogger("spanel.teardown")


def rollback_uncommitted_database(db_info: dict[str, str] | None) -> None:
    """Drop a freshly created local MariaDB database and user during creation rollback."""
    if not db_info:
        return
    db_name = db_info.get("db_name")
    db_user = db_info.get("db_user")
    if db_name and db_user:
        mariadb.drop_database(db_name, db_user)


def drop_database_record(db, db_item: DatabaseAccount) -> None:
    """Drop the database and account wherever they live (local MariaDB or a
    remote host), then forget the panel row.

    The row goes even if the drop fails, so a MariaDB that is already missing
    the database cannot wedge an account deletion forever.
    """
    try:
        db_backends.backend_for(db_item).drop_database(db_item.db_name, db_item.db_user)
    finally:
        db.delete(db_item)
        db.flush()


def purge_owner_databases(db, owner_id: int) -> list[str]:
    """Every database this user owns, including ones attached to no website."""
    dropped: list[str] = []
    rows = db.query(DatabaseAccount).filter(DatabaseAccount.owner_id == owner_id).all()
    for db_item in rows:
        name = db_item.db_name
        drop_database_record(db, db_item)
        dropped.append(name)
    return dropped


def purge_owner_apps(db, owner_id: int) -> list[str]:
    """Stop and remove this user's applications, then forget the rows.

    delete_runtime failing must not strand the account: the unit or compose
    project may already be gone, or the Application addon may have been
    uninstalled underneath it. The row is removed either way - leaving it would
    reproduce the IntegrityError this function exists to prevent - and the
    failure is logged rather than raised.
    """
    removed: list[str] = []
    rows = db.query(SiteApp).filter(SiteApp.owner_id == owner_id).all()
    for app in rows:
        try:
            site_apps.delete_runtime(app)
        except Exception as exc:  # noqa: BLE001 - see docstring
            logger.warning("could not remove runtime for app %s: %s", app.name, exc)
        db.delete(app)
        db.flush()
        removed.append(app.name)
    db.query(NodejsInstance).filter(NodejsInstance.owner_id == owner_id).delete(
        synchronize_session=False
    )
    db.flush()
    return removed


def purge_owner_sftp_accounts(db, owner_id: int) -> list[str]:
    """Remove every SFTP sub-account this user owns.

    These are real Linux users with a real password. Leaving one behind after
    the panel account is gone leaves a working credential into a home directory
    that is about to be handed to somebody else - the exact failure the
    database sweep above exists to prevent, with a login attached.

    Removal failing must not strand the deletion: the chroot may already be
    unmounted or the Linux user already gone. The row goes either way, and the
    failure is logged.
    """
    removed: list[str] = []
    rows = db.query(SftpAccount).filter(SftpAccount.owner_id == owner_id).all()
    for account in rows:
        try:
            sftp_accounts.delete_account(account.linux_user)
        except Exception as exc:  # noqa: BLE001 - see docstring
            logger.warning(
                "could not remove SFTP account %s: %s", account.linux_user, exc
            )
        db.delete(account)
        db.flush()
        removed.append(account.linux_user)
    return removed


def purge_website_sftp_accounts(db, website_id: int) -> list[str]:
    """The same sweep, for one website going away rather than a whole account."""
    removed: list[str] = []
    rows = db.query(SftpAccount).filter(SftpAccount.website_id == website_id).all()
    for account in rows:
        try:
            sftp_accounts.delete_account(account.linux_user)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "could not remove SFTP account %s: %s", account.linux_user, exc
            )
        db.delete(account)
        db.flush()
        removed.append(account.linux_user)
    return removed


def set_owner_sftp_accounts_locked(db, owner_id: int, locked: bool) -> list[str]:
    """Suspending a panel account has to reach its file credentials too.

    A suspended customer whose SFTP sub-account still works keeps write access
    to the very sites the suspension disabled.
    """
    touched: list[str] = []
    rows = db.query(SftpAccount).filter(SftpAccount.owner_id == owner_id).all()
    for account in rows:
        try:
            sftp_accounts.set_locked(account.linux_user, locked)
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "could not %s SFTP account %s: %s",
                "lock" if locked else "unlock",
                account.linux_user,
                exc,
            )
        account.is_active = not locked
        touched.append(account.linux_user)
    db.flush()
    return touched


def set_owner_databases_locked(db, owner_id: int, locked: bool) -> list[str]:
    """Suspending a panel account has to reach its databases too.

    The sites are taken offline, but a database account keeps working with
    the credentials in their config files - from a script, a cron job or a
    client on a host it may connect from. ACCOUNT LOCK on every one of the
    owner's accounts, on whichever server it lives. Returns the accounts that
    could not be changed; the suspension itself goes ahead.
    """
    rows = db.query(DatabaseAccount).filter(DatabaseAccount.owner_id == owner_id).all()
    return db_backends.set_accounts_locked(rows, locked)


def purge_owner_passkeys(db, owner_id: int) -> list[str]:
    """Passkeys are rows and nothing else - no Linux user, no files.

    They still have to go with the account. A credential left behind keeps a
    unique index entry pointing at a user id that no longer exists, and the
    next person to hold that id would inherit a way in.
    """
    removed: list[str] = []
    rows = db.query(WebauthnCredential).filter(WebauthnCredential.user_id == owner_id).all()
    for credential in rows:
        removed.append(f"{credential.name or 'Passkey'} ({credential.rp_id})")
        db.delete(credential)
    db.flush()
    return removed


def purge_owned_resources(db, owner_id: int) -> dict[str, list[str]]:
    """Everything keyed on owner_id that a user deletion has to take with it.

    Call this before db.delete(user), and after the websites have been removed
    - website-attached databases are dropped by the website path, and this
    sweep then catches whatever is left.
    """
    pg_redis_cleanup = pg_redis.teardown_owner_resources(owner_id)
    return {
        "databases": purge_owner_databases(db, owner_id),
        "postgres_databases": pg_redis_cleanup["postgres_dbs"],
        "applications": purge_owner_apps(db, owner_id),
        "sftp_accounts": purge_owner_sftp_accounts(db, owner_id),
        "passkeys": purge_owner_passkeys(db, owner_id),
    }


def reconcile_site_owned_records(
    db,
    *,
    website_ids: list[int] | None = None,
    move_maildirs: bool = True,
    sync_mail: bool = True,
    commit: bool = True,
    best_effort: bool = True,
) -> dict[str, int]:
    """Reconcile website-related records (NodejsInstance, DatabaseAccount,
    SftpAccount + chroot, SiteApp, DnsZone, MailDomain, MailAccount + maildirs)
    so every record's ``owner_id`` matches the owning ``Website.owner_id``.

    Used in two places (Round 22 T1 & T2):
    1) On upgrade (`update.sh`), repairs sites previously reassigned via the
       legacy `PATCH /websites/{id}` `owner_id` path before anyone deletes the
       old owner account (which would otherwise DROP the new owner's database).
    2) During failed reverse-move rollback in website owner transfer, aligns
       all related records with the moved runtime on disk before `db.commit()`.
    """
    from app.models.entities import DnsZone, MailAccount, MailDomain, User, Website
    from app.services import mail, site_users

    counts: dict[str, int] = {
        "nodejs_instances": 0,
        "databases": 0,
        "sftp_accounts": 0,
        "site_apps": 0,
        "dns_zones": 0,
        "mail_domains": 0,
        "mail_accounts": 0,
    }

    all_sites = db.query(Website).filter(Website.owner_id.isnot(None)).all()
    owners_by_domain: dict[str, set[int]] = {}
    for s in all_sites:
        doms = {(s.domain or "").strip().lower()}
        for alias in getattr(s, "aliases", None) or []:
            if getattr(alias, "domain", None):
                doms.add(alias.domain.strip().lower())
        doms.discard("")
        for d in doms:
            owners_by_domain.setdefault(d, set()).add(int(s.owner_id))

    if website_ids is not None:
        id_set = {int(wid) for wid in website_ids}
        target_sites = [s for s in all_sites if s.id in id_set]
    else:
        target_sites = all_sites

    if not target_sites:
        return counts

    users_by_id = {u.id: u for u in db.query(User).all()}
    mail_changed = False

    for site in target_sites:
        owner = users_by_id.get(site.owner_id)
        if owner is None:
            continue
        new_linux_user = site.linux_user or site_users.linux_user_for_panel_username(owner.username)
        site_domains = {(site.domain or "").strip().lower()}
        for alias in getattr(site, "aliases", None) or []:
            if getattr(alias, "domain", None):
                site_domains.add(alias.domain.strip().lower())
        site_domains.discard("")

        for node_row in db.query(NodejsInstance).filter(NodejsInstance.website_id == site.id).all():
            if node_row.owner_id != owner.id:
                node_row.owner_id = owner.id
                counts["nodejs_instances"] += 1

        for db_acc in db.query(DatabaseAccount).filter(DatabaseAccount.website_id == site.id).all():
            if db_acc.owner_id != owner.id:
                db_acc.owner_id = owner.id
                counts["databases"] += 1

        for sftp_acc in db.query(SftpAccount).filter(SftpAccount.website_id == site.id).all():
            needs_owner = sftp_acc.owner_id != owner.id
            expected_chroot = None
            if sftp_acc.linux_user:
                try:
                    expected_chroot = sftp_accounts.chroot_path_for(sftp_acc.linux_user)
                except ValueError:
                    expected_chroot = None
            needs_chroot = bool(expected_chroot and sftp_acc.chroot_path != expected_chroot)
            if needs_owner or needs_chroot:
                sftp_acc.owner_id = owner.id
                if new_linux_user and site.root_path:
                    try:
                        sftp_acc.chroot_path = sftp_accounts.ensure_account(
                            new_linux_user, sftp_acc.linux_user, site.root_path
                        )
                    except Exception as exc:  # noqa: BLE001
                        if not best_effort:
                            raise
                        logger.warning(
                            "reconcile_site_owned_records: could not update SFTP chroot for %s: %s",
                            sftp_acc.linux_user,
                            exc,
                        )
                counts["sftp_accounts"] += 1

        if site.app_id:
            app_row = db.query(SiteApp).filter(SiteApp.id == site.app_id).first()
            if app_row and app_row.owner_id != owner.id:
                other_site = (
                    db.query(Website)
                    .filter(Website.app_id == app_row.id, Website.id != site.id)
                    .first()
                )
                if not other_site:
                    conflict = (
                        db.query(SiteApp)
                        .filter(
                            SiteApp.owner_id == owner.id,
                            SiteApp.name == app_row.name,
                            SiteApp.id != app_row.id,
                        )
                        .first()
                    )
                    if conflict:
                        app_row.name = f"{app_row.name[:50]}-{app_row.id}"
                    app_row.owner_id = owner.id
                    counts["site_apps"] += 1

        if site_domains:
            for z in db.query(DnsZone).filter(DnsZone.name.in_(list(site_domains))).all():
                z_name = (z.name or "").strip().lower()
                if z.owner_id != owner.id and int(z.owner_id or 0) not in owners_by_domain.get(z_name, set()):
                    z.owner_id = owner.id
                    counts["dns_zones"] += 1

            moved_mail_pairs: set[tuple[int, str]] = set()
            for md in db.query(MailDomain).filter(MailDomain.domain.in_(list(site_domains))).all():
                md_dom = (md.domain or "").strip().lower()
                if md.owner_id != owner.id and int(md.owner_id or 0) not in owners_by_domain.get(md_dom, set()):
                    if md.owner_id is not None:
                        moved_mail_pairs.add((int(md.owner_id), md.domain))
                    md.owner_id = owner.id
                    counts["mail_domains"] += 1
                    mail_changed = True

            for ma in db.query(MailAccount).filter(MailAccount.domain.in_(list(site_domains))).all():
                ma_dom = (ma.domain or "").strip().lower()
                if ma.owner_id != owner.id and int(ma.owner_id or 0) not in owners_by_domain.get(ma_dom, set()):
                    if ma.owner_id is not None:
                        moved_mail_pairs.add((int(ma.owner_id), ma.domain))
                    ma.owner_id = owner.id
                    counts["mail_accounts"] += 1
                    mail_changed = True

            if move_maildirs and moved_mail_pairs and new_linux_user:
                for old_oid, dom in sorted(moved_mail_pairs, key=lambda p: (p[1], p[0])):
                    old_owner = users_by_id.get(old_oid)
                    if not old_owner:
                        continue
                    old_lu = site_users.linux_user_for_panel_username(old_owner.username)
                    if old_lu and old_lu != new_linux_user:
                        try:
                            mail.move_domain_maildirs(old_lu, new_linux_user, dom)
                        except Exception as exc:  # noqa: BLE001
                            if not best_effort:
                                raise
                            logger.warning(
                                "reconcile_site_owned_records: could not move maildir %s (%s -> %s): %s",
                                dom,
                                old_lu,
                                new_linux_user,
                                exc,
                            )

    if commit and any(counts.values()):
        db.commit()
    if sync_mail and mail_changed:
        mail.sync_quietly(db)
    return counts
