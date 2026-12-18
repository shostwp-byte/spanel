# shellcheck shell=bash
# SPanel helper module: Panel snapshots, SQLite backup/swap, DR archive & updates.
# Sourced exclusively by spanel-helper via HELPER_ALLOWED_MODULES.

# among them - so every directory on their path must be root's. They used
# to sit under BACKUP_ROOT, which the panel account owns: it could rename
# panel-snapshots/ away, create its own in its place, and have
# panel-snapshot-restore install a helper of its choosing.
PANEL_SNAPSHOT_DIR="/var/backups/spanel-panel-snapshots"
LEGACY_PANEL_SNAPSHOT_DIR="${BACKUP_ROOT:-/var/backups/spanel}/panel-snapshots"
# Where a database restore keeps the database it replaced. Root's: see
# swap_panel_db.
PANEL_DB_PRE_RESTORE_DIR="/var/backups/spanel-panel-snapshots/db-pre-restore"
PANEL_DB_BACKUP_DIR="${SPANEL_DATA_DIR}/db-backups"
DEFAULT_SNAPSHOT_KEEP=5
# The units that open spanel.db. All of them are stopped while the file is
# swapped: a oneshot still holding the old file would write into a WAL that
# no longer belongs to the database on disk.
SPANEL_DB_TIMERS=(spanel-backup-scheduler.timer spanel-malware-scheduler.timer spanel-notify.timer spanel-watchdog.timer spanel-maintenance.timer)
SPANEL_DB_ONESHOTS=(spanel-backup-scheduler.service spanel-malware-scheduler.service spanel-notify.service spanel-watchdog.service spanel-maintenance.service)
# What spanel-update rewrites outside the code tree, relative to /. A rollback
# that restores the code but keeps the new units or the new tools vhost is
# half a rollback.
PANEL_SNAPSHOT_SYSTEM_GLOBS=(
  "etc/systemd/system/spanel-*.service"
  "etc/systemd/system/spanel-*.timer"
  "etc/systemd/system/spanel-api.service.d"
  "etc/nginx/conf.d/00-spanel-*.conf"
  "etc/sudoers.d/spanel"
  "usr/local/sbin/spanel"
  "usr/local/sbin/spanel-api-start"
  "usr/local/sbin/spanel-memory-guard"
  "usr/local/sbin/spanel-change-ip"
  "usr/local/bin/spanel-cron-jail"
)

panel_current_version() {
  local ver="1.0.0"
  if [[ -f "${APP_DIR}/backend/app/core/version.py" ]]; then
    ver="$(awk -F'"' '/APP_VERSION/ {print $2; exit}' "${APP_DIR}/backend/app/core/version.py" 2>/dev/null || echo "1.0.0")"
  fi
  [[ -n "$ver" ]] && echo "$ver" || echo "1.0.0"
}

# The panel's SQLite file, from DATABASE_URL in .env. Only an absolute
# sqlite:/// path with plain characters is accepted.
panel_db_path() {
  local url path
  url="$(env_get DATABASE_URL)"
  if [[ "$url" =~ ^sqlite:///(/[A-Za-z0-9._/-]+\.db)$ ]]; then
    path="${BASH_REMATCH[1]}"
  else
    path="${APP_DIR}/backend/spanel.db"
  fi
  [[ "$path" != *..* ]] || deny "invalid database path"
  echo "$path"
}

# The system python and its stdlib only (-I: no user site, no cwd on the path).
# Never the panel's venv: that would be panel-writable code running as root.
sqlite_online_copy() {
  /usr/bin/python3 -I - "$1" "$2" <<'PY'
import sqlite3, sys
src = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
dst = sqlite3.connect(sys.argv[2])
with dst:
    src.backup(dst)
dst.close()
src.close()
PY
}

sqlite_integrity_ok() {
  /usr/bin/python3 -I - "$1" <<'PY'
import sqlite3, sys
try:
    conn = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=30)
    row = conn.execute("PRAGMA integrity_check").fetchone()
    tables = conn.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0]
    conn.close()
except sqlite3.Error as exc:
    print(f"integrity_check: {exc}", file=sys.stderr)
    sys.exit(1)
if not row or row[0] != "ok" or tables == 0:
    print(f"integrity_check: {row[0] if row else 'no answer'} ({tables} tables)", file=sys.stderr)
    sys.exit(1)
PY
}

sqlite_alembic_revision() {
  /usr/bin/python3 -I - "$1" <<'PY' 2>/dev/null || true
import sqlite3, sys
conn = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True)
try:
    print(",".join(r[0] for r in conn.execute("SELECT version_num FROM alembic_version")))
except sqlite3.Error:
    pass
PY
}

start_panel_db_units() {
  local timer
  systemctl start spanel-api >/dev/null 2>&1 || true
  for timer in "$@"; do
    [[ -n "$timer" ]] && systemctl start "$timer" >/dev/null 2>&1 || true
  done
}

# Replace the panel database with <src>, safely:
#   1. copy the replacement into a root-only staging directory and
#      integrity_check that copy, before anything is stopped;
#   2. stop the API and every timer/oneshot that opens the database;
#   3. keep the current database (read through its WAL) as
#      PANEL_DB_PRE_RESTORE_DIR/spanel.db.pre-restore-<ts>, so nothing is
#      ever lost by a restore;
#   4. drop -wal/-shm (they belong to the old file) and move the copy in;
#   5. start what was running again.
#
# The database lives in backend/, which the panel account owns. Root never
# writes, chowns or deletes by name in there: a name the panel account
# planted (a symlink, a name with spaces) would point root at any file on
# the box. Everything in backend/ is done as spanel; root only reads the
# current database (refusing a symlink) and writes into directories that are
# root's own. <src> may sit in a spanel-writable directory too
# (db-backups/), so it is checked after it has been copied, never before.
swap_panel_db() {
  local src="$1" db dir ts tmp stage timer
  local -a active_timers=()
  db="$(panel_db_path)"
  dir="$(dirname -- "$db")"
  [[ -f "$src" && ! -L "$src" ]] || deny "database copy not found"
  stage="$(mktemp -d /run/spanel-db-swap.XXXXXX)"
  # shellcheck disable=SC2064
  trap "rm -rf -- '$stage'" EXIT
  cp --no-dereference -- "$src" "$stage/new.db"
  [[ -f "$stage/new.db" && ! -L "$stage/new.db" ]] || deny "database copy not found"
  sqlite_integrity_ok "$stage/new.db" || deny "the database copy failed PRAGMA integrity_check; nothing was changed"
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  [[ ! -L "$db" ]] || deny "refusing to restore over a symlinked database: $db"
  install -d -o root -g spanel -m 0750 "$PANEL_DB_PRE_RESTORE_DIR"

  for timer in "${SPANEL_DB_TIMERS[@]}"; do
    if systemctl is-active --quiet "$timer" 2>/dev/null; then
      active_timers+=("$timer")
    fi
  done
  systemctl stop "${SPANEL_DB_TIMERS[@]}" >/dev/null 2>&1 || true
  systemctl stop spanel-api >/dev/null 2>&1 || true
  # A oneshot already running is given a minute to finish, never killed: the
  # maintenance runner may be half-way through apt, the backup runner through
  # an archive. One still running after that keeps the old file open and
  # writes there - a lost status line, not a damaged database (SQLite locks
  # by inode, and the copy moved in below is a new one).
  local deadline=$((SECONDS + 60)) unit
  for unit in "${SPANEL_DB_ONESHOTS[@]}"; do
    while systemctl is-active --quiet "$unit" 2>/dev/null && (( SECONDS < deadline )); do
      sleep 2
    done
  done

  local previous="${PANEL_DB_PRE_RESTORE_DIR}/spanel.db.pre-restore-${ts}"
  if [[ -f "$db" ]]; then
    # No cp fallback: a copy of the main file alone misses the WAL's rows,
    # and a restore that cannot keep what it replaces does not run.
    if ! sqlite_online_copy "$db" "$stage/previous.db"; then
      start_panel_db_units "${active_timers[@]:-}"
      deny "could not copy the current database aside; nothing was changed"
    fi
    install -m 0640 -o root -g spanel "$stage/previous.db" "$previous"
  fi

  # The replacement goes in under a fresh name, written by spanel from a
  # descriptor root opened, then renamed over the database by spanel.
  tmp="${db}.restore-${ts}"
  if ! runuser -u spanel -- /bin/sh -c 'umask 027; cat >"$1"' sh "$tmp" <"$stage/new.db"; then
    start_panel_db_units "${active_timers[@]:-}"
    deny "could not write the restored database into ${dir}; nothing was changed"
  fi
  runuser -u spanel -- rm -f -- "${db}-wal" "${db}-shm"
  runuser -u spanel -- mv -f -- "$tmp" "$db"

  # Keep the three newest pre-restore copies. Root's own directory, but the
  # names still go through NUL-separated lists, never a word-split one.
  find "$PANEL_DB_PRE_RESTORE_DIR" -maxdepth 1 -type f -name 'spanel.db.pre-restore-*' -printf '%T@ %p\0' \
    | sort -z -rn | tail -z -n +4 | cut -z -d' ' -f2- | xargs -0 -r rm -f -- || true

  start_panel_db_units "${active_timers[@]:-}"
  echo "database_restored=${db} previous=${previous}"
}

# Create the snapshot directory and bring over the snapshots the previous
# location holds. Only regular files root owns are moved: the panel account
# can create files in the old location but never root-owned ones, so what it
# planted stays behind. A rename moves a link rather than following it, so
# whatever arrived is checked again on this side.
panel_snapshot_dir_ensure() {
  local f dest
  install -d -o root -g spanel -m 0750 "$PANEL_SNAPSHOT_DIR"
  [[ -d "$LEGACY_PANEL_SNAPSHOT_DIR" && ! -L "$LEGACY_PANEL_SNAPSHOT_DIR" ]] || return 0
  while IFS= read -r -d '' f; do
    dest="${PANEL_SNAPSHOT_DIR}/$(basename -- "$f")"
    [[ -e "$dest" || -L "$dest" ]] && continue
    mv -n -- "$f" "$dest" 2>/dev/null || continue
    if [[ -L "$dest" || ! -f "$dest" || "$(stat -c %u -- "$dest")" != 0 ]]; then
      rm -f -- "$dest"
    fi
  done < <(find "$LEGACY_PANEL_SNAPSHOT_DIR" -maxdepth 1 -type f -user root \
             \( -name 'snapshot-*.tar.gz' -o -name 'snapshot-*.json' \) -print0 2>/dev/null)
  rmdir -- "$LEGACY_PANEL_SNAPSHOT_DIR" 2>/dev/null || true
}

# A snapshot archive restore may trust: a root-owned regular file in the
# root-owned snapshot directory.
panel_snapshot_trusted() {
  local path="$1"
  [[ -f "$path" && ! -L "$path" && "$(stat -c %u -- "$path")" == 0 ]]
}

panel_snapshot_prune() {
  local keep="$1" s
  while IFS= read -r -d '' s; do
    rm -f -- "$s" "${s%.tar.gz}.json" 2>/dev/null || true
  done < <(find "$PANEL_SNAPSHOT_DIR" -maxdepth 1 -type f -name 'snapshot-*.tar.gz' -printf '%T@ %p\0' 2>/dev/null \
             | sort -z -rn | tail -z -n +"$((keep + 1))" | cut -z -d' ' -f2-)
}

panel_snapshot_create() {
  local reason="${1:-manual}" keep="${2:-$DEFAULT_SNAPSHOT_KEEP}"
  [[ "$reason" =~ ^[a-zA-Z0-9_-]{1,32}$ ]] || reason="manual"
  [[ "$keep" =~ ^[0-9]{1,2}$ ]] || deny "snapshot keep must be a number"
  (( keep >= 1 && keep <= 20 )) || deny "snapshot keep must be between 1 and 20"
  panel_snapshot_dir_ensure
  local ver ts snap_id work tar_path meta_path size_bytes db revision="" glob path
  local -a system_paths=()
  ver="$(panel_current_version)"
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  snap_id="snapshot-v${ver}-${ts}"
  tar_path="${PANEL_SNAPSHOT_DIR}/${snap_id}.tar.gz"
  meta_path="${PANEL_SNAPSHOT_DIR}/${snap_id}.json"
  work="$(mktemp -d /tmp/spanel-snap.XXXXXX)"

  mkdir -p "$work/backend" "$work/frontend" "$work/sbin" "$work/lib"
  [[ -d "${APP_DIR}/backend/app" ]] && cp -a "${APP_DIR}/backend/app" "$work/backend/app"
  [[ -d "${APP_DIR}/backend/alembic" ]] && cp -a "${APP_DIR}/backend/alembic" "$work/backend/alembic"
  [[ -f "${APP_DIR}/backend/requirements.txt" ]] && cp -a "${APP_DIR}/backend/requirements.txt" "$work/backend/requirements.txt"
  [[ -d "${APP_DIR}/frontend/dist" ]] && cp -a "${APP_DIR}/frontend/dist" "$work/frontend/dist"
  [[ -f "/usr/local/sbin/spanel-helper" ]] && cp -a "/usr/local/sbin/spanel-helper" "$work/sbin/spanel-helper"
  [[ -f "/usr/local/sbin/spanel-update" ]] && cp -a "/usr/local/sbin/spanel-update" "$work/sbin/spanel-update"
  if [[ -d "/usr/local/lib/spanel-helper.d" && ! -L "/usr/local/lib/spanel-helper.d" ]]; then
    cp -a "/usr/local/lib/spanel-helper.d" "$work/lib/spanel-helper.d"
  fi

  # The database through SQLite's online backup API, which reads committed
  # pages from the WAL too: a plain cp of a WAL-mode file can miss them.
  # Taken before spanel-update runs any migration, so restoring it is what
  # reverses one (Alembic downgrades are not written for this schema).
  db="$(panel_db_path)"
  # backend/ is the panel account's: a symlink there would have root read
  # some other file into an archive the panel account can read back.
  if [[ -f "$db" ]]; then
    [[ ! -L "$db" ]] || { rm -rf "$work"; deny "refusing to snapshot a symlinked database: $db"; }
    if ! sqlite_online_copy "$db" "$work/backend/spanel.db.bak"; then
      rm -rf "$work"
      deny "could not copy the database into the snapshot; no snapshot was taken"
    fi
    revision="$(sqlite_alembic_revision "$work/backend/spanel.db.bak")"
  fi

  # The virtualenv is ~160 MB, too much to keep five copies of. Its exact
  # package set is recorded instead; a rollback reinstalls it when it differs.
  if [[ -x "${APP_DIR}/backend/.venv/bin/python" ]]; then
    "${APP_DIR}/backend/.venv/bin/python" -m pip freeze --all >"$work/backend/pip-freeze.txt" 2>/dev/null || rm -f "$work/backend/pip-freeze.txt"
  fi

  shopt -s nullglob
  for glob in "${PANEL_SNAPSHOT_SYSTEM_GLOBS[@]}"; do
    for path in /$glob; do
      [[ -e "$path" && ! -L "$path" ]] && system_paths+=("${path#/}")
    done
  done
  shopt -u nullglob
  if [[ ${#system_paths[@]} -gt 0 ]]; then
    tar -C / -cpf "$work/system.tar" "${system_paths[@]}" 2>/dev/null || rm -f "$work/system.tar"
  fi

  tar -czf "$tar_path" -C "$work" .
  rm -rf "$work"
  chmod 0640 "$tar_path"
  chown root:spanel "$tar_path" 2>/dev/null || true
  size_bytes="$(stat -c %s "$tar_path" 2>/dev/null || echo 0)"

  cat >"$meta_path" <<EOF
{
  "id": "${snap_id}",
  "version": "${ver}",
  "created_at": "$(date -u +%Y-%m-%dT%H:%M:%SZ)",
  "size_bytes": ${size_bytes},
  "reason": "${reason}",
  "db_revision": "${revision}",
  "has_db": $([[ -n "$revision" || -f "$db" ]] && echo true || echo false),
  "has_system_files": $([[ ${#system_paths[@]} -gt 0 ]] && echo true || echo false)
}
EOF
  chmod 0640 "$meta_path"
  chown root:spanel "$meta_path" 2>/dev/null || true

  panel_snapshot_prune "$keep"
  echo "${snap_id}"
}

# Put the system files of a snapshot back. The current versions are kept
# aside first; if nginx refuses the restored set, they go back.
panel_snapshot_restore_system() {
  local work="$1" saved path
  local -a paths=()
  [[ -f "$work/system.tar" ]] || return 0
  while IFS= read -r path; do
    [[ -n "$path" && "$path" != /* && "$path" != *..* ]] && paths+=("$path")
  done < <(tar -tf "$work/system.tar" 2>/dev/null)
  [[ ${#paths[@]} -gt 0 ]] || return 0
  saved="$work/system-current.tar"
  tar -C / -cpf "$saved" --ignore-failed-read "${paths[@]}" 2>/dev/null || true
  tar -C / -xpf "$work/system.tar"
  # Units the newer release added and the snapshot's release does not know:
  # left in place they would start code that is no longer there.
  local unit_file unit
  local -A in_snapshot=()
  for path in "${paths[@]}"; do
    in_snapshot["$path"]=1
  done
  # Only when the snapshot did record units, and never the API itself.
  if [[ -n "${in_snapshot[etc/systemd/system/spanel-api.service]:-}" ]]; then
    shopt -s nullglob
    for unit_file in /etc/systemd/system/spanel-*.service /etc/systemd/system/spanel-*.timer; do
      [[ "$unit_file" == /etc/systemd/system/spanel-api.service ]] && continue
      if [[ -z "${in_snapshot[${unit_file#/}]:-}" ]]; then
        unit="$(basename "$unit_file")"
        systemctl disable --now "$unit" >/dev/null 2>&1 || true
        rm -f "$unit_file"
      fi
    done
    shopt -u nullglob
  fi
  systemctl daemon-reload >/dev/null 2>&1 || true
  if command -v nginx >/dev/null 2>&1 && ! nginx -t >/dev/null 2>&1; then
    echo "restored nginx files fail nginx -t; keeping the current ones" >&2
    [[ -f "$saved" ]] && tar -C / -xpf "$saved" 2>/dev/null || true
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  visudo -c -f /etc/sudoers.d/spanel >/dev/null 2>&1 || {
    [[ -f "$saved" ]] && tar -C / -xpf "$saved" etc/sudoers.d/spanel 2>/dev/null || true
  }
}

panel_snapshot_restore_venv() {
  local work="$1" current
  [[ -f "$work/backend/pip-freeze.txt" && -x "${APP_DIR}/backend/.venv/bin/python" ]] || return 0
  current="$(mktemp)"
  "${APP_DIR}/backend/.venv/bin/python" -m pip freeze --all >"$current" 2>/dev/null || true
  if ! cmp -s "$current" "$work/backend/pip-freeze.txt"; then
    echo "Python packages differ from the snapshot; reinstalling the recorded set" >&2
    "${APP_DIR}/backend/.venv/bin/python" -m pip install --no-input -q -r "$work/backend/pip-freeze.txt" >&2 \
      || echo "pip could not reinstall the recorded packages; the panel may need: spanel-update" >&2
  fi
  rm -f "$current"
}

# Record the outcome of a restore that ran detached from the API, so the
# Updates page does not show "rolling back" forever. The directory belongs to
# the panel account: never follow a link it planted, write a fresh file and
# rename it over the old name.
panel_update_state_set() {
  local status="$1" message="$2" snap="$3"
  /usr/bin/python3 -I - "${SPANEL_DATA_DIR}/update-status.json" "$status" "$message" "$snap" <<'PY' || true
import json, os, sys, tempfile, time
path, status, message, snap = sys.argv[1:5]
state = {}
if os.path.isfile(path) and not os.path.islink(path):
    try:
        with open(path, encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        state = {}
state.update({"last_update_status": status, "progress_phase": status, "progress_percent": 100,
              "progress_message": message, "last_update_message": message, "rollback_snapshot_id": snap,
              "last_update_finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())})
fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".update-status.")
# Owner and mode on the descriptor, before the rename: a chown by name
# afterwards would follow whatever the panel account put there meanwhile.
try:
    import pwd
    account = pwd.getpwnam("spanel")
    os.fchown(fd, account.pw_uid, account.pw_gid)
except (KeyError, OSError):
    pass
os.fchmod(fd, 0o640)
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    json.dump(state, handle, indent=2, sort_keys=True)
    handle.write("\n")
os.replace(tmp, path)
PY
}

# Put <src_parent>/<name> back as <dst_parent>/<name>. The destination is
# the panel account's tree, so the account does the moving and the writing:
# root only streams the files out of its own extraction directory. Done by
# root, a link the account dropped in at the right moment would have the
# copy land - root-owned - wherever it points.
#
# The old tree is removed by root: the frontend build runs as root, so dist/
# holds files the account cannot delete. rm -rf never follows a link, and
# the name is fixed, so the account can at most point it at another *.prev.
panel_snapshot_restore_tree() {
  local src_parent="$1" name="$2" dst_parent="$3"
  [[ -d "$src_parent/$name" && ! -L "$src_parent/$name" ]] || return 0
  rm -rf -- "$dst_parent/$name.prev"
  runuser -u spanel -- /bin/sh -c '
    if [ -e "$1/$2" ] || [ -L "$1/$2" ]; then mv -- "$1/$2" "$1/$2.prev"; fi
  ' sh "$dst_parent" "$name"
  tar -C "$src_parent" -cf - "$name" \
    | runuser -u spanel -- tar -C "$dst_parent" --no-same-owner -xf -
  rm -rf -- "$dst_parent/$name.prev"
}

panel_snapshot_restore() {
  local snap_id="${1:-}" restore_db="" now="" arg
  [[ "$snap_id" =~ ^snapshot-[A-Za-z0-9._-]+$ ]] || deny "invalid snapshot id: $snap_id"
  shift || true
  for arg in "$@"; do
    case "$arg" in
      --restore-db) restore_db=1 ;;
      --now) now=1 ;;
      *) deny "usage: panel-snapshot-restore <snapshot-id> [--restore-db] [--now]" ;;
    esac
  done
  panel_snapshot_dir_ensure
  local tar_path="${PANEL_SNAPSHOT_DIR}/${snap_id}.tar.gz"
  panel_snapshot_trusted "$tar_path" || deny "snapshot not found: $snap_id"

  # From the API this runs inside spanel-api's own cgroup, and stopping
  # spanel-api (to swap the database, or to restart it) would kill this
  # very process half-way. Run the restore in a unit of its own instead.
  if [[ -z "$now" ]] && command -v systemd-run >/dev/null 2>&1; then
    systemd-run --unit="spanel-snapshot-restore-$(date +%s)" --collect \
      --description="SPanel snapshot restore ${snap_id}" \
      --on-active=2s \
      --setenv=SUDO_USER=spanel \
      /usr/local/sbin/spanel-helper panel-snapshot-restore "$snap_id" ${restore_db:+--restore-db} --now >/dev/null
    echo "scheduled=${snap_id}"
    return 0
  fi

  local work
  work="$(mktemp -d /tmp/spanel-restore.XXXXXX)"
  tar -xzf "$tar_path" -C "$work"

  panel_snapshot_restore_tree "$work/backend" app "${APP_DIR}/backend"
  panel_snapshot_restore_tree "$work/backend" alembic "${APP_DIR}/backend"
  panel_snapshot_restore_tree "$work/frontend" dist "${APP_DIR}/frontend"
  if [[ -d "$work/lib/spanel-helper.d" ]]; then
    install -d -m 0755 -o root -g root "/usr/local/lib/spanel-helper.d"
    local _m _base
    for _m in "$work/lib/spanel-helper.d/"*.sh; do
      [[ -f "$_m" ]] || continue
      _base="$(basename "$_m")"
      install -m 0644 -o root -g root "$_m" "/usr/local/lib/spanel-helper.d/.${_base}.new.$$"
      mv -f "/usr/local/lib/spanel-helper.d/.${_base}.new.$$" "/usr/local/lib/spanel-helper.d/${_base}"
    done
  fi
  if [[ -f "$work/sbin/spanel-helper" ]]; then
    cp -a "$work/sbin/spanel-helper" "/usr/local/sbin/spanel-helper.new"
    chmod 0750 "/usr/local/sbin/spanel-helper.new"
    chown root:spanel "/usr/local/sbin/spanel-helper.new" 2>/dev/null || true
    mv -f "/usr/local/sbin/spanel-helper.new" "/usr/local/sbin/spanel-helper"
  fi
  if [[ -d "$work/lib/spanel-helper.d" ]]; then
    local _old _old_base
    for _old in /usr/local/lib/spanel-helper.d/*.sh; do
      [[ -f "$_old" ]] || continue
      _old_base="$(basename "$_old")"
      if [[ ! -f "$work/lib/spanel-helper.d/${_old_base}" ]]; then
        rm -f "$_old"
      fi
    done
  fi
  if [[ -f "$work/sbin/spanel-update" ]]; then
    cp -a "$work/sbin/spanel-update" "/usr/local/sbin/spanel-update.new"
    chmod 0755 "/usr/local/sbin/spanel-update.new"
    chown root:root "/usr/local/sbin/spanel-update.new" 2>/dev/null || true
    mv -f "/usr/local/sbin/spanel-update.new" "/usr/local/sbin/spanel-update"
  fi
  panel_snapshot_restore_system "$work"
  panel_snapshot_restore_venv "$work"

  if [[ -n "$restore_db" && -f "$work/backend/spanel.db.bak" ]]; then
    # swap_panel_db stops and starts spanel-api itself.
    swap_panel_db "$work/backend/spanel.db.bak"
  else
    systemctl restart spanel-api >/dev/null 2>&1 || true
  fi

  rm -rf "$work"
  rm -rf /var/lib/spanel/update-state 2>/dev/null || true
  systemctl reload nginx >/dev/null 2>&1 || true
  panel_update_state_set "rolled_back" "Restored snapshot ${snap_id}${restore_db:+ (database included)}." "$snap_id"
  echo "restored=${snap_id}"
}

panel_snapshot_delete() {
  local snap_id="${1:-}"
  [[ "$snap_id" =~ ^snapshot-[A-Za-z0-9._-]+$ ]] || deny "invalid snapshot id: $snap_id"
  panel_snapshot_dir_ensure
  rm -f -- "${PANEL_SNAPSHOT_DIR}/${snap_id}.tar.gz" "${PANEL_SNAPSHOT_DIR}/${snap_id}.json" 2>/dev/null || true
  echo "deleted=${snap_id}"
}

# ---- panel self-backup (disaster recovery) ----------------------------------
# One encrypted archive of everything that makes this server this panel and is
# not in the per-account backups: the panel database and .env (SECRET_KEY
# decrypts every stored secret), /etc/spanel, certificates, the nginx/PHP/mail
# configuration the panel wrote, DKIM keys and the PowerDNS zones.
#
# It is encrypted here, as root, with a passphrase only root can read
# (PANEL_DR_KEY_FILE). The panel account uploads the result but cannot open
# it: the archive holds secrets - the audit key, DKIM private keys - that the
# panel account itself is not meant to be able to read back from a bucket.
PANEL_DR_DIR="${BACKUP_ROOT:-/var/backups/spanel}/panel-dr"
PANEL_DR_KEY_FILE="/etc/spanel/dr-passphrase"
PANEL_DR_KEEP_LOCAL=3
# Relative to /. Globs are expanded; what does not exist is skipped.
PANEL_DR_PATHS=(
  "opt/spanel/backend/.env"
  "etc/spanel"
  "var/lib/spanel"
  "etc/nginx/nginx.conf"
  "etc/nginx/conf.d"
  "etc/nginx/spanel"
  "etc/php/*/fpm/pool.d"
  "etc/php/*/fpm/conf.d/*spanel*"
  "etc/php/*/cli/conf.d/*spanel*"
  "etc/exim4"
  "etc/dovecot"
  "etc/rspamd/local.d"
  "etc/rspamd/override.d"
  "etc/spanel-mail-tls"
  "etc/powerdns"
  "etc/letsencrypt"
  "etc/mysql/mariadb.conf.d/90-spanel-tuning.cnf"
  "etc/ssh/sshd_config.d"
  "etc/sudoers.d/spanel"
  "etc/systemd/system/spanel-*.service"
  "etc/systemd/system/spanel-*.timer"
  "var/spool/cron/crontabs"
)
# Never in the archive: the passphrase that encrypts it, bulky caches and
# copies that are themselves backups.
PANEL_DR_EXCLUDES=(
  "etc/spanel/dr-passphrase"
  "var/lib/spanel/db-backups"
  "var/lib/spanel/geoip"
  "var/lib/spanel/malware-scan-jobs"
  "var/lib/spanel/da-import"
  "var/lib/spanel/import-stage"
  "*.sock"
)

# The include list, relative to <root> (/ on a server; a test points it at a
# fixture tree). The app directory is taken from APP_DIR when it differs.
panel_dr_include_paths() {
  local root="${1:-/}" glob path app_rel
  app_rel="${APP_DIR#/}"
  shopt -s nullglob
  for glob in "${PANEL_DR_PATHS[@]}"; do
    glob="${glob/opt\/spanel/$app_rel}"
    for path in "${root%/}"/$glob; do
      [[ -e "$path" && ! -L "$path" ]] || continue
      printf '%s\n' "${path#"${root%/}"/}"
    done
  done
  shopt -u nullglob
}

panel_dr_fingerprint() {
  /usr/bin/python3 -I - "$PANEL_DR_KEY_FILE" <<'PY'
import hashlib, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    secret = handle.readline().strip()
print(hashlib.sha256(secret.encode("utf-8")).hexdigest()[:16])
PY
}

panel_dr_key_status() {
  if [[ -s "$PANEL_DR_KEY_FILE" ]]; then
    echo "initialised=yes"
    echo "fingerprint=$(panel_dr_fingerprint)"
  else
    echo "initialised=no"
  fi
}

# Generate the passphrase and print it, once. It is not printed again by
# anything: the panel shows it to the administrator, who must keep a copy
# off this server - without it the archive cannot be opened on a new one.
panel_dr_key_init() {
  local mode="${1:-}" tmp
  if [[ -s "$PANEL_DR_KEY_FILE" && "$mode" != "--rotate" ]]; then
    deny "the panel self-backup passphrase is already set; rotate it explicitly"
  fi
  [[ -z "$mode" || "$mode" == "--rotate" ]] || deny "usage: panel-dr-key-init [--rotate]"
  install -d -o root -g spanel -m 0750 /etc/spanel
  tmp="$(mktemp /etc/spanel/.dr-passphrase.XXXXXX)"
  chmod 0600 "$tmp"
  /usr/bin/python3 -I -c 'import secrets; print(secrets.token_urlsafe(30))' >"$tmp"
  [[ -s "$tmp" ]] || { rm -f "$tmp"; deny "could not generate a passphrase"; }
  chown root:root "$tmp"
  mv -f "$tmp" "$PANEL_DR_KEY_FILE"
  echo "passphrase=$(head -n 1 "$PANEL_DR_KEY_FILE")"
  echo "fingerprint=$(panel_dr_fingerprint)"
}

# Encrypt <plain> to <out> in the panel's backup format: OpenSSL
# AES-256-CBC with PBKDF2-HMAC-SHA256 (100000 rounds, "Salted__" header),
# then an SPNLMAC1 + HMAC-SHA256 trailer over header and ciphertext, keyed
# with bytes 48-80 of the same PBKDF2 output. backup.decrypt_backup_archive
# and `spanelctl dr-restore` both open it. The passphrase never appears on a
# command line: openssl reads it from the root-only file.
panel_dr_encrypt() {
  local plain="$1" out="$2"
  openssl enc -aes-256-cbc -salt -pbkdf2 -iter 100000 -md sha256 \
    -pass file:"$PANEL_DR_KEY_FILE" -in "$plain" -out "$out"
  /usr/bin/python3 -I - "$out" "$PANEL_DR_KEY_FILE" <<'PY'
import hashlib, hmac, sys
path, keyfile = sys.argv[1], sys.argv[2]
with open(keyfile, encoding="utf-8") as handle:
    secret = handle.readline().strip()
with open(path, "rb") as handle:
    header = handle.read(16)
    if header[:8] != b"Salted__":
        sys.exit("openssl did not write a salted header")
    key = hashlib.pbkdf2_hmac("sha256", secret.encode("utf-8"), header[8:16], 100000, dklen=80)
    mac = hmac.new(key[48:80], digestmod=hashlib.sha256)
    mac.update(header)
    while chunk := handle.read(1024 * 1024):
        mac.update(chunk)
with open(path, "ab") as handle:
    handle.write(b"SPNLMAC1" + mac.digest())
PY
}

# PowerDNS data the way its backend holds it, plus a plain zone-file export
# that any backend can load (pdnsutil load-zone).
panel_dr_dump_pdns() {
  local out="$1" dbname zone
  mkdir -p "$out/zones"
  if [[ -f "$PDNS_DB" ]]; then
    sqlite_online_copy "$PDNS_DB" "$out/pdns.sqlite3" && echo "gsqlite3" >"$out/backend"
  elif grep -qs '^launch=.*gmysql' /etc/powerdns/pdns.conf /etc/powerdns/pdns.d/*.conf 2>/dev/null; then
    dbname="$(awk -F= '/^gmysql-dbname=/{print $2; exit}' /etc/powerdns/pdns.conf /etc/powerdns/pdns.d/*.conf 2>/dev/null || true)"
    dbname="${dbname:-pdns}"
    [[ "$dbname" =~ ^[A-Za-z0-9_]{1,64}$ ]] || dbname="pdns"
    if mysqldump --single-transaction --routines "$dbname" >"$out/pdns.sql" 2>/dev/null; then
      echo "gmysql:${dbname}" >"$out/backend"
    else
      rm -f "$out/pdns.sql"
    fi
  fi
  if command -v pdnsutil >/dev/null 2>&1; then
    while IFS= read -r zone; do
      zone="${zone%.}"
      is_domain "$zone" || continue
      pdnsutil list-zone "$zone" >"$out/zones/${zone}.zone" 2>/dev/null || rm -f "$out/zones/${zone}.zone"
    done < <(pdnsutil list-all-zones 2>/dev/null)
  fi
}

panel_dr_archive() {
  [[ -s "$PANEL_DR_KEY_FILE" ]] || deny "set the panel self-backup passphrase first (panel-dr-key-init)"
  local host ts work name plain out manifest db exclude
  local -a includes=() tar_excludes=()
  host="$(hostname -f 2>/dev/null || hostname)"
  host="$(printf '%s' "$host" | tr -c 'A-Za-z0-9.-' '-' | cut -c1-63)"
  ts="$(date -u +%Y%m%dT%H%M%SZ)"
  name="panel-dr-${host}-${ts}"
  install -d -o root -g spanel -m 0750 "$PANEL_DR_DIR"
  work="$(mktemp -d /var/tmp/spanel-dr.XXXXXX)"
  chmod 0700 "$work"
  PANEL_DR_WORK="$work"   # removed by the EXIT trap set in the command case

  mkdir -p "$work/db" "$work/pdns"
  db="$(panel_db_path)"
  [[ -f "$db" ]] && sqlite_online_copy "$db" "$work/db/spanel.db"
  panel_dr_dump_pdns "$work/pdns"

  while IFS= read -r path; do
    [[ -n "$path" ]] && includes+=("$path")
  done < <(panel_dr_include_paths /)
  for exclude in "${PANEL_DR_EXCLUDES[@]}"; do
    tar_excludes+=("--exclude=${exclude}")
  done
  # The live database is in db/ as an online copy; the file itself may be
  # mid-write.
  tar_excludes+=("--exclude=${db#/}" "--exclude=${db#/}-wal" "--exclude=${db#/}-shm")
  if [[ ${#includes[@]} -gt 0 ]]; then
    tar -C / -cpf "$work/files.tar" "${tar_excludes[@]}" --ignore-failed-read "${includes[@]}" 2>/dev/null || true
  fi

  /usr/bin/python3 -I - "$work" "$host" "$(panel_current_version)" "${includes[@]}" <<'PY'
import json, os, sqlite3, sys, time
work, host, version, includes = sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4:]
revision = ""
db = os.path.join(work, "db", "spanel.db")
if os.path.isfile(db):
    try:
        conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        revision = ",".join(r[0] for r in conn.execute("SELECT version_num FROM alembic_version"))
        conn.close()
    except sqlite3.Error:
        pass
backend = ""
backend_file = os.path.join(work, "pdns", "backend")
if os.path.isfile(backend_file):
    backend = open(backend_file, encoding="utf-8").read().strip()
zones = sorted(f[:-5] for f in os.listdir(os.path.join(work, "pdns", "zones")) if f.endswith(".zone")) \
    if os.path.isdir(os.path.join(work, "pdns", "zones")) else []
manifest = {
    "kind": "spanel_panel_dr",
    "format": 1,
    "hostname": host,
    "panel_version": version,
    "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "db_revision": revision,
    "has_database": os.path.isfile(db),
    "pdns_backend": backend,
    "dns_zones": len(zones),
    "paths": includes,
}
with open(os.path.join(work, "manifest.json"), "w", encoding="utf-8") as handle:
    json.dump(manifest, handle, indent=2)
PY

  plain="$work/${name}.tar.gz"
  tar -C "$work" -czf "$plain" manifest.json db pdns $([[ -f "$work/files.tar" ]] && echo files.tar)
  out="${PANEL_DR_DIR}/${name}.spdr"
  manifest="${PANEL_DR_DIR}/${name}.json"
  panel_dr_encrypt "$plain" "$out.tmp"
  mv -f "$out.tmp" "$out"
  # The manifest beside the archive is plain and holds no secret: what is in
  # it, for the page and for a person choosing which archive to restore.
  /usr/bin/python3 -I - "$work/manifest.json" "$out" "$manifest" <<'PY'
import hashlib, json, os, sys
src, archive, dst = sys.argv[1:4]
data = json.load(open(src, encoding="utf-8"))
digest = hashlib.sha256()
with open(archive, "rb") as handle:
    while chunk := handle.read(1024 * 1024):
        digest.update(chunk)
data.update({"archive": os.path.basename(archive), "size": os.path.getsize(archive), "sha256": digest.hexdigest()})
with open(dst, "w", encoding="utf-8") as handle:
    json.dump(data, handle, indent=2)
PY
  chown root:spanel "$out" "$manifest"
  chmod 0640 "$out" "$manifest"

  ls -1t "${PANEL_DR_DIR}"/panel-dr-*.spdr 2>/dev/null | tail -n +"$((PANEL_DR_KEEP_LOCAL + 1))" | while IFS= read -r old; do
    rm -f "$old" "${old%.spdr}.json"
  done || true
  echo "archive=${out}"
  echo "manifest=${manifest}"
}

# Hot database backups (taken by the watchdog every 6 h and on demand) live
# in PANEL_DB_BACKUP_DIR as spanel-<UTC stamp>-<reason>.db.
panel_db_restore() {
  local name="${1:-}" mode="${2:-}" src
  [[ "$name" =~ ^spanel-[0-9]{8}T[0-9]{6}Z-[a-z0-9_-]{1,24}\.db$ ]] || deny "invalid database backup name"
  src="${PANEL_DB_BACKUP_DIR}/${name}"
  [[ -f "$src" && ! -L "$src" ]] || deny "database backup not found: $name"
  sqlite_integrity_ok "$src" || deny "the backup failed PRAGMA integrity_check; nothing was changed"
  if [[ "$mode" == "--now" ]] || ! command -v systemd-run >/dev/null 2>&1; then
    swap_panel_db "$src"
    return 0
  fi
  [[ -z "$mode" ]] || deny "usage: panel-db-restore <backup-name> [--now]"
  # Same reason as panel-snapshot-restore: stopping spanel-api from inside
  # spanel-api's cgroup would kill this process before the swap.
  systemd-run --unit="spanel-db-restore-$(date +%s)" --collect \
    --description="SPanel database restore ${name}" \
    --on-active=2s \
    --setenv=SUDO_USER=spanel \
    /usr/local/sbin/spanel-helper panel-db-restore "$name" --now >/dev/null
  echo "scheduled=${name}"
}

run_panel_update() {
  [[ -f "$UPDATE_SCRIPT" ]] || deny "missing $UPDATE_SCRIPT"
  local unit="spanel-panel-update"
  if systemctl is-active --quiet "${unit}.service"; then
    echo "Panel update is already running: ${unit}.service"
    return 0
  fi
  if command -v systemd-run >/dev/null 2>&1; then
    systemd-run \
      --unit="$unit" \
      --collect \
      --description="SPanel Safe Transactional Online Update" \
      --property="Environment=SOURCE_DIR=${SOURCE_DIR}" \
      --property="Environment=APP_DIR=${APP_DIR}" \
      --property="Environment=REPO_URL=${REPO_URL:-https://github.com/shostwp-byte/spanel.git}" \
      --property="Environment=GIT_REMOTE=${GIT_REMOTE:-origin}" \
      --property="Environment=UPDATE_CHANNEL=${UPDATE_CHANNEL:-release}" \
      --property="Environment=BRANCH=${BRANCH:-main}" \
      --property="Environment=RELEASE_TAG=${RELEASE_TAG:-}" \
      --property="Environment=RELEASE_PATTERN=${RELEASE_PATTERN:-v[0-9]*.[0-9]*.[0-9]*}" \
      --property="Environment=SKIP_PULL=${SKIP_PULL:-false}" \
      /bin/bash "$UPDATE_SCRIPT"
    echo "Panel update started: ${unit}.service"
    echo "Check progress: journalctl -u ${unit}.service -f"
    return 0
  fi
  nohup env \
    SOURCE_DIR="$SOURCE_DIR" \
    APP_DIR="$APP_DIR" \
    REPO_URL="${REPO_URL:-https://github.com/shostwp-byte/spanel.git}" \
    GIT_REMOTE="${GIT_REMOTE:-origin}" \
    UPDATE_CHANNEL="${UPDATE_CHANNEL:-release}" \
    BRANCH="${BRANCH:-main}" \
    RELEASE_TAG="${RELEASE_TAG:-}" \
    RELEASE_PATTERN="${RELEASE_PATTERN:-v[0-9]*.[0-9]*.[0-9]*}" \
    SKIP_PULL="${SKIP_PULL:-false}" \
    /bin/bash "$UPDATE_SCRIPT" \
    >/var/log/spanel-panel-update.log 2>&1 &
  echo "Panel update started in background. Log: /var/log/spanel-panel-update.log"
}
