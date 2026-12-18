# PR-14: PostgreSQL database & Per-User Redis ACL privileged helper functions.
# Sourced by spanel-helper.sh from /usr/local/lib/spanel-helper.d/60-pg-redis.sh.

_pg_valid_ident() {
  local val="${1:-}"
  [[ "$val" =~ ^[a-z][a-z0-9_]{1,62}$ ]]
}

_redis_valid_user() {
  local val="${1:-}"
  [[ "$val" =~ ^[a-z][a-z0-9_-]{1,48}$ ]]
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
  [[ "${#pw}" -ge 12 ]] || deny "postgres password must be at least 12 characters"
  command -v psql >/dev/null 2>&1 || deny "postgresql client not installed"

  local esc_pw="${pw//\'/\'\'}"
  su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1" <<SQL
DO \$\$
BEGIN
  IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = '${db_user}') THEN
    EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L NOSUPERUSER NOCREATEDB NOCREATEROLE', '${db_user}', '${esc_pw}');
  ELSE
    EXECUTE format('ALTER ROLE %I WITH LOGIN PASSWORD %L', '${db_user}', '${esc_pw}');
  END IF;
END
\$\$;
SQL
  su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1 -c \"CREATE DATABASE \\\"${db_name}\\\" OWNER \\\"${db_user}\\\";\""
  su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1 -c \"REVOKE ALL ON DATABASE \\\"${db_name}\\\" FROM PUBLIC;\""
  su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1 -c \"GRANT ALL PRIVILEGES ON DATABASE \\\"${db_name}\\\" TO \\\"${db_user}\\\";\""
  echo "pg_created=${db_name}"
}

pg_db_password() {
  local db_user="${1:-}"
  _pg_valid_ident "$db_user" || deny "invalid postgres user"
  local pw=""
  IFS= read -r pw || true
  [[ "${#pw}" -ge 12 ]] || deny "postgres password must be at least 12 characters"
  command -v psql >/dev/null 2>&1 || deny "postgresql client not installed"

  local esc_pw="${pw//\'/\'\'}"
  su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=1" <<SQL
ALTER ROLE "${db_user}" WITH PASSWORD '${esc_pw}';
SQL
  echo "pg_password_updated=${db_user}"
}

pg_db_drop() {
  local db_name="${1:-}"
  local db_user="${2:-}"
  _pg_valid_ident "$db_name" || deny "invalid postgres db name"
  _pg_valid_ident "$db_user" || deny "invalid postgres user"
  command -v psql >/dev/null 2>&1 || deny "postgresql client not installed"

  su - postgres -s /bin/bash -c "psql -v ON_ERROR_STOP=0" <<SQL
SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '${db_name}' AND pid <> pg_backend_pid();
DROP DATABASE IF EXISTS "${db_name}";
DROP ROLE IF EXISTS "${db_user}";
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
  [[ "${#pw}" -ge 12 ]] || deny "redis password must be at least 12 characters"
  command -v redis-cli >/dev/null 2>&1 || deny "redis-cli not installed"

  _redis_cli_exec ACL SETUSER "$username" reset on ">${pw}" "~${key_prefix}" "+@all" "-@dangerous" "-@admin" "-@blocking" >/dev/null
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
  [[ "$memory_mb" =~ ^[0-9]+$ ]] || deny "invalid redis memory_mb"
  (( memory_mb < 32 )) && memory_mb=32
  (( memory_mb > 4096 )) && memory_mb=4096
  id "$linux_user" >/dev/null 2>&1 || deny "linux user does not exist: $linux_user"
  command -v redis-server >/dev/null 2>&1 || deny "redis-server not installed"

  local rdir="/home/${linux_user}/.redis"
  local sock="${rdir}/redis.sock"
  local conf="${rdir}/redis.conf"
  install -d -o "$linux_user" -g "$linux_user" -m 0700 "$rdir"
  cat > "$conf" <<CONF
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
  chown "${linux_user}:${linux_user}" "$conf"
  chmod 0600 "$conf"

  local uid
  uid="$(id -u "$linux_user")"
  local dropin_dir="/etc/systemd/system/spanel-redis@${linux_user}.service.d"
  install -d -m 0755 "$dropin_dir"
  cat > "${dropin_dir}/limits.conf" <<DROPIN
[Service]
Slice=user-${uid}.slice
MemoryMax=$(( memory_mb + 64 ))M
MemorySwapMax=0
DROPIN
  systemctl daemon-reload
  systemctl enable --now "spanel-redis@${linux_user}.service"
  echo "redis_socket=${sock}"
}

redis_socket_disable() {
  local linux_user="${1:-}"
  _redis_valid_user "$linux_user" || deny "invalid linux user for redis socket"
  systemctl disable --now "spanel-redis@${linux_user}.service" 2>/dev/null || true
  rm -rf "/etc/systemd/system/spanel-redis@${linux_user}.service.d"
  rm -f "/home/${linux_user}/.redis/redis.sock"
  systemctl daemon-reload 2>/dev/null || true
  echo "redis_socket_disabled=${linux_user}"
}
