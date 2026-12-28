# shellcheck shell=bash
# PR-14 / Round 25 Hardening: PostgreSQL database & Per-User Redis ACL/Socket helper functions.
# Sourced by spanel-helper.sh from /usr/local/lib/spanel-helper.d/60-pg-redis.sh.

_pg_valid_ident() {
  local val="${1:-}"
  [[ "$val" =~ ^[a-z][a-z0-9_]{1,62}$ ]]
}

_pg_valid_password() {
  local val="${1:-}"
  [[ "${#val}" -ge 12 && "${#val}" -le 128 ]] || return 1
  # Disallow $, \, ', ", whitespace, control characters and semicolons to prevent
  # SQL/meta-command/shell injection and redis-cli tokenizer ambiguity.
  local re='^[A-Za-z0-9._~!@#%^&*()+=-]+$'
  [[ "$val" =~ $re ]]
}

_redis_valid_user() {
  local val="${1:-}"
  [[ "$val" =~ ^[a-z][a-z0-9_-]{1,48}$ ]]
}

_redis_is_reserved_linux_user() {
  case "${1:-}" in
    root|daemon|bin|sys|sync|games|man|lp|mail|news|uucp|proxy|www-data|backup|list|irc|_apt|nobody|systemd-*|messagebus|syslog|sshd|postgres|mysql|mariadb|redis|pdns|dovecot|Debian-exim|spanel|SPanel-webmail)
      return 0
      ;;
  esac
  return 1
}

_run_as_postgres_psql() {
  if command -v runuser >/dev/null 2>&1; then
    runuser -u postgres -- psql "$@"
  else
    su -s /bin/bash postgres -c 'exec psql "$@"' -- _ "$@"
  fi
}

_redis_cli_exec() {
  local pass=""
  local user=""
  if [[ -r /etc/spanel/redis.pass ]]; then
    pass="$(tr -d '\r\n' < /etc/spanel/redis.pass)"
    user="spanel_panel"
  elif [[ -r /etc/redis/redis.conf ]]; then
    pass="$(awk '/^[[:space:]]*requirepass[[:space:]]+/{print $2; exit}' /etc/redis/redis.conf | tr -d '"' || true)"
  fi
  if [[ -n "$pass" && -n "$user" ]]; then
    REDISCLI_AUTH="$pass" redis-cli --user "$user" "$@"
  elif [[ -n "$pass" ]]; then
    REDISCLI_AUTH="$pass" redis-cli "$@"
  else
    redis-cli "$@"
  fi
}

pg_db_create() {
  local db_name="${1:-}"
  local db_user="${2:-}"
  _pg_valid_ident "$db_name" || deny "invalid postgres db name"
  _pg_valid_ident "$db_user" || deny "invalid postgres user"
  local pw=""
  IFS= read -r pw || true
  _pg_valid_password "$pw" || deny "postgres password must be 12-128 safe ASCII characters (no $, \\, quotes, or spaces)"
  command -v psql >/dev/null 2>&1 || deny "postgresql client not installed"

  # X3 & Y1: Feed password via stdin (\set pw '...') so it NEVER appears on /proc/*/cmdline
  # (safe because _pg_valid_password strictly forbids single quotes, backslashes, $, and spaces).
  # Create role first, then database; if database creation fails, drop the role so no orphan remains.
  _run_as_postgres_psql -X -v ON_ERROR_STOP=1 -v "u=${db_user}" <<SQL
\set pw '${pw}'
SELECT format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', :'u', :'pw') \gexec
SQL
  if ! _run_as_postgres_psql -X -v ON_ERROR_STOP=1 -v "u=${db_user}" -v "d=${db_name}" <<'SQL'
SELECT format('CREATE DATABASE %I OWNER %I', :'d', :'u') \gexec
SELECT format('REVOKE ALL ON DATABASE %I FROM PUBLIC', :'d') \gexec
SELECT format('GRANT ALL PRIVILEGES ON DATABASE %I TO %I', :'d', :'u') \gexec
SQL
  then
    _run_as_postgres_psql -X -v ON_ERROR_STOP=0 -v "u=${db_user}" <<'SQL' >/dev/null 2>&1 || true
SELECT format('DROP ROLE IF EXISTS %I', :'u') \gexec
SQL
    deny "failed to create postgres database ${db_name}; rolled back role ${db_user}"
  fi
  echo "pg_created=${db_name}"
}

pg_db_password() {
  local db_user="${1:-}"
  _pg_valid_ident "$db_user" || deny "invalid postgres user"
  local pw=""
  IFS= read -r pw || true
  _pg_valid_password "$pw" || deny "postgres password must be 12-128 safe ASCII characters (no $, \\, quotes, or spaces)"
  command -v psql >/dev/null 2>&1 || deny "postgresql client not installed"

  # X3: Pass password via stdin (\set pw '...') instead of -v pw=... argv.
  _run_as_postgres_psql -X -v ON_ERROR_STOP=1 -v "u=${db_user}" <<SQL
\set pw '${pw}'
SELECT format('ALTER ROLE %I WITH PASSWORD %L', :'u', :'pw') \gexec
SQL
  echo "pg_password_updated=${db_user}"
}

pg_db_drop() {
  local db_name="${1:-}"
  local db_user="${2:-}"
  _pg_valid_ident "$db_name" || deny "invalid postgres db name"
  _pg_valid_ident "$db_user" || deny "invalid postgres user"
  command -v psql >/dev/null 2>&1 || deny "postgresql client not installed"

  _run_as_postgres_psql -X -v ON_ERROR_STOP=0 -v "u=${db_user}" -v "d=${db_name}" <<'SQL'
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = :'d' AND pid <> pg_backend_pid();
SELECT format('DROP DATABASE IF EXISTS %I', :'d') \gexec
SELECT format('DROP ROLE IF EXISTS %I', :'u') \gexec
SQL
  echo "pg_dropped=${db_name}"
}

redis_acl_set() {
  local username="${1:-}"
  local key_prefix="${2:-}"
  _redis_valid_user "$username" || deny "invalid redis acl username"
  [[ "$key_prefix" == "user:${username}:*" ]] || deny "redis key prefix must match user:<username>:*"
  local pw=""
  IFS= read -r pw || true
  _pg_valid_password "$pw" || deny "redis password must be 12-128 safe ASCII characters (no $, \\, quotes, or spaces)"
  command -v redis-cli >/dev/null 2>&1 || deny "redis-cli not installed"

  # Feed ACL SETUSER via stdin so the password never appears in /proc/*/cmdline.
  # Block -scan, -randomkey, -function, and -script|flush in addition to -@dangerous -@admin -@blocking
  # so tenants cannot enumerate keys or flush/replace Redis 7 Lua functions across accounts (Y7).
  local acl_out=""
  acl_out="$(
    printf 'ACL SETUSER %s reset on >%s ~%s +@all -@dangerous -@admin -@blocking -scan -randomkey -function -script|flush\n' \
      "$username" "$pw" "$key_prefix" | _redis_cli_exec
  )" || deny "failed to execute redis-cli ACL SETUSER"
  [[ "$acl_out" == "OK" ]] || deny "redis ACL SETUSER failed: ${acl_out}"
  _redis_cli_exec ACL SAVE >/dev/null || true
  echo "redis_acl_set=${username}"
}

redis_acl_del() {
  local username="${1:-}"
  _redis_valid_user "$username" || deny "invalid redis acl username"
  command -v redis-cli >/dev/null 2>&1 || deny "redis-cli not installed"

  _redis_cli_exec ACL DELUSER "$username" >/dev/null
  _redis_cli_exec ACL SAVE >/dev/null || true
  echo "redis_acl_deleted=${username}"
}

redis_socket_enable() {
  local linux_user="${1:-}"
  local memory_mb="${2:-128}"
  _redis_valid_user "$linux_user" || deny "invalid linux user for redis socket"
  _redis_is_reserved_linux_user "$linux_user" && deny "refusing redis socket for system user: $linux_user"
  [[ "$memory_mb" =~ ^[0-9]+$ ]] || deny "invalid redis memory_mb"
  (( memory_mb < 32 )) && memory_mb=32
  (( memory_mb > 4096 )) && memory_mb=4096
  id "$linux_user" >/dev/null 2>&1 || deny "linux user does not exist: $linux_user"
  local uid
  uid="$(id -u "$linux_user")"
  (( uid >= 1000 )) || deny "refusing redis socket for low-UID user: $linux_user ($uid)"
  command -v redis-server >/dev/null 2>&1 || deny "redis-server not installed"

  local home_dir="/home/${linux_user}"
  [[ ! -L "$home_dir" && -d "$home_dir" ]] || deny "invalid home directory for redis socket: $home_dir"

  local rdir="${home_dir}/.redis"
  local sock="${rdir}/redis.sock"
  local legacy_conf="${rdir}/redis.conf"

  # Reject symlinks anywhere in the user's .redis directory before and after creation.
  [[ ! -L "$rdir" ]] || deny "refusing symlink at $rdir"
  [[ ! -L "$legacy_conf" ]] || deny "refusing symlink at $legacy_conf"
  [[ ! -L "$sock" ]] || deny "refusing symlink at $sock"

  local gid home_stat home_uid home_mode
  gid="$(id -g "$linux_user")"
  home_stat="$(stat -c '%u:%a' "$home_dir" 2>/dev/null || true)"
  home_uid="${home_stat%%:*}"
  home_mode="${home_stat#*:}"

  if [[ "$home_uid" == "0" ]] && (( (8#${home_mode:-777} & 8#022) == 0 )); then
    # SPanel SFTP-chroot home layout (/home/<user> is root:<user> 0751, non-writable by tenant):
    # create/verify ~/.redis via O_NOFOLLOW + fchown/fchmod so symlinks can never be followed.
    python3 - "$rdir" "$uid" "$gid" <<'PY' || deny "failed to prepare isolated redis directory $rdir"
import os, stat, sys

rdir, uid, gid = sys.argv[1], int(sys.argv[2]), int(sys.argv[3])
try:
    os.mkdir(rdir, 0o700)
except FileExistsError:
    pass
fd = os.open(rdir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    st = os.fstat(fd)
    if not stat.S_ISDIR(st.st_mode):
        raise SystemExit("not a directory")
    if st.st_uid not in (0, uid):
        raise SystemExit(f"unexpected owner uid={st.st_uid}")
    os.fchown(fd, uid, gid)
    os.fchmod(fd, 0o700)
finally:
    os.close(fd)
PY
  else
    # Non-chroot user-owned home: create ~/.redis as the unprivileged user
    # (never mkdir/chown inside a user-writable directory as root).
    if command -v runuser >/dev/null 2>&1; then
      runuser -u "$linux_user" -- mkdir -p -m 0700 "$rdir"
    else
      su -s /bin/bash "$linux_user" -c 'mkdir -p -m 0700 "$1"' -- _ "$rdir"
    fi
  fi
  [[ ! -L "$rdir" && -d "$rdir" ]] || deny "refusing non-directory or symlink at $rdir"
  [[ ! -L "$legacy_conf" ]] || deny "refusing symlink at $legacy_conf"
  [[ ! -L "$sock" ]] || deny "refusing symlink at $sock"
  local rdir_uid
  rdir_uid="$(stat -c '%u' "$rdir")"
  [[ "$rdir_uid" == "$uid" ]] || deny "unexpected owner on $rdir"

  # X2: Store Redis config OUTSIDE /home AND outside /etc/spanel (which is 0750 root:spanel
  # and therefore non-traversable by tenant UIDs). /etc/spanel-redis is 0755 root:root while
  # each per-user config file is 0640 root:<user> so only root and that tenant can read it.
  local conf_dir="/etc/spanel-redis"
  local conf="${conf_dir}/${linux_user}.conf"
  install -d -o root -g root -m 0755 "$conf_dir"
  [[ ! -L "$conf" ]] || deny "refusing symlink at $conf"
  rm -f "/etc/spanel/redis/${linux_user}.conf" 2>/dev/null || true
  local tmp_conf
  tmp_conf="$(mktemp "${conf_dir}/.${linux_user}.conf.XXXXXX")"
  cat > "$tmp_conf" <<CONF
port 0
unixsocket ${sock}
unixsocketperm 700
dir ${rdir}
maxmemory ${memory_mb}mb
maxmemory-policy allkeys-lru
save ""
appendonly no
daemonize no
protected-mode yes
rename-command FLUSHALL ""
rename-command CONFIG ""
rename-command DEBUG ""
rename-command SHUTDOWN ""
CONF
  chown "root:${linux_user}" "$tmp_conf"
  chmod 0640 "$tmp_conf"
  local _need_restart=0
  if [[ ! -f "$conf" ]] || ! cmp -s "$tmp_conf" "$conf"; then
    mv -f "$tmp_conf" "$conf"
    _need_restart=1
  else
    rm -f "$tmp_conf"
  fi

  local dropin_dir="/etc/systemd/system/spanel-redis@${linux_user}.service.d"
  local dropin_file="${dropin_dir}/limits.conf"
  install -d -m 0755 "$dropin_dir"
  local tmp_dropin
  tmp_dropin="$(mktemp "${dropin_dir}/.limits.conf.XXXXXX")"
  cat > "$tmp_dropin" <<DROPIN
[Service]
Slice=user-${uid}.slice
MemoryMax=$(( memory_mb + 64 ))M
MemorySwapMax=0
DROPIN
  chmod 0644 "$tmp_dropin"
  if [[ ! -f "$dropin_file" ]] || ! cmp -s "$tmp_dropin" "$dropin_file"; then
    mv -f "$tmp_dropin" "$dropin_file"
    _need_restart=1
  else
    rm -f "$tmp_dropin"
  fi
  systemctl daemon-reload
  if systemctl is-active --quiet "spanel-redis@${linux_user}.service"; then
    systemctl enable "spanel-redis@${linux_user}.service" >/dev/null 2>&1 || true
    if (( _need_restart == 1 )); then
      # P3-3: Restart running per-user Redis so updated maxmemory / MemoryMax actually takes effect.
      systemctl restart "spanel-redis@${linux_user}.service"
    fi
  else
    systemctl enable --now "spanel-redis@${linux_user}.service"
  fi
  # Wait briefly for the Unix socket to come online after start/restart.
  local _w=0
  while [[ ! -S "$sock" ]] && (( _w < 30 )); do
    sleep 0.1
    _w=$(( _w + 1 ))
  done

  # Ensure existing PHP-FPM pools for this user allow /home/<user>/.redis in open_basedir
  # so WordPress cache plugins (Redis Object Cache, LiteSpeed, W3TC) can stat & connect to the Unix socket.
  local _pool_file _updated_pools=()
  local _pool_candidates=()
  if [[ -d "/etc/spanel/php-fpm" ]]; then
    while IFS= read -r -d '' _pool_file; do
      _pool_candidates+=("$_pool_file")
    done < <(find /etc/spanel/php-fpm -maxdepth 4 -type f -path "*/${linux_user}/pool.d/spanel-${linux_user}-*.conf" -print0 2>/dev/null)
  fi
  if [[ -d "/etc/php" ]]; then
    while IFS= read -r -d '' _pool_file; do
      _pool_candidates+=("$_pool_file")
    done < <(find /etc/php -maxdepth 4 -type f -path "*/fpm/pool.d/spanel-${linux_user}-*.conf" -print0 2>/dev/null)
  fi
  for _pool_file in "${_pool_candidates[@]}"; do
    [[ -f "$_pool_file" && ! -L "$_pool_file" ]] || continue
    if grep -q '^php_admin_value\[open_basedir\]' "$_pool_file" && ! grep -qF "${rdir}" "$_pool_file"; then
      sed -i "s|:/usr/share/php[[:space:]]*\$|:${rdir}:/usr/share/php|" "$_pool_file"
      _updated_pools+=("$_pool_file")
    fi
  done
  if (( ${#_updated_pools[@]} > 0 )) && declare -F reload_php_pool_owners >/dev/null 2>&1; then
    # P3-2: reload_php_pool_owners reads pool paths from stdin (one per line), not argv.
    printf '%s\n' "${_updated_pools[@]}" | reload_php_pool_owners >/dev/null 2>&1 || true
  fi

  echo "redis_socket=${sock}"
}

redis_socket_disable() {
  local linux_user="${1:-}"
  _redis_valid_user "$linux_user" || deny "invalid linux user for redis socket"
  _redis_is_reserved_linux_user "$linux_user" && deny "refusing redis socket disable for system user: $linux_user"
  systemctl disable --now "spanel-redis@${linux_user}.service" 2>/dev/null || true
  rm -rf "/etc/systemd/system/spanel-redis@${linux_user}.service.d"
  rm -f "/etc/spanel-redis/${linux_user}.conf" "/etc/spanel/redis/${linux_user}.conf"
  local rdir="/home/${linux_user}/.redis"
  local sock="${rdir}/redis.sock"
  if [[ ! -L "/home/${linux_user}" && ! -L "$rdir" && -d "$rdir" && ! -L "$sock" && -S "$sock" ]]; then
    if id "$linux_user" >/dev/null 2>&1 && command -v runuser >/dev/null 2>&1; then
      runuser -u "$linux_user" -- rm -f "$sock" 2>/dev/null || true
    fi
  fi
  systemctl daemon-reload 2>/dev/null || true
  echo "redis_socket_disabled=${linux_user}"
}
