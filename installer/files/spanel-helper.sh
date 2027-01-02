#!/usr/bin/env bash
# /usr/local/sbin/spanel-helper
#
# Root-privileged trampoline for the SPanel API daemon.
# This is the ONLY code that runs as root for the daemon.
# Installed by install.sh as root:root mode 0750, callable only by user
# 'spanel' through sudo (see /etc/sudoers.d/spanel).
#
# Every operation here is the trust boundary. Validate aggressively.

set -euo pipefail

if [[ "${SUDO_USER:-}" != "spanel" && "${SUDO_USER:-}" != "root" ]]; then
  echo "spanel-helper must be invoked by user 'spanel' via sudo" >&2
  exit 2
fi

# Reset PATH so an attacker cannot ship a shadow binary in spanel's PATH.
PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin
export PATH

# sudo keeps the caller's working directory, which for the API is the
# spanel-owned backend/. `python3 - <<PY` puts the working directory first
# on sys.path, so a planted json.py there would run as root. Start every
# command from / and tell Python 3.11+ not to add the directory at all.
cd /
PYTHONSAFEPATH=1
export PYTHONSAFEPATH

ALLOWED_SERVICES=(nginx mariadb postgresql redis-server fail2ban clamav-daemon exim4 dovecot rspamd pdns maldet docker php5.6-fpm php7.4-fpm php8.0-fpm php8.1-fpm php8.2-fpm php8.3-fpm php8.4-fpm php8.5-fpm spanel-api)
ALLOWED_ACTIONS=(start stop restart reload status is-active is-enabled)
HOME_ROOT="/home"
CGROUP_ROOT="/sys/fs/cgroup"
SPANEL_LIMITS_DIR="/etc/spanel/limits"
NGINX_CONF_DIR="/etc/nginx/conf.d"
PHP_CONF_DIRS=(/etc/php/{5.6,7.4,8.0,8.1,8.2,8.3,8.4,8.5}/fpm/conf.d)
SPANEL_SITES_GROUP="spanel-sites"
# Default permissions for everything inside a site tree. 0644/0755 is what every
# hosting panel gives a customer, and what PHP applications, SFTP clients and
# their documentation assume. Sites stay separated by the PHP-FPM open_basedir
# of each pool, by the SFTP chroot and by the panel terminal, not by these bits.
SITE_FILE_MODE="0644"
SITE_DIR_MODE="0755"
# Files that carry database credentials are kept off the default mode.
SITE_SECRET_FILES=(wp-config.php .env .env.bak .my.cnf)
SPANEL_SFTP_GROUP="spanel-sftp"
# Per-website SFTP sub-accounts. A separate group because they get a different
# sshd Match block: the panel user's own account chroots to its whole home,
# these chroot to one root-owned directory holding a bind mount of one site.
#
# The chroot roots deliberately do NOT live under /var/lib/spanel, which is
# owned by the panel account. OpenSSH refuses a chroot whose parents are
# writable by anyone but root, and it is right to: a chroot root the confined
# account can write is not a boundary at all.
SPANEL_SFTP_SITE_GROUP="spanel-sftp-site"
SPANEL_SFTP_CHROOT_ROOT="/var/lib/spanel-sftp"
# One directory per certificate, so the panel can answer a TLS handshake with
# the certificate for whichever hostname the browser asked for. The panel runs
# as 'spanel' and cannot read /etc/letsencrypt, hence the copies.
PANEL_SNI_DIR="/etc/spanel/sni"
# IPv6 is off until somebody turns it on, and this file is what says so. It is
# the only truth: the panel reads it, the tools vhost is rendered from it, and
# an update re-applies it. World readable on purpose - it holds no secret and
# the panel runs as 'spanel'.
PANEL_IPV6_MARKER="/etc/spanel/ipv6-enabled"
MALWARE_JOBS_DIR="/var/lib/spanel/malware-scan-jobs"
# Left out of a whole-server scan: kernel filesystems that are not files at
# all, read-only squashfs images, package caches that are re-downloadable, and
# the signature database itself. Scanning them costs hours and finds nothing.
MALWARE_SCAN_PRUNE=(/proc /sys /dev /run /snap /var/lib/docker /var/lib/lxcfs /var/lib/clamav /var/cache/apt/archives)
APP_DIR="/opt/spanel"
ENV_FILE="${APP_DIR}/backend/.env"
DEFAULT_PANEL_PORT="2222"
SOURCE_DIR="/opt/spanel-source"
UPDATE_SCRIPT="/usr/local/sbin/spanel-update"
SPANEL_DATA_DIR="/var/lib/spanel"
BACKUP_ROOT="/var/backups/spanel"
FIREWALL_BLOCKLIST_URLS="${SPANEL_DATA_DIR}/firewall-blocklists.urls"
FIREWALL_BLOCKLIST_WORK="${SPANEL_DATA_DIR}/firewall-blocklists.current"
FIREWALL_DIR="${SPANEL_DATA_DIR}/firewall"

# Allowlisted helper module loader. Production invocations at
# /usr/local/sbin/spanel-helper strictly read from root-owned
# /usr/local/lib/spanel-helper.d (rejecting symlinks, non-root owners, and
# group/world-writable permissions). Direct repo/CI invocations read the
# sibling helper.d directory.
HELPER_ALLOWED_MODULES=(
  "00-common.sh"
  "10-php-runtime.sh"
  "15-ssl.sh"
  "20-dns.sh"
  "30-mail.sh"
  "35-panel-snapshot-dr.sh"
  "40-firewall.sh"
  "50-maldet.sh"
  "55-quota-mariadb.sh"
  "60-pg-redis.sh"
  "70-terminal-pty.sh"
)

resolve_helper_module_dir() {
  local script_real
  script_real="$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || printf '%s' "${BASH_SOURCE[0]}")"
  if [[ "$script_real" == "/usr/local/sbin/spanel-helper" ]]; then
    printf '%s\n' "/usr/local/lib/spanel-helper.d"
  else
    printf '%s/helper.d\n' "$(dirname "$script_real")"
  fi
}

load_helper_modules() {
  local mod_dir="${1:-$(resolve_helper_module_dir)}"
  local strict_root=0
  [[ "$mod_dir" == "/usr/local/lib/spanel-helper.d" ]] && strict_root=1
  [[ "${#HELPER_ALLOWED_MODULES[@]}" -eq 0 ]] && return 0

  if [[ ! -d "$mod_dir" || -L "$mod_dir" ]]; then
    echo "spanel-helper module directory missing or invalid: $mod_dir" >&2
    exit 2
  fi
  if (( strict_root )); then
    local dir_stat dir_uid dir_mode
    dir_stat="$(stat -c '%u:%a' "$mod_dir" 2>/dev/null || true)"
    dir_uid="${dir_stat%%:*}"
    dir_mode="${dir_stat#*:}"
    if [[ "$dir_uid" != "0" ]] || (( (8#${dir_mode:-777} & 8#022) != 0 )); then
      echo "spanel-helper refuses unsafe module directory permissions: $mod_dir ($dir_stat)" >&2
      exit 2
    fi
  fi

  local mod mod_path file_stat file_uid file_mode
  for mod in "${HELPER_ALLOWED_MODULES[@]}"; do
    if [[ ! "$mod" =~ ^[0-9]{2}-[a-z0-9-]+\.sh$ ]]; then
      echo "spanel-helper invalid module name in allowlist: $mod" >&2
      exit 2
    fi
    mod_path="${mod_dir}/${mod}"
    if [[ ! -f "$mod_path" || -L "$mod_path" ]]; then
      echo "spanel-helper missing or symlinked module: $mod_path" >&2
      exit 2
    fi
    if (( strict_root )); then
      file_stat="$(stat -c '%u:%a' "$mod_path" 2>/dev/null || true)"
      file_uid="${file_stat%%:*}"
      file_mode="${file_stat#*:}"
      if [[ "$file_uid" != "0" ]] || (( (8#${file_mode:-777} & 8#022) != 0 )); then
        echo "spanel-helper refuses unsafe module permissions: $mod_path ($file_stat)" >&2
        exit 2
      fi
    fi
    # shellcheck source=/dev/null
    source "$mod_path"
  done
}

load_helper_modules
FIREWALL_RULES_FILE="${FIREWALL_DIR}/rules.tsv"
FIREWALL_STATE_FILE="${FIREWALL_DIR}/state"
FIREWALL_CHAIN="SPANEL-INPUT"
FIREWALL_PROTECTED_PORTS=(22 80 443 465 587)
# Ports an addon opens while it is on: one file per addon, "<port> <tcp|udp>" a line.
FIREWALL_ADDON_PORTS_DIR="${FIREWALL_DIR}/addon-ports"
# DNS Manager (PowerDNS). The zones live in PDNS_DB, which nothing here removes.
PDNS_CONF="/etc/powerdns/pdns.d/zz-spanel.conf"
PDNS_DB="/var/lib/powerdns/pdns.sqlite3"
PDNS_SCHEMA="/usr/share/pdns-backend-sqlite3/schema/schema.sqlite3.sql"
PDNS_API_KEY_FILE="/etc/spanel/pdns-api.key"
PDNS_API_PORT="8053"
PDNS_INSTALL_LOG="/var/log/spanel-dns-install.log"
NGINX_SPANEL_DIR="/etc/nginx/spanel"
NGINX_BLOCKLIST_DIR="$NGINX_SPANEL_DIR"
NGINX_BLOCKLIST_CONF="/etc/nginx/conf.d/spanel-ip-blocklist.conf"
NGINX_BLOCKLIST_RULES="${NGINX_SPANEL_DIR}/ip-blocklist-geo.conf"
NGINX_BLOCKLIST_SERVER_CONF="${NGINX_SPANEL_DIR}/ip-blocklist-server.conf"
NGINX_CUSTOM_DIR="${NGINX_SPANEL_DIR}/custom"
NGINX_HTTP_FLOOD_CONF="/etc/nginx/conf.d/00-spanel-http-flood.conf"
NGINX_HTTP_FLOOD_LEGACY_CONF="/etc/nginx/conf.d/spanel-http-flood.conf"
NGINX_HTTP_FLOOD_ZONES="${NGINX_BLOCKLIST_DIR}/http-flood-zones.conf"
NGINX_HTTP_FLOOD_SERVER_CONF="${NGINX_BLOCKLIST_DIR}/http-flood-server.conf"
PHP_FPM_DEFAULT_WORKER_MB=128
PHP_FPM_DEFAULT_REQUEST_TERMINATE_TIMEOUT=300
# Per-account PHP-FPM masters. Every hosting account gets one php-fpm master
# per PHP version, run as spanel-php<ver>-fpm@<user>.service with
# Slice=user-<uid>.slice, so the master and every worker it forks are born
# under the account's CPU/memory/IO/tasks limits instead of being moved there
# by a later scan. Pools live in ${SPANEL_PHP_FPM_ROOT}/<ver>/<user>/pool.d and
# listen on ${SPANEL_PHP_RUN_ROOT}/<user>/<pool>.sock. The distro php<ver>-fpm
# master stays for phpMyAdmin and the panel tools, and still serves any pool in
# /etc/php/<ver>/fpm/pool.d that has not moved (or could not move) yet.
# backend/app/services/site_users.py names the same paths; a test holds the two
# together.
SPANEL_PHP_FPM_ROOT="/etc/spanel/php-fpm"
SPANEL_PHP_RUN_ROOT="/run/spanel-php"
SYSTEMD_UNIT_DIR="/etc/systemd/system"
PHP_ETC_ROOT="/etc/php"
PHP_LOG_DIR="/var/log/php"
PHP_CLI_BIN_DIR="/usr/bin"
PHP_FPM_SBIN_DIR="/usr/sbin"
IONCUBE_TARGET_DIR="/usr/local/ioncube"
IONCUBE_CACHE_DIR="/var/cache/spanel/ioncube"
# Both socket layouts, as they appear in a vhost's fastcgi_pass.
PHP_FPM_SOCKET_GREP='(/run/php/[A-Za-z0-9._-]+|/run/spanel-php/[a-z0-9_-]+/[A-Za-z0-9._-]+)\.sock'
MARIADB_TUNING_CONF="/etc/mysql/mariadb.conf.d/90-spanel-tuning.cnf"

deny() { echo "spanel-helper: $*" >&2; exit 1; }

# Every apt call in this file goes through here, by shadowing the command
# rather than by editing thirty-eight call sites and hoping the next one
# remembers. `command apt-get` is the real binary; without it this recurses.
#
# A freshly-booted Ubuntu runs unattended-upgrades and apt-daily in its first
# minutes and holds the dpkg locks while it does. apt does not wait - it exits
# immediately with "Could not get lock /var/lib/dpkg/lock-frontend". install.sh
# learned this long ago and has had a wrapper ever since; the helper never got
# one, so every addon the panel installs could fail for six seconds' bad luck.
# The operator saw "500 internal server error" and nothing else.
#
# Not reachable from the two OS-upgrade paths that run `bash -lc '...apt-get
# ...'` detached: a new shell does not inherit this. Those are deliberately
# fire-and-forget and already tolerate a busy lock by running again tomorrow.
release_stuck_apt_locks() {
  local min_age="${1:-120}" pid
  local stale_pids=()
  while IFS= read -r pid; do
    [[ -n "$pid" ]] && stale_pids+=("$pid")
  done < <(ps -eo pid=,etimes=,comm= 2>/dev/null | awk -v age="$min_age" '$3 ~ /^(apt-get|apt|dpkg|unattended-upgr)$/ && $2 >= age {print $1}')
  if [[ ${#stale_pids[@]} -gt 0 ]]; then
    echo "Cleaning up stuck package manager process(es): ${stale_pids[*]}..." >&2
    kill -TERM "${stale_pids[@]}" 2>/dev/null || true
    sleep 2
    kill -KILL "${stale_pids[@]}" 2>/dev/null || true
    sleep 1
    DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none dpkg --configure -a --force-confdef --force-confold </dev/null >/dev/null 2>&1 || true
  fi
}

apt_locks_busy() {
  if command -v fuser >/dev/null 2>&1; then
    fuser /var/lib/dpkg/lock-frontend /var/lib/dpkg/lock /var/lib/apt/lists/lock /var/cache/apt/archives/lock >/dev/null 2>&1 && return 0
  fi
  pgrep -x 'apt-get|apt|dpkg' >/dev/null 2>&1 && return 0
  return 1
}

apt-get() {
  export DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none
  release_stuck_apt_locks 120
  local waited=0
  while apt_locks_busy; do
    if (( waited == 0 )); then
      echo "Waiting for another package manager to finish..." >&2
    fi
    if (( waited >= 90 )); then
      release_stuck_apt_locks 0
      break
    fi
    sleep 3
    waited=$(( waited + 3 ))
  done
  local apt_opts=(
    -o DPkg::Lock::Timeout=120
    -o Dpkg::Options::=--force-confdef
    -o Dpkg::Options::=--force-confold
  )
  if ! command apt-get "${apt_opts[@]}" "$@" </dev/null; then
    DEBIAN_FRONTEND=noninteractive dpkg --configure -a --force-confdef --force-confold </dev/null >/dev/null 2>&1 || true
    command apt-get "${apt_opts[@]}" "$@" </dev/null
  fi
}


# `dpkg -s <pkg>` exits 0 for a package that has been REMOVED but still has
# its config files on disk ("deinstall ok config-files"). Every caller here
# means "is this usable", and for a removed package the answer is no - the
# binaries are gone.
#
# This bit on a live server: after clamav-daemon was removed, turning
# scan-on-upload back on would have skipped `apt-get install` (dpkg -s said
# yes) and then failed on `systemctl enable --now clamav-daemon`, because
# /usr/sbin/clamd no longer existed. The feature would have been broken on
# exactly the machines that had removed the daemon.
pkg_installed() {
  [[ "$(dpkg-query -W -f='${Status}' "$1" 2>/dev/null)" == "install ok installed" ]]
}


ensure_spanel_data_dir() {
  install -d -o spanel -g spanel -m 0750 "$SPANEL_DATA_DIR"
}

ensure_nginx_conf_dir_writable() {
  install -d -o root -g root -m 0755 "$NGINX_BLOCKLIST_DIR"
  if getent group spanel >/dev/null 2>&1; then
    install -d -o root -g spanel -m 2775 "$NGINX_CONF_DIR"
    install -d -o root -g spanel -m 2775 "$NGINX_CUSTOM_DIR"
    chmod g+s "$NGINX_CONF_DIR" 2>/dev/null || true
    chmod g+s "$NGINX_CUSTOM_DIR" 2>/dev/null || true
  else
    install -d -o root -g root -m 0755 "$NGINX_CONF_DIR"
    install -d -o root -g root -m 0755 "$NGINX_CUSTOM_DIR"
  fi
}

file_has_nul() {
  local path="$1"
  python3 - "$path" <<'PY'
import sys

with open(sys.argv[1], "rb") as handle:
    data = handle.read()
sys.exit(0 if b"\0" in data else 1)
PY
}

env_get() {
  local key="$1"
  [[ -f "$ENV_FILE" ]] || return 0
  awk -F= -v key="$key" '$1 == key { sub(/^[^=]*=/, ""); print; exit }' "$ENV_FILE"
}

env_set() {
  local key="$1" value="$2" escaped
  [[ -f "$ENV_FILE" ]] || deny "$ENV_FILE not found"
  escaped="$(printf '%s' "$value" | sed -e 's/[&|]/\\&/g')"
  if grep -q "^${key}=" "$ENV_FILE"; then
    sed -i "s|^${key}=.*|${key}=${escaped}|" "$ENV_FILE"
  else
    printf '%s=%s\n' "$key" "$value" >>"$ENV_FILE"
  fi
}

detect_ip() {
  hostname -I 2>/dev/null | awk '{print $1}' || true
}

is_ipv4() {
  local value="$1" part
  local -a parts
  [[ "$value" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || return 1
  IFS=. read -r -a parts <<<"$value"
  for part in "${parts[@]}"; do
    (( 10#$part >= 0 && 10#$part <= 255 )) || return 1
  done
}

is_domain() {
  [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]]
}

require_panel_scheme() {
  [[ "$1" == "http" || "$1" == "https" ]] || deny "invalid panel scheme: $1"
}

require_panel_host() {
  local host="$1"
  if is_domain "$host" || is_ipv4 "$host" || [[ "$host" == "localhost" ]]; then
    return 0
  fi
  deny "invalid panel host: $host"
}

allow_panel_port() {
  # Panel/SSH/web ports are always derived from the environment, so re-applying
  # the iptables chain is enough to open a newly selected panel port.
  #
  # This must never fail the caller (panel-ssl-install, panel-url-set, ...):
  # a firewall problem here is not the SSL/URL change failing. `|| true`
  # alone does not guarantee that - firewall_apply (via firewall_require_tools)
  # calls deny(), which does `exit`, and exit in a plain command tears down
  # this whole process before `|| true` ever gets a status to swallow. Run it
  # in a subshell so that exit only ends the subshell.
  local port="$1"
  require_port "$port"
  ( firewall_apply ) >/dev/null 2>&1 || true
}

schedule_panel_restart() {
  local unit
  systemctl daemon-reload || true
  if command -v systemd-run >/dev/null 2>&1; then
    unit="spanel-api-delayed-restart-$(date +%s)"
    systemd-run --unit="$unit" --on-active=2s /bin/systemctl restart spanel-api >/dev/null 2>&1 || true
  else
    (sleep 2; systemctl restart spanel-api >/dev/null 2>&1 || true) >/dev/null 2>&1 &
  fi
}

refresh_tools_nginx() {
  local port cert key domain host api_scheme tools_scheme pma_secure ssl_block php_version
  port="$(env_get PANEL_PORT)"; port="${port:-$DEFAULT_PANEL_PORT}"
  cert="$(env_get PANEL_SSL_CERT)"; key="$(env_get PANEL_SSL_KEY)"
  domain="$(env_get PANEL_DOMAIN)"; host="${domain:-$(detect_ip)}"
  php_version="${PHP_DEFAULT:-8.4}"
  api_scheme="http"; tools_scheme="http"; pma_secure="false"; ssl_block=""
  local v6_http="" v6_https=""
  if ipv6_is_enabled; then
    # default_server is per address:port, so [::]:80 may carry it as well.
    v6_http=$'\n    listen [::]:80 default_server;'
    v6_https=$'\n    listen [::]:443 ssl http2 default_server;'
  fi
  if [[ -n "$cert" && -n "$key" && -f "$cert" && -f "$key" ]]; then
    api_scheme="https"; tools_scheme="https"; pma_secure="true"
    printf -v ssl_block '\n    listen 443 ssl http2 default_server;%s\n    ssl_certificate %s;\n    ssl_certificate_key %s;' "$v6_https" "$cert" "$key"
  fi
  rm -f /etc/nginx/sites-enabled/default /etc/nginx/conf.d/default.conf 2>/dev/null || true
  ensure_nginx_conf_dir_writable
  firewall_purge_nginx_blocklist 2>/dev/null || true
  write_http_flood_nginx_conf 2>/dev/null || true
  cat >/etc/nginx/conf.d/00-spanel-tools.conf <<NGINX
server {
    listen 80 default_server;${v6_http}${ssl_block}
    server_name _;
    client_max_body_size 1100M;

    # Panel certificates are issued through this, so the panel no longer has to
    # stop nginx to prove it owns its own hostname.
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/spanel-acme;
        default_type text/plain;
        try_files \$uri =404;
        access_log off;
        auth_basic off;
    }
    location = /phpmyadmin { return 301 /phpmyadmin/; }
    location /phpmyadmin/ { alias /usr/share/phpmyadmin/; index index.php; try_files \$uri \$uri/ =404; }
    location ~ ^/phpmyadmin/(.+\.php)$ { alias /usr/share/phpmyadmin/\$1; include fastcgi_params; fastcgi_param SCRIPT_FILENAME /usr/share/phpmyadmin/\$1; fastcgi_param SCRIPT_NAME /phpmyadmin/\$1; fastcgi_pass unix:/run/php/php${php_version}-fpm.sock; fastcgi_read_timeout 300; }
}
NGINX
  sed -i -E "/api\/databases\/phpmyadmin-sso/s#'[^']+/api/databases/phpmyadmin-sso/'#'${api_scheme}://127.0.0.1:${port}/api/databases/phpmyadmin-sso/'#" /usr/share/phpmyadmin/spanel-signon.php 2>/dev/null || true
  sed -i -E "s#('secure' => )(true|false)#\1${pma_secure}#" /etc/phpmyadmin/conf.d/spanel-signon.php /usr/share/phpmyadmin/spanel-signon.php /etc/phpmyadmin/conf.d/spanel-remote-servers.php 2>/dev/null || true
  [[ -n "$host" ]] && sed -i -E "/PmaAbsoluteUri/s#'https?://[^']+/phpmyadmin/'#'${tools_scheme}://${host}/phpmyadmin/'#" /etc/phpmyadmin/conf.d/spanel-signon.php 2>/dev/null || true
  nginx -t
  systemctl reload nginx || true
}

# phpMyAdmin servers 2..99 are the panel's remote MySQL hosts (server 1 is the
# local MariaDB, configured by spanel-signon.php). The panel sends the list as
# INDEX,HOST,PORT,TLS,CA tuples; nothing free-form reaches the PHP file.
PMA_CONF_DIR="/etc/phpmyadmin/conf.d"
PMA_REMOTE_SERVERS_CONF="${PMA_CONF_DIR}/spanel-remote-servers.php"
PMA_REMOTE_CA_DIR="/etc/phpmyadmin/spanel-remote-ca"
PMA_REMOTE_SPEC_RE='^([0-9]{1,2}),([A-Za-z0-9][A-Za-z0-9.:-]{0,252}),([0-9]{1,5}),([01]),([01])$'

write_phpmyadmin_remote_ca() {
  # CA bundle for one remote host, PEM on stdin. Only what openssl parses as
  # certificates is written back out, so nothing else sent here reaches disk.
  local index="$1" payload out
  [[ -d "$PMA_CONF_DIR" ]] || deny "phpMyAdmin is not installed"
  payload="$(mktemp)"
  head -c 65536 >"$payload"
  install -d -o root -g www-data -m 0750 "$PMA_REMOTE_CA_DIR"
  out="$(mktemp "${PMA_REMOTE_CA_DIR}/.ca-${index}.XXXXXX")"
  if ! openssl crl2pkcs7 -nocrl -certfile "$payload" 2>/dev/null | openssl pkcs7 -print_certs -out "$out" 2>/dev/null \
      || ! grep -q -- "-----BEGIN CERTIFICATE-----" "$out"; then
    rm -f "$payload" "$out"
    deny "phpmyadmin-remote-ca: stdin is not a PEM certificate"
  fi
  rm -f "$payload"
  chown root:www-data "$out"
  chmod 0640 "$out"
  mv -f "$out" "${PMA_REMOTE_CA_DIR}/${index}.pem"
}

write_phpmyadmin_remote_servers() {
  local spec index host port tls ca secure tmp name f
  local -a keep=()
  if [[ ! -d "$PMA_CONF_DIR" ]]; then
    echo "phpMyAdmin is not installed; nothing to configure"
    return 0
  fi
  secure="false"
  grep -Eq "'secure' => true" "${PMA_CONF_DIR}/spanel-signon.php" 2>/dev/null && secure="true"
  tmp="$(mktemp "${PMA_CONF_DIR}/.spanel-remote-servers.XXXXXX")"
  printf '%s\n' "<?php" "// Managed by SPanel (spanel-helper phpmyadmin-remote-servers): the panel's" \
    "// remote MySQL hosts. Server 1 is the local MariaDB. Do not edit." >"$tmp"
  for spec in "$@"; do
    if [[ ! "$spec" =~ $PMA_REMOTE_SPEC_RE ]]; then
      rm -f "$tmp"; deny "phpmyadmin-remote-servers: invalid server spec"
    fi
    # Decimal, so "08" can neither become a bad PHP octal literal nor miss 8.pem.
    index="$((10#${BASH_REMATCH[1]}))"; host="${BASH_REMATCH[2]}"; port="${BASH_REMATCH[3]}"
    tls="${BASH_REMATCH[4]}"; ca="${BASH_REMATCH[5]}"
    if (( 10#$index < 2 || 10#$index > 99 || 10#$port < 1 || 10#$port > 65535 )); then
      rm -f "$tmp"; deny "phpmyadmin-remote-servers: index or port out of range"
    fi
    cat >>"$tmp" <<PHP
\$cfg['Servers'][${index}] = [
    'verbose' => 'Remote MySQL ${host}:${port}',
    'host' => '${host}',
    'port' => '${port}',
    'auth_type' => 'signon',
    'SignonSession' => 'SPanelPmaSignon',
    'SignonURL' => '/phpmyadmin/spanel-signon.php',
    'SignonCookieParams' => [
        'lifetime' => 0,
        'path' => '/',
        'domain' => '',
        'secure' => ${secure},
        'httponly' => true,
        'samesite' => 'Lax',
    ],
    'AllowNoPassword' => false,
PHP
    if [[ "$tls" == "1" ]]; then
      printf '%s\n' "    'ssl' => true," "    'ssl_verify' => true," >>"$tmp"
      if [[ "$ca" == "1" ]]; then
        if [[ ! -f "${PMA_REMOTE_CA_DIR}/${index}.pem" ]]; then
          rm -f "$tmp"; deny "phpmyadmin-remote-servers: no CA for server ${index}; send it with phpmyadmin-remote-ca first"
        fi
        printf '%s\n' "    'ssl_ca' => '${PMA_REMOTE_CA_DIR}/${index}.pem'," >>"$tmp"
        keep+=("${index}.pem")
      else
        printf '%s\n' "    'ssl_ca_path' => '/etc/ssl/certs'," >>"$tmp"
      fi
    fi
    printf '%s\n' "];" >>"$tmp"
  done
  if command -v php >/dev/null 2>&1 && ! php -l "$tmp" >/dev/null 2>&1; then
    rm -f "$tmp"; deny "phpmyadmin-remote-servers: generated config does not parse"
  fi
  chown root:www-data "$tmp"
  chmod 0640 "$tmp"
  mv -f "$tmp" "$PMA_REMOTE_SERVERS_CONF"
  if [[ -d "$PMA_REMOTE_CA_DIR" ]]; then
    for f in "$PMA_REMOTE_CA_DIR"/*.pem; do
      [[ -e "$f" ]] || continue
      name="$(basename -- "$f")"
      [[ " ${keep[*]:-} " == *" ${name} "* ]] || rm -f -- "$f"
    done
  fi
  echo "phpMyAdmin remote servers: $#"
}

configure_unattended_upgrades() {
  local enabled="$1" mode="$2" reboot="$3" origins
  [[ "$enabled" == "on" || "$enabled" == "off" ]] || deny "enabled must be on/off"
  [[ "$mode" == "security" || "$mode" == "all" ]] || deny "mode must be security/all"
  [[ "$reboot" == "on" || "$reboot" == "off" ]] || deny "auto reboot must be on/off"

  DEBIAN_FRONTEND=noninteractive apt-get update --allow-releaseinfo-change
  DEBIAN_FRONTEND=noninteractive apt-get install -y unattended-upgrades apt-listchanges

  if [[ "$enabled" == "off" ]]; then
    cat >/etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Unattended-Upgrade "0";
APT
    systemctl disable --now unattended-upgrades.service 2>/dev/null || true
    echo "OS auto updates disabled"
    return 0
  fi

  origins='        "${distro_id}:${distro_codename}-security";'
  if [[ "$mode" == "all" ]]; then
    origins='        "${distro_id}:${distro_codename}";
        "${distro_id}:${distro_codename}-updates";
        "${distro_id}:${distro_codename}-security";'
  fi

  cat >/etc/apt/apt.conf.d/20auto-upgrades <<'APT'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
APT
  # Remove-Unused-Dependencies stays false. It is not a tidiness setting on
  # a web server: PHP extensions, and anything else nothing depends on, are
  # "unused" by apt's definition. On 2026-09-23 it removed php8.3-mysql
  # overnight and every WordPress site on that interpreter answered
  # "missing the MySQL extension" until someone noticed. Ubuntu's own default
  # is false; we had it true.
  cat >/etc/apt/apt.conf.d/51spanel-unattended-upgrades <<APT
Unattended-Upgrade::Allowed-Origins {
${origins}
};
Unattended-Upgrade::Remove-Unused-Dependencies "false";
Unattended-Upgrade::Automatic-Reboot "$([[ "$reboot" == "on" ]] && echo true || echo false)";
Unattended-Upgrade::Automatic-Reboot-Time "03:00";
APT
  systemctl enable --now unattended-upgrades.service 2>/dev/null || true
  echo "OS auto updates enabled (${mode}, reboot=${reboot})"
}

run_os_update_now() {
  export DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none
  apt-get update --allow-releaseinfo-change
  apt-get \
    -o Dpkg::Options::=--force-confdef \
    -o Dpkg::Options::=--force-confold \
    upgrade -y
}

run_os_update() {
  local unit="spanel-os-update"
  if systemctl is-active --quiet "${unit}.service"; then
    echo "OS update is already running: ${unit}.service"
    return 0
  fi
  if command -v systemd-run >/dev/null 2>&1; then
    systemd-run \
      --unit="$unit" \
      --collect \
      --description="Update OS packages for SPanel" \
      /bin/bash -lc 'export DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none; apt-get update --allow-releaseinfo-change; apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade -y'
    echo "OS update started: ${unit}.service"
    echo "Check progress: journalctl -u ${unit}.service -f"
    return 0
  fi
  nohup /bin/bash -lc 'export DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none; apt-get update --allow-releaseinfo-change; apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold upgrade -y' \
    >/var/log/spanel-os-update.log 2>&1 &
  echo "OS update started in background. Log: /var/log/spanel-os-update.log"
}

CORE_STACK_BLACKLIST_FILE="/etc/apt/apt.conf.d/52spanel-core-stack-blacklist"

# The unit to reload after a core stack package changed version. Empty where
# the package's own postinst already restarts the daemon (MariaDB, Redis,
# PowerDNS) or there is no daemon (openssl).
core_stack_reload_unit() {
  case "$1" in
    nginx) echo nginx ;;
    exim4-daemon-heavy) echo exim4 ;;
    dovecot-core) echo dovecot ;;
    rspamd) echo rspamd ;;
    fail2ban) echo fail2ban ;;
    *) echo "" ;;
  esac
}

# Package-Blacklist entries for one core stack package: the binary packages
# that come from the same source and move together. unattended-upgrades
# matches each entry as a Python regex anchored at the start of the name.
core_stack_blacklist_patterns() {
  case "$1" in
    nginx) printf '%s\n' '^nginx$' '^nginx-(common|core|full|light|extras)$' '^libnginx-mod-' ;;
    mariadb-server) printf '%s\n' '^mariadb-' '^libmariadb' '^mysql-common$' ;;
    redis-server) printf '%s\n' '^redis-(server|tools)$' ;;
    pdns-server) printf '%s\n' '^pdns-' ;;
    exim4-daemon-heavy) printf '%s\n' '^exim4' ;;
    dovecot-core) printf '%s\n' '^dovecot-' ;;
    rspamd) printf '%s\n' '^rspamd$' ;;
    openssl) printf '%s\n' '^openssl$' '^libssl3' ;;
    fail2ban) printf '%s\n' '^fail2ban$' ;;
    *) return 1 ;;
  esac
}

# The apt.conf.d snippet that keeps unattended-upgrades off the packages the
# panel patches itself, so exactly one mechanism upgrades them: the panel's,
# inside its maintenance window and with nginx -t before and after.
render_core_blacklist() {
  local pkg pattern
  echo "// Managed by SPanel. These packages are patched by the panel's scheduled"
  echo "// core stack patching (maintenance window, nginx -t before and after);"
  echo "// turning that off in Updates removes this file."
  echo "Unattended-Upgrade::Package-Blacklist {"
  for pkg in "$@"; do
    while IFS= read -r pattern; do
      [[ -n "$pattern" ]] && printf '    "%s";\n' "$pattern"
    done < <(core_stack_blacklist_patterns "$pkg")
  done
  echo "};"
}

set_core_stack_blacklist() {
  local mode="${1:-}" pkg tmp
  shift || true
  case "$mode" in
    off)
      [[ $# -eq 0 ]] || deny "usage: updates-core-blacklist off"
      rm -f "$CORE_STACK_BLACKLIST_FILE"
      echo "core stack blacklist removed"
      ;;
    on)
      [[ $# -ge 1 ]] || deny "usage: updates-core-blacklist on <pkg> [pkg...]"
      for pkg in "$@"; do
        core_stack_blacklist_patterns "$pkg" >/dev/null || deny "core stack package not allowed: $pkg"
      done
      install -d -m 0755 /etc/apt/apt.conf.d
      tmp="$(mktemp "${CORE_STACK_BLACKLIST_FILE}.XXXXXX")"
      render_core_blacklist "$@" >"$tmp"
      chmod 0644 "$tmp"
      mv -f "$tmp" "$CORE_STACK_BLACKLIST_FILE"
      echo "core stack blacklist written: $*"
      ;;
    *)
      deny "usage: updates-core-blacklist <on|off> [pkg...]"
      ;;
  esac
}

upgrade_core_stack_packages() {
  export DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none
  local valid_pkgs=() pkg need_nginx_check=0 unit after
  local changed=() reloaded=()
  declare -A before=()
  for pkg in "$@"; do
    case "$pkg" in
      nginx)
        valid_pkgs+=("nginx")
        need_nginx_check=1
        ;;
      mariadb-server|redis-server|pdns-server|exim4-daemon-heavy|dovecot-core|rspamd|openssl|fail2ban)
        valid_pkgs+=("$pkg")
        ;;
      *)
        deny "core stack package not allowed: $pkg"
        ;;
    esac
  done
  [[ ${#valid_pkgs[@]} -gt 0 ]] || deny "no core stack packages specified"

  if [[ "$need_nginx_check" -eq 1 ]] && command -v nginx >/dev/null 2>&1; then
    nginx -t >/dev/null 2>&1 || deny "nginx -t pre-upgrade configuration test failed"
  fi

  for pkg in "${valid_pkgs[@]}"; do
    before[$pkg]="$(dpkg-query -W -f='${Version}' "$pkg" 2>/dev/null || true)"
  done

  # Holds are not used any more (they block security updates too); undo any
  # an older panel left behind so --only-upgrade can move these packages.
  apt-mark unhold "${valid_pkgs[@]}" >/dev/null 2>&1 || true
  apt-get update --allow-releaseinfo-change -qq >/dev/null 2>&1 || true
  local upgrade_rc=0
  apt-get install --only-upgrade -y "${valid_pkgs[@]}" || upgrade_rc=$?
  [[ "$upgrade_rc" -eq 0 ]] || deny "apt-get --only-upgrade failed for core stack packages"

  for pkg in "${valid_pkgs[@]}"; do
    after="$(dpkg-query -W -f='${Version}' "$pkg" 2>/dev/null || true)"
    if [[ -n "${before[$pkg]}" && "$after" != "${before[$pkg]}" ]]; then
      changed+=("$pkg")
    fi
  done
  echo "upgraded=$(IFS=,; echo "${changed[*]:-}")"

  if [[ "$need_nginx_check" -eq 1 ]] && command -v nginx >/dev/null 2>&1; then
    if ! nginx -t >/dev/null 2>&1; then
      # Leave the running nginx alone: a reload with a config the new
      # binary rejects would take every site down.
      echo "post_check=failed:nginx"
      deny "nginx -t post-upgrade configuration test failed; nginx was not reloaded"
    fi
  fi

  for pkg in "${changed[@]:-}"; do
    [[ -n "$pkg" ]] || continue
    unit="$(core_stack_reload_unit "$pkg")"
    [[ -n "$unit" ]] || continue
    if systemctl is-active --quiet "$unit" 2>/dev/null; then
      systemctl reload "$unit" >/dev/null 2>&1 || systemctl restart "$unit" >/dev/null 2>&1 || true
      reloaded+=("$unit")
    fi
  done
  echo "reloaded=$(IFS=,; echo "${reloaded[*]:-}")"
  echo "post_check=ok"
}

ensure_cron_jail_binary() {
  local src="${APP_DIR}/installer/files/spanel-cron-jail.sh"
  local dst="/usr/local/bin/spanel-cron-jail"
  if [[ -f "$src" ]]; then
    install -o root -g root -m 0755 "$src" "$dst" 2>/dev/null || true
  fi
}


# Snapshots are what a rollback installs as root - spanel-helper itself
# (Extracted to helper.d/35-panel-snapshot-dr.sh)

write_modsec_base_conf() {
  install -d -o root -g root -m 0755 /etc/nginx/modsec /etc/nginx/modsec/sites
  {
    [[ -f /etc/modsecurity/modsecurity.conf ]] && echo "Include /etc/modsecurity/modsecurity.conf"
    echo "SecRuleEngine On"
    # Request bodies are not buffered: uploads on a shared host are large and
    # frequent, and buffering them costs memory on every PHP site at once.
    #
    # The consequence is easy to miss and was live for months: with body access
    # off the nginx connector never runs phase 2 at all, so a phase:2 rule is
    # silently dead - it loads, it shows as enabled, and it never matches.
    # Every rule SPanel ships is therefore phase:1, which sees the URI and the
    # query string. test_waf_rules_are_phase_1 enforces that.
    #
    # Turning this on is what a payload-inspecting rule set (OWASP CRS) needs,
    # and it must arrive together with CRS's exclusion tuning: on its own it
    # would make the traversal rule match "../" inside any post body a customer
    # saves.
    echo "SecRequestBodyAccess Off"
  } >/etc/nginx/modsec/spanel-base.conf
}

write_modsec_main_conf() {
  write_waf_default_rules
  write_modsec_base_conf
  touch /etc/nginx/modsec/spanel-custom.conf
  {
    echo "Include /etc/nginx/modsec/spanel-base.conf"
    echo "Include /etc/nginx/modsec/spanel-default.conf"
    echo "Include /etc/nginx/modsec/spanel-custom.conf"
  } >/etc/nginx/modsec/spanel-main.conf
}

write_waf_default_rules() {
  install -d -o root -g root -m 0755 /etc/nginx/modsec
  cat >/etc/nginx/modsec/spanel-default.conf <<'RULES'
# SPanel default WAF rules: lightweight WordPress, Laravel, and PHP probes only.
SecRule REQUEST_URI "@rx (?i)(?:/\.env(?:\.|$)|/\.user\.ini(?:\.|$)|/\.git/|/composer\.(?:json|lock)(?:$|[?])|/(?:phpinfo|info)\.php(?:$|[?])|/(?:config|database|db)\.php\.(?:bak|old|save|txt)(?:$|[?]))" "id:1001301,phase:1,deny,status:403,log,msg:'SPanel blocked PHP sensitive file probe'"
SecRule REQUEST_URI|ARGS "@rx (?i)(?:\.\./|\.\.\\|%2e%2e%2f|%252e%252e%252f)" "id:1001302,phase:1,deny,status:403,log,msg:'SPanel blocked PHP path traversal'"
SecRule REQUEST_URI "@rx (?i)(?:/(?:c99|r57|shell|cmd|wso)\.php(?:$|[?])|/vendor/phpunit/phpunit/src/Util/PHP/eval-stdin\.php(?:$|[?]))" "id:1001303,phase:1,deny,status:403,log,msg:'SPanel blocked PHP runtime probe'"
SecRule REQUEST_URI "@rx (?i)(?:/\.env(?:\.|$)|/artisan(?:$|[?])|/server\.php(?:$|[?])|/storage/logs/[^?]*\.log(?:$|[?])|/bootstrap/cache/[^?]*\.php(?:$|[?]))" "id:1001201,phase:1,deny,status:403,log,msg:'SPanel blocked Laravel sensitive path'"
SecRule REQUEST_URI "@rx (?i)(?:/_ignition/execute-solution(?:$|[?]))" "id:1001202,phase:1,deny,status:403,log,msg:'SPanel blocked Laravel Ignition RCE probe'"
SecRule REQUEST_URI "@rx (?i)(?:/wp-config\.php(?:\.|$|[?])|/wp-content/(?:uploads|cache|upgrade)/[^?]*\.php(?:$|[?])|/wp-admin/includes/[^?]*\.php(?:$|[?])|/wp-includes/[^?]*\.php(?:$|[?]))" "id:1001101,phase:1,deny,status:403,log,msg:'SPanel blocked WordPress sensitive path'"
SecRule ARGS:author "@rx ^[0-9]+$" "id:1001103,phase:1,deny,status:403,log,msg:'SPanel blocked WordPress author enumeration'"
SecRule REQUEST_URI "@rx (?i)(?:/wp-admin/install\.php(?:$|[?])|/wp-admin/setup-config\.php(?:$|[?]))" "id:1001104,phase:1,deny,status:403,log,msg:'SPanel blocked WordPress installer probe'"
RULES
}

ORPHAN_ARCHIVE_ROOT=/root/spanel-removed

orphan_live_domains() {
  # The panel owns the truth about which domains exist, so it hands the list in
  # on stdin rather than the helper guessing from the filesystem it is about to
  # delete from. Anything that is not a valid domain is dropped, not trusted.
  local line
  while IFS= read -r line; do
    line="$(printf '%s' "$line" | tr -d '[:space:]' | tr 'A-Z' 'a-z')"
    [[ -n "$line" ]] || continue
    is_domain "$line" || continue
    printf '%s\n' "$line"
  done
}

orphan_cert_covers_live() {
  # A lineage named for a dead site can still carry a live name as a SAN, and
  # deleting it would take that live site's HTTPS down.
  local cert="$1" live_file="$2" san
  [[ -f "$cert" ]] || return 1
  while read -r san; do
    [[ -n "$san" ]] || continue
    grep -qxF "$san" "$live_file" && return 0
  done < <( { openssl x509 -ext subjectAltName -noout -in "$cert" 2>/dev/null || true; } \
            | grep -oE 'DNS:[^,]+' | sed 's/DNS://g; s/ //g' )
  return 1
}

cleanup_orphans() {
  # Remove what is left on disk for websites this panel no longer has.
  #
  # Everything is copied into /root/spanel-removed first. These are customer
  # certificates and configuration: "unreferenced" is a strong inference, not a
  # certainty, and an admin who removed a site by accident should be able to get
  # it back. Nothing here is ever deleted without a copy.
  local mode="${1:-clean}" live_file stamp archive panel_domain name base
  local sock vhost_socks php_version removed_pools
  local -i certs=0 rules=0 baks=0 manual=0 sni=0 pools=0
  live_file="$(mktemp)"
  orphan_live_domains >"$live_file"
  panel_domain="$(env_get PANEL_DOMAIN)"
  [[ -n "$panel_domain" ]] && printf '%s\n' "$panel_domain" >>"$live_file"
  # An empty list almost certainly means the caller failed, not that the server
  # hosts nothing. Refuse rather than delete everything on the machine.
  if [[ ! -s "$live_file" ]]; then
    rm -f "$live_file"
    deny "refusing to clean orphans: no live domains were supplied"
  fi

  stamp="$(date -u +%Y%m%d-%H%M%S)"
  archive="${ORPHAN_ARCHIVE_ROOT}/orphans-${stamp}"
  [[ "$mode" == "clean" ]] && install -d -m 0700 "$archive"

  is_live() { grep -qxF "$1" "$live_file"; }

  # 1. Let's Encrypt lineages for sites that are gone. These are the ones that
  #    matter: the renewal config keeps waking certbot.timer and starts failing
  #    the day the domain stops pointing here.
  for conf in /etc/letsencrypt/renewal/*.conf; do
    [[ -f "$conf" ]] || continue
    name="$(basename "$conf" .conf)"
    is_domain "$name" || continue
    is_live "$name" && continue
    orphan_cert_covers_live "/etc/letsencrypt/live/${name}/cert.pem" "$live_file" && continue
    echo "cert	${name}"
    certs+=1
    if [[ "$mode" == "clean" ]]; then
      install -d -m 0700 "${archive}/certs"
      cp -a "$conf" "${archive}/certs/" 2>/dev/null || true
      tar czhf "${archive}/certs/${name}.tar.gz" -C /etc/letsencrypt/live "$name" 2>/dev/null || true
      certbot delete --cert-name "$name" --non-interactive >/dev/null 2>&1 || true
    fi
  done

  # 2. Per-site WAF rule files. delete_waf_site_rules has the check that matters
  #    - a file a running vhost still names must never go - so reuse it.
  for f in /etc/nginx/modsec/sites/*.conf; do
    [[ -f "$f" ]] || continue
    name="$(basename "$f" .conf)"
    is_domain "$name" || continue
    is_live "$name" && continue
    echo "waf-rules	${name}"
    rules+=1
    if [[ "$mode" == "clean" ]]; then
      install -d -m 0700 "${archive}/waf"
      cp -a "$f" "${archive}/waf/" 2>/dev/null || true
      delete_waf_site_rules "$name" >/dev/null 2>&1 || true
    fi
  done

  # 3. Vhost backups nginx never reads. Only for domains with no vhost left.
  for f in /etc/nginx/conf.d/*.conf.bak*; do
    [[ -f "$f" ]] || continue
    base="$(basename "$f")"
    name="${base%%.conf.bak*}"
    is_domain "$name" || continue
    is_live "$name" && continue
    [[ -f "/etc/nginx/conf.d/${name}.conf" ]] && continue
    echo "vhost-backup	${base}"
    baks+=1
    if [[ "$mode" == "clean" ]]; then
      install -d -m 0700 "${archive}/vhost"
      cp -a "$f" "${archive}/vhost/" 2>/dev/null || true
      rm -f "$f"
    fi
  done

  # 4. Uploaded certificates for sites that are gone.
  for d in /etc/nginx/spanel/ssl/sites/*/; do
    [[ -d "$d" ]] || continue
    name="$(basename "$d")"
    is_domain "$name" || continue
    is_live "$name" && continue
    echo "manual-ssl	${name}"
    manual+=1
    if [[ "$mode" == "clean" ]]; then
      install -d -m 0700 "${archive}/manual-ssl"
      tar czf "${archive}/manual-ssl/${name}.tar.gz" -C /etc/nginx/spanel/ssl/sites "$name" 2>/dev/null || true
      remove_manual_ssl "$name" >/dev/null 2>&1 || true
    fi
  done

  # 5. SNI copies the panel serves on :2222. sync_panel_sni_certificates drops
  #    copies whose source is gone, so this only reports what it will clear.
  for d in "$PANEL_SNI_DIR"/*/; do
    [[ -d "$d" ]] || continue
    name="$(basename "$d")"
    is_domain "$name" || continue
    is_live "$name" && continue
    echo "sni-copy	${name}"
    sni+=1
  done

  # 6. PHP-FPM pools nothing can reach. A pool is only ever addressed through
  #    its socket, so a socket named by no vhost is a pool no request can be
  #    routed to. These are not inert: pm.max_children divides the memory
  #    budget across the pool count, so dead pools quietly shrink every living
  #    site's worker allowance. One server carried 25 of them against 22 live
  #    sites and had been cut to 6 workers per site because of it.
  vhost_socks="$(mktemp)"
  cat /etc/nginx/conf.d/*.conf 2>/dev/null \
    | grep -oE "$PHP_FPM_SOCKET_GREP" | sort -u >"$vhost_socks" || true
  removed_pools=""
  # No sockets at all means nginx is unconfigured or unreadable, not that every
  # pool is dead. Same refusal as the empty live-domain list above.
  if [[ -s "$vhost_socks" ]]; then
    while IFS= read -r f; do
      [[ -f "$f" ]] || continue
      sock="$(php_pool_listen "$f" || true)"
      [[ "$sock" == /run/php/*.sock || "$sock" == "$SPANEL_PHP_RUN_ROOT"/*.sock ]] || continue
      grep -qxF "$sock" "$vhost_socks" && continue
      base="$(basename "$f")"
      echo "php-pool	${base}"
      pools+=1
      if [[ "$mode" == "clean" ]]; then
        install -d -m 0700 "${archive}/php-pools"
        cp -a "$f" "${archive}/php-pools/" 2>/dev/null || true
        rm -f "$f"
        removed_pools+="${f}"$'\n'
      fi
    done <<<"$(managed_php_pool_files)"
  fi
  rm -f "$vhost_socks"

  if [[ "$mode" == "clean" ]]; then
    sync_panel_sni_certificates >/dev/null 2>&1 || true
    if nginx -t >/dev/null 2>&1; then
      systemctl reload nginx >/dev/null 2>&1 || true
    fi
    if (( pools > 0 )); then
      # Distro masters reload; an account master whose last pool went stops.
      reload_php_pool_owners <<<"$removed_pools"
      # The pool count is an input to pm.max_children, so the sites that are
      # left are entitled to the share the dead pools were holding.
      retune_php_fpm_pools >/dev/null 2>&1 || true
    fi
    rmdir "$archive" 2>/dev/null || true
  fi
  rm -f "$live_file"
  echo "summary	certs=${certs} waf-rules=${rules} vhost-backups=${baks} manual-ssl=${manual} sni-copies=${sni} php-pools=${pools}"
  [[ "$mode" == "clean" && -d "$archive" ]] && echo "archive	${archive}"
  return 0
}

CRS_MODE_FILE=/etc/nginx/modsec/spanel-crs-mode
CRS_CONF=/etc/nginx/modsec/spanel-crs.conf
CRS_AUDIT_LOG=/var/log/nginx/spanel-modsec-audit.log

crs_rules_dir() {
  # Debian/Ubuntu ship the rules under one of these; the setup file sits either
  # beside them or one level up.
  local dir
  for dir in /usr/share/modsecurity-crs/rules /etc/modsecurity/crs/rules /usr/local/owasp-crs/rules; do
    [[ -d "$dir" ]] && { echo "$dir"; return 0; }
  done
  return 1
}

crs_setup_file() {
  local f
  for f in /etc/modsecurity/crs/crs-setup.conf /usr/share/modsecurity-crs/crs-setup.conf \
           /etc/modsecurity/crs/crs-setup.conf.example /usr/share/modsecurity-crs/crs-setup.conf.example; do
    [[ -f "$f" ]] && { echo "$f"; return 0; }
  done
  return 1
}

install_waf_crs() {
  export DEBIAN_FRONTEND=noninteractive
  if ! crs_rules_dir >/dev/null; then
    apt-get update -y || true
    apt-get install -y modsecurity-crs || deny "could not install modsecurity-crs"
  fi
  crs_rules_dir >/dev/null || deny "modsecurity-crs installed but no rules directory found"
  echo "OWASP CRS rules: $(crs_rules_dir)"
  echo "OWASP CRS setup: $(crs_setup_file || echo 'none - using built-in defaults')"
}

write_crs_conf() {
  # mode: detect | block
  #
  # CRS scores a request across many rules and acts only when the total crosses
  # a threshold, unlike SPanel's own rules which deny on a single match.
  #
  # Detect mode puts the threshold out of reach so 949110 never refuses
  # anything, and adds a SPanel rule that reads the same score and only logs.
  #
  # That extra rule is not decoration. Individual CRS rules score silently -
  # measured on a live server, a request that 949110 blocks with a 403 in block
  # mode produces exactly one log line, from 949110 itself. Raise the threshold
  # and the logging goes with it, so the obvious form of detect mode observes
  # nothing at all.
  #
  # Two things that look like alternatives and are not. SecRuleUpdateActionById
  # on 949110: libmodsecurity answers "action has not expected to be used with
  # UpdateActionByID" and the rejected directive takes the rest of the rule set
  # with it. SecRuleEngine DetectionOnly: it would also stop SPanel's own rules
  # denying on that site, trading real protection for observation.
  #
  # Where to read the results: the audit log configured below. That is where the
  # verdict lands, together with every CRS rule that contributed to the score -
  # on a live server, one SQLi probe recorded 942100, 942190 and 942360 next to
  # the SPanel line saying the score reached 15. The nginx error_log is the
  # wrong place to look, and the shared /var/log/nginx/error.log doubly so,
  # since each vhost writes to its own.
  local mode="$1" rules setup
  rules="$(crs_rules_dir)" || deny "OWASP CRS is not installed"
  setup="$(crs_setup_file || true)"
  install -d -o root -g root -m 0755 /etc/nginx/modsec
  # The audit log is opened by the nginx worker, so it has to exist and be
  # writable by it before the config is loaded.
  local nginx_user
  nginx_user="$(awk '$1=="user"{gsub(/;/,"",$2); print $2; exit}' /etc/nginx/nginx.conf 2>/dev/null)"
  [[ -n "$nginx_user" ]] || nginx_user=www-data
  touch "$CRS_AUDIT_LOG"
  chown "${nginx_user}:adm" "$CRS_AUDIT_LOG" 2>/dev/null || true
  chmod 0640 "$CRS_AUDIT_LOG"
  {
    echo "# SPanel OWASP CRS include - generated, do not edit"
    echo "# mode: ${mode}"
    # CRS needs request bodies; without them it sees only the URL and the rule
    # set is largely decorative.
    echo "SecRequestBodyAccess On"
    echo "SecRequestBodyLimit 13107200"
    echo "SecRequestBodyNoFilesLimit 131072"
    # Anything over the limit is inspected as far as it goes and then passed.
    # Rejecting instead would turn every large media upload into a 413.
    echo "SecRequestBodyLimitAction ProcessPartial"
    # Record what matched. Without this there is no audit log at all on this
    # machine: Debian's modsecurity.conf is not shipped by the nginx connector
    # package, so nothing configures one.
    echo "SecAuditEngine RelevantOnly"
    echo "SecAuditLogParts ABIJDEFHZ"
    echo "SecAuditLogType Serial"
    echo "SecAuditLog ${CRS_AUDIT_LOG}"
    [[ -n "$setup" ]] && echo "Include ${setup}"
    if [[ "$mode" == "detect" ]]; then
      echo "SecAction \"id:900110,phase:1,nolog,pass,t:none,setvar:tx.inbound_anomaly_score_threshold=1000000,setvar:tx.outbound_anomaly_score_threshold=1000000\""
    else
      echo "SecAction \"id:900110,phase:1,nolog,pass,t:none,setvar:tx.inbound_anomaly_score_threshold=5,setvar:tx.outbound_anomaly_score_threshold=4\""
    fi
    echo "SecAction \"id:900000,phase:1,nolog,pass,t:none,setvar:tx.blocking_paranoia_level=1\""
    echo "Include ${rules}/*.conf"
    if [[ "$mode" == "detect" ]]; then
      # After the rules, so the score is final. 5 and 4 are the thresholds block
      # mode uses, so this reports exactly what block mode would have refused.
      echo "SecRule TX:ANOMALY_SCORE \"@ge 5\" \"id:1009001,phase:2,pass,log,auditlog,msg:'SPanel CRS detect: inbound score %{tx.anomaly_score}, block mode would have refused this request'\""
      echo "SecRule TX:OUTBOUND_ANOMALY_SCORE \"@ge 4\" \"id:1009002,phase:4,pass,log,auditlog,msg:'SPanel CRS detect: outbound score %{tx.outbound_anomaly_score}, block mode would have refused this response'\""
    fi
  } >"${CRS_CONF}.tmp"
  install -m 0644 -o root -g root "${CRS_CONF}.tmp" "$CRS_CONF"
  rm -f "${CRS_CONF}.tmp"
  printf '%s\n' "$mode" >"$CRS_MODE_FILE"
  chmod 0644 "$CRS_MODE_FILE"
}

set_waf_crs_mode() {
  local mode="$1"
  case "$mode" in
    off|detect|block) ;;
    *) deny "usage: waf-crs-mode <off|detect|block>" ;;
  esac
  if [[ "$mode" == "off" ]]; then
    rm -f "$CRS_CONF"
    printf 'off\n' >"$CRS_MODE_FILE"
    chmod 0644 "$CRS_MODE_FILE"
    echo "OWASP CRS disabled"
    return 0
  fi
  install_waf_crs >/dev/null
  write_crs_conf "$mode"
  echo "OWASP CRS mode: ${mode}"
}

nginx_memory_pss_mb() {
  # PSS, not RSS. nginx parses the rule set in the master and the workers fork,
  # so those pages are shared: summing RSS across processes counts them once per
  # worker and overstates the cost several times over. Reading smaps_rollup for
  # another user's processes needs root, which is why this lives in the helper.
  python3 - <<'PY' 2>/dev/null || echo 0
import os, re
pss = 0
for pid in os.listdir('/proc'):
    if not pid.isdigit():
        continue
    try:
        if open(f'/proc/{pid}/comm').read().strip() != 'nginx':
            continue
        roll = open(f'/proc/{pid}/smaps_rollup').read()
    except OSError:
        continue
    m = re.search(r'^Pss:\s+(\d+) kB', roll, re.M)
    if m:
        pss += int(m.group(1))
print(pss // 1024)
PY
}

waf_crs_status() {
  local mode="off"
  [[ -f "$CRS_MODE_FILE" ]] && mode="$(tr -d '[:space:]' <"$CRS_MODE_FILE")"
  echo "mode=${mode}"
  echo "nginx_pss_mb=$(nginx_memory_pss_mb)"
  echo "ram_available_mb=$(free -m | awk '/^Mem:/{print $7}')"
  echo "ram_total_mb=$(free -m | awk '/^Mem:/{print $2}')"
  echo "installed=$(crs_rules_dir >/dev/null && echo yes || echo no)"
  echo "conf=$([[ -f "$CRS_CONF" ]] && echo yes || echo no)"
  echo "rule_files=$( { crs_rules_dir >/dev/null && ls "$(crs_rules_dir)"/*.conf 2>/dev/null | wc -l; } || echo 0)"
  echo "sites_including=$(grep -lF "Include ${CRS_CONF}" /etc/nginx/modsec/sites/*.conf 2>/dev/null | wc -l)"
}

save_waf_custom_rules() {
  install -d -o root -g root -m 0755 /etc/nginx/modsec
  write_waf_default_rules
  local tmp
  tmp="$(mktemp)"
  cat >"$tmp"
  if file_has_nul "$tmp"; then
    rm -f "$tmp"
    deny "WAF rules cannot contain NUL bytes"
  fi
  if [[ $(wc -c <"$tmp") -gt 65536 ]]; then
    rm -f "$tmp"
    deny "WAF custom rules must be 64 KB or smaller"
  fi
  # Every site's rule file includes this one, so a rule nginx refuses would
  # fail the next reload for all of them. Keep the old file until nginx has
  # accepted the new one.
  local target=/etc/nginx/modsec/spanel-custom.conf backup=""
  if [[ -f "$target" ]]; then
    backup="${target}.bak.$(date +%s)"
    cp "$target" "$backup"
  fi
  install -m 0644 -o root -g root "$tmp" "$target"
  rm -f "$tmp"
  write_modsec_main_conf
  if ! nginx -t; then
    if [[ -n "$backup" ]]; then mv -f "$backup" "$target"; else : >"$target"; fi
    deny "Nginx rejected the WAF custom rules; the previous rules are still in place"
  fi
  rm -f "$backup" 2>/dev/null || true
  systemctl reload nginx
  echo "WAF custom rules saved"
}

DA_BACKUP_DIR="/home/admin/spanel_backups/da"
DA_IMPORT_UNIT="spanel-da-import"

start_da_import() {
  # Run the import as its own systemd unit rather than a thread inside
  # spanel-api. An import of a few GB takes minutes, and anything that restarts
  # the API during one used to kill it halfway and leave a half-created
  # account behind, with the job record - an in-memory dict - gone too.
  local archive="$1" force="$2"
  [[ "$archive" != *$'\n'* ]] || deny "invalid archive path"
  case "$archive" in
    "${DA_BACKUP_DIR}"/*) : ;;
    *) deny "archive must be inside ${DA_BACKUP_DIR}" ;;
  esac
  [[ "$archive" != *".."* ]] || deny "archive path may not contain .."
  [[ -f "$archive" ]] || deny "archive not found: $archive"
  case "$force" in
    force|noforce) : ;;
    *) deny "usage: da-import-start <archive> <force|noforce>" ;;
  esac
  if systemctl is-active --quiet "${DA_IMPORT_UNIT}.service"; then
    deny "an import is already running"
  fi
  systemctl reset-failed "${DA_IMPORT_UNIT}.service" >/dev/null 2>&1 || true
  systemd-run --unit="${DA_IMPORT_UNIT}" --collect \
    --uid=spanel --gid=spanel \
    -p WorkingDirectory="${APP_DIR}/backend" \
    -p EnvironmentFile="${APP_DIR}/backend/.env" \
    -p Environment=PYTHONPATH="${APP_DIR}/backend" \
    -p Environment=HOME="${APP_DIR}" \
    -p Environment=SPANEL_USE_HELPER=true \
    -p NoNewPrivileges=false \
    "${APP_DIR}/backend/.venv/bin/python" \
    "${APP_DIR}/backend/app/services/da_import_run.py" "$archive" "$force" >/dev/null \
    || deny "could not start the import unit"
  systemctl show "${DA_IMPORT_UNIT}.service" -p InvocationID --value
}

da_import_status() {
  # The unit is the job record. Nothing is held in the API's memory, so this
  # still answers after spanel-api has been restarted.
  local unit="${DA_IMPORT_UNIT}.service"
  echo "active=$(systemctl is-active "$unit" 2>/dev/null)"
  echo "result=$(systemctl show "$unit" -p Result --value 2>/dev/null)"
  echo "exit=$(systemctl show "$unit" -p ExecMainStatus --value 2>/dev/null)"
  echo "invocation=$(systemctl show "$unit" -p InvocationID --value 2>/dev/null)"
  echo "---log---"
  journalctl -u "$unit" --no-pager -n 200 -o cat 2>/dev/null \
    | grep -viE "CryptographyDeprecation|TripleDES|^ *\"(cipher|class)\":" | tail -60
}

ensure_da_backup_dir() {
  # The panel runs as spanel, and /home/admin is root:admin 0751 - spanel can
  # traverse it but cannot create anything in it. So on a server where this
  # directory does not already exist, every DirectAdmin import call died on
  # PermissionError: the upload, and the listing behind the page itself, both
  # mkdir here. The user saw "Internal server error" and an upload that went
  # nowhere, with no trace in the log.
  #
  # Root creates it and hands the group to spanel, matching how BACKUP_ROOT is
  # owned. Existing servers already have the directory and are unaffected.
  [[ -d /home/admin ]] || install -d -m 0755 -o root -g root /home/admin
  install -d -m 0750 -o root -g spanel /home/admin/spanel_backups
  install -d -m 0770 -o root -g spanel "$DA_BACKUP_DIR"
  echo "$DA_BACKUP_DIR"
}

delete_waf_site_rules() {
  # Deleting a website used to leave /etc/nginx/modsec/sites/<domain>.conf
  # behind for ever. Harmless to serve, but it hides real state: a rule fix
  # looks half-applied because stale files still carry the old text, and the
  # directory fills with names nobody hosts.
  local domain="$1" target loaded
  require_domain "$domain"
  target="/etc/nginx/modsec/sites/${domain}.conf"
  # A vhost still pointing at this file would make `nginx -t` fail on the next
  # reload and take every site on the box down with it. Never remove a file
  # something still references, whatever the caller believes.
  #
  # Ask nginx what it actually loads rather than grepping conf.d: the directory
  # is full of .conf.bak copies nginx never reads, and matching those refused
  # every legitimate cleanup.
  if ! loaded="$(nginx -T 2>/dev/null)"; then
    deny "refusing to delete WAF rules for ${domain}: nginx config could not be read"
  fi
  if grep -qF "modsecurity_rules_file ${target}" <<<"$loaded"; then
    deny "refusing to delete WAF rules for ${domain}: a vhost still references them"
  fi
  rm -f "$target" "${target}".bak.*
  echo "Removed WAF rules for ${domain}"
}

save_waf_site_rules() {
  local domain="$1" tmp target backup=""
  require_domain "$domain"
  install -d -o root -g root -m 0755 /etc/nginx/modsec /etc/nginx/modsec/sites
  write_modsec_base_conf
  tmp="$(mktemp)"
  cat >"$tmp"
  if file_has_nul "$tmp"; then
    rm -f "$tmp"
    deny "WAF rules cannot contain NUL bytes"
  fi
  if [[ $(wc -c <"$tmp") -gt 163840 ]]; then
    rm -f "$tmp"
    deny "WAF site rules must be 160 KB or smaller"
  fi
  target="/etc/nginx/modsec/sites/${domain}.conf"
  # The site file includes the global custom rules; Include on a missing file
  # fails nginx -t, so it must exist even when nobody has written a rule yet.
  [[ -f /etc/nginx/modsec/spanel-custom.conf ]] || install -m 0644 -o root -g root /dev/null /etc/nginx/modsec/spanel-custom.conf
  if [[ -f "$target" ]]; then
    backup="${target}.bak.$(date +%s)"
    cp "$target" "$backup"
  fi
  install -m 0644 -o root -g root "$tmp" "$target"
  rm -f "$tmp"
  if ! nginx -t; then
    if [[ -n "$backup" && -f "$backup" ]]; then
      mv -f "$backup" "$target"
    else
      rm -f "$target"
    fi
    deny "Nginx rejected WAF site rules"
  fi
  rm -f "$backup" 2>/dev/null || true
  systemctl reload nginx
  echo "WAF site rules saved: ${domain}"
}

install_waf_engine() {
  export DEBIAN_FRONTEND=noninteractive
  if ! pkg_installed libnginx-mod-http-modsecurity; then
    apt-get update --allow-releaseinfo-change
    apt-get install -y libnginx-mod-http-modsecurity modsecurity-crs libmodsecurity3 || \
      apt-get install -y libnginx-mod-http-modsecurity libmodsecurity3
  fi
  install -d -o root -g root -m 0755 /etc/nginx/modsec /etc/nginx/modsec/sites
  write_waf_default_rules
  touch /etc/nginx/modsec/spanel-custom.conf
  if [[ -f /etc/modsecurity/modsecurity.conf-recommended && ! -f /etc/modsecurity/modsecurity.conf ]]; then
    cp /etc/modsecurity/modsecurity.conf-recommended /etc/modsecurity/modsecurity.conf
  fi
  if [[ -f /etc/modsecurity/modsecurity.conf ]]; then
    sed -i -E 's/^SecRuleEngine .*/SecRuleEngine On/' /etc/modsecurity/modsecurity.conf
  fi
  if [[ -f /usr/share/nginx/modules-available/mod-http-modsecurity.conf ]]; then
    install -d /etc/nginx/modules-enabled
    ln -sfn /usr/share/nginx/modules-available/mod-http-modsecurity.conf /etc/nginx/modules-enabled/50-mod-http-modsecurity.conf
  fi
  write_modsec_main_conf
  write_http_flood_nginx_conf
  nginx -t
  systemctl reload nginx
  echo "WAF engine installed with SPanel lightweight WordPress/Laravel/PHP rules."
}

# clamd ships limits sized for mail attachments, not for a hosting panel's
# file manager. Two of them decide whether an upload is really examined:
#
#   StreamMaxLength - a hard refusal. An INSTREAM body over this is rejected
#                     mid-send, which the panel sees as a broken pipe.
#   MaxFileSize     - not a refusal at all. clamd answers OK on a larger file
#                     without reading it, so "clean" and "never looked" are
#                     indistinguishable from the outside. Padding a payload
#                     past the default 25 MB walked it straight through.
#   MaxScanSize     - total bytes examined per file, archives expanded. Left
#                     at twice MaxFileSize so a large archive is not silently
#                     truncated halfway.
#
# 256 MB covers the uploads a hosting customer actually makes - plugin bundles,
# theme archives, site backups - while staying well inside the clamd memory
# ceiling the memory guard sets (2048 MB floor).
CLAMD_CONF="/etc/clamav/clamd.conf"
CLAMD_MAX_FILE_SIZE="256M"
CLAMD_MAX_SCAN_SIZE="512M"

tune_clamd_limits() {
  [[ -f "$CLAMD_CONF" ]] || { echo "clamd.conf is not present; nothing to tune"; return 0; }

  local changed=0 key value
  for pair in "MaxFileSize ${CLAMD_MAX_FILE_SIZE}"               "MaxScanSize ${CLAMD_MAX_SCAN_SIZE}"               "StreamMaxLength ${CLAMD_MAX_FILE_SIZE}"; do
    key="${pair%% *}"
    value="${pair##* }"
    if grep -qE "^[[:space:]]*${key}[[:space:]]" "$CLAMD_CONF"; then
      # Already the value we want? Leave the file alone so an update does not
      # restart clamd for nothing.
      if grep -qE "^[[:space:]]*${key}[[:space:]]+${value}[[:space:]]*$" "$CLAMD_CONF"; then
        continue
      fi
      sed -i -E "s|^[[:space:]]*${key}[[:space:]].*$|${key} ${value}|" "$CLAMD_CONF"
    else
      printf '%s %s
' "$key" "$value" >>"$CLAMD_CONF"
    fi
    changed=1
  done

  if [[ "$changed" -eq 1 ]]; then
    if systemctl is-active --quiet clamav-daemon 2>/dev/null; then
      systemctl restart clamav-daemon || echo "WARNING: clamav-daemon did not restart" >&2
    fi
    echo "clamd limits set to MaxFileSize ${CLAMD_MAX_FILE_SIZE}, MaxScanSize ${CLAMD_MAX_SCAN_SIZE}, StreamMaxLength ${CLAMD_MAX_FILE_SIZE}"
  else
    echo "clamd limits already set"
  fi
}

# The engine is `clamscan` plus the signature database. The resident daemon is
# a separate decision, below.
#
# maldet - which is what every scheduled, on-demand and real-time scan actually
# runs - calls `clamscan` with both signature sets on the command line. It
# never opens clamd's socket. Installing the daemon alongside it therefore buys
# nothing and costs a second resident copy of the same ~1 GB of signatures.
#
# That cost was not theoretical. On a live 8 GB server, 16 OOM kills in 7 days:
#
#   Sep 18 22:13  clamd     1.56 GB       Sep 21 01:40  clamd     1.14 GB
#   Sep 18 22:18  clamscan  0.87 GB       Sep 21 01:40  clamscan  1.05 GB
#   Sep 18 22:18  nginx     0.69 GB       Sep 21 15:50  clamd     2.17 GB
#                                         Sep 21 15:50  nginx     0.71 GB
#
# clamd in 9 of the 16, twice taking nginx down with it. clamscan stayed at
# ~1 GB throughout - the size of the signature set, and unavoidable.
install_clamav_engine() {
  export DEBIAN_FRONTEND=noninteractive
  apt-get update --allow-releaseinfo-change
  if ! pkg_installed clamav; then
    apt-get install -y clamav
  fi
  # Triggers an initial signature database refresh in the background.
  freshclam >/dev/null 2>&1 || true
  echo "ClamAV engine installed (clamscan + signatures; no resident daemon)."
}

# The resident daemon, installed only when something scans one file at a time.
#
# Loading the signature set costs ~23 s and ~1 GB per invocation, measured. A
# batch scan pays that once for thousands of files and does not care. Scanning
# each upload pays it per file, which is why that feature - and only that
# feature - wants clamd.
install_clamav_daemon() {
  export DEBIAN_FRONTEND=noninteractive
  if ! pkg_installed clamav; then
    install_clamav_engine
  fi
  if ! pkg_installed clamav-daemon; then
    apt-get update --allow-releaseinfo-change
    apt-get install -y clamav-daemon || deny "could not install clamav-daemon"
  fi
  install -d -o clamav -g clamav -m 0755 /run/clamav 2>/dev/null || true
  systemctl enable --now clamav-daemon
  tune_clamd_limits
  # Give the new daemon the same ceiling the guard sets for an existing one,
  # so it cannot grow to the 2.17 GB that took nginx down twice.
  [[ -x /usr/local/sbin/spanel-memory-guard ]] && /usr/local/sbin/spanel-memory-guard >/dev/null 2>&1
  echo "clamav-daemon installed and running."
}

remove_clamav_daemon() {
  # Removing the daemon must never take the engine with it: maldet needs
  # `clamscan` and /var/lib/clamav, and a machine without maldet falls back to
  # `clamdscan`, which needs the daemon. Both are checked before anything is
  # removed.
  if ! pkg_installed clamav-daemon; then
    echo "clamav-daemon is not installed; nothing to remove."
    return 0
  fi
  if [[ ! -x "$MALDET_BIN" ]]; then
    deny "maldet is not installed, so scans would fall back to clamdscan and need this daemon"
  fi

  export DEBIAN_FRONTEND=noninteractive
  # Ask apt what it would do first. If the answer includes the engine, stop.
  local plan
  plan="$(apt-get -s remove clamav-daemon 2>/dev/null | grep -E '^Remv ' || true)"
  if grep -qE '^Remv (clamav|clamav-base|clamav-freshclam) ' <<<"$plan"; then
    deny "removing clamav-daemon here would also remove the scan engine; left alone"
  fi

  systemctl disable --now clamav-daemon 2>/dev/null || true
  systemctl disable --now clamav-daemon.socket 2>/dev/null || true
  apt-get remove -y clamav-daemon || deny "could not remove clamav-daemon"

  # Deliberately no autoremove: it decides for itself what else is unused and
  # has no way of knowing maldet calls clamscan.
  command -v clamscan >/dev/null 2>&1 || echo "WARNING: clamscan is gone; scanning will not work" >&2
  echo "clamav-daemon removed. The engine (clamscan + signatures) is untouched."
}

# --- fail2ban ---------------------------------------------------------------
#
# Optional. SSH on a public address collects a few hundred password attempts a
# day without anyone noticing: a live customer server showed 679 failed root
# logins in 24 hours, from six sources, with nothing in the way.
#
# Two things decide whether this works at all.
#
# **The ban action is pinned.** Debian's fail2ban picks one by probing the
# machine, and a server that once had ufw keeps 18 ufw-* chains in iptables
# long after the package is gone. Picked on that evidence, every ban would be
# handed to a firewall that is not running: the log says "Ban 1.2.3.4" and the
# address carries on connecting. iptables-multiport is named here so nothing
# is inferred.
#
# **The install proves a ban lands.** Writing config and starting a service
# says nothing about whether bans reach the kernel. install_fail2ban bans a
# documentation address, looks for it in iptables, and unbans it. If it is not
# there the install fails loudly rather than leaving a service that looks
# healthy and protects nothing.
#
# SPanel's own chain returns rather than accepts, so packets it allows fall
# through to fail2ban's chain further down INPUT. The two do not fight.
FAIL2BAN_JAIL_LOCAL=/etc/fail2ban/jail.local
# TEST-NET-1 (RFC 5737). Never routed, so banning it can inconvenience nobody.
FAIL2BAN_PROBE_IP=192.0.2.1

fail2ban_ssh_unit() {
  # Debian and Ubuntu call it ssh.service; the fail2ban default filter matches
  # _SYSTEMD_UNIT=sshd.service and therefore sees nothing on either. Both names
  # resolve - sshd.service is an alias - so ask systemd for the canonical Id,
  # which is what the journal records.
  local name
  for name in ssh sshd; do
    if [[ "$(systemctl show -p LoadState --value "$name" 2>/dev/null)" == "loaded" ]]; then
      systemctl show -p Id --value "$name" 2>/dev/null
      return 0
    fi
  done
  echo "sshd.service"
}

fail2ban_local_addresses() {
  # Never ban the machine itself. Loopback plus every global address it holds.
  {
    echo "127.0.0.1/8"
    echo "::1"
    ip -o addr show scope global 2>/dev/null | awk '{print $4}'
  } | sort -u | tr '\n' ' '
}

write_fail2ban_jail() {
  local ignore unit
  ignore="$(fail2ban_local_addresses)"
  unit="$(fail2ban_ssh_unit)"
  install -d -m 0755 /etc/fail2ban
  cat >"$FAIL2BAN_JAIL_LOCAL" <<EOF
# Managed by SPanel. Edits here are replaced when the addon is reinstalled.
[DEFAULT]
# Pinned, not detected. See the note in spanel-helper about ufw leftovers.
banaction = iptables-multiport
banaction_allports = iptables-allports
backend = systemd
ignoreip = ${ignore}
bantime = 1h
# An hour, not fail2ban's usual ten minutes. The stock window is sized for a
# fast brute force - fifty passwords a minute - and what actually knocks on a
# hosting server paces itself under that. Measured on a live panel: two hosts
# each reached exactly five attempts, spaced eight to fifteen minutes apart,
# and neither ever filled a ten-minute window:
#
#   36.140.150.164   01:54  02:02  02:12  02:22  02:33
#   185.240.215.110  01:54  02:01  02:16  02:32  02:32
#
# At an hour both are caught. The cost is that an admin who fumbles a password
# five times in an hour is locked out for one - and the jail only blocks port
# 22, so the panel is still there to release them.
findtime = 1h
maxretry = 5

[sshd]
enabled = true
port = ssh
# Named, not defaulted. The stock filter looks for sshd.service and Debian
# calls the unit ssh.service. The plus sign is a disjunction in fail2ban,
# so the _COMM branch keeps the filter sighted even where the unit name is
# wrong. No backticks in here: this heredoc is unquoted, so prose in it runs.
journalmatch = _SYSTEMD_UNIT=${unit} + _COMM=sshd
# A host that keeps coming back stays out for longer each time, up to a week.
bantime.increment = true
bantime.maxtime = 1w
EOF
  chmod 0644 "$FAIL2BAN_JAIL_LOCAL"
}

fail2ban_ban_reaches_the_kernel() {
  # Ban an unroutable address, look for it, unban it. The point is not whether
  # fail2ban says it banned something - it always does - but whether the rule
  # is in iptables afterwards.
  local found=1 saved
  fail2ban-client set sshd banip "$FAIL2BAN_PROBE_IP" >/dev/null 2>&1 || true
  sleep 1
  # Captured, not piped into grep -q: that exits on the first match, the
  # producer takes SIGPIPE, and under `set -o pipefail` the pipeline reports
  # 141 - a match read as a miss. Which here would fail an install that
  # actually worked.
  saved="$(iptables-save 2>/dev/null || true)"
  if [[ "$saved" == *"$FAIL2BAN_PROBE_IP"* ]]; then
    found=0
  fi
  fail2ban-client set sshd unbanip "$FAIL2BAN_PROBE_IP" >/dev/null 2>&1 || true
  return "$found"
}

fail2ban_filter_sees_the_journal() {
  # The other half of "is this actually protecting anything": a jail can ban on
  # command and still never notice an attack, if its journalmatch selects
  # nothing.
  #
  # The match has to be evaluated the way fail2ban evaluates it, and that is
  # not how journalctl reads the same string. In fail2ban a `+` between match
  # groups is a DISJUNCTION - "unit is this OR the process is called sshd" -
  # while `journalctl A B` ANDs them. Checking with journalctl's meaning
  # reports a blind filter on a machine whose filter sees everything, which is
  # how this function first got written and how it was wrong.
  #
  # So: either branch producing entries is enough. sshd on a live machine logs
  # constantly - accepted logins, disconnects, refusals - so both branches
  # silent means the match is wrong, not that the server is quiet.
  local unit
  unit="$(fail2ban_ssh_unit)"
  [[ -n "$(journalctl _SYSTEMD_UNIT="$unit" --since '24 hours ago' -q --no-pager 2>/dev/null | head -c 1)" ]] && return 0
  [[ -n "$(journalctl _COMM=sshd --since '24 hours ago' -q --no-pager 2>/dev/null | head -c 1)" ]] && return 0
  return 1
}

install_fail2ban() {
  export DEBIAN_FRONTEND=noninteractive
  if ! pkg_installed fail2ban; then
    apt-get update --allow-releaseinfo-change
    apt-get install -y fail2ban || deny "could not install fail2ban"
  fi
  write_fail2ban_jail
  systemctl enable fail2ban >/dev/null 2>&1 || true
  systemctl restart fail2ban || deny "fail2ban did not start"

  # Give it a moment to read the jail and open its socket.
  local waited=0
  while [[ $waited -lt 30 ]]; do
    fail2ban-client ping >/dev/null 2>&1 && break
    sleep 1
    waited=$((waited + 1))
  done
  fail2ban-client ping >/dev/null 2>&1 || deny "fail2ban is running but not answering its socket"

  fail2ban_ban_reaches_the_kernel     || deny "fail2ban is running but a test ban never reached iptables - check banaction in $FAIL2BAN_JAIL_LOCAL"

  fail2ban_filter_sees_the_journal     || deny "fail2ban is running but its sshd jail matches a journal unit with no entries ($(fail2ban_ssh_unit)) - it would never see a failed login"

  echo "fail2ban installed: sshd jail active, a test ban reached iptables, and the filter is reading $(fail2ban_ssh_unit)."
}

remove_fail2ban() {
  # Stop protecting, keep everything: the jail config, the ban database and
  # the package all stay, so turning the addon back on is instant and no
  # history is lost.
  if ! pkg_installed fail2ban; then
    echo "fail2ban is not installed; nothing to stop."
    return 0
  fi
  systemctl disable --now fail2ban >/dev/null 2>&1 || true
  echo "fail2ban stopped and disabled. Config and ban history kept."
}

# [Extracted to helper.d/20-dns.sh]

# [Extracted to helper.d/30-mail.sh]

fail2ban_status() {
  if ! pkg_installed fail2ban && ! command -v fail2ban-client >/dev/null 2>&1 && ! [[ -x /usr/bin/fail2ban-client ]]; then
    echo "installed=no"; echo "running=no"; echo "jails="; echo "banned=0"; echo "banaction="
    return 0
  fi
  echo "installed=yes"
  local is_running=no
  if systemctl is-active --quiet fail2ban 2>/dev/null || pgrep -f fail2ban-server >/dev/null 2>&1; then
    is_running=yes
  fi
  echo "running=${is_running}"
  local banact=""
  if [[ -f "$FAIL2BAN_JAIL_LOCAL" ]]; then
    banact="$(awk -F= '/^banaction[[:space:]]*=/ {gsub(/[ \t]/,"",$2); print $2; exit}' "$FAIL2BAN_JAIL_LOCAL" 2>/dev/null || true)"
  fi
  [[ -z "$banact" ]] && banact="iptables-multiport"
  echo "banaction=${banact}"

  local jails="" banned=0 total_failed=0 jail count fcount
  jails="$(fail2ban-client status 2>/dev/null | awk -F: '/Jail list/ {gsub(/[ \t]/,"",$2); print $2}' || true)"
  if [[ -z "$jails" && "$is_running" == "yes" ]]; then
    jails="sshd"
  fi
  echo "jails=${jails}"
  for jail in ${jails//,/ }; do
    count="$(fail2ban-client status "$jail" 2>/dev/null | awk -F: '/Currently banned/ {gsub(/[ \t]/,"",$2); print $2}' || true)"
    if [[ "$count" =~ ^[0-9]+$ ]]; then
      banned=$((banned + count))
    fi
    fcount="$(fail2ban-client status "$jail" 2>/dev/null | awk -F: '/Total failed/ {gsub(/[ \t]/,"",$2); print $2}' || true)"
    if [[ "$fcount" =~ ^[0-9]+$ ]]; then
      total_failed=$((total_failed + fcount))
    fi
  done
  echo "banned=${banned}"
  if [[ "$is_running" == "yes" ]]; then
    local saved_rules=""
    saved_rules="$(iptables-save 2>/dev/null || true)"
    if [[ "$saved_rules" == *"f2b-"* || "$saved_rules" == *"fail2ban"* ]] || fail2ban_ban_reaches_the_kernel; then
      echo "bans_reach_kernel=yes"
    else
      echo "bans_reach_kernel=no"
    fi
  else
    echo "bans_reach_kernel=no"
  fi
  echo "ssh_unit=$(fail2ban_ssh_unit || echo ssh.service)"
  if fail2ban_filter_sees_the_journal; then
    echo "filter_sees_journal=yes"
  else
    echo "filter_sees_journal=no"
  fi
  echo "total_failed=${total_failed}"
}

fail2ban_banned_list() {
  local jail
  for jail in ${1//,/ }; do
    fail2ban-client status "$jail" 2>/dev/null \
      | awk -F: '/Banned IP list/ {gsub(/^[ \t]+/,"",$2); print $2}' \
      | tr ' ' '\n' | grep -E '^[0-9a-fA-F:.]+$' || true
  done
}

# [Extracted to helper.d/50-maldet.sh]

# The PHP extensions the panel offers to install. Standard entries map to one
# apt package each (php<version>-<name>); "ioncube" is installed from the
# (Extracted to helper.d/10-php-runtime.sh)

waf_status() {
  echo "ModSecurity module:"
  if grep -qi modsecurity <<<"$(nginx -V 2>&1 || true)" || [[ -e /etc/nginx/modules-enabled/50-mod-http-modsecurity.conf ]]; then
    echo "  installed"
  else
    echo "  not installed"
  fi
  echo "Rules file:"
  [[ -f /etc/nginx/modsec/spanel-main.conf ]] && echo "  /etc/nginx/modsec/spanel-main.conf" || echo "  missing"
  echo "Default rules:"
  [[ -f /etc/nginx/modsec/spanel-default.conf ]] && echo "  /etc/nginx/modsec/spanel-default.conf" || echo "  missing"
  echo "Custom rules:"
  [[ -f /etc/nginx/modsec/spanel-custom.conf ]] && echo "  /etc/nginx/modsec/spanel-custom.conf" || echo "  missing"
  echo "Managed profile:"
  echo "  SPanel built-in lightweight WordPress/Laravel/PHP rules"
  echo "Timers:"
  systemctl list-timers apt-daily-upgrade.timer --no-pager 2>/dev/null || true
}

audit_log() {
  local quoted="" arg
  for arg in "$@"; do
    printf -v quoted '%s %q' "$quoted" "$arg"
  done
  if command -v logger >/dev/null 2>&1; then
    logger -t spanel-helper -- "cmd=${cmd:-unknown}${quoted}"
  fi
}

# (Extracted to helper.d/15-ssl.sh)

# ---- managed application runtimes ------------------------------------------
# A site app runs as a systemd unit whose name the panel never gets to choose:
# it is derived here from the site user and site root, so a caller cannot aim
# start/stop/logs at nginx, mariadb, or another tenant's unit.

ensure_proxy_upgrade_map() {
  # `map` only works at http level, so a proxied vhost needs this file to exist
  # before nginx will even load. The installer writes it too, but the panel must
  # not depend on the installer having run since the feature shipped: without it
  # the first proxy vhost fails `nginx -t` and gets rolled back.
  local target=/etc/nginx/conf.d/00-spanel-upgrade-map.conf
  grep -q '\$spanel_pp_microphone' "$target" 2>/dev/null && return 0
  local tmp="${target}.tmp.$$"
  cat >"$tmp" <<'NGINX'
map $http_upgrade $connection_upgrade {
    default upgrade;
    ''      close;
}

# Upstream-aware Permissions-Policy feature maps for proxied apps (Next.js / Node.js).
# Preserves SPanel's hardened defaults for omitted directives while honoring
# app-declared directives without emitting duplicate Permissions-Policy headers.
map $upstream_http_permissions_policy $spanel_pp_camera {
    default "camera=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>camera[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_microphone {
    default "microphone=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>microphone[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_geolocation {
    default "geolocation=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>geolocation[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_payment {
    default "payment=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>payment[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_usb {
    default "usb=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>usb[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_bluetooth {
    default "bluetooth=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>bluetooth[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_magnetometer {
    default "magnetometer=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>magnetometer[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_gyroscope {
    default "gyroscope=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>gyroscope[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
map $upstream_http_permissions_policy $spanel_pp_accelerometer {
    default "accelerometer=()";
    "~*(?:^|,)[ \t]*(?<spanel_pp_val>accelerometer[ \t]*=[ \t]*(?:\([A-Za-z0-9_:/.* \t\x22-]*\)|\*|self))[ \t]*(?:,|$)" $spanel_pp_val;
}
NGINX
  chown root:root "$tmp"
  chmod 0644 "$tmp"
  mv -f "$tmp" "$target"
}

require_app_name() {
  [[ "$1" =~ ^[a-z0-9]([a-z0-9_-]{0,30}[a-z0-9])?$ ]] || deny "invalid app name: $1"
}

app_unit_name() {
  local user="$1" name="$2"
  printf 'spanel-app-%s-%s' "$user" "$name"
}

app_env_file() {
  # Deliberately outside the customer's home. Inside it the file was reachable
  # through the file manager, went into every site backup, and the permission
  # hardening pass in update.sh handed ownership back to the site user on the
  # next update. Nothing but root needs to read it: systemd loads
  # EnvironmentFile before dropping privileges, and the docker CLI runs as root.
  local user="$1" name="$2"
  printf '%s/apps/%s-%s.env' "$SPANEL_DATA_DIR" "$user" "$name"
}

app_compose_file() {
  local user="$1" name="$2"
  printf '%s/apps/%s-%s.compose.yml' "$SPANEL_DATA_DIR" "$user" "$name"
}

write_app_compose_file() {
  # The panel generates this from the customer's imported file, so it should
  # never contain any of the keys below. Checking anyway means a bug in the
  # generator cannot quietly hand a container the whole host.
  local target="$1" line tmp
  install -d -o root -g root -m 0700 "${SPANEL_DATA_DIR}/apps"
  tmp="${target}.spanel-tmp"
  install -m 0600 -o root -g root /dev/null "$tmp"
  cat >"$tmp"
  if grep -Eq '^[[:space:]]*(privileged|network_mode|pid|ipc|userns_mode|devices|cgroup_parent|volumes_from|build|env_file):' "$tmp"; then
    rm -f "$tmp"
    deny "generated compose contains a forbidden key"
  fi
  if grep -Eq '^[[:space:]]*-[[:space:]]*"?/' "$tmp"; then
    rm -f "$tmp"
    deny "generated compose mounts a host path"
  fi
  # The long form of the same thing: the panel only ever writes tmpfs this way.
  if grep -Eq '^[[:space:]]*(type:[[:space:]]*"?bind|source:[[:space:]]*"?/)' "$tmp"; then
    rm -f "$tmp"
    deny "generated compose mounts a host path"
  fi
  grep -q '^services:' "$tmp" || { rm -f "$tmp"; deny "generated compose has no services"; }
  mv -f "$tmp" "$target"
  chown root:root "$target"
  chmod 0600 "$target"
}

is_compose_file_mount() {
  local src_base="$1" dst_base="$2" name
  for name in "$src_base" "$dst_base"; do
    case "$name" in
      *.conf|*.cnf|*.cfg|*.ini|*.yml|*.yaml|*.json|*.toml|*.env|*.sql|\
      *.js|*.mjs|*.cjs|*.ts|*.py|*.sh|*.html|*.css|*.xml|*.txt|*.pem|*.crt|*.key|\
      Caddyfile|Dockerfile|.env|.env.*)
        return 0
        ;;
    esac
  done
  return 1
}

scaffold_compose_file_safe() {
  local app_dir="$1" rel_path="$2" user="$3" kind="$4" has_backend="$5"
  local app_name
  app_name="$(basename "$app_dir")"
  python3 - "$HOME_ROOT" "$app_name" "$rel_path" "$user" "$SPANEL_SITES_GROUP" "$kind" "$has_backend" <<'PY'
import grp, os, pwd, stat, sys

home_root, app_name, rel_path, username, groupname, kind, has_backend = sys.argv[1:8]
pw = pwd.getpwnam(username)
try:
    gid = grp.getgrnam(groupname).gr_gid
except KeyError:
    gid = pw.pw_gid

parts = [p for p in rel_path.strip("/").split("/") if p]
if not parts or any(p in (".", "..") for p in parts):
    sys.exit(0)

dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
dfd = os.open(home_root, dir_flags)
try:
    for base_seg in (username, "apps", app_name):
        ndfd = os.open(base_seg, dir_flags, dir_fd=dfd)
        os.close(dfd)
        dfd = ndfd
    for seg in parts[:-1]:
        try:
            st_pre = os.lstat(seg, dir_fd=dfd)
            if stat.S_ISLNK(st_pre.st_mode):
                sys.stderr.write(f"refusing symlink in compose bind path: {rel_path}\n")
                sys.exit(1)
        except FileNotFoundError:
            os.mkdir(seg, 0o750, dir_fd=dfd)
        ndfd = os.open(seg, dir_flags, dir_fd=dfd)
        st = os.fstat(ndfd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid not in (0, pw.pw_uid):
            os.close(ndfd)
            sys.stderr.write(f"unsafe directory owner in compose bind path: {rel_path}\n")
            sys.exit(1)
        os.fchown(ndfd, pw.pw_uid, gid)
        os.fchmod(ndfd, 0o750)
        os.close(dfd)
        dfd = ndfd

    leaf = parts[-1]
    # Recover cleanly if an earlier deploy accidentally created an empty directory
    # where a file bind mount (like nginx.conf) belongs.
    try:
        st = os.lstat(leaf, dir_fd=dfd)
        if stat.S_ISLNK(st.st_mode):
            sys.stderr.write(f"refusing symlink at compose file mount: {rel_path}\n")
            sys.exit(1)
        if stat.S_ISDIR(st.st_mode):
            try:
                os.rmdir(leaf, dir_fd=dfd)
            except OSError:
                # Non-empty directory: do not touch user data.
                sys.exit(0)
        else:
            # Already a regular file: leave untouched.
            sys.exit(0)
    except FileNotFoundError:
        pass

    if kind == "nginx_default":
        proxy_block = ""
        if has_backend == "1":
            proxy_block = """
    location /api/ {
        proxy_pass http://backend:4000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 60s;
    }

    location /sso/ {
        proxy_pass http://backend:4000;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
    }

    location = /health {
        proxy_pass http://backend:4000;
        access_log off;
    }

    location /socket.io/ {
        proxy_pass http://backend:4000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection "upgrade";
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
    }
"""
        content = f"""server {{
    listen 8080;
    server_name _;
    root /usr/share/nginx/html;
    index index.html;

    location ~ /\\.(?!well-known) {{
        deny all;
        return 404;
    }}
{proxy_block}
    location / {{
        try_files $uri $uri/ /index.html;
    }}
}}
"""
    elif kind == "index_html":
        content = """<!doctype html>
<html lang="en">
<head><meta charset="utf-8"><title>SPanel Docker App Ready</title></head>
<body style="font-family:system-ui,sans-serif;max-width:640px;margin:4rem auto;padding:0 1rem;color:#0f172a">
  <h1>SPanel Application Ready</h1>
  <p>Upload your frontend build into <code>public_html/</code> (via the <strong>Files</strong> button on your Docker app card) to replace this page.</p>
</body>
</html>
"""
    else:
        content = ""

    fd = os.open(leaf, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=dfd)
    try:
        os.write(fd, content.encode("utf-8"))
        os.fchown(fd, pw.pw_uid, gid)
        os.fchmod(fd, 0o644)
    finally:
        os.close(fd)
finally:
    os.close(dfd)
PY
}

ensure_compose_bind_dir_safe() {
  local user="$1" app_name="$2" rel_path="$3"
  python3 - "$HOME_ROOT" "$user" "$app_name" "$rel_path" "$SPANEL_SITES_GROUP" <<'PY'
import grp, os, pwd, stat, sys

home_root, username, app_name, rel_path, groupname = sys.argv[1:6]
pw = pwd.getpwnam(username)
try:
    gid = grp.getgrnam(groupname).gr_gid
except KeyError:
    gid = pw.pw_gid

parts = [p for p in rel_path.strip("/").split("/") if p]
if any(p in (".", "..") for p in parts):
    sys.stderr.write(f"unsafe compose bind path: {rel_path}\n")
    sys.exit(1)

dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
dfd = os.open(home_root, dir_flags)
try:
    for base_seg in (username, "apps", app_name):
        ndfd = os.open(base_seg, dir_flags, dir_fd=dfd)
        os.close(dfd)
        dfd = ndfd
    for seg in parts:
        created = False
        try:
            st_pre = os.lstat(seg, dir_fd=dfd)
            if stat.S_ISLNK(st_pre.st_mode):
                sys.stderr.write(f"refusing symlink in compose bind mount: {rel_path}\n")
                sys.exit(1)
            if not stat.S_ISDIR(st_pre.st_mode):
                # Existing regular file at bind source: leave untouched.
                sys.exit(0)
        except FileNotFoundError:
            os.mkdir(seg, 0o750, dir_fd=dfd)
            created = True
        ndfd = os.open(seg, dir_flags, dir_fd=dfd)
        st = os.fstat(ndfd)
        if not stat.S_ISDIR(st.st_mode) or st.st_uid not in (0, pw.pw_uid):
            os.close(ndfd)
            sys.stderr.write(f"unsafe owner on compose bind directory: {rel_path}\n")
            sys.exit(1)
        if created or st.st_uid == 0:
            os.fchown(ndfd, pw.pw_uid, gid)
            os.fchmod(ndfd, 0o750)
        os.close(dfd)
        dfd = ndfd
finally:
    os.close(dfd)
PY
}

verify_compose_bind_mounts() {
  local compose_file="$1" user="$2" app_name="$3"
  python3 - "$HOME_ROOT" "$compose_file" "$user" "$app_name" <<'PY'
import os, pwd, stat, sys

home_root, compose_file, username, app_name = sys.argv[1:5]
pw = pwd.getpwnam(username)
dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

sources = []
with open(compose_file, "r", encoding="utf-8") as fh:
    for raw in fh:
        line = raw.lstrip()
        if not line.startswith("- ./") and not line.startswith("- .:/"):
            continue
        if ":/" not in line:
            continue
        src = line[2:].split(":", 1)[0].strip()
        if src == ".":
            sources.append("")
            continue
        if src.startswith("./"):
            src = src[2:]
        if src.startswith("/") or ".." in src.split("/"):
            sys.stderr.write(f"forbidden compose bind source: {src}\n")
            sys.exit(1)
        sources.append(src)

base_fd = os.open(home_root, dir_flags)
try:
    for base_seg in (username, "apps", app_name):
        nfd = os.open(base_seg, dir_flags, dir_fd=base_fd)
        os.close(base_fd)
        base_fd = nfd
    st_app = os.fstat(base_fd)
    if st_app.st_uid not in (0, pw.pw_uid):
        sys.stderr.write("app directory has unexpected owner\n")
        sys.exit(1)

    for src in sources:
        parts = [p for p in src.strip("/").split("/") if p]
        if not parts:
            continue
        cur_fd = os.dup(base_fd)
        try:
            for idx, seg in enumerate(parts):
                try:
                    st = os.lstat(seg, dir_fd=cur_fd)
                except FileNotFoundError:
                    break
                if stat.S_ISLNK(st.st_mode):
                    sys.stderr.write(f"refusing symlink in compose bind mount: ./{src}\n")
                    sys.exit(1)
                if idx < len(parts) - 1:
                    if not stat.S_ISDIR(st.st_mode):
                        sys.stderr.write(f"non-directory parent in compose bind mount: ./{src}\n")
                        sys.exit(1)
                    nfd = os.open(seg, dir_flags, dir_fd=cur_fd)
                    os.close(cur_fd)
                    cur_fd = nfd
        finally:
            os.close(cur_fd)
finally:
    os.close(base_fd)
PY
}

ensure_compose_bind_dirs() {
  local compose_file="$1" user="$2" app_dir="$3" line source rest dest src_base dst_base has_backend="0" app_name
  app_name="$(basename "$app_dir")"
  # Fail closed if any existing bind source traverses a symlink inside $app_dir.
  verify_compose_bind_mounts "$compose_file" "$user" "$app_name"
  if grep -Eq '^[[:space:]]{2}backend:[[:space:]]*$' "$compose_file" 2>/dev/null; then
    has_backend="1"
  fi
  while IFS= read -r line; do
    line="${line#"${line%%[![:space:]]*}"}"
    [[ "$line" == "- ./"*":/"* ]] || continue
    source="${line#- ./}"
    rest="${source#*:}"
    source="${source%%:*}"
    dest="${rest%%:*}"
    [[ -n "$source" && "$source" != *".."* && "$source" != /* ]] || continue
    src_base="$(basename "$source")"
    dst_base="$(basename "$dest")"

    if is_compose_file_mount "$src_base" "$dst_base"; then
      if [[ "$dst_base" == "default.conf" || "$src_base" == "nginx.conf" ]]; then
        scaffold_compose_file_safe "$app_dir" "$source" "$user" "nginx_default" "$has_backend"
      else
        scaffold_compose_file_safe "$app_dir" "$source" "$user" "empty" "$has_backend"
      fi
      continue
    fi

    ensure_compose_bind_dir_safe "$user" "$app_name" "$source"
    if [[ "$source" == "public_html" ]]; then
      scaffold_compose_file_safe "$app_dir" "public_html/index.html" "$user" "index_html" "$has_backend"
    fi
  done < "$compose_file"
}

write_compose_app_unit() {
  local unit_path="$1" app_label="$2" user="$3" app_dir="$4" compose_file="$5" project="$6"
  local identifier
  identifier="$(basename "$unit_path" .service)"
  # Runs as root because it drives the Docker socket. Every container inside the
  # generated file is capped, capability-stripped and published on loopback only.
  # ExecStartPre verifies no relative bind mount traverses a symlink before up.
  cat >"$unit_path" <<UNIT
[Unit]
Description=SPanel compose application ${app_label} (${user})
After=network-online.target docker.service
Requires=docker.service

[Service]
Type=exec
WorkingDirectory=${app_dir}
ExecStartPre=-/usr/bin/docker compose -f ${compose_file} --project-directory ${app_dir} -p ${project} down --remove-orphans
ExecStartPre=/usr/bin/env SUDO_USER=root /usr/local/sbin/spanel-helper site-app-verify-binds ${user} ${app_label}
ExecStart=/usr/bin/docker compose -f ${compose_file} --project-directory ${app_dir} -p ${project} up --remove-orphans
ExecStop=/usr/bin/docker compose -f ${compose_file} --project-directory ${app_dir} -p ${project} down
Restart=always
RestartSec=5
TimeoutStartSec=600
StandardOutput=journal
StandardError=journal
SyslogIdentifier=${identifier}

[Install]
WantedBy=multi-user.target
UNIT
}

app_container_name() {
  local user="$1" name="$2"
  printf 'spanel-%s-%s' "$user" "$name"
}

app_directory() {
  # Apps live side by side under the owner's home, one directory each. The
  # customer's SFTP is chrooted to that home, so they can upload code without
  # the app being tied to any website.
  local user="$1" name="$2"
  printf '%s/%s/apps/%s' "$HOME_ROOT" "$user" "$name"
}

laravel_worker_unit_base() {
  local user="$1" site_root="$2" root_target site_hash
  require_linux_user "$user"
  root_target=$(require_managed_path "$site_root" "$user")
  site_hash=$(printf '%s' "$root_target" | sha256sum | awk '{print substr($1, 1, 12)}')
  printf 'spanel-laravel-%s-%s' "$user" "$site_hash"
}

verify_laravel_app_artisan() {
  local user="$1" expected_uid="$2" root_target="$3" app_target="$4"
  python3 - "$HOME_ROOT" "$user" "$expected_uid" "$root_target" "$app_target" <<'PY'
import os
import stat
import sys

home_root, user, expected_uid_raw, root_target, app_target = sys.argv[1:6]
expected_uid = int(expected_uid_raw)
base = os.path.normpath(os.path.join(home_root, user))
root = os.path.normpath(root_target)
app = os.path.normpath(app_target)

if os.path.dirname(root) not in (base, os.path.join(base, "apps")):
    raise SystemExit("invalid site root")
if app != root and not app.startswith(root + os.sep):
    raise SystemExit("laravel app directory outside site root")

rel = os.path.relpath(app, base)
if rel.startswith("..") or rel == ".":
    raise SystemExit("laravel app directory outside user home")

parts = [p for p in rel.split(os.sep) if p]
base_fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
cur_fd = base_fd
try:
    for part in parts:
        nxt = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
        if cur_fd != base_fd:
            os.close(cur_fd)
        cur_fd = nxt
    st = os.lstat("artisan", dir_fd=cur_fd)
    if not stat.S_ISREG(st.st_mode):
        raise SystemExit("artisan must be a regular file (symlinks refused)")
    if st.st_uid != expected_uid:
        raise SystemExit(f"artisan is not owned by {user} (uid={st.st_uid})")
except FileNotFoundError:
    raise SystemExit(f"artisan not found in {app}")
finally:
    try:
        if cur_fd != base_fd:
            os.close(cur_fd)
    finally:
        os.close(base_fd)
PY
}

delete_laravel_worker_units() {
  local user="$1" site_root="$2" base unit_file i
  base="$(laravel_worker_unit_base "$user" "$site_root")" || return 0
  unit_file="${SYSTEMD_UNIT_DIR}/${base}@.service"
  for i in 1 2 3 4 5 6 7 8; do
    systemctl disable --now "${base}@${i}.service" >/dev/null 2>&1 || true
  done
  if [[ -f "$unit_file" ]]; then
    rm -f -- "$unit_file"
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
}

delete_laravel_worker_units_for_user() {
  local user="$1" unit_file unit_base i removed=0
  require_linux_user "$user"
  shopt -s nullglob
  for unit_file in "${SYSTEMD_UNIT_DIR}/spanel-laravel-${user}-"*@.service; do
    [[ -f "$unit_file" ]] || continue
    unit_base="$(basename "$unit_file" "@.service")"
    for i in 1 2 3 4 5 6 7 8; do
      systemctl disable --now "${unit_base}@${i}.service" >/dev/null 2>&1 || true
    done
    rm -f -- "$unit_file"
    removed=1
  done
  shopt -u nullglob
  if (( removed == 1 )); then
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
}

sync_laravel_worker_unit() {
  local user="$1" site_root="$2" app_dir="$3" php_ver="$4"
  local workers="$5" queue_name="$6" tries="$7" timeout_sec="$8" memory_mb="$9" enabled_flag="${10}"
  local restart_mode="${11:-always}"
  local uid root_target app_target php_bin base unit_file tmp_file open_basedir mem_cap i
  local unit_unchanged=0 all_running=1 extra_active=0

  require_linux_user "$user"
  uid="$(id -u "$user" 2>/dev/null)" || deny "panel Linux user does not exist: $user"
  [[ "$uid" =~ ^[0-9]+$ && "$uid" -ge 1000 ]] || deny "refusing privileged uid for laravel worker: $uid"
  root_target="$(require_managed_path "$site_root" "$user")"
  app_target="$(require_bound_managed_path "$user" "$root_target" "$app_dir")"
  require_php_version "$php_ver"
  [[ "$workers" =~ ^[1-8]$ ]] || deny "invalid worker count: $workers"
  [[ "$queue_name" =~ ^[A-Za-z0-9_,-]{1,120}$ ]] || deny "invalid queue name: $queue_name"
  [[ "$tries" =~ ^([1-9]|10)$ ]] || deny "invalid tries count: $tries"
  [[ "$timeout_sec" =~ ^[0-9]{2,4}$ ]] && (( 10#$timeout_sec >= 15 && 10#$timeout_sec <= 3600 )) \
    || deny "invalid worker timeout: $timeout_sec"
  [[ "$memory_mb" =~ ^[0-9]{2,4}$ ]] && (( 10#$memory_mb >= 64 && 10#$memory_mb <= 1024 )) \
    || deny "invalid worker memory limit: $memory_mb"
  [[ "$enabled_flag" == "0" || "$enabled_flag" == "1" ]] || deny "invalid enabled flag: $enabled_flag"

  if [[ "$enabled_flag" == "0" ]]; then
    delete_laravel_worker_units "$user" "$root_target"
    echo "status=stopped"
    echo "active_workers=0"
    return 0
  fi

  php_bin="$(command -v "php${php_ver}" || true)"
  [[ -n "$php_bin" ]] || deny "PHP CLI is not installed: php${php_ver}"
  verify_laravel_app_artisan "$user" "$uid" "$root_target" "$app_target"

  install -d -o "$user" -g "$user" -m 0700 "/var/lib/php/sessions/${user}" "/var/lib/php/uploads/${user}"
  install -d -o root -g root -m 0755 "$SYSTEMD_UNIT_DIR"

  open_basedir="$(site_open_basedir "$user"):/usr/local/bin:/usr/share/composer:/run/mysqld:/var/run/mysqld:/etc/ssl/certs:/usr/share/ca-certificates:/dev"
  base="$(laravel_worker_unit_base "$user" "$root_target")"
  unit_file="${SYSTEMD_UNIT_DIR}/${base}@.service"
  tmp_file="${unit_file}.spanel-tmp-$$"
  mem_cap=$(( 10#$memory_mb + 64 ))

  cat >"$tmp_file" <<UNIT
[Unit]
Description=SPanel Laravel Queue Worker (%i) for ${user} (${root_target})
After=network.target mariadb.service redis-server.service

[Service]
Type=simple
User=${user}
Group=${user}
Slice=user-${uid}.slice
WorkingDirectory=${app_target}
UMask=0027
Environment=HOME=${HOME_ROOT}/${user}
Environment=APP_RUNNING_IN_CONSOLE=true
ExecStart=${php_bin} -d open_basedir=${open_basedir} ${app_target}/artisan queue:work --queue=${queue_name} --tries=${tries} --timeout=${timeout_sec} --memory=${memory_mb} --sleep=3 --no-interaction
Restart=always
RestartSec=5
TimeoutStopSec=30
MemoryAccounting=yes
MemoryMax=${mem_cap}M
TasksMax=64
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=tmpfs
BindReadOnlyPaths=${HOME_ROOT}/${user}
ReadWritePaths=${app_target} /var/lib/php/sessions/${user} /var/lib/php/uploads/${user}
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
RestrictNamespaces=yes
LockPersonality=yes
StandardOutput=journal
StandardError=journal
SyslogIdentifier=${base}

[Install]
WantedBy=multi-user.target
UNIT
  chown root:root "$tmp_file"
  chmod 0644 "$tmp_file"
  if [[ -f "$unit_file" ]] && cmp -s "$tmp_file" "$unit_file"; then
    unit_unchanged=1
    rm -f -- "$tmp_file"
  else
    mv -f -- "$tmp_file" "$unit_file"
  fi

  if [[ "$restart_mode" == "if-changed" && "$unit_unchanged" -eq 1 ]]; then
    for (( i = 1; i <= 10#$workers; i++ )); do
      if ! systemctl is-active --quiet "${base}@${i}.service" 2>/dev/null; then
        all_running=0
        break
      fi
    done
    for (( i = 10#$workers + 1; i <= 8; i++ )); do
      if systemctl is-active --quiet "${base}@${i}.service" 2>/dev/null; then
        extra_active=1
        break
      fi
    done
    if (( all_running == 1 && extra_active == 0 )); then
      echo "status=running"
      echo "unit=${base}@.service"
      echo "active_workers=${workers}"
      echo "unchanged=1"
      return 0
    fi
  fi

  systemctl daemon-reload
  for (( i = 1; i <= 10#$workers; i++ )); do
    systemctl enable "${base}@${i}.service" >/dev/null 2>&1 || true
    systemctl restart "${base}@${i}.service"
  done
  for (( i = 10#$workers + 1; i <= 8; i++ )); do
    systemctl disable --now "${base}@${i}.service" >/dev/null 2>&1 || true
  done

  echo "status=running"
  echo "unit=${base}@.service"
  echo "active_workers=${workers}"
}

status_laravel_worker_unit() {
  local user="$1" site_root="$2" base unit_file i
  local unit_present=0 enabled_count=0 active_count=0 failed_count=0 state="inactive"
  base="$(laravel_worker_unit_base "$user" "$site_root")"
  unit_file="${SYSTEMD_UNIT_DIR}/${base}@.service"
  if [[ -f "$unit_file" ]]; then
    unit_present=1
    for i in 1 2 3 4 5 6 7 8; do
      if systemctl is-enabled --quiet "${base}@${i}.service" 2>/dev/null; then
        enabled_count=$((enabled_count + 1))
      fi
      if systemctl is-active --quiet "${base}@${i}.service" 2>/dev/null; then
        active_count=$((active_count + 1))
      elif systemctl is-failed --quiet "${base}@${i}.service" 2>/dev/null; then
        failed_count=$((failed_count + 1))
      fi
    done
    if (( active_count > 0 && failed_count == 0 )); then
      state="active"
    elif (( active_count > 0 && failed_count > 0 )); then
      state="degraded"
    elif (( failed_count > 0 )); then
      state="failed"
    elif (( enabled_count > 0 )); then
      state="starting"
    fi
  fi
  echo "unit_present=${unit_present}"
  echo "enabled=$(( enabled_count > 0 || active_count > 0 ? 1 : 0 ))"
  echo "configured_workers=${enabled_count}"
  echo "active_workers=${active_count}"
  echo "failed_workers=${failed_count}"
  echo "state=${state}"
}

nodejs_worker_unit_base() {
  local user="$1" site_root="$2" root_target site_hash
  require_linux_user "$user"
  root_target=$(require_managed_path "$site_root" "$user")
  site_hash=$(printf '%s' "$root_target" | sha256sum | awk '{print substr($1, 1, 12)}')
  printf 'spanel-nodejs-%s-%s' "$user" "$site_hash"
}

nodejs_env_file() {
  local base="$1"
  printf '%s/nodejs/%s.env' "${SPANEL_DATA_DIR:-/var/lib/spanel}" "$base"
}

copy_site_env_as_user() {
  local user="$1" app_target="$2" dest="$3" data_dir tmp_dest raw line trimmed key_name
  data_dir="${SPANEL_DATA_DIR:-/var/lib/spanel}/nodejs"
  install -d -o root -g root -m 0700 "$data_dir"
  tmp_dest="${dest}.spanel-tmp-$$"
  install -m 0600 -o root -g root /dev/null "$tmp_dest"
  raw="$(runuser -u "$user" -- head -c 65536 -- "${app_target}/.env" 2>/dev/null || true)"
  if [[ -n "$raw" ]]; then
    while IFS= read -r line || [[ -n "$line" ]]; do
      line="${line%$'\r'}"
      trimmed="${line#"${line%%[![:space:]]*}"}"
      [[ -z "$trimmed" || "$trimmed" == \#* ]] && continue
      if [[ "$trimmed" == export[[:space:]]* ]]; then
        trimmed="${trimmed#export}"
        trimmed="${trimmed#"${trimmed%%[![:space:]]*}"}"
      fi
      [[ "$trimmed" =~ ^[A-Za-z_][A-Za-z0-9_]*= ]] || continue
      key_name="${trimmed%%=*}"
      case "$key_name" in
        PORT|HOST|NODE_ENV|PATH|HOME|npm_config_cache) continue ;;
      esac
      printf '%s\n' "$trimmed" >>"$tmp_dest"
    done <<<"$raw"
  fi
  chown root:root "$tmp_dest"
  chmod 0600 "$tmp_dest"
  if [[ -f "$dest" ]] && cmp -s "$tmp_dest" "$dest"; then
    rm -f -- "$tmp_dest"
    return 1
  fi
  mv -f -- "$tmp_dest" "$dest"
  return 0
}

# File repairs only, as the site user. npm install and npm run build are the
# tenant's code (lifecycle scripts, the build script) and run from the API
# through terminal-exec: /home jail, timeout, the user's slice. Running them
# here as well, with a bare runuser, gave a build script a second, unjailed
# run it could tell apart from the jailed one and wait for.
prepare_nodejs_app_as_user() {
  local user="$1" app_target="$2" bin_dir="$3"
  local bin_entry first_line repaired=0
  [[ -f "${app_target}/package.json" && -x "${bin_dir}/npm" ]] || return 1

  # 1. Repair or remove broken zip-extracted symlink stubs in node_modules/.bin
  # (extract_zip writes zip symlink entries as regular 0644 files containing "../<pkg>/.../bin/<cli>").
  if [[ -d "${app_target}/node_modules/.bin" ]]; then
    for bin_entry in "${app_target}/node_modules/.bin"/*; do
      [[ -e "$bin_entry" || -L "$bin_entry" ]] || continue
      if [[ -f "$bin_entry" && ! -L "$bin_entry" ]]; then
        first_line="$(runuser -u "$user" -- head -n 1 -- "$bin_entry" 2>/dev/null || true)"
        first_line="${first_line%$'\r'}"
        if [[ "$first_line" == ../* && "$first_line" != '#!'* ]]; then
          if [[ "$first_line" =~ ^\.\./[A-Za-z0-9._/@-]+$ ]] && runuser -u "$user" -- test -f "${app_target}/node_modules/.bin/${first_line}"; then
            runuser -u "$user" -- ln -snf -- "$first_line" "$bin_entry" >/dev/null 2>&1 || true
            runuser -u "$user" -- chmod u+x,go+rx -- "${app_target}/node_modules/.bin/${first_line}" >/dev/null 2>&1 || true
            repaired=1
          else
            runuser -u "$user" -- rm -f -- "$bin_entry" >/dev/null 2>&1 || true
            repaired=1
          fi
        fi
      fi
    done
  fi

  # 2. Restore execute bit on node_modules/.bin and symlink target scripts (stripped by archive extraction)
  if [[ -d "${app_target}/node_modules/.bin" ]]; then
    runuser -u "$user" -- chmod -R u+x,go+rx -- "${app_target}/node_modules/.bin" >/dev/null 2>&1 || true
    runuser -u "$user" -- find -L "${app_target}/node_modules/.bin" -maxdepth 1 -type f -exec chmod u+x,go+rx -- {} + >/dev/null 2>&1 || true
  fi
  if [[ -d "${app_target}/node_modules/next/dist/bin" ]]; then
    runuser -u "$user" -- chmod -R u+x,go+rx -- "${app_target}/node_modules/next/dist/bin" >/dev/null 2>&1 || true
  fi
  (( repaired == 1 )) && return 0
  return 1
}

resolve_or_install_node_bin_dir() {
  local major="$1" dir=""
  require_node_major "$major"
  dir="$(resolve_node_bin_dir "$major" 2>/dev/null)" || return 1
  printf '%s' "$dir"
  return 0
}

delete_nodejs_worker_units() {
  local user="$1" site_root="$2" base unit_file env_file
  base="$(nodejs_worker_unit_base "$user" "$site_root")" || return 0
  unit_file="${SYSTEMD_UNIT_DIR}/${base}.service"
  env_file="$(nodejs_env_file "$base")"
  systemctl disable --now "${base}.service" >/dev/null 2>&1 || true
  rm -f -- "$env_file"
  if [[ -f "$unit_file" ]]; then
    rm -f -- "$unit_file"
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
}

delete_nodejs_worker_units_for_user() {
  local user="$1" unit_file unit_name base_name removed=0
  require_linux_user "$user"
  shopt -s nullglob
  for unit_file in "${SYSTEMD_UNIT_DIR}/spanel-nodejs-${user}-"*.service; do
    [[ -f "$unit_file" ]] || continue
    unit_name="$(basename "$unit_file")"
    base_name="${unit_name%.service}"
    systemctl disable --now "$unit_name" >/dev/null 2>&1 || true
    rm -f -- "$unit_file" "$(nodejs_env_file "$base_name")"
    removed=1
  done
  shopt -u nullglob
  if (( removed == 1 )); then
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
}

sync_nodejs_worker_unit() {
  local user="$1" site_root="$2" app_dir="$3" node_major="$4"
  local port="$5" memory_mb="$6" start_mode="$7" start_arg="$8" node_env="$9" enabled_flag="${10}"
  local restart_mode="${11:-always}"
  local uid root_target app_target bin_dir exec_start base unit_file env_file tmp_file
  local env_changed=1 unit_changed=1 prep_changed=0

  require_linux_user "$user"
  uid="$(id -u "$user" 2>/dev/null)" || deny "panel Linux user does not exist: $user"
  [[ "$uid" =~ ^[0-9]+$ && "$uid" -ge 1000 ]] || deny "refusing privileged uid for nodejs worker: $uid"
  root_target="$(require_managed_path "$site_root" "$user")"
  app_target="$(require_bound_managed_path "$user" "$root_target" "$app_dir")"
  require_node_major "$node_major"
  require_app_port "$port"
  require_app_memory "$memory_mb"
  is_in "$start_mode" node npm npx yarn || deny "invalid nodejs start mode: $start_mode"
  [[ "$start_arg" =~ ^[A-Za-z0-9._:@/-]{1,120}$ ]] || deny "invalid nodejs start argument: $start_arg"
  case "$start_arg" in
    -*|*..*) deny "unsafe nodejs start argument: $start_arg" ;;
  esac
  is_in "$node_env" production development staging test || deny "invalid NODE_ENV: $node_env"
  [[ "$enabled_flag" == "0" || "$enabled_flag" == "1" ]] || deny "invalid enabled flag: $enabled_flag"

  base="$(nodejs_worker_unit_base "$user" "$root_target")"
  unit_file="${SYSTEMD_UNIT_DIR}/${base}.service"
  env_file="$(nodejs_env_file "$base")"

  if [[ "$enabled_flag" == "0" ]]; then
    systemctl disable --now "${base}.service" >/dev/null 2>&1 || true
    echo "status=stopped"
    echo "unit=${base}.service"
    echo "port=${port}"
    return 0
  fi

  bin_dir="$(resolve_or_install_node_bin_dir "$node_major")" \
    || deny "Node ${node_major} is not installed; run node-install ${node_major} first"

  case "$start_mode" in
    node) exec_start="${bin_dir}/node ${start_arg}" ;;
    npm)  exec_start="${bin_dir}/npm run --silent ${start_arg}" ;;
    npx)  exec_start="${bin_dir}/npx --yes ${start_arg}" ;;
    yarn)
      if [[ -x "${bin_dir}/yarn" ]]; then
        exec_start="${bin_dir}/yarn ${start_arg}"
      elif [[ -x /usr/local/bin/yarn ]]; then
        exec_start="/usr/local/bin/yarn ${start_arg}"
      elif [[ -x /usr/bin/yarn ]]; then
        exec_start="/usr/bin/yarn ${start_arg}"
      else
        deny "yarn is not installed; use npm instead"
      fi
      ;;
  esac

  install -d -o "$user" -g "$user" -m 0700 "${HOME_ROOT}/${user}/.npm"
  install -d -o root -g root -m 0755 "$SYSTEMD_UNIT_DIR"
  if prepare_nodejs_app_as_user "$user" "$app_target" "$bin_dir"; then
    prep_changed=1
  else
    prep_changed=0
  fi
  if copy_site_env_as_user "$user" "$app_target" "$env_file"; then
    env_changed=1
  else
    env_changed=0
  fi
  tmp_file="${unit_file}.spanel-tmp-$$"

  cat >"$tmp_file" <<UNIT
[Unit]
Description=SPanel Node.js Application Daemon for ${user} (${root_target})
After=network-online.target mariadb.service redis-server.service
Wants=network-online.target
StartLimitIntervalSec=60
StartLimitBurst=5

[Service]
Type=simple
User=${user}
Group=${user}
Slice=user-${uid}.slice
WorkingDirectory=${app_target}
UMask=0027
Environment=UV_THREADPOOL_SIZE=4
Environment=RAYON_NUM_THREADS=4
Environment=TOKIO_WORKER_THREADS=4
Environment=NEXT_TELEMETRY_DISABLED=1
Environment=npm_config_jobs=4
EnvironmentFile=-${env_file}
Environment=HOST=127.0.0.1
Environment=PORT=${port}
Environment=NODE_ENV=${node_env}
Environment=HOME=${HOME_ROOT}/${user}
Environment=npm_config_cache=${HOME_ROOT}/${user}/.npm
Environment=PATH=${app_target}/node_modules/.bin:${bin_dir}:/usr/local/bin:/usr/bin:/bin
ExecStart=${exec_start}
Restart=always
RestartSec=5
TimeoutStopSec=30
MemoryAccounting=yes
MemoryMax=${memory_mb}M
TasksMax=2048
LimitNPROC=4096
LimitNOFILE=8192
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=tmpfs
BindReadOnlyPaths=${HOME_ROOT}/${user}
ReadWritePaths=${app_target} ${HOME_ROOT}/${user}/.npm
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
RestrictNamespaces=yes
LockPersonality=yes
StandardOutput=journal
StandardError=journal
SyslogIdentifier=${base}

[Install]
WantedBy=multi-user.target
UNIT
  chown root:root "$tmp_file"
  chmod 0644 "$tmp_file"
  if [[ -f "$unit_file" ]] && cmp -s "$tmp_file" "$unit_file"; then
    unit_changed=0
    rm -f -- "$tmp_file"
  else
    unit_changed=1
    mv -f -- "$tmp_file" "$unit_file"
  fi

  if [[ "$restart_mode" == "if-changed" && "$unit_changed" -eq 0 && "$env_changed" -eq 0 && "$prep_changed" -eq 0 ]] \
    && systemctl is-active --quiet "${base}.service" 2>/dev/null; then
    echo "status=running"
    echo "unit=${base}.service"
    echo "port=${port}"
    echo "unchanged=1"
    return 0
  fi

  systemctl daemon-reload
  systemctl enable "${base}.service" >/dev/null 2>&1 || true
  systemctl reset-failed "${base}.service" >/dev/null 2>&1 || true
  systemctl restart "${base}.service"

  echo "status=running"
  echo "unit=${base}.service"
  echo "port=${port}"
}

status_nodejs_worker_unit() {
  local user="$1" site_root="$2" base unit_file
  local unit_present=0 enabled=0 state="inactive" pid=0 mem_bytes=0 restarts=0
  base="$(nodejs_worker_unit_base "$user" "$site_root")"
  unit_file="${SYSTEMD_UNIT_DIR}/${base}.service"
  if [[ -f "$unit_file" ]]; then
    unit_present=1
    if systemctl is-enabled --quiet "${base}.service" 2>/dev/null; then
      enabled=1
    fi
    if systemctl is-active --quiet "${base}.service" 2>/dev/null; then
      state="active"
      enabled=1
    elif systemctl is-failed --quiet "${base}.service" 2>/dev/null; then
      state="failed"
    elif (( enabled == 1 )); then
      state="starting"
    fi
    pid="$(systemctl show -p MainPID --value "${base}.service" 2>/dev/null || echo 0)"
    mem_bytes="$(systemctl show -p MemoryCurrent --value "${base}.service" 2>/dev/null || echo 0)"
    restarts="$(systemctl show -p NRestarts --value "${base}.service" 2>/dev/null || echo 0)"
    [[ "$pid" =~ ^[0-9]+$ ]] || pid=0
    [[ "$mem_bytes" =~ ^[0-9]+$ ]] || mem_bytes=0
    [[ "$restarts" =~ ^[0-9]+$ ]] || restarts=0
  fi
  echo "unit_present=${unit_present}"
  echo "enabled=${enabled}"
  echo "state=${state}"
  echo "pid=${pid}"
  echo "main_pid=${pid}"
  echo "memory_bytes=${mem_bytes}"
  echo "memory_current_bytes=${mem_bytes}"
  echo "restarts=${restarts}"
  echo "unit=${base}.service"
}

ipv6_available() {
  # A global address, not the loopback and not a link-local one: those cannot
  # carry traffic from outside, so listening on them would prove nothing.
  #
  # Read it all before testing it. `ip | grep -q` looks equivalent and is not:
  # iproute2 flushes one line per address, so with two addresses grep can exit
  # on the first while ip is still writing the second, and under pipefail the
  # SIGPIPE that follows becomes the answer. A server with more than one IPv6
  # address was intermittently told it had none.
  local found
  found="$(ip -6 -o addr show scope global 2>/dev/null || true)"
  [[ -n "$found" ]]
}

ipv6_global_addresses() {
  ip -6 -o addr show scope global 2>/dev/null | awk '{print $4}' | cut -d/ -f1
}

ipv6_is_enabled() {
  [[ -f "$PANEL_IPV6_MARKER" ]]
}

# Add or remove the IPv6 twin of every listen directive SPanel manages. The
# 443 lines are written by certbot, not by the panel, so this works on the
# files as they are rather than re-rendering them.
nginx_ipv6_rewrite() {
  local mode="$1"
  python3 - "$mode" <<'PY'
import glob
import re
import sys

mode = sys.argv[1]
# SPanel owns everything in conf.d; the distribution's own vhosts are not here.
# certbot writes "listen 443 ssl; # managed by Certbot", so the trailing
# comment has to be allowed or every HTTPS vhost would be skipped.
listen_v4 = re.compile(r"^(\s*)listen\s+((?:\d{1,3}\.){3}\d{1,3}:)?(\d+)([^;]*);\s*(#.*)?$")
listen_v6 = re.compile(r"^\s*listen\s+\[::\]:")
changed = []

for path in sorted(glob.glob("/etc/nginx/conf.d/*.conf")):
    with open(path, "r", encoding="utf-8") as handle:
        lines = handle.read().splitlines()
    out = []
    for index, line in enumerate(lines):
        if listen_v6.match(line):
            # Drop the ones we added; "off" keeps nothing, "on" re-adds below.
            continue
        out.append(line)
        if mode != "on":
            continue
        match = listen_v4.match(line)
        if not match:
            continue
        indent, address, port, rest, _comment = match.groups()
        if address and not address.startswith("0.0.0.0"):
            # A vhost pinned to one IPv4 address has no IPv6 counterpart to
            # guess, so leave it exactly as the operator wrote it.
            continue
        out.append(f"{indent}listen [::]:{port}{rest};")
    if out != lines:
        with open(path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(out) + "\n")
        changed.append(path)

for path in changed:
    print(path)
PY
}

# Apply whatever the marker says, with every touched file restored if nginx
# refuses the result. Silent no-op when the switch is off and nothing carries
# an IPv6 listen line already.
nginx_ipv6_apply() {
  local mode backup file
  mode="off"
  ipv6_is_enabled && mode="on"
  backup="$(mktemp -d /tmp/spanel-ipv6-backup.XXXXXX)"
  for file in /etc/nginx/conf.d/*.conf; do
    [[ -f "$file" ]] || continue
    cp -a "$file" "${backup}/$(basename "$file")"
  done
  nginx_ipv6_rewrite "$mode" >/dev/null
  if ! nginx -t >/dev/null 2>&1; then
    for file in "$backup"/*.conf; do
      [[ -f "$file" ]] || continue
      cp -a "$file" "/etc/nginx/conf.d/$(basename "$file")"
    done
    rm -rf "$backup"
    return 1
  fi
  rm -rf "$backup"
  systemctl reload nginx
}

malware_scan_file_list() {
  # One find over the machine, with the noise pruned. Ten seconds on a normal
  # VPS, and it buys an exact total so the panel can show real progress.
  local args=() path
  for path in "${MALWARE_SCAN_PRUNE[@]}"; do
    args+=(-path "$path" -prune -o)
  done
  find / "${args[@]}" -type f -print 2>/dev/null
}

run_malware_server_scan() {
  local job="$1" list log total rc
  [[ "$job" =~ ^[0-9a-f]{8,64}$ ]] || deny "invalid scan job id"
  command -v clamdscan >/dev/null 2>&1 || deny "clamdscan is not installed"
  systemctl is-active --quiet clamav-daemon || deny "clamav-daemon is not running"
  install -d -o spanel -g spanel -m 0750 "$MALWARE_JOBS_DIR"
  list="${MALWARE_JOBS_DIR}/${job}.files"
  log="${MALWARE_JOBS_DIR}/${job}.scan.log"
  rm -f "$list" "$log"

  malware_scan_file_list >"$list"
  total="$(wc -l <"$list")"
  # The panel reads its progress out of this file while the scan runs, so the
  # total has to be in there rather than only in the exit output.
  printf 'total=%s\n' "$total" >"$log"
  chown spanel:spanel "$list" "$log"
  chmod 0640 "$list" "$log"

  # --fdpass hands clamd an open descriptor, which is the only way it reads
  # files its own user cannot. Niced hard: a scan must never be the reason a
  # website goes slow.
  rc=0
  nice -n 19 ionice -c3 clamdscan --fdpass --stdout --no-summary --file-list="$list" >>"$log" 2>&1 || rc=$?
  rm -f "$list"
  printf 'total=%s\n' "$total"
  printf 'exit=%s\n' "$rc"
}

install_sni_cert_pair() {
  local domain="$1" cert="$2" key="$3" target="${PANEL_SNI_DIR}/${domain}"
  install -d -o root -g spanel -m 0750 "$target"
  install -m 0640 -o root -g spanel "$cert" "${target}/fullchain.pem"
  install -m 0640 -o root -g spanel "$key" "${target}/privkey.pem"
}

sync_panel_sni_certificates() {
  # Every certificate on this machine, copied where the panel can read it.
  # Manual uploads are written after Let's Encrypt on purpose: when a domain
  # has both, the uploaded one is what nginx serves, so it is what the panel
  # should serve too.
  local live_dir manual_dir domain target keep served_domain
  local -a served=()
  install -d -o root -g spanel -m 0750 /etc/spanel "$PANEL_SNI_DIR"
  for live_dir in /etc/letsencrypt/live/*/; do
    [[ -f "${live_dir}fullchain.pem" && -f "${live_dir}privkey.pem" ]] || continue
    domain="$(basename "$live_dir")"
    is_domain "$domain" || continue
    install_sni_cert_pair "$domain" "${live_dir}fullchain.pem" "${live_dir}privkey.pem"
    served+=("$domain")
  done
  for manual_dir in /etc/nginx/spanel/ssl/sites/*/; do
    [[ -f "${manual_dir}fullchain.crt" && -f "${manual_dir}privkey.key" ]] || continue
    domain="$(basename "$manual_dir")"
    is_domain "$domain" || continue
    install_sni_cert_pair "$domain" "${manual_dir}fullchain.crt" "${manual_dir}privkey.key"
    served+=("$domain")
  done
  # A certificate that is gone must stop being served, or the panel would keep
  # answering for a domain this server no longer hosts.
  for target in "$PANEL_SNI_DIR"/*/; do
    [[ -d "$target" ]] || continue
    domain="$(basename "$target")"
    keep=0
    for served_domain in ${served[@]+"${served[@]}"}; do
      [[ "$served_domain" == "$domain" ]] && { keep=1; break; }
    done
    (( keep == 1 )) || rm -rf -- "$target"
  done
  printf '%s\n' ${served[@]+"${served[@]}"}
}

install_sni_renewal_hook() {
  # The panel reads these copies again whenever they change on disk, so a
  # renewal needs no restart - only a fresh copy.
  install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
  cat >/etc/letsencrypt/renewal-hooks/deploy/spanel-sni-certs <<'HOOK'
#!/usr/bin/env bash
# Installed by SPanel. Keeps the panel's per-hostname certificate copies fresh.
set -euo pipefail
# RENEWED_LINEAGE is set by certbot to the live directory that just changed.
[[ -n "${RENEWED_LINEAGE:-}" ]] || exit 0
domain="$(basename "$RENEWED_LINEAGE")"
[[ "$domain" =~ ^[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?(\.[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$ ]] || exit 0
[[ -f "${RENEWED_LINEAGE}/fullchain.pem" && -f "${RENEWED_LINEAGE}/privkey.pem" ]] || exit 0
install -d -o root -g spanel -m 0750 /etc/spanel /etc/spanel/sni "/etc/spanel/sni/${domain}"
install -m 0640 -o root -g spanel "${RENEWED_LINEAGE}/fullchain.pem" "/etc/spanel/sni/${domain}/fullchain.pem"
install -m 0640 -o root -g spanel "${RENEWED_LINEAGE}/privkey.pem" "/etc/spanel/sni/${domain}/privkey.pem"
HOOK
  chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/spanel-sni-certs
}

install_panel_cert_renewal_hook() {
  # A certificate the panel borrowed from a website is a copy, and copies go
  # stale: certbot renews the website's lineage every couple of months and the
  # panel would keep serving the expired one until someone noticed.
  install -d -m 0755 /etc/letsencrypt/renewal-hooks/deploy
  cat >/etc/letsencrypt/renewal-hooks/deploy/spanel-panel-cert <<'HOOK'
#!/usr/bin/env bash
# Installed by SPanel. Refreshes the panel's copy of a website certificate.
set -euo pipefail
env_file="/opt/spanel/backend/.env"
[[ -f "$env_file" ]] || exit 0
mode="$(sed -nE 's/^PANEL_SSL_MODE=//p' "$env_file" | tail -n1 | tr -d '"')"
domain="$(sed -nE 's/^PANEL_DOMAIN=//p' "$env_file" | tail -n1 | tr -d '"')"
[[ "$mode" == "domain" && -n "$domain" ]] || exit 0
# RENEWED_LINEAGE is set by certbot to the live directory that just changed.
[[ "${RENEWED_LINEAGE:-}" == "/etc/letsencrypt/live/${domain}" ]] || exit 0
install -d -o root -g spanel -m 0750 /etc/spanel
install -m 0640 -o root -g spanel "${RENEWED_LINEAGE}/fullchain.pem" /etc/spanel/panel-fullchain.pem
install -m 0640 -o root -g spanel "${RENEWED_LINEAGE}/privkey.pem" /etc/spanel/panel-privkey.pem
systemctl restart spanel-api || true
HOOK
  chmod 0755 /etc/letsencrypt/renewal-hooks/deploy/spanel-panel-cert
}

require_backup_path() {
  # These commands write and read files as root at a path the panel chose, which
  # is only safe while that path cannot leave the backup tree — directly, through
  # .., or through a symlinked parent.
  local target="$1" parent real_parent
  [[ -n "$target" ]] || deny "empty backup path"
  [[ "$target" != *$'\n'* ]] || deny "invalid backup path"
  [[ "$target" != *".."* ]] || deny "backup path may not contain .."
  case "$target" in
    "${BACKUP_ROOT}"/*) : ;;
    *) deny "backup path must be under ${BACKUP_ROOT}" ;;
  esac
  # -o spanel, not -o root. `install -d` rewrites the owner of a directory
  # that already exists, so the root:spanel this used to set would take
  # ${BACKUP_ROOT} away from the panel the first time an operator exported an
  # application - 0750 with the group gives read and traverse, not write, and
  # from then on every website backup fails to create its own directory. The
  # installer and spanelctl both make this spanel:spanel; this now agrees.
  install -d -m 0750 -o spanel -g spanel "$BACKUP_ROOT"
  parent="$(dirname "$target")"
  [[ -d "$parent" ]] || deny "backup directory does not exist: $parent"
  real_parent="$(readlink -f "$parent")" || deny "cannot resolve $parent"
  case "$real_parent" in
    "${BACKUP_ROOT}"|"${BACKUP_ROOT}"/*) : ;;
    *) deny "backup directory escapes ${BACKUP_ROOT}" ;;
  esac
}

ensure_user_backup_dir() {
  # ${BACKUP_ROOT}/users was never created by the installer, so it belonged to
  # whichever process reached it first. On a server where that was a root one
  # it came out root:root, and from then on every scheduled account backup
  # failed with "[Errno 13] Permission denied" on the account directory one
  # level below - the panel owns ${BACKUP_ROOT} but cannot write inside a
  # root-owned child of it.
  #
  # The caller passes a single name, never a path, and this builds the path
  # itself: nothing a compromised API process sends can point this chown
  # somewhere else.
  local name="$1" users_dir
  [[ "$name" =~ ^[A-Za-z0-9._-]{3,64}$ ]] || deny "invalid backup directory name: $name"
  [[ "$name" != *".."* ]] || deny "invalid backup directory name: $name"

  users_dir="${BACKUP_ROOT}/users"
  install -d -m 0750 -o spanel -g spanel "$BACKUP_ROOT"
  install -d -m 0750 -o spanel -g spanel "$users_dir"
  # Not the whole tree: only the container. Archives already sitting in an
  # account's directory are handed over with it, because the panel is what
  # prunes them, but the sweep stops at ${BACKUP_ROOT}/users.
  install -d -m 0750 -o spanel -g spanel "${users_dir}/${name}"
  chown -R spanel:spanel "${users_dir}/${name}"
  printf '%s' "${users_dir}/${name}"
}

ensure_app_directory() {
  local user="$1" name="$2" apps_root target
  require_linux_user "$user"
  require_app_name "$name"
  apps_root="$(printf '%s/%s/apps' "$HOME_ROOT" "$user")"
  target="$(app_directory "$user" "$name")"
  [[ -d "${HOME_ROOT}/${user}" ]] || deny "home directory missing for $user"
  ensure_sites_group
  install -d -m 0750 "$apps_root"
  install -d -m 0750 "$target"
  harden_site_dir "$apps_root" "$user"
  harden_site_dir "$target" "$user"
  printf '%s' "$target"
}

remove_legacy_app_units() {
  # Units and containers from the release where an app was named after the
  # website it hung off. Nothing else would ever clean them up.
  local user="$1" name="$2" legacy unit stale
  for legacy in /etc/systemd/system/spanel-app-"${user}"-*-"${name}".service; do
    [[ -f "$legacy" ]] || continue
    unit="$(basename "$legacy")"
    systemctl disable --now "$unit" 2>/dev/null || true
    rm -f "$legacy"
  done
  if command -v docker >/dev/null 2>&1; then
    # The trailing `|| true` matters: under `set -o pipefail` a grep that
    # matches nothing fails the pipeline, and `set -e` then kills the helper
    # without printing anything at all.
    stale="$(docker ps -a --format '{{.Names}}' 2>/dev/null | grep -E "^spanel-${user}-[0-9a-f]{8}-${name}$" || true)"
    for legacy in $stale; do
      docker rm -f "$legacy" >/dev/null 2>&1 || true
    done
  fi
  rm -f "${SPANEL_DATA_DIR}/apps/${user}"-*-"${name}.env"
}

require_app_port() {
  [[ "$1" =~ ^[0-9]{4,5}$ ]] || deny "invalid app port: $1"
  (( $1 >= 21000 && $1 <= 21999 )) || deny "app port outside the managed range: $1"
}

require_container_port() {
  [[ "$1" =~ ^[0-9]{1,5}$ ]] || deny "invalid container port: $1"
  (( $1 >= 1 && $1 <= 65535 )) || deny "container port out of range: $1"
}

require_app_memory() {
  [[ "$1" =~ ^[0-9]{2,5}$ ]] || deny "invalid memory limit: $1"
  (( $1 >= 64 && $1 <= 16384 )) || deny "memory limit out of range: $1"
}

require_app_cpus() {
  [[ "$1" =~ ^[0-9]{1,2}(\.[0-9])?$ ]] || deny "invalid cpu limit: $1"
}

require_node_major() {
  [[ "$1" =~ ^[1-9][0-9]$ ]] || deny "invalid node major version: $1"
}

require_docker_image() {
  # Registry/name[:tag][@digest]. No whitespace and no leading dash, so the
  # reference can never be read by docker as a flag.
  [[ "$1" =~ ^[a-z0-9][a-z0-9._/-]{0,159}(:[A-Za-z0-9._-]{1,127})?(@sha256:[a-f0-9]{64})?$ ]] \
    || deny "invalid container image reference: $1"
  case "$1" in
    -*|*..*) deny "invalid container image reference: $1" ;;
  esac
}

resolve_node_bin_dir() {
  local major="$1" sys_major=""
  if [[ -x "/opt/spanel/node/${major}/bin/node" ]]; then
    printf '/opt/spanel/node/%s/bin' "$major"
    return 0
  fi
  if [[ -x /usr/bin/node ]]; then
    sys_major="$(/usr/bin/node -p 'process.versions.node.split(".")[0]' 2>/dev/null || true)"
    if [[ "$sys_major" == "$major" ]]; then
      printf '/usr/bin'
      return 0
    fi
  fi
  return 1
}

write_app_env_file() {
  # Environment arrives on stdin as KEY=value lines, and only root ever reads
  # the result, so the site user cannot edit a value past validation.
  local target="$1" line tmp
  install -d -o root -g root -m 0700 "${SPANEL_DATA_DIR}/apps"
  tmp="${target}.spanel-tmp"
  install -m 0600 -o root -g root /dev/null "$tmp"
  while IFS= read -r line; do
    [[ -z "${line//[[:space:]]/}" ]] && continue
    [[ "$line" =~ ^[A-Z_][A-Z0-9_]*= ]] || deny "invalid environment line (expected KEY=value)"
    printf '%s\n' "$line" >>"$tmp"
  done
  mv -f "$tmp" "$target"
  chown root:root "$target"
  chmod 0600 "$target"
}

write_node_app_unit() {
  local unit_path="$1" app_label="$2" user="$3" app_dir="$4" env_file="$5"
  local port="$6" memory="$7" node_major="$8" app_exec="${9}" app_arg="${10}"
  local bin_dir exec_start identifier
  bin_dir="$(resolve_node_bin_dir "$node_major")" \
    || deny "Node ${node_major} is not installed; run node-install ${node_major} first"
  case "$app_exec" in
    node) exec_start="${bin_dir}/node ${app_arg}" ;;
    npm)  exec_start="${bin_dir}/npm run --silent ${app_arg}" ;;
    npx)  exec_start="${bin_dir}/npx --yes ${app_arg}" ;;
    yarn)
      if [[ -x "${bin_dir}/yarn" ]]; then
        exec_start="${bin_dir}/yarn ${app_arg}"
      elif [[ -x /usr/local/bin/yarn ]]; then
        exec_start="/usr/local/bin/yarn ${app_arg}"
      else
        deny "yarn is not installed; use npm instead"
      fi
      ;;
    *) deny "invalid start command: $app_exec" ;;
  esac
  identifier="$(basename "$unit_path" .service)"
  cat >"$unit_path" <<UNIT
[Unit]
Description=SPanel application ${app_label} (${user})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${user}
Group=${user}
WorkingDirectory=${app_dir}
Environment=UV_THREADPOOL_SIZE=4
Environment=RAYON_NUM_THREADS=4
Environment=TOKIO_WORKER_THREADS=4
Environment=NEXT_TELEMETRY_DISABLED=1
Environment=npm_config_jobs=4
EnvironmentFile=-${env_file}
# HOST is forced so a misconfigured app cannot bind a public interface. The
# firewall is the second layer here, not the only one.
Environment=HOST=127.0.0.1
Environment=NODE_ENV=production
Environment=PORT=${port}
Environment=HOME=${HOME_ROOT}/${user}
Environment=PATH=${bin_dir}:/usr/local/bin:/usr/bin:/bin
ExecStart=${exec_start}
Restart=always
RestartSec=5
MemoryAccounting=yes
MemoryMax=${memory}M
TasksMax=2048
LimitNPROC=4096
LimitNOFILE=8192
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=tmpfs
BindReadOnlyPaths=${HOME_ROOT}/${user}
ReadWritePaths=${app_dir}
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
RestrictNamespaces=yes
LockPersonality=yes
StandardOutput=journal
StandardError=journal
SyslogIdentifier=${identifier}

[Install]
WantedBy=multi-user.target
UNIT
}

write_python_app_unit() {
  local unit_path="$1" app_label="$2" user="$3" app_dir="$4" env_file="$5"
  local port="$6" memory="$7" app_exec="${8}" app_arg="${9}"
  local venv_dir="${app_dir}/.venv" exec_start identifier
  if [[ ! -x "${venv_dir}/bin/python" ]]; then
    command -v python3 >/dev/null 2>&1 || deny "python3 is not installed on the server"
    runuser -u "$user" -- python3 -m venv "$venv_dir" 2>/dev/null \
      || deny "failed to initialize Python virtualenv in ${venv_dir}; install python3-venv"
  fi
  case "$app_exec" in
    uvicorn)
      exec_start="${venv_dir}/bin/python -m uvicorn ${app_arg} --host 127.0.0.1 --port ${port}"
      ;;
    gunicorn)
      exec_start="${venv_dir}/bin/python -m gunicorn ${app_arg} --bind 127.0.0.1:${port}"
      ;;
    python)
      exec_start="${venv_dir}/bin/python ${app_arg}"
      ;;
    *) deny "invalid Python start command: $app_exec" ;;
  esac
  identifier="$(basename "$unit_path" .service)"
  cat >"$unit_path" <<UNIT
[Unit]
Description=SPanel Python application ${app_label} (${user})
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=${user}
Group=${user}
WorkingDirectory=${app_dir}
EnvironmentFile=-${env_file}
Environment=HOST=127.0.0.1
Environment=PORT=${port}
Environment=PYTHONUNBUFFERED=1
Environment=VIRTUAL_ENV=${venv_dir}
Environment=HOME=${HOME_ROOT}/${user}
Environment=PATH=${venv_dir}/bin:/usr/local/bin:/usr/bin:/bin
ExecStart=${exec_start}
Restart=always
RestartSec=5
MemoryAccounting=yes
MemoryMax=${memory}M
TasksMax=2048
LimitNPROC=4096
LimitNOFILE=8192
NoNewPrivileges=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectSystem=strict
ProtectHome=tmpfs
BindReadOnlyPaths=${HOME_ROOT}/${user}
ReadWritePaths=${app_dir}
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectKernelLogs=yes
ProtectControlGroups=yes
ProtectClock=yes
RestrictSUIDSGID=yes
RestrictRealtime=yes
RestrictNamespaces=yes
LockPersonality=yes
StandardOutput=journal
StandardError=journal
SyslogIdentifier=${identifier}

[Install]
WantedBy=multi-user.target
UNIT
}

write_docker_app_unit() {
  local unit_path="$1" app_label="$2" user="$3" container="$4" app_dir="$5" env_file="$6"
  local port="$7" memory="$8" image="$9" container_port="${10}" cpus="${11}"
  local uid gid identifier
  uid="$(id -u "$user")" || deny "cannot resolve uid for $user"
  gid="$(id -g "$user")" || deny "cannot resolve gid for $user"
  identifier="$(basename "$unit_path" .service)"
  # The unit runs as root because it talks to the Docker socket, but the
  # container is the site user, has no capabilities, cannot gain privileges and
  # publishes only on loopback. The customer never gets socket access - that
  # would be equivalent to handing out root.
  cat >"$unit_path" <<UNIT
[Unit]
Description=SPanel container ${app_label} (${user})
After=network-online.target docker.service
Requires=docker.service

[Service]
Type=exec
ExecStartPre=-/usr/bin/docker rm -f ${container}
ExecStart=/usr/bin/docker run --rm --name ${container} \\
  --user ${uid}:${gid} \\
  --publish 127.0.0.1:${port}:${container_port} \\
  --env-file ${env_file} \\
  --env PORT=${container_port} \\
  --env HOST=0.0.0.0 \\
  --volume ${app_dir}:/app \\
  --workdir /app \\
  --memory ${memory}m \\
  --memory-swap ${memory}m \\
  --cpus ${cpus} \\
  --pids-limit 2048 \\
  --cap-drop ALL \\
  --security-opt no-new-privileges \\
  --log-driver json-file --log-opt max-size=10m --log-opt max-file=3 \\
  ${image}
ExecStop=/usr/bin/docker stop --time 20 ${container}
Restart=always
RestartSec=5
TimeoutStartSec=300
StandardOutput=journal
StandardError=journal
SyslogIdentifier=${identifier}

[Install]
WantedBy=multi-user.target
UNIT
}

write_docker_daemon_config() {
  install -d -m 0755 /etc/docker
  # Log rotation is not optional on a shared host: an unbounded container log
  # fills the disk and takes every other site down with it.
  cat >/etc/docker/daemon.json <<'JSON'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" },
  "live-restore": true,
  "no-new-privileges": true,
  "default-address-pool": [ { "base": "172.31.0.0/16", "size": 24 } ]
}
JSON
}

install_docker_firewall_guard() {
  # Docker publishes ports by DNAT in PREROUTING and allows them through its own
  # FORWARD chain, so a published port never passes through SPANEL-INPUT. Panel
  # apps only ever publish on loopback, but a container started by hand could
  # publish on 0.0.0.0 and be reachable while the firewall looks enabled.
  # DOCKER-USER is the one chain Docker leaves to the operator.
  command -v iptables >/dev/null 2>&1 || return 0
  command -v docker >/dev/null 2>&1 || return 0
  local iface
  iface="$(ip route show default 2>/dev/null | awk '/^default/{print $5; exit}')"
  [[ -n "$iface" ]] || return 0
  iptables -w -N DOCKER-USER 2>/dev/null || true
  iptables -w -D DOCKER-USER -i "$iface" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN 2>/dev/null || true
  iptables -w -D DOCKER-USER -i "$iface" -j DROP 2>/dev/null || true
  iptables -w -I DOCKER-USER 1 -i "$iface" -j DROP
  iptables -w -I DOCKER-USER 1 -i "$iface" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN
}

install_docker_engine() {
  if command -v docker >/dev/null 2>&1; then
    write_docker_daemon_config
    systemctl restart docker >/dev/null 2>&1 || true
    install_docker_firewall_guard
    echo "Docker is already installed"
    return 0
  fi
  local distro codename arch
  # shellcheck disable=SC1091
  . /etc/os-release
  case "${ID:-}" in
    ubuntu) distro=ubuntu ;;
    debian) distro=debian ;;
    *) deny "unsupported distribution for Docker install: ${ID:-unknown}" ;;
  esac
  codename="${VERSION_CODENAME:-}"
  [[ -n "$codename" ]] || deny "cannot determine distribution codename"
  arch="$(dpkg --print-architecture)"
  export DEBIAN_FRONTEND=noninteractive
  apt-get update --allow-releaseinfo-change
  apt-get install -y ca-certificates curl gnupg
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL "https://download.docker.com/linux/${distro}/gpg" -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  printf 'deb [arch=%s signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/%s %s stable\n' \
    "$arch" "$distro" "$codename" >/etc/apt/sources.list.d/docker.list
  apt-get update
  apt-get install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
  write_docker_daemon_config
  systemctl enable --now docker
  install_docker_firewall_guard
  echo "Docker installed"
}

install_node_major() {
  local major="$1" arch tmp url latest
  require_node_major "$major"
  if [[ -x "/opt/spanel/node/${major}/bin/node" ]]; then
    echo "Node ${major} is already installed"
    return 0
  fi
  case "$(dpkg --print-architecture)" in
    amd64) arch=x64 ;;
    arm64) arch=arm64 ;;
    *) deny "unsupported architecture for Node install" ;;
  esac
  latest="$(curl -fsSL https://nodejs.org/dist/index.json | SPANEL_NODE_MAJOR="$major" python3 -c 'import json, os, sys
major = os.environ["SPANEL_NODE_MAJOR"]
names = [item["version"] for item in json.load(sys.stdin) if item["version"].startswith("v" + major + ".")]
print(names[0] if names else "")' || true)"
  [[ "$latest" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || deny "no Node ${major} release found upstream"
  url="https://nodejs.org/dist/${latest}/node-${latest}-linux-${arch}.tar.xz"
  tmp="$(mktemp -d)"
  curl -fsSL "$url" -o "${tmp}/node.tar.xz" || { rm -rf "$tmp"; deny "cannot download ${url}"; }
  install -d -m 0755 /opt/spanel/node
  rm -rf "/opt/spanel/node/${major}.tmp"
  install -d -m 0755 "/opt/spanel/node/${major}.tmp"
  tar -xJf "${tmp}/node.tar.xz" -C "/opt/spanel/node/${major}.tmp" --strip-components=1
  rm -rf "$tmp"
  rm -rf "/opt/spanel/node/${major}"
  mv "/opt/spanel/node/${major}.tmp" "/opt/spanel/node/${major}"
  chown -R root:root "/opt/spanel/node/${major}"
  echo "Node ${latest} installed to /opt/spanel/node/${major}"
}

list_installed_node_majors() {
  local dir
  [[ -d /opt/spanel/node ]] || return 0
  for dir in /opt/spanel/node/*; do
    [[ -x "$dir/bin/node" ]] || continue
    basename "$dir"
  done
}

is_in() {
  local needle="$1"; shift
  local x
  for x in "$@"; do [[ "$x" == "$needle" ]] && return 0; done
  return 1
}

is_allowed_service() {
  local service="$1" php_version=""
  if is_in "$service" "${ALLOWED_SERVICES[@]}"; then
    return 0
  fi
  if [[ "$service" =~ ^php([0-9]+\.[0-9]+)-fpm$ ]]; then
    php_version="${BASH_REMATCH[1]}"
    [[ -f "/etc/php/${php_version}/fpm/php-fpm.conf" ]] && return 0
  fi
  # A hosting account's own PHP-FPM master, once SPanel has set it up.
  if [[ "$service" =~ ^spanel-php(5\.6|7\.4|8\.[0-5])-fpm@([a-z_][a-z0-9_-]{2,31})$ ]]; then
    [[ -f "${SPANEL_PHP_FPM_ROOT}/${BASH_REMATCH[1]}/${BASH_REMATCH[2]}/php-fpm.conf" ]] && return 0
  fi
  return 1
}

require_safe_path() {
  local prefix="$1" path="$2"
  # Reject path traversal components, newlines, and empty input. Bash strings
  # cannot carry NUL bytes, so there is no separate NUL pattern here.
  # Note: we cannot use `*..*` as a glob because that would also reject
  # legitimate filenames that just happen to contain a dot adjacent to a dot
  # via Bash's pattern matching quirks; instead we match the `..` only when
  # it actually forms a path component.
  case "$path" in
    *$'\n'*) deny "unsafe path: $path" ;;
    "") deny "empty path" ;;
    "..") deny "path traversal not allowed" ;;
    "../"*|*"/.."|*"/../"*) deny "path traversal not allowed" ;;
  esac
  local resolved
  resolved=$(readlink -m "$path") || deny "cannot resolve $path"
  case "$resolved/" in
    "$prefix"/*) ;;
    *) deny "path outside $prefix: $resolved" ;;
  esac
  echo "$resolved"
}

require_domain() {
  local d="$1"
  [[ "$d" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]] \
    || deny "invalid domain: $d"
}

require_email() {
  local e="$1"
  [[ "$e" =~ ^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}$ ]] \
    || deny "invalid email: $e"
}

require_port() {
  [[ "$1" =~ ^[0-9]{1,5}$ ]] || deny "invalid port: $1"
  (( $1 >= 1 && $1 <= 65535 )) || deny "port out of range: $1"
}

require_tail_lines() {
  [[ "$1" =~ ^[0-9]{1,4}$ ]] || deny "invalid log line count: $1"
  (( $1 >= 1 && $1 <= 5000 )) || deny "log line count out of range: $1"
}

require_proto() {
  [[ "$1" == "tcp" || "$1" == "udp" ]] || deny "invalid protocol: $1"
}

require_php_version() {
  [[ "$1" =~ ^(5\.6|7\.4|8\.0|8\.1|8\.2|8\.3|8\.4|8\.5)$ ]] || deny "invalid PHP version: $1"
}

require_linux_user() {
  [[ "$1" =~ ^[a-z_][a-z0-9_-]{2,31}$ ]] || deny "invalid panel Linux user: $1"
  case "$1" in
    root|daemon|bin|sys|sync|games|man|lp|mail|news|uucp|proxy|www-data|backup|list|irc|_apt|nobody|spanel|spanel-sites|spanel-sftp|spanel-sftp-site|mysql|redis|nginx)
      deny "reserved panel Linux user: $1" ;;
    # The sftp_ namespace belongs to per-website sub-accounts. Keeping the two
    # apart is what lets require_sftp_sub_user prove that no sub-account verb
    # can ever be aimed at a panel user, or the reverse.
    sftp_*)
      deny "reserved panel Linux user prefix: $1" ;;
  esac
}

managed_root_depth() {
  # How many leading components of a path under a user's home make up a managed
  # root. A website root is <domain>; an application root is apps/<name>. Both
  # keep operations inside a named subtree instead of the bare home directory.
  local relative="$1" first second
  first="${relative%%/*}"
  if [[ "$first" == "apps" ]]; then
    [[ "$relative" == */* ]] || deny "application path is missing an application name"
    second="${relative#*/}"
    second="${second%%/*}"
    require_app_name "$second"
    printf '2'
    return 0
  fi
  require_site_domain_segment "$first"
  printf '1'
}

require_site_domain_segment() {
  [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$ ]] \
    || deny "invalid site domain path segment: $1"
}

read_site_logs_many() {
  # read_site_logs_many <access|error> <lines> <domain>...
  # One spawn for every site's log instead of one sudo round-trip each. Output
  # is per-domain, each block introduced by a US (0x1f) record separator so the
  # panel can split it without guessing.
  local kind="$1" lines="$2"; shift 2
  [[ "$kind" == "access" || "$kind" == "error" ]] || deny "invalid log kind: $kind"
  require_tail_lines "$lines"
  local domain path
  for domain in "$@"; do
    require_domain "$domain"
    path="/var/log/nginx/${domain}.${kind}.log"
    printf '\x1f%s\n' "$domain"
    if [[ -f "$path" && ! -L "$path" ]]; then
      tail -n "$lines" -- "$path" 2>/dev/null || true
    else
      printf 'SPANEL_LOG_MISSING\n'
    fi
  done
}

read_site_log() {
  local domain="$1" kind="$2" lines="$3" path resolved
  require_domain "$domain"
  [[ "$kind" == "access" || "$kind" == "error" ]] || deny "invalid log kind: $kind"
  require_tail_lines "$lines"
  path="/var/log/nginx/${domain}.${kind}.log"
  resolved=$(readlink -m "$path") || deny "cannot resolve log path"
  case "$resolved" in
    /var/log/nginx/*) ;;
    *) deny "log path outside /var/log/nginx: $resolved" ;;
  esac
  echo "SPANEL_LOG_PATH=$resolved" >&2
  if [[ ! -f "$resolved" ]]; then
    echo "SPANEL_LOG_MISSING=1" >&2
    return 0
  fi
  tail -n "$lines" -- "$resolved"
}

require_managed_path() {
  local path="$1" user="${2:-}"
  local resolved first_part relative domain_part
  resolved=$(require_safe_path "$HOME_ROOT" "$path")
  if [[ -n "$user" ]]; then
    require_linux_user "$user"
    case "$resolved/" in
      "$HOME_ROOT/$user/"*)
        relative="${resolved#${HOME_ROOT}/${user}/}"
        managed_root_depth "$relative" >/dev/null
        ;;
      *) deny "path is not owned by panel Linux user $user: $resolved" ;;
    esac
  else
    case "$resolved/" in
      "$HOME_ROOT"/*/*)
        first_part="${resolved#${HOME_ROOT}/}"
        first_part="${first_part%%/*}"
        require_linux_user "$first_part"
        relative="${resolved#${HOME_ROOT}/${first_part}/}"
        managed_root_depth "$relative" >/dev/null
        ;;
      *) deny "path outside managed site roots: $resolved" ;;
    esac
  fi
  echo "$resolved"
}

require_bound_managed_path() {
  local user="$1" root="$2" path="$3"
  local normalized_root normalized target target_relative root_relative root_depth
  require_linux_user "$user"
  case "$root" in
    *$'\n'*) deny "unsafe root: $root" ;;
    "") deny "empty root" ;;
    "..") deny "root traversal not allowed" ;;
    "../"*|*"/.."|*"/../"*) deny "root traversal not allowed" ;;
  esac
  [[ "$root" == /* ]] || deny "root must be absolute: $root"
  normalized_root=$(python3 -c 'import os, sys; print(os.path.normpath(sys.argv[1]))' "$root") || deny "cannot normalize $root"
  case "$normalized_root/" in
    "$HOME_ROOT/$user/"*) ;;
    *) deny "root is not owned by panel Linux user $user: $normalized_root" ;;
  esac
  root_relative="${normalized_root#${HOME_ROOT}/${user}/}"
  root_depth="$(managed_root_depth "$root_relative")"
  if [[ "$root_depth" == "1" ]]; then
    [[ "$root_relative" == */* ]] && deny "site root must be a direct domain path: $normalized_root"
  else
    [[ "$root_relative" == */*/* ]] && deny "application root must be apps/<name>: $normalized_root"
  fi

  case "$path" in
    *$'\n'*) deny "unsafe path: $path" ;;
    "") deny "empty path" ;;
    "..") deny "path traversal not allowed" ;;
    "../"*|*"/.."|*"/../"*) deny "path traversal not allowed" ;;
  esac
  [[ "$path" == /* ]] || deny "path must be absolute: $path"
  normalized=$(python3 -c 'import os, sys; print(os.path.normpath(sys.argv[1]))' "$path") || deny "cannot normalize $path"
  case "$normalized/" in
    "$normalized_root"|"$normalized_root/"*) ;;
    *) deny "path outside expected site root: $normalized" ;;
  esac
  target="$normalized"
  target_relative="${target#${HOME_ROOT}/${user}/}"
  [[ "$target" == "$normalized_root" || "$target_relative" == */* ]] || deny "refusing to operate on a panel user home"
  echo "$target"
}

delete_no_follow() {
  local user="$1" root="$2" target="$3"
  python3 - "$user" "$root" "$target" <<'PY'
import os
import stat
import sys

user, root, target = sys.argv[1:4]
base = f"/home/{user}"
root = os.path.normpath(root)
target = os.path.normpath(target)

# A website root is /home/<user>/<domain>; an application root is one level
# deeper, /home/<user>/apps/<name>. Anything else is not a managed tree.
if os.path.dirname(root) not in (base, os.path.join(base, "apps")):
    raise SystemExit("invalid site root")
if target != root and not target.startswith(root + os.sep):
    raise SystemExit("target outside site root")

rel = os.path.relpath(target, base)
if rel.startswith("..") or rel == ".":
    raise SystemExit("target outside site root")

def open_child(parent_fd, name):
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)

base_fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    parent_fd = base_fd
    close_parent = False
    parts = rel.split(os.sep)
    for part in parts[:-1]:
        next_fd = open_child(parent_fd, part)
        if close_parent:
            os.close(parent_fd)
        parent_fd = next_fd
        close_parent = True

    leaf = parts[-1]

    def remove_entry(dir_fd, name):
        st = os.lstat(name, dir_fd=dir_fd)
        if stat.S_ISDIR(st.st_mode):
            child_fd = open_child(dir_fd, name)
            try:
                for entry in os.listdir(child_fd):
                    remove_entry(child_fd, entry)
            finally:
                os.close(child_fd)
            os.rmdir(name, dir_fd=dir_fd)
        else:
            os.unlink(name, dir_fd=dir_fd)

    remove_entry(parent_fd, leaf)
finally:
    try:
        if 'parent_fd' in locals() and parent_fd != base_fd:
            os.close(parent_fd)
    finally:
        os.close(base_fd)
PY
}

require_terminal_cwd() {
  local path="$1" user="$2" resolved
  require_linux_user "$user"
  resolved=$(require_safe_path "$HOME_ROOT" "$path")
  case "$resolved" in
    "$HOME_ROOT/$user"|"$HOME_ROOT/$user"/*) ;;
    *) deny "terminal cwd is not owned by panel Linux user $user: $resolved" ;;
  esac
  [[ -d "$resolved" ]] || deny "terminal cwd is not a directory: $resolved"
  echo "$resolved"
}

# The open_basedir a PHP interpreter started for a site user must carry.
#
# One definition, three callers: terminal-exec, the wp-site verb, and (mirrored
# in Python, because it renders a crontab line) services/cron.py. It used to
# live inline in terminal-exec only, which is how wp-site and cron came to
# start unconfined interpreters while the terminal was confined.
#
# The boundary is the tenant's own home, not one site root: a customer with
# several sites still has to work across them, and the leak being closed is
# between customers. /var/lib/php/{sessions,uploads}/<user> match the FPM pool.
# /tmp and /usr/share/php are what composer and PEAR-era libraries expect. A
# caller that runs a phar appends that tool's directory itself.
# Ensure the leaf cgroup v2 scope user-<uid>.slice/spanel.scope exists and has
# the account's persisted /etc/spanel/limits/<user>.env applied before moving a
# process in (Round 20 N5: writing directly to non-leaf user-<uid>.slice fails
# with EBUSY once controllers are delegated).
ensure_tenant_cgroup_scope() {
  local uname="$1" uid="$2" io_majmin="${3:-}"
  local slice_unit cg_slice cg_scope limits_file io_dev io_line
  local cpu_pct mem_high mem_max tasks_max io_r io_w iops_r iops_w
  [[ -d "${CGROUP_ROOT}/user.slice" ]] || return 1
  [[ "$uid" =~ ^[0-9]+$ ]] && (( uid >= 1000 && uid < 65000 )) || return 1
  echo "+cpu +memory +io +pids" >"${CGROUP_ROOT}/user.slice/cgroup.subtree_control" 2>/dev/null || true
  slice_unit="user-${uid}.slice"
  cg_slice="${CGROUP_ROOT}/user.slice/${slice_unit}"
  cg_scope="${cg_slice}/spanel.scope"
  if [[ ! -d "$cg_slice" ]]; then
    systemctl start "$slice_unit" >/dev/null 2>&1 || mkdir -p "$cg_slice" 2>/dev/null || true
  fi
  echo "+cpu +memory +io +pids" >"${cg_slice}/cgroup.subtree_control" 2>/dev/null || true
  if ! mkdir -p "$cg_scope" 2>/dev/null; then
    logger -t spanel-helper -p daemon.warning "failed to create tenant cgroup scope ${cg_scope} for ${uname}" 2>/dev/null || true
    return 1
  fi
  limits_file="${SPANEL_LIMITS_DIR}/${uname}.env"
  if [[ -f "$limits_file" ]]; then
    if [[ -z "$io_majmin" ]]; then
      io_dev="$(tenant_io_base_device)"
      if [[ -n "$io_dev" ]]; then
        io_majmin="$(lsblk -dno MAJ:MIN "$io_dev" 2>/dev/null | tr -d '[:space:]' || true)"
      fi
    fi
    cpu_pct="$(awk -F= '$1=="CPU_PCT"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    mem_high="$(awk -F= '$1=="MEM_HIGH_MB"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    mem_max="$(awk -F= '$1=="MEM_MAX_MB"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    tasks_max="$(awk -F= '$1=="TASKS_MAX"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    io_r="$(awk -F= '$1=="IO_READ_MBPS"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    io_w="$(awk -F= '$1=="IO_WRITE_MBPS"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    iops_r="$(awk -F= '$1=="IOPS_READ"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    iops_w="$(awk -F= '$1=="IOPS_WRITE"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
    if [[ "$cpu_pct" =~ ^[0-9]+$ ]] && (( cpu_pct > 0 )); then
      echo "$(( cpu_pct * 1000 )) 100000" >"${cg_scope}/cpu.max" 2>/dev/null || true
    fi
    if [[ "$mem_high" =~ ^[0-9]+$ ]] && (( mem_high > 0 )); then
      echo "$(( mem_high * 1048576 ))" >"${cg_scope}/memory.high" 2>/dev/null || true
    fi
    if [[ "$mem_max" =~ ^[0-9]+$ ]] && (( mem_max > 0 )); then
      echo "$(( mem_max * 1048576 ))" >"${cg_scope}/memory.max" 2>/dev/null || true
    fi
    if [[ "$tasks_max" =~ ^[0-9]+$ ]] && (( tasks_max > 0 )); then
      (( tasks_max < 2048 )) && tasks_max=2048
      echo "$tasks_max" >"${cg_scope}/pids.max" 2>/dev/null || true
      echo "$tasks_max" >"${cg_slice}/pids.max" 2>/dev/null || true
    fi
    if [[ -n "$io_majmin" ]] && io_line="$(render_io_max_line "$io_majmin" "$io_r" "$io_w" "$iops_r" "$iops_w")"; then
      echo "$io_line" >"${cg_scope}/io.max" 2>/dev/null || true
    fi
  fi
  return 0
}

# Run a command as a panel Linux user inside a private mount namespace where
# /home is replaced by a tmpfs containing ONLY /home/<user>, placed inside
# user-<uid>.slice/spanel.scope when cgroup v2 is available, and guarded by
# timeout with --kill-after=10 (Round 18 V2 / P1-5 / Round 20 N5).
run_in_tenant_home_jail() {
  local user="$1" cwd="$2" timeout_sec="$3"
  shift 3
  local uid_num jail_script
  require_linux_user "$user"
  uid_num="$(id -u "$user" 2>/dev/null || true)"
  [[ "$uid_num" =~ ^[0-9]+$ && "$uid_num" -ge 1000 ]] || deny "panel Linux user does not exist: $user"
  [[ -d "$cwd" ]] || deny "working directory does not exist: $cwd"
  ensure_tenant_cgroup_scope "$user" "$uid_num" || true

  jail_script='
    set -e
    jail_user="$1"
    jail_root="$2"
    jail_cwd="$3"
    jail_uid="$4"
    jail_cg_root="$5"
    shift 5
    if [[ -n "$jail_uid" && -d "${jail_cg_root}/user.slice" ]]; then
      jail_cg_procs="${jail_cg_root}/user.slice/user-${jail_uid}.slice/spanel.scope/cgroup.procs"
      if [[ -w "$jail_cg_procs" ]]; then
        if ! echo "$$" > "$jail_cg_procs" 2>/dev/null; then
          logger -t spanel-helper -p daemon.warning "failed to move tenant jail pid $$ for ${jail_user} into ${jail_cg_procs}" 2>/dev/null || true
        fi
      else
        logger -t spanel-helper -p daemon.warning "tenant cgroup scope unavailable for ${jail_user}: ${jail_cg_procs}" 2>/dev/null || true
      fi
    fi
    jail_home="$jail_root/$jail_user"
    hold="$(mktemp -d)"
    mount --bind "$jail_home" "$hold"
    mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs "$jail_root"
    mkdir -p "$jail_home"
    mount --move "$hold" "$jail_home"
    rmdir "$hold" 2>/dev/null || true
    cd "$jail_cwd"
    exec "$@"
  '

  local -a runner=(
    unshare --mount --propagation private --
    bash -c "$jail_script" spanel-tenant-jail "$user" "$HOME_ROOT" "$cwd" "$uid_num" "$CGROUP_ROOT"
    runuser -u "$user" --
  )
  if [[ -n "$timeout_sec" && "$timeout_sec" != "0" ]] && command -v timeout >/dev/null 2>&1; then
    runner=(timeout --signal=TERM --kill-after=10 "$timeout_sec" "${runner[@]}")
  fi
  "${runner[@]}" "$@"
}

site_open_basedir() {
  local user="$1"
  require_linux_user "$user"
  printf '%s' "$HOME_ROOT/$user:/var/lib/php/sessions/$user:/var/lib/php/uploads/$user:/tmp:/usr/share/php"
}

require_terminal_path_args() {
  local user="$1" cwd="$2" arg resolved
  shift 2
  require_linux_user "$user"
  for arg in "$@"; do
    case "$arg" in
      ""|"-"*|"--") continue ;;
      *$'\n'*|".."|"../"*|*"/.."|*"/../"*) deny "terminal path argument escapes user home: $arg" ;;
    esac
    if [[ "$arg" = /* ]]; then
      resolved=$(readlink -m -- "$arg") || deny "cannot resolve terminal path: $arg"
    else
      resolved=$(readlink -m -- "$cwd/$arg") || deny "cannot resolve terminal path: $arg"
    fi
    case "$resolved/" in
      "$HOME_ROOT/$user/"*) ;;
      *) deny "terminal path argument is outside panel user home: $arg" ;;
    esac
  done
}

require_terminal_download_args() {
  local user="$1" cwd="$2" arg value expect_output=0
  shift 2
  for arg in "$@"; do
    case "${arg,,}" in
      file://*) deny "terminal URL argument uses local file scheme: $arg" ;;
    esac
    if (( expect_output )); then
      require_terminal_path_args "$user" "$cwd" "$arg"
      expect_output=0
      continue
    fi
    case "$arg" in
      --output=*|--output-document=*|-O=*)
        value="${arg#*=}"
        require_terminal_path_args "$user" "$cwd" "$value"
        ;;
      -o|-O|--output|--output-document)
        expect_output=1
        ;;
      http://*|https://*|ftp://*|ftps://*|sftp://*)
        ;;
      -*|"")
        ;;
      *)
        require_terminal_path_args "$user" "$cwd" "$arg"
        ;;
    esac
  done
  (( expect_output == 0 )) || deny "terminal download output path is missing"
}

ensure_sites_group() {
  getent group "$SPANEL_SITES_GROUP" >/dev/null || groupadd --system "$SPANEL_SITES_GROUP"
  usermod -aG "$SPANEL_SITES_GROUP" spanel 2>/dev/null || true
  usermod -aG "$SPANEL_SITES_GROUP" www-data 2>/dev/null || true
}

ensure_sftp_group() {
  getent group "$SPANEL_SFTP_GROUP" >/dev/null || groupadd --system "$SPANEL_SFTP_GROUP"
}

clear_path_acl() {
  local target="$1"
  if command -v setfacl >/dev/null 2>&1; then
    setfacl -b -k "$target" 2>/dev/null || true
  fi
}

protect_site_secret_file() {
  local target="$1" name
  name="$(basename -- "$target")"
  local secret
  for secret in "${SITE_SECRET_FILES[@]}"; do
    if [[ "$name" == "$secret" ]]; then
      chmod 0640 "$target" 2>/dev/null || true
      return 0
    fi
  done
  return 0
}

protect_site_secret_tree() {
  local target="$1" secret
  for secret in "${SITE_SECRET_FILES[@]}"; do
    find "$target" -type f -name "$secret" -exec chmod 0640 {} + 2>/dev/null || true
  done
  return 0
}

harden_site_dir() {
  local target="$1" user="$2"
  chown "$user:$SPANEL_SITES_GROUP" "$target"
  clear_path_acl "$target"
  chmod "$SITE_DIR_MODE" "$target"
  chmod a-s "$target" 2>/dev/null || true
  chmod -t "$target" 2>/dev/null || true
}

harden_site_file() {
  local target="$1" user="$2"
  chown "$user:$SPANEL_SITES_GROUP" "$target"
  clear_path_acl "$target"
  chmod "$SITE_FILE_MODE" "$target"
  chmod a-s "$target" 2>/dev/null || true
  chmod -t "$target" 2>/dev/null || true
  protect_site_secret_file "$target"
}

harden_site_dir_path() {
  local root="$1" target="$2" user="$3"
  ensure_sites_group
  require_linux_user "$user"
  python3 - "$HOME_ROOT" "$root" "$target" "$user" "$SPANEL_SITES_GROUP" "$SITE_DIR_MODE" <<'PY'
import grp, os, pwd, stat, sys

home_root, root_raw, target_raw, username, groupname, mode_oct = sys.argv[1:7]
pw = pwd.getpwnam(username)
gid = grp.getgrnam(groupname).gr_gid
mode_val = int(mode_oct, 8)
dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

home_abs = os.path.normpath(os.path.join(home_root, username))
root_abs = os.path.normpath(root_raw)
target_abs = os.path.normpath(target_raw)

if root_abs != home_abs and not root_abs.startswith(home_abs + "/"):
    sys.stderr.write(f"site root outside user home: {root_abs}\n")
    sys.exit(1)
if target_abs != root_abs and not target_abs.startswith(root_abs + "/"):
    sys.stderr.write(f"directory path outside site root: {target_abs}\n")
    sys.exit(1)

rel_from_home = [p for p in os.path.relpath(target_abs, home_abs).split("/") if p not in ("", ".")]
root_depth = len([p for p in os.path.relpath(root_abs, home_abs).split("/") if p not in ("", ".")])

dfd = os.open(home_root, dir_flags)
try:
    nfd = os.open(username, dir_flags, dir_fd=dfd)
    os.close(dfd)
    dfd = nfd
    for idx, seg in enumerate(rel_from_home, start=1):
        if seg == "..":
            sys.stderr.write("unsafe traversal segment\n")
            sys.exit(1)
        st_l = os.lstat(seg, dir_fd=dfd)
        if stat.S_ISLNK(st_l.st_mode) or not stat.S_ISDIR(st_l.st_mode):
            sys.stderr.write(f"refusing symlink or non-directory: {seg}\n")
            sys.exit(1)
        nfd = os.open(seg, dir_flags, dir_fd=dfd)
        os.close(dfd)
        dfd = nfd
        if idx >= root_depth:
            st = os.fstat(dfd)
            if st.st_uid not in (0, pw.pw_uid):
                sys.stderr.write(f"foreign owner on directory: {seg}\n")
                sys.exit(1)
            if st.st_uid != pw.pw_uid or st.st_gid != gid:
                os.fchown(dfd, pw.pw_uid, gid)
                os.fchmod(dfd, mode_val)
finally:
    os.close(dfd)
PY
}

# A folder that already belongs to the site keeps its mode - saving a file
# inside a 777 upload folder must not make the folder 755. One that is new or
# belongs to someone else (made by root, or by the user outside the site
# group) is brought to the site's owner, group and default mode.
harden_site_dir_if_foreign() {
  local target="$1" user="$2"
  [[ "$(stat -c '%U:%G' -- "$target")" == "$user:$SPANEL_SITES_GROUP" ]] && return 0
  harden_site_dir "$target" "$user"
}

ensure_panel_user_home() {
  local user="$1" home_dir="$HOME_ROOT/$1"
  ensure_sites_group
  ensure_sftp_group
  require_linux_user "$user"
  getent group "$user" >/dev/null || groupadd "$user"
  usermod -aG "$user" www-data 2>/dev/null || true
  chown root:root "$HOME_ROOT"
  chmod 0711 "$HOME_ROOT"
  chmod a-s "$HOME_ROOT" 2>/dev/null || true
  chmod -t "$HOME_ROOT" 2>/dev/null || true
  if ! id -u "$user" >/dev/null 2>&1; then
    useradd --create-home --home-dir "$home_dir" --shell /usr/sbin/nologin --gid "$user" "$user"
  fi
  usermod --home "$home_dir" --shell /usr/sbin/nologin --gid "$user" "$user" 2>/dev/null || true
  usermod -aG "$SPANEL_SFTP_GROUP" "$user" 2>/dev/null || true
  mkdir -p "$home_dir"
  chown "root:$user" "$home_dir"
  chmod 0751 "$home_dir"
  chmod a-s "$home_dir" 2>/dev/null || true
  chmod -t "$home_dir" 2>/dev/null || true
  clear_path_acl "$home_dir"
}

set_panel_user_password() {
  local user="$1" password
  require_linux_user "$user"
  id -u "$user" >/dev/null 2>&1 || deny "panel Linux user does not exist: $user"
  password="$(cat)"
  password="${password%$'\n'}"
  [[ ${#password} -ge 12 && ${#password} -le 72 ]] || deny "password must be 12-72 characters"
  case "$password" in
    *:*|*$'\r'*|*$'\n'*) deny "password cannot contain ':', carriage returns or newlines" ;;
  esac
  printf '%s:%s\n' "$user" "$password" | chpasswd
  passwd -u "$user" >/dev/null 2>&1 || true
}

delete_panel_user_runtime() {
  local user="$1"
  require_linux_user "$user"
  for dir in /etc/php/*/fpm/pool.d; do
    [[ -d "$dir" ]] || continue
    for pool_file in "$dir"/spanel-${user}.conf "$dir"/spanel-${user}-*.conf; do
      [[ -f "$pool_file" ]] || continue
      rm -f "$pool_file"
      local php_version
      php_version="$(echo "$dir" | awk -F/ '{print $4}')"
      systemctl reload "php${php_version}-fpm" 2>/dev/null || true
    done
  done
  # The account's own PHP-FPM masters, one per PHP version it used.
  local user_fpm_dir user_fpm_ver user_fpm_unit
  for user_fpm_dir in "$SPANEL_PHP_FPM_ROOT"/*/"$user"; do
    [[ -d "$user_fpm_dir" ]] || continue
    user_fpm_ver="$(basename "$(dirname "$user_fpm_dir")")"
    user_fpm_unit="$(user_php_fpm_unit "$user_fpm_ver" "$user")"
    systemctl disable --now "$user_fpm_unit" >/dev/null 2>&1 || true
    rm -rf -- "$user_fpm_dir" "${SYSTEMD_UNIT_DIR}/${user_fpm_unit}.d"
    rmdir -- "$(dirname "$user_fpm_dir")" 2>/dev/null || true
    systemctl daemon-reload >/dev/null 2>&1 || true
  done
  delete_laravel_worker_units_for_user "$user"
  delete_nodejs_worker_units_for_user "$user"
  crontab -r -u "$user" 2>/dev/null || true
  rm -f "/etc/cron.d/spanel-user-${user}" 2>/dev/null || true
  local old_uid
  old_uid="$(id -u "$user" 2>/dev/null || true)"
  rm -f "/etc/spanel/limits/${user}.env" 2>/dev/null || true
  if [[ "$old_uid" =~ ^[0-9]+$ && "$old_uid" -ge 1000 ]]; then
    rm -rf "/etc/systemd/system/user-${old_uid}.slice.d" 2>/dev/null || true
  fi
  # Ask, then insist. An SFTP session or a PHP worker still winding down is
  # enough to make the userdel below refuse.
  pkill -u "$user" 2>/dev/null || true
  pkill -KILL -u "$user" 2>/dev/null || true
  # -f is not belt and braces. userdel decides whether an account is "in use"
  # by scanning for processes owned by its uid, and that scan races with the
  # kill above - measured on a live server, deleting an account that had just
  # held an SFTP session left the passwd entry behind while `|| true` reported
  # success. Never add -r: the home is removed explicitly below, and -r would
  # take a directory this function has not checked.
  userdel -f "$user" 2>/dev/null || true
  # ensure_panel_user_home puts www-data in this group so the web server can
  # read the site. groupdel then refuses it as "has other members", which left
  # one orphan group behind per deleted account, silently, for as long as this
  # function has existed.
  gpasswd -d www-data "$user" >/dev/null 2>&1 || true
  groupdel "$user" 2>/dev/null || true
  rm -rf "$HOME_ROOT/$user" 2>/dev/null || true
  rm -rf "/var/lib/php/sessions/$user" 2>/dev/null || true
  rm -rf "/var/lib/php/uploads/$user" 2>/dev/null || true
}

ensure_sftp_site_group() {
  getent group "$SPANEL_SFTP_SITE_GROUP" >/dev/null || groupadd --system "$SPANEL_SFTP_SITE_GROUP"
  install -d -o root -g root -m 0755 "$SPANEL_SFTP_CHROOT_ROOT"
}

# Sub-account names are generated by the panel and always carry the sftp_
# prefix. Requiring it here is what makes it impossible to aim any of these
# verbs at a panel user, a site user or a system account: the names simply
# cannot collide, whatever the caller sends.
require_sftp_sub_user() {
  [[ "$1" =~ ^sftp_[a-z0-9_]{3,26}$ ]] || deny "invalid SFTP sub-account: $1"
}

sftp_account_chroot() {
  require_sftp_sub_user "$1"
  printf '%s/%s' "$SPANEL_SFTP_CHROOT_ROOT" "$1"
}

sftp_account_mount_unit() {
  systemd-escape -p --suffix=mount "$1"
}

# Bind the one website this account may reach into a root-owned chroot.
#
# The account shares the site owner's uid on purpose: files it uploads then
# carry exactly the ownership the owner's own upload would produce, so PHP-FPM
# keeps write access and WordPress can still update itself in place. That makes
# the chroot the only boundary, which is why every directory above it is
# root-owned and why the account gets no shell and no exec of any kind.
ensure_sftp_account() {
  local owner="$1" sub="$2" site_path="$3"
  local target chroot domain where unit owner_uid owner_gid
  require_linux_user "$owner"
  require_sftp_sub_user "$sub"
  id -u "$owner" >/dev/null 2>&1 || deny "panel Linux user does not exist: $owner"

  target=$(require_managed_path "$site_path" "$owner")
  [[ -d "$target" ]] || deny "site directory does not exist: $target"
  # Exactly one component below the home: the website root itself. apps/<name>
  # resolves to depth 2 and is refused, and so is anything deeper - a
  # sub-account is scoped to a site, not to a directory inside one.
  local relative
  relative="${target#${HOME_ROOT}/${owner}/}"
  [[ "$(managed_root_depth "$relative")" == "1" && "$relative" != */* ]] \
    || deny "SFTP sub-accounts are scoped to a website root: $target"
  domain="$relative"
  require_site_domain_segment "$domain"

  ensure_sftp_site_group
  chroot=$(sftp_account_chroot "$sub")
  where="$chroot/$domain"

  owner_uid=$(id -u "$owner")
  owner_gid=$(id -g "$owner")
  if ! id -u "$sub" >/dev/null 2>&1; then
    # -o: share the owner's uid. -M: no home of its own. -d /: the home inside
    # the chroot is the chroot root. Created locked; a password arrives on the
    # next verb.
    useradd -o -u "$owner_uid" -g "$owner_gid" -M -d / -s /usr/sbin/nologin "$sub"
  else
    usermod -o -u "$owner_uid" -g "$owner_gid" -d / -s /usr/sbin/nologin "$sub" 2>/dev/null || true
  fi
  usermod -aG "$SPANEL_SFTP_SITE_GROUP" "$sub" 2>/dev/null || true

  # Root owns the chroot and everything above it, and nothing else may write
  # it. sshd refuses to chroot otherwise, and the refusal is the point.
  install -d -o root -g root -m 0755 "$chroot"
  install -d -o root -g root -m 0755 "$where"

  unit=$(sftp_account_mount_unit "$where")
  cat >"/etc/systemd/system/$unit" <<UNIT
[Unit]
Description=SPanel SFTP chroot for $sub ($domain)
After=local-fs.target

[Mount]
What=$target
Where=$where
Type=none
Options=bind,nosuid,nodev

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable --now "$unit" >/dev/null 2>&1 \
    || deny "could not bind $target into the SFTP chroot for $sub"
  mountpoint -q "$where" || deny "SFTP chroot bind mount is not active for $sub"
}

set_sftp_account_password() {
  local sub="$1" password
  require_sftp_sub_user "$sub"
  id -u "$sub" >/dev/null 2>&1 || deny "SFTP sub-account does not exist: $sub"
  password="$(cat)"
  password="${password%$'\n'}"
  [[ ${#password} -ge 12 && ${#password} -le 72 ]] || deny "password must be 12-72 characters"
  case "$password" in
    *:*|*$'\r'*|*$'\n'*) deny "password cannot contain ':', carriage returns or newlines" ;;
  esac
  printf '%s:%s\n' "$sub" "$password" | chpasswd
  passwd -u "$sub" >/dev/null 2>&1 || true
}

set_sftp_account_lock() {
  local sub="$1" action="$2"
  require_sftp_sub_user "$sub"
  id -u "$sub" >/dev/null 2>&1 || return 0
  case "$action" in
    lock) usermod -L "$sub" 2>/dev/null || true ;;
    unlock) usermod -U "$sub" 2>/dev/null || true ;;
    *) deny "usage: sftp-account-lock <sub-account> <lock|unlock>" ;;
  esac
  sftp_account_kill_sessions "$sub"
}

# The account shares the owner's uid, so `pkill -u` would kill the customer's
# PHP workers and cron jobs as well. Match sshd's own process title instead,
# which carries the login name rather than the uid.
sftp_account_kill_sessions() {
  local sub="$1"
  require_sftp_sub_user "$sub"
  pkill -f "^sshd: ${sub}([@ ]|$)" 2>/dev/null || true
}

delete_sftp_account() {
  local sub="$1" chroot where unit
  require_sftp_sub_user "$sub"
  chroot=$(sftp_account_chroot "$sub")
  sftp_account_kill_sessions "$sub"

  if [[ -d "$chroot" ]]; then
    for where in "$chroot"/*; do
      [[ -d "$where" ]] || continue
      unit=$(sftp_account_mount_unit "$where")
      systemctl disable --now "$unit" >/dev/null 2>&1 || true
      rm -f "/etc/systemd/system/$unit"
      # A session that is still attached holds the mount. Detach it rather than
      # leaving the bind in place; the kernel drops it when the last reference
      # goes, and the account is gone by then either way.
      mountpoint -q "$where" && { umount "$where" 2>/dev/null || umount -l "$where" 2>/dev/null || true; }
      rmdir "$where" 2>/dev/null || true
    done
    systemctl daemon-reload
    rmdir "$chroot" 2>/dev/null || true
  fi

  # -f is required, not defensive. userdel decides whether an account is "in
  # use" by scanning for processes owned by its UID, and this account shares
  # the site owner's UID - so a customer with any PHP-FPM worker or cron job
  # running makes a plain userdel exit 8 and leave the passwd entry behind.
  # Measured on a live server: plain userdel refused, -f removed it and left
  # the owner, their home and their files untouched.
  #
  # Never add -r. The home recorded for this account is "/" - it is the chroot
  # root, which is what sshd chdirs to - and -r would aim a recursive delete at
  # it. -f alone does not touch the home directory.
  userdel -f "$sub" 2>/dev/null || true
}

# (Extracted to helper.d/10-php-runtime.sh)

# (Extracted to helper.d/55-quota-mariadb.sh)

# --- clock --------------------------------------------------------------------
# Cheap VPS hosts routinely block outbound UDP 123, so systemd-timesyncd and
# chrony never converge and the clock drifts until TOTP logins stop matching.
# When the kernel clock is not disciplined, read the time from an HTTPS Date
# header instead - it travels over the same 443 the panel already needs - and
# step the clock to it.
TIME_HTTP_SOURCES=(https://time.google.com https://www.cloudflare.com https://www.google.com)
CLOCK_SKEW_THRESHOLD=2   # seconds; a smaller drift is left alone

clock_is_synchronized() {
  [[ "$(timedatectl show -p NTPSynchronized --value 2>/dev/null)" == "yes" ]]
}

http_date_epoch() {
  # Print epoch seconds from the first reachable source's Date header.
  local url header
  for url in "$@"; do
    header="$(curl -sI --max-time 8 -H 'Cache-Control: no-cache' "$url" 2>/dev/null \
      | tr -d '\r' | awk -F': ' 'tolower($1) == "date" { print $2; exit }')"
    [[ -n "$header" ]] || continue
    date -u -d "$header" +%s 2>/dev/null && return 0
  done
  return 1
}

time_sync() {
  local before target skew
  if clock_is_synchronized; then
    echo "clock already disciplined by NTP; nothing to do"
    return 0
  fi
  target="$(http_date_epoch "${TIME_HTTP_SOURCES[@]}" || true)"
  if [[ -z "$target" ]]; then
    echo "no HTTPS time source was reachable; leaving the clock as is (the timer will retry)"
    return 0
  fi
  # Sample the local clock now, after the fetch, so curl round-trip latency
  # is not counted as skew.
  before="$(date -u +%s)"
  skew=$(( target - before ))
  if (( skew < 0 )); then skew=$(( -skew )); fi
  if (( skew < CLOCK_SKEW_THRESHOLD )); then
    echo "clock is within ${skew}s of the HTTPS time source; left as is"
    return 0
  fi
  date -u -s "@${target}" >/dev/null || deny "could not step the system clock"
  hwclock --systohc 2>/dev/null || true
  logger -t spanel-helper -- "time-sync: stepped the clock by ${skew}s (HTTPS Date header)"
  echo "clock stepped by ${skew}s from an HTTPS Date header; now $(date -u +%FT%TZ)"
}

delete_site_php_pools() {
  local user="$1" target="$2" glob dir pool_file php_version removed=""
  glob="$(site_php_pool_glob "$user" "$target")"
  # Pools of the account's own masters, then any the distro master still has.
  for dir in "$SPANEL_PHP_FPM_ROOT"/*/"$user"/pool.d "$PHP_ETC_ROOT"/*/fpm/pool.d; do
    [[ -d "$dir" ]] || continue
    for pool_file in "$dir"/$glob.conf; do
      [[ -f "$pool_file" ]] || continue
      rm -f "$pool_file"
      removed+="${pool_file}"$'\n'
    done
  done
  # Y16: Also purge per-site PHP pool security overrides (version-independent & legacy versioned).
  local sec_key sec_f
  sec_key="spanel-${user}-$(site_root_hash "$target")"
  rm -f -- "/etc/spanel/php-pool-security/${sec_key}.env" 2>/dev/null || true
  for sec_f in "/etc/spanel/php-pool-security/${sec_key}-"*.env; do
    [[ -e "$sec_f" ]] && rm -f -- "$sec_f" 2>/dev/null || true
  done
  # A master whose last pool went is stopped and removed by the re-sync.
  [[ -n "$removed" ]] && reload_php_pool_owners <<<"$removed"
  return 0
}

# Writes the site's pool for its account's own master and brings that master
# up. When the master cannot serve a pool that is new to it - a new site, a
# PHP version change, or the move of an existing site off the distro master -
# the pool goes to the distro master instead, as before per-account masters,
# and site_users.php_fpm_socket() follows: it names the account socket only
# while the account's pool file exists.
ensure_php_pool() {
  local user="$1" target="$2" php_version="$3"
  [[ "$php_version" != "none" ]] || return 0
  require_linux_user "$user"
  require_php_version "$php_version"
  target=$(readlink -m "$target") || deny "cannot resolve $target"
  local pool_name user_dir pool_file legacy_file unit previous=""
  pool_name="$(php_pool_name "$user" "$target" "$php_version")"
  user_dir="$(user_php_fpm_dir "$php_version" "$user")"
  pool_file="${user_dir}/pool.d/${pool_name}.conf"
  legacy_file="$(legacy_php_pool_file "$php_version" "$pool_name")"
  unit="$(user_php_fpm_unit "$php_version" "$user")"
  ensure_php_runtime_dirs "$user"
  # The distro copy of a pool that moved is NOT retired here: callers rewrite
  # the vhost after this returns, and nginx may only reload at the end of a
  # whole batch (update.sh's site refresh). php-fpm-legacy-prune does it once
  # nginx is on the new socket.
  calculate_php_fpm_pool_tuning "$pool_file"
  install -d -m 0755 "$SPANEL_PHP_FPM_ROOT" "${SPANEL_PHP_FPM_ROOT}/${php_version}" "$user_dir" "${user_dir}/pool.d"
  if [[ -f "$pool_file" ]]; then
    previous="$(mktemp)"
    cp -p -- "$pool_file" "$previous"
  fi
  render_php_pool_conf "$pool_name" "$user" "$target" "$(user_php_fpm_socket "$user" "$pool_name")" >"$pool_file"
  chmod 0644 "$pool_file"
  apply_saved_user_limits_to_pool_file "$pool_file" "$user"
  if sync_user_php_fpm_master "$php_version" "$user"; then
    [[ -z "$previous" ]] || rm -f -- "$previous"
    return 0
  fi

  if [[ -n "$previous" ]]; then
    # The site was already served by this master and its vhost names the
    # account socket: moving it now would point nginx at nothing. Put the
    # pool back as it was and report.
    mv -f -- "$previous" "$pool_file"
    sync_user_php_fpm_master "$php_version" "$user" || true
    deny "${unit} did not accept the updated pool ${pool_name}; the previous pool was restored (journalctl -u ${unit})"
  fi

  rm -f -- "$pool_file"
  sync_user_php_fpm_master "$php_version" "$user" || true
  logger -t spanel-helper -- "php-fpm: ${unit} did not start; ${pool_name} stays on php${php_version}-fpm" 2>/dev/null || true
  echo "warning: ${unit} did not start; ${pool_name} is served by php${php_version}-fpm instead (journalctl -u ${unit})" >&2
  render_php_pool_conf "$pool_name" "$user" "$target" "/run/php/${pool_name}.sock" >"$legacy_file"
  chmod 0644 "$legacy_file"
  apply_saved_user_limits_to_pool_file "$legacy_file" "$user"
  ensure_php_fpm_cgroup_dropin "$php_version"
  systemctl reload "php${php_version}-fpm"
  classify_all_tenant_workers
}

ensure_php_runtime_dirs() {
  local user="$1"
  local sess_dir="/var/lib/php/sessions/${user}"
  local upload_dir="/var/lib/php/uploads/${user}"
  ensure_sites_group
  require_linux_user "$user"
  install -d -o root -g "$SPANEL_SITES_GROUP" -m 0750 /var/log/php 2>/dev/null || true
  install -d -o "$user" -g "$user" -m 0700 "$sess_dir"
  # PHP keeps uploaded files in this directory before WordPress renames them
  # into wp-content/uploads. Keep the directory private to the site user, but
  # make it setgid spanel-sites so moved uploads remain readable by nginx.
  install -d -o "$user" -g "$SPANEL_SITES_GROUP" -m 2700 "$upload_dir"
  chmod g+s "$upload_dir" 2>/dev/null || true
}

# Ownership and ACLs for a site tree, and nothing else about its modes: they
# are the owner's to choose in the file manager - a 755 script, a 777 upload
# folder, a 600 secret. This is what runs after anything the owner did not
# ask to reset permissions with: a file manager operation, a new cron job, a
# PHP version change, an update. Resetting modes there undid those choices
# without a word (operator, 2026-09-27). The special bits the file manager
# refuses are still taken off: setuid, setgid on a file, the sticky bit.
own_site_tree() {
  local target="$1" user="$2"
  ensure_sites_group
  require_linux_user "$user"
  chown -R "$user:$SPANEL_SITES_GROUP" "$target"
  if command -v setfacl >/dev/null 2>&1; then
    setfacl -Rb "$target" 2>/dev/null || true
    if [[ -d "$target" ]]; then
      find "$target" -type d -exec setfacl -k {} + 2>/dev/null || true
    fi
  fi
  find "$target" ! -type l -perm /4000 -exec chmod u-s {} + 2>/dev/null || true
  find "$target" -type f -perm /2000 -exec chmod g-s {} + 2>/dev/null || true
  find "$target" ! -type l -perm /1000 -exec chmod -t {} + 2>/dev/null || true
}

# The same, then every folder 755 and every file 644: only for an explicit
# request - the fix-permissions button, a WordPress install, a restore, a
# DirectAdmin import - or for a tree the panel has just put there.
fix_site_tree() {
  local target="$1" user="$2"
  own_site_tree "$target" "$user"
  if [[ -d "$target" ]]; then
    find "$target" -type d -exec chmod 755 {} +
    find "$target" -type d -exec chmod a-s {} + 2>/dev/null || true
    find "$target" -type d -exec chmod -t {} + 2>/dev/null || true
    find "$target" -type f -exec chmod 644 {} +
    protect_site_secret_tree "$target"
  else
    harden_site_file "$target" "$user"
  fi
}

require_ip_or_cidr() {
  [[ "$1" =~ ^[0-9a-fA-F.:/]+$ ]] || deny "invalid IP/CIDR: $1"
}

# Validate and canonicalise an address/network before it reaches ipset. The
# value ends up in an `ipset restore` script, so nothing but a normalised
# network is ever allowed through.
require_ip_or_cidr_normalized() {
  local value="$1" normalized
  require_ip_or_cidr "$value"
  normalized="$(python3 - "$value" <<'PY' 2>/dev/null || true
import ipaddress
import sys

try:
    print(ipaddress.ip_network(sys.argv[1], strict=False))
except ValueError:
    sys.exit(1)
PY
)"
  [[ -n "$normalized" ]] || deny "invalid IP/CIDR: $value"
  [[ "$normalized" =~ ^[0-9a-fA-F.:]+/[0-9]{1,3}$ ]] || deny "invalid IP/CIDR: $value"
  printf '%s' "$normalized"
}

cmd="${1:-}"
shift || true
audit_log "$@"

case "$cmd" in

  # ---- systemctl --------------------------------------------------------
  systemctl)
    [[ $# -ge 2 ]] || deny "usage: systemctl <service> <action>"
    service="$1"; action="$2"
    is_allowed_service "$service" || deny "service not allowed: $service"
    is_in "$action" "${ALLOWED_ACTIONS[@]}" || deny "action not allowed: $action"
    if [[ "$action" == "stop" && ( "$service" == "spanel-api" || "$service" == "redis-server" ) ]]; then
      deny "refusing to stop panel-critical service: $service"
    fi
    exec systemctl "$action" "$service"
    ;;

  daemon-reload)
    exec systemctl daemon-reload
    ;;

  # ---- nginx ------------------------------------------------------------
  nginx-test)
    exec nginx -t
    ;;

  nginx-reload)
    nginx -t
    exec systemctl reload nginx
    ;;
  nginx-custom-write)
    [[ $# -eq 1 ]] || deny "usage: nginx-custom-write <domain>"
    domain="$1"
    require_domain "$domain"
    ensure_nginx_conf_dir_writable
    target="${NGINX_CUSTOM_DIR}/${domain}.conf"
    tmp="${target}.tmp.$$"
    cat >"$tmp"
    if file_has_nul "$tmp"; then
      rm -f "$tmp"
      deny "custom nginx include contains NUL byte"
    fi
    install -m 0664 -o root -g spanel "$tmp" "$target"
    rm -f "$tmp"
    ;;
  nginx-custom-delete)
    [[ $# -eq 1 ]] || deny "usage: nginx-custom-delete <domain>"
    domain="$1"
    require_domain "$domain"
    rm -f "${NGINX_CUSTOM_DIR}/${domain}.conf"
    ;;

  fastcgi-cache-clear)
    [[ $# -eq 0 ]] || deny "usage: fastcgi-cache-clear"
    install -d -o www-data -g www-data -m 0755 /var/cache/nginx/spanel-fastcgi
    find /var/cache/nginx/spanel-fastcgi -mindepth 1 -delete
    ;;

  fastcgi-cache-purge-domain)
    [[ $# -ge 1 && $# -le 64 ]] || deny "usage: fastcgi-cache-purge-domain <domain> [alias...]"
    for _h in "$@"; do
      require_domain "$_h"
    done
    install -d -o www-data -g www-data -m 0755 /var/cache/nginx/spanel-fastcgi
    python3 - /var/cache/nginx/spanel-fastcgi "$@" <<'PY'
import pathlib, re, sys
root = pathlib.Path(sys.argv[1])
hosts = [h.strip().lower() for h in sys.argv[2:] if h.strip()]
pattern = re.compile(
    b"KEY:[ \\t]*(?:https?)(?:GET|HEAD)(?:"
    + b"|".join(re.escape(h.encode("ascii")) for h in hosts)
    + b")(?:/|\\r|\\n|$)"
)
removed = 0
if root.is_dir():
    for p in root.rglob("*"):
        if not p.is_file() or p.is_symlink():
            continue
        try:
            with p.open("rb") as fh:
                head = fh.read(512)
            if pattern.search(head):
                p.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
print(f"files_removed={removed}")
PY
    ;;

  # ---- updates ----------------------------------------------------------
  updates-status)
    echo "SPanel release status:"
    if [[ -f "${SPANEL_DATA_DIR}/update-status.json" ]]; then
      cat "${SPANEL_DATA_DIR}/update-status.json"
    else
      echo "No update status file found."
    fi
    echo ""
    echo "APT upgradable packages:"
    apt list --upgradable 2>/dev/null | sed -n '1,60p' || true
    echo ""
    echo "Unattended upgrades:"
    systemctl is-enabled unattended-upgrades.service 2>/dev/null || true
    systemctl is-active unattended-upgrades.service 2>/dev/null || true
    echo ""
    echo "OS update service:"
    systemctl is-active spanel-os-update.service 2>/dev/null | sed 's/^inactive$/idle/' || true
    journalctl -u spanel-os-update.service -n 16 --no-pager 2>/dev/null | grep -v "Failed to open /run/systemd/transient" || true
    echo ""
    echo "Panel update service:"
    systemctl is-active spanel-panel-update.service 2>/dev/null | sed 's/^inactive$/idle/' || true
    journalctl -u spanel-panel-update.service -n 16 --no-pager 2>/dev/null | grep -v "Failed to open /run/systemd/transient" || true
    echo ""
    echo "Panel update log:"
    if command -v journalctl >/dev/null 2>&1 && systemctl cat spanel-panel-update.service >/dev/null 2>&1; then
      journalctl -u spanel-panel-update.service -n 60 --no-pager 2>/dev/null | grep -v "Failed to open /run/systemd/transient" || true
    fi
    if [[ ! -s /dev/stdin ]]; then :; fi
    if [[ -f /var/log/spanel-panel-update.log ]]; then
      echo "--- /var/log/spanel-panel-update.log (tail) ---"
      tail -n 60 /var/log/spanel-panel-update.log 2>/dev/null || true
    fi
    ;;

  updates-os-run)
    run_os_update
    ;;

  updates-core-stack-patch)
    [[ $# -ge 1 ]] || deny "usage: updates-core-stack-patch <pkg> [pkg...]"
    upgrade_core_stack_packages "$@"
    ;;

  updates-core-blacklist)
    [[ $# -ge 1 ]] || deny "usage: updates-core-blacklist <on|off> [pkg...]"
    set_core_stack_blacklist "$@"
    ;;

  updates-os-auto)
    [[ $# -eq 3 ]] || deny "usage: updates-os-auto <on|off> <security|all> <on|off>"
    configure_unattended_upgrades "$1" "$2" "$3"
    ;;

  updates-panel-run)
    run_panel_update
    ;;

  panel-snapshot-create)
    [[ $# -le 2 ]] || deny "usage: panel-snapshot-create [reason] [keep]"
    panel_snapshot_create "${1:-manual}" "${2:-$DEFAULT_SNAPSHOT_KEEP}"
    ;;

  panel-snapshot-restore)
    [[ $# -ge 1 && $# -le 3 ]] || deny "usage: panel-snapshot-restore <snapshot-id> [--restore-db] [--now]"
    panel_snapshot_restore "$@"
    ;;

  panel-snapshot-delete)
    [[ $# -eq 1 ]] || deny "usage: panel-snapshot-delete <snapshot-id>"
    panel_snapshot_delete "$1"
    ;;

  panel-db-restore)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: panel-db-restore <backup-name> [--now]"
    panel_db_restore "$1" "${2:-}"
    ;;

  panel-dr-key-status)
    [[ $# -eq 0 ]] || deny "usage: panel-dr-key-status"
    panel_dr_key_status
    ;;

  panel-dr-key-init)
    [[ $# -le 1 ]] || deny "usage: panel-dr-key-init [--rotate]"
    panel_dr_key_init "${1:-}"
    ;;

  panel-dr-archive)
    [[ $# -eq 0 ]] || deny "usage: panel-dr-archive"
    PANEL_DR_WORK=""
    trap '[[ -n "${PANEL_DR_WORK:-}" ]] && rm -rf "$PANEL_DR_WORK"' EXIT
    panel_dr_archive
    ;;

  # ---- WAF --------------------------------------------------------------
  waf-status)
    waf_status
    ;;

  waf-install)
    install_waf_engine
    ;;

  # ---- ClamAV malware scanning (optional) -------------------------------
  fail2ban-install)
    [[ $# -eq 0 ]] || deny "usage: fail2ban-install"
    install_fail2ban
    ;;

  fail2ban-remove)
    [[ $# -eq 0 ]] || deny "usage: fail2ban-remove"
    remove_fail2ban
    ;;

  fail2ban-status)
    [[ $# -eq 0 ]] || deny "usage: fail2ban-status"
    fail2ban_status
    ;;

  # ---- DNS Manager (PowerDNS, optional) ---------------------------------
  dns-install)
    [[ $# -eq 0 ]] || deny "usage: dns-install"
    install_dns
    ;;

  dns-remove)
    [[ $# -eq 0 ]] || deny "usage: dns-remove"
    remove_dns
    ;;

  dns-status)
    [[ $# -eq 0 ]] || deny "usage: dns-status"
    dns_status
    ;;

  dns-transfers)
    [[ $# -eq 1 ]] || deny "usage: dns-transfers <on|off>"
    dns_transfers "$1"
    ;;

  # ---- Email (Exim + Dovecot + webmail, optional) -------------------------
  mail-install)
    [[ $# -eq 1 ]] || deny "usage: mail-install <mail-hostname>"
    install_mail "$1"
    ;;

  mail-remove)
    [[ $# -eq 0 ]] || deny "usage: mail-remove"
    remove_mail
    ;;

  mail-status)
    [[ $# -eq 0 ]] || deny "usage: mail-status"
    mail_status
    ;;

  mail-sync)
    [[ $# -eq 0 ]] || deny "usage: mail-sync < mailboxes.json"
    mail_sync
    ;;

  mail-delete-box)
    [[ $# -eq 3 ]] || deny "usage: mail-delete-box <site-user> <domain> <name>"
    mail_delete_box "$1" "$2" "$3"
    ;;

  mail-import)
    [[ $# -eq 4 ]] || deny "usage: mail-import <site-user> <domain> <name> <staged-dir>"
    mail_import "$1" "$2" "$3" "$4"
    ;;

  mail-webmail-host)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: mail-webmail-host <domain> [email]"
    mail_webmail_host "$1" "${2:-}"
    ;;

  mail-webmail-host-remove)
    [[ $# -eq 1 ]] || deny "usage: mail-webmail-host-remove <domain>"
    mail_webmail_host_remove "$1"
    ;;

  mail-webmail-hosts)
    [[ $# -eq 0 ]] || deny "usage: mail-webmail-hosts"
    mail_webmail_hosts
    ;;

  mail-hosts-apply)
    [[ $# -eq 0 ]] || deny "usage: mail-hosts-apply < hosts.json"
    mail_hosts_apply
    ;;

  mail-hosts-remove)
    [[ $# -eq 1 ]] || deny "usage: mail-hosts-remove <domain>"
    mail_hosts_remove "$1"
    ;;

  mail-configure)
    [[ $# -eq 0 ]] || deny "usage: mail-configure < settings.json"
    mail_configure
    ;;

  mail-reconfigure)
    [[ $# -eq 0 ]] || deny "usage: mail-reconfigure"
    mail_reconfigure
    ;;

  mail-webmail-lo-guard)
    [[ $# -eq 0 ]] || deny "usage: mail-webmail-lo-guard"
    mail_apply_webmail_lo_guard
    ;;

  mail-dkim)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: mail-dkim <domain> [selector]"
    mail_dkim "$1" "${2:-spanel}"
    ;;

  mail-dkim-drop)
    [[ $# -eq 2 ]] || deny "usage: mail-dkim-drop <domain> <selector>"
    mail_dkim_drop "$1" "$2"
    ;;

  mail-dkim-export)
    [[ $# -eq 1 ]] || deny "usage: mail-dkim-export <domain>"
    mail_dkim_export "$1"
    ;;

  mail-dkim-import)
    [[ $# -eq 2 ]] || deny "usage: mail-dkim-import <domain> <selector> < key.pem"
    mail_dkim_import "$1" "$2"
    ;;

  mail-log)
    [[ $# -eq 1 ]] || deny "usage: mail-log <lines>"
    mail_log_tail "$1"
    ;;

  mail-queue)
    [[ $# -eq 0 ]] || deny "usage: mail-queue"
    mail_queue_count
    ;;

  mail-queue-list)
    [[ $# -eq 0 ]] || deny "usage: mail-queue-list"
    mail_queue_list
    ;;

  mail-queue-show)
    [[ $# -eq 1 ]] || deny "usage: mail-queue-show <id>"
    mail_queue_show "$1"
    ;;

  mail-queue-action)
    [[ $# -ge 2 ]] || deny "usage: mail-queue-action <retry|freeze|thaw|delete> <id>..."
    mail_queue_action "$@"
    ;;

  mail-queue-retry-all)
    [[ $# -eq 0 ]] || deny "usage: mail-queue-retry-all"
    mail_queue_retry_all
    ;;

  mail-rspamd-log)
    [[ $# -eq 1 ]] || deny "usage: mail-rspamd-log <lines>"
    mail_rspamd_log "$1"
    ;;

  mail-purge-domain)
    [[ $# -eq 2 ]] || deny "usage: mail-purge-domain <site-user> <domain>"
    mail_purge_domain "$1" "$2"
    ;;

  mail-move-domain)
    [[ $# -eq 3 ]] || deny "usage: mail-move-domain <old-user> <new-user> <domain>"
    mail_move_domain "$1" "$2" "$3"
    ;;

  mail-relay-test)
    [[ $# -eq 1 ]] || deny "usage: mail-relay-test <address>"
    mail_relay_test "$1"
    ;;

  fail2ban-banned)
    [[ $# -le 1 ]] || deny "usage: fail2ban-banned [jail]"
    fail2ban_banned_list "${1:-sshd}"
    ;;

  fail2ban-ban)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: fail2ban-ban <ip> [jail]"
    [[ "$1" =~ ^[0-9a-fA-F:./]+$ ]] || deny "not an address: $1"
    jail_name="${2:-sshd}"
    [[ "$jail_name" =~ ^[a-z0-9_-]{1,32}$ ]] || deny "invalid jail: $jail_name"
    fail2ban-client set "$jail_name" banip "$1" >/dev/null 2>&1 || true
    ;;

  fail2ban-unban)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: fail2ban-unban <ip> [jail]"
    [[ "$1" =~ ^[0-9a-fA-F:./]+$ ]] || deny "not an address: $1"
    if [[ -n "${2:-}" ]]; then
      fail2ban-client set "$2" unbanip "$1" >/dev/null 2>&1 || fail2ban-client unban "$1" >/dev/null 2>&1 || deny "could not unban $1"
    else
      fail2ban-client unban "$1" >/dev/null 2>&1 || fail2ban-client set sshd unbanip "$1" >/dev/null 2>&1 || deny "could not unban $1"
    fi
    ;;

  clamav-tune)
    [[ $# -eq 0 ]] || deny "usage: clamav-tune"
    tune_clamd_limits
    ;;

  clamav-daemon-install)
    [[ $# -eq 0 ]] || deny "usage: clamav-daemon-install"
    install_clamav_daemon
    ;;

  clamav-daemon-remove)
    [[ $# -eq 0 ]] || deny "usage: clamav-daemon-remove"
    remove_clamav_daemon
    ;;

  clamav-install)
    install_clamav_engine
    ;;

  clamav-status)
    if command -v clamd >/dev/null 2>&1 || command -v clamscan >/dev/null 2>&1; then
      installed=1
    else
      installed=0
    fi
    if systemctl is-active --quiet clamav-daemon 2>/dev/null; then
      running=1
    else
      running=0
    fi
    echo "installed=${installed} running=${running}"
    ;;

  clamav-start)
    install -d -o clamav -g clamav -m 0755 /run/clamav 2>/dev/null || true
    systemctl enable --now clamav-daemon
    echo "clamav-daemon started"
    ;;

  clamav-stop)
    systemctl disable --now clamav-daemon 2>/dev/null || systemctl stop clamav-daemon
    echo "clamav-daemon stopped"
    ;;

  # ---- Linux Malware Detect (LMD) --------------------------------------
  maldet-install)
    [[ $# -eq 0 ]] || deny "usage: maldet-install"
    install_maldet_engine
    ;;

  maldet-status)
    if [[ -x "$MALDET_BIN" ]]; then echo "installed=1"; else echo "installed=0"; fi
    if maldet_monitor_running; then echo "monitor=1"; else echo "monitor=0"; fi
    maldet_sig_file="${MALDET_HOME}/sigs/maldet.sigs.ver"
    if [[ -f "$maldet_sig_file" ]]; then
      echo "sig_version=$(cat "$maldet_sig_file" 2>/dev/null || echo unknown)"
      echo "sig_updated=$(date -u -r "$maldet_sig_file" +%Y-%m-%dT%H:%M:%SZ 2>/dev/null || echo '')"
    else
      echo "sig_version=unknown"
      echo "sig_updated="
    fi
    ;;

  maldet-update-sigs)
    [[ $# -eq 0 ]] || deny "usage: maldet-update-sigs"
    [[ -x "$MALDET_BIN" ]] || deny "maldet is not installed"
    # Update runs this on every release, so it is also where an install that
    # predates the ignore list picks it up.
    maldet_write_conf
    "$MALDET_BIN" -u --force 2>&1 || true
    freshclam >/dev/null 2>&1 || true
    echo "signatures updated"
    ;;

  maldet-scan)
    # maldet-scan <job-id> <all|recent> <days> <path>...
    [[ $# -ge 4 ]] || deny "usage: maldet-scan <job-id> <all|recent> <days> <path>..."
    run_maldet_scan "$@"
    ;;

  maldet-progress)
    # maldet-progress <job-id>
    [[ $# -eq 1 ]] || deny "usage: maldet-progress <job-id>"
    maldet_scan_progress "$1"
    ;;

  maldet-report)
    [[ $# -eq 1 ]] || deny "usage: maldet-report <scanid>"
    [[ "$1" =~ ^[0-9]{6}-[0-9]{4}\.[0-9]+$ ]] || deny "invalid scanid"
    [[ -x "$MALDET_BIN" ]] || deny "maldet is not installed"
    [[ -f "${MALDET_HOME}/sess/session.${1}" ]] && cat "${MALDET_HOME}/sess/session.${1}" || true
    ;;

  maldet-monitor)
    [[ $# -eq 1 ]] || deny "usage: maldet-monitor <start|stop|status>"
    [[ -x "$MALDET_BIN" ]] || deny "maldet is not installed"
    case "$1" in
      start)
        command -v inotifywait >/dev/null 2>&1 || { export DEBIAN_FRONTEND=noninteractive; apt-get install -y inotify-tools >/dev/null 2>&1; }
        command -v inotifywait >/dev/null 2>&1 || deny "inotify-tools is required for real-time protection and could not be installed"
        write_inotify_sysctl
        grep -qE '^default_monitor_mode=' "$MALDET_CONF" 2>/dev/null || printf 'default_monitor_mode="users"\n' >>"$MALDET_CONF"
        # Run the monitor through maldet.service: its children stay in the unit's
        # cgroup, so `systemctl stop` cleans them all up. A bare `maldet -b -m`
        # daemonises outside systemd and orphans its inotifywait.
        systemctl enable maldet >/dev/null 2>&1 || true
        systemctl restart maldet >/dev/null 2>&1 || true
        for _ in 1 2 3 4 5 6 7 8 9 10; do
          maldet_monitor_running && break
          sleep 1
        done
        maldet_monitor_running && echo "monitor started" || deny "monitor did not start"
        ;;
      stop)
        systemctl disable --now maldet >/dev/null 2>&1 || true
        systemctl reset-failed maldet >/dev/null 2>&1 || true
        "$MALDET_BIN" --kill-monitor >/dev/null 2>&1 || true
        # Kill the supervisor first (it respawns inotifywait), then the watcher.
        pkill -f 'maldet .*--monitor' >/dev/null 2>&1 || true
        sleep 1
        pkill -f 'inotifywait .*maldetect/sess/inotify' >/dev/null 2>&1 || true
        sleep 1
        pkill -9 -f 'inotifywait .*maldetect/sess/inotify' >/dev/null 2>&1 || true
        rm -f "${MALDET_HOME}/tmp/inotifywait.pid" 2>/dev/null || true
        maldet_monitor_running && deny "monitor still running after stop" || echo "monitor stopped"
        ;;
      status)
        if maldet_monitor_running; then echo "running=1"; else echo "running=0"; fi
        echo "watches=$(cat /proc/sys/fs/inotify/max_user_watches 2>/dev/null || echo 0)"
        ;;
      *) deny "usage: maldet-monitor <start|stop|status>" ;;
    esac
    ;;

  waf-update)
    write_modsec_main_conf
    nginx -t
    systemctl reload nginx
    echo "SPanel lightweight WAF rules refreshed"
    ;;

  waf-default-rules)
    write_waf_default_rules
    exec cat /etc/nginx/modsec/spanel-default.conf
    ;;

  waf-custom-rules)
    touch /etc/nginx/modsec/spanel-custom.conf
    exec cat /etc/nginx/modsec/spanel-custom.conf
    ;;

  waf-custom-save)
    save_waf_custom_rules
    ;;
  waf-site-rules)
    [[ $# -eq 1 ]] || deny "usage: waf-site-rules <domain>"
    require_domain "$1"
    exec cat "/etc/nginx/modsec/sites/${1}.conf"
    ;;
  waf-site-save)
    [[ $# -eq 1 ]] || deny "usage: waf-site-save <domain>"
    save_waf_site_rules "$1"
    ;;
  waf-site-delete)
    [[ $# -eq 1 ]] || deny "usage: waf-site-delete <domain>"
    delete_waf_site_rules "$1"
    ;;
  da-backup-dir-ensure)
    [[ $# -eq 0 ]] || deny "usage: da-backup-dir-ensure"
    ensure_da_backup_dir
    ;;
  user-backup-dir-ensure)
    [[ $# -eq 1 ]] || deny "usage: user-backup-dir-ensure <name>"
    ensure_user_backup_dir "$1"
    ;;
  da-import-start)
    [[ $# -eq 2 ]] || deny "usage: da-import-start <archive> <force|noforce>"
    start_da_import "$1" "$2"
    ;;
  da-import-status)
    [[ $# -eq 0 ]] || deny "usage: da-import-status"
    da_import_status
    ;;
  orphans-scan)
    [[ $# -eq 0 ]] || deny "usage: orphans-scan  (live domains on stdin)"
    cleanup_orphans scan
    ;;
  orphans-clean)
    [[ $# -eq 0 ]] || deny "usage: orphans-clean  (live domains on stdin)"
    cleanup_orphans clean
    ;;
  waf-crs-install)
    [[ $# -eq 0 ]] || deny "usage: waf-crs-install"
    install_waf_crs
    ;;
  waf-crs-mode)
    [[ $# -eq 1 ]] || deny "usage: waf-crs-mode <off|detect|block>"
    set_waf_crs_mode "$1"
    ;;
  waf-crs-status)
    [[ $# -eq 0 ]] || deny "usage: waf-crs-status"
    waf_crs_status
    ;;
  http-flood-zones-save)
    [[ $# -eq 0 ]] || deny "usage: http-flood-zones-save"
    save_http_flood_zones
    ;;

  # ---- PHP installation --------------------------------------------------
  php-install)
    [[ $# -eq 1 ]] || deny "usage: php-install <version>"
    install_php_version "$1"
    ;;

  php-safe-upgrade)
    [[ $# -eq 1 ]] || deny "usage: php-safe-upgrade <version>"
    upgrade_php_version "$1"
    ;;

  php-security-harden)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: php-security-harden <version> [strict|balanced|off]"
    harden_php_security "$1" "${2:-strict}"
    ;;

  php-uninstall)
    [[ $# -eq 1 ]] || deny "usage: php-uninstall <version>"
    uninstall_php_version "$1"
    ;;

  php-ext-install)
    [[ $# -eq 2 ]] || deny "usage: php-ext-install <version> <extension>"
    install_php_extension "$1" "$2"
    ;;

  php-ioncube-sync)
    [[ $# -eq 0 ]] || deny "usage: php-ioncube-sync"
    sync_ioncube_loaders
    ;;

  php-opcache-set)
    [[ $# -eq 2 ]] || deny "usage: php-opcache-set <php-version> <0|1>"
    write_php_opcache_switch "$1" "$2"
    ;;

  php-tune-write)
    [[ $# -eq 1 ]] || deny "usage: php-tune-write <php-version>"
    write_php_tune "$1"
    ;;

  php-pool-security-set)
    # PR-20: Per-site open_basedir toggle and granular disable_functions override.
    [[ $# -eq 5 ]] || deny "usage: php-pool-security-set <php-ver> <linux-user> <site-root> <open-basedir:0|1> <disabled-csv|__default__|__none__>"
    _php_ver="$1"; _u="$2"; _root_arg="$3"; _ob="$4"; _df_arg="$5"
    require_php_version "$_php_ver"
    require_linux_user "$_u"
    _root_target=$(require_managed_path "$_root_arg" "$_u")
    [[ "$_ob" == "0" || "$_ob" == "1" ]] || deny "open_basedir must be 0 or 1"
    _df_mode="custom"
    _df_clean=""
    if [[ "$_df_arg" == "__default__" ]]; then
      _df_mode="default"
    elif [[ "$_df_arg" == "__none__" ]]; then
      _df_mode="none"
    else
      IFS=',' read -r -a _df_items <<< "$_df_arg"
      for _fn in "${_df_items[@]}"; do
        case "$_fn" in
          exec|passthru|shell_exec|system|proc_open|popen|pcntl_exec|pcntl_fork|pcntl_signal|pcntl_alarm|pcntl_waitpid|posix_kill|posix_mkfifo|posix_setpgid|posix_setsid|posix_setuid|show_source|highlight_file)
            _df_clean="${_df_clean:+${_df_clean},}${_fn}"
            ;;
          *)
            deny "unsupported disable_functions entry: $_fn"
            ;;
        esac
      done
    fi
    _pool_name="$(php_pool_name "$_u" "$_root_target" "$_php_ver")"
    _sec_key="spanel-${_u}-$(site_root_hash "$_root_target")"
    install -d -o root -g root -m 0755 /etc/spanel/php-pool-security
    _sec_file="/etc/spanel/php-pool-security/${_sec_key}.env"
    [[ ! -L "$_sec_file" ]] || deny "refusing symlink at $_sec_file"
    _sec_tmp="$(mktemp "/etc/spanel/php-pool-security/.${_sec_key}.XXXXXX")"
    {
      printf 'OPEN_BASEDIR_ENABLED=%s\n' "$_ob"
      printf 'DISABLE_FUNCTIONS_MODE=%s\n' "$_df_mode"
      printf 'DISABLE_FUNCTIONS=%s\n' "$_df_clean"
    } > "$_sec_tmp"
    chown root:root "$_sec_tmp"
    chmod 0644 "$_sec_tmp"
    mv -f "$_sec_tmp" "$_sec_file"
    rm -f -- "/etc/spanel/php-pool-security/${_pool_name}.env" 2>/dev/null || true
    ensure_php_pool "$_u" "$_root_target" "$_php_ver"
    echo "php_pool_security_updated=${_sec_key}"
    ;;

  php-pools-retune)
    # Pool sizes are decided when a pool is written. A server that gained RAM
    # keeps the old numbers until every site happens to be touched; this walks
    # them all and rewrites each one against the machine as it is now.
    [[ $# -eq 0 ]] || deny "usage: php-pools-retune"
    retuned=0
    pool_files="$(managed_php_pool_files)"
    while IFS= read -r pool_file; do
      [[ -n "$pool_file" && -f "$pool_file" ]] || continue
      calculate_php_fpm_pool_tuning "$pool_file"
      php_fpm_set_directive "$pool_file" "pm" "$PHP_FPM_PM_MODE"
      php_fpm_set_directive "$pool_file" "pm.max_children" "$PHP_FPM_MAX_CHILDREN"
      php_fpm_set_directive "$pool_file" "pm.process_idle_timeout" "${PHP_FPM_PROCESS_IDLE_TIMEOUT}s"
      php_fpm_set_directive "$pool_file" "pm.max_requests" "$PHP_FPM_MAX_REQUESTS"
      php_fpm_set_directive "$pool_file" "request_terminate_timeout" "${PHP_FPM_REQUEST_TERMINATE_TIMEOUT}s"
      echo "$(basename "$pool_file"): pm.max_children=${PHP_FPM_MAX_CHILDREN} idle=${PHP_FPM_PROCESS_IDLE_TIMEOUT}s max_requests=${PHP_FPM_MAX_REQUESTS}"
      retuned=$((retuned + 1))
    done <<<"$pool_files"
    reload_php_pool_owners <<<"$pool_files"
    echo "retuned ${retuned} pool(s)"
    ;;

  php-fpm-legacy-prune)
    # Run after vhosts were rewritten to the per-account sockets (update.sh
    # does, right after its site refresh): drops the distro-master copies of
    # pools that moved and that no vhost names any more.
    [[ $# -eq 0 ]] || deny "usage: php-fpm-legacy-prune"
    prune_legacy_php_pools
    ;;

  php-config-write)
    [[ $# -eq 1 ]] || deny "usage: php-config-write <version>"
    write_php_config "$1"
    ;;

  php-fpm-retune)
    [[ $# -eq 0 ]] || deny "usage: php-fpm-retune"
    retune_php_fpm_pools
    ;;

  mariadb-retune)
    [[ $# -eq 0 ]] || deny "usage: mariadb-retune"
    retune_mariadb
    ;;

  time-sync)
    [[ $# -eq 0 ]] || deny "usage: time-sync"
    time_sync
    ;;

  time-status)
    [[ $# -eq 0 ]] || deny "usage: time-status"
    if clock_is_synchronized; then echo "synchronized=yes"; else echo "synchronized=no"; fi
    echo "timezone=$(timedatectl show -p Timezone --value 2>/dev/null)"
    now="$(date -u +%s)"
    ref="$(http_date_epoch "${TIME_HTTP_SOURCES[@]}" || true)"
    if [[ -n "$ref" ]]; then
      echo "skew_seconds=$(( ref - now ))"
      echo "reference=https-date"
    else
      echo "skew_seconds="
      echo "reference=none"
    fi
    ;;

  # ---- panel runtime ----------------------------------------------------
  panel-url-set)
    [[ $# -eq 3 ]] || deny "usage: panel-url-set <http|https> <host> <port>"
    scheme="$1"; host="$2"; port="$3"
    require_panel_scheme "$scheme"
    require_panel_host "$host"
    require_port "$port"
    env_set PANEL_PORT "$port"
    env_set PANEL_URL "${scheme}://${host}:${port}"
    env_set ALLOWED_ORIGINS "${scheme}://${host}:${port}"
    if is_domain "$host"; then
      env_set PANEL_DOMAIN "$host"
    else
      env_set PANEL_DOMAIN ""
    fi
    if [[ "$scheme" == "http" ]]; then
      env_set PANEL_SSL_CERT ""
      env_set PANEL_SSL_KEY ""
    fi
    allow_panel_port "$port"
    refresh_tools_nginx
    schedule_panel_restart
    echo "Panel URL: ${scheme}://${host}:${port}"
    ;;

  malware-scan-server)
    # Scan the whole machine. The panel owns the job bookkeeping; this only
    # runs the scanner and leaves its output where the panel can read it.
    [[ $# -eq 1 ]] || deny "usage: malware-scan-server <job-id>"
    run_malware_server_scan "$1"
    ;;

  malware-scan-server-estimate)
    [[ $# -eq 0 ]] || deny "usage: malware-scan-server-estimate"
    printf 'total=%s\n' "$(malware_scan_file_list | wc -l)"
    ;;

  ipv6-status)
    [[ $# -eq 0 ]] || deny "usage: ipv6-status"
    if ipv6_available; then
      echo "available=yes"
    else
      echo "available=no"
    fi
    if ipv6_is_enabled; then
      echo "enabled=yes"
    else
      echo "enabled=no"
    fi
    echo "addresses=$(ipv6_global_addresses | paste -sd, -)"
    ;;

  ipv6-enable)
    [[ $# -eq 0 ]] || deny "usage: ipv6-enable"
    ipv6_available || deny "this server has no global IPv6 address"
    install -d -o root -g spanel -m 0750 /etc/spanel
    : >"$PANEL_IPV6_MARKER"
    chmod 0644 "$PANEL_IPV6_MARKER"
    if ! nginx_ipv6_apply; then
      # nginx_ipv6_apply already put every file back the way it found it.
      rm -f "$PANEL_IPV6_MARKER"
      deny "nginx refused the IPv6 configuration; nothing was changed"
    fi
    refresh_tools_nginx
    schedule_panel_restart
    echo "IPv6 enabled: $(ipv6_global_addresses | paste -sd, -)"
    ;;

  ipv6-disable)
    [[ $# -eq 0 ]] || deny "usage: ipv6-disable"
    rm -f "$PANEL_IPV6_MARKER"
    nginx_ipv6_apply || deny "nginx refused the configuration without IPv6"
    refresh_tools_nginx
    schedule_panel_restart
    echo "IPv6 disabled"
    ;;

  ipv6-apply)
    # Re-apply the switch after an update rewrote the vhosts. No-op when off.
    [[ $# -eq 0 ]] || deny "usage: ipv6-apply"
    if ipv6_is_enabled && ! ipv6_available; then
      # The address went away with the switch left on; do not hand nginx a
      # socket it cannot bind.
      rm -f "$PANEL_IPV6_MARKER"
      nginx_ipv6_apply || deny "nginx refused the configuration without IPv6"
      echo "IPv6 is no longer available on this server; the switch was turned off"
      exit 0
    fi
    nginx_ipv6_apply || deny "nginx refused the IPv6 configuration"
    ipv6_is_enabled && echo "IPv6 applied" || echo "IPv6 is off"
    ;;

  panel-sni-sync)
    # Refresh the certificates the panel can answer a handshake with. Safe to
    # run at any time: it only copies what is already on the machine.
    [[ $# -eq 0 ]] || deny "usage: panel-sni-sync"
    install_sni_renewal_hook
    sync_panel_sni_certificates
    ;;

  panel-ssl-domains)
    # /etc/letsencrypt/live is root-only, so the panel cannot see for itself
    # which of its websites already have a certificate it could borrow.
    [[ $# -eq 0 ]] || deny "usage: panel-ssl-domains"
    for live_dir in /etc/letsencrypt/live/*/; do
      [[ -f "${live_dir}fullchain.pem" && -f "${live_dir}privkey.pem" ]] || continue
      basename "$live_dir"
    done
    ;;

  panel-ssl-selfsigned)
    # The panel should never be reachable in the clear, and a brand new server
    # has no domain and no certificate authority that will vouch for its IP.
    # A self-signed certificate warns the browser once; plain HTTP does not warn
    # anybody while it hands over the admin password.
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: panel-ssl-selfsigned <hostname-or-ip> <port>"
    host="$1"; port="${2:-2222}"
    require_port "$port"
    [[ "$host" =~ ^[A-Za-z0-9.:_-]{1,253}$ ]] || deny "invalid panel hostname: $host"
    install -d -o root -g spanel -m 0750 /etc/spanel
    san="DNS:${host}"
    [[ "$host" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ ]] && san="IP:${host}"
    server_ip="$(hostname -I 2>/dev/null | awk '{print $1}')"
    [[ -n "$server_ip" && "$server_ip" != "$host" ]] && san="${san},IP:${server_ip}"
    openssl req -x509 -newkey rsa:2048 -nodes -days 3650 \
      -keyout /etc/spanel/panel-selfsigned-privkey.pem \
      -out /etc/spanel/panel-selfsigned-fullchain.pem \
      -subj "/CN=${host}" -addext "subjectAltName=${san}" >/dev/null 2>&1 \
      || deny "could not generate a self-signed certificate"
    chown root:spanel /etc/spanel/panel-selfsigned-fullchain.pem /etc/spanel/panel-selfsigned-privkey.pem
    chmod 0640 /etc/spanel/panel-selfsigned-fullchain.pem /etc/spanel/panel-selfsigned-privkey.pem
    env_set PANEL_SSL_CERT "/etc/spanel/panel-selfsigned-fullchain.pem"
    env_set PANEL_SSL_KEY "/etc/spanel/panel-selfsigned-privkey.pem"
    env_set PANEL_SSL_MODE "selfsigned"
    env_set PANEL_URL "https://${host}:${port}"
    env_set ALLOWED_ORIGINS "https://${host}:${port}"
    allow_panel_port "$port"
    refresh_tools_nginx
    schedule_panel_restart
    echo "Panel is on a self-signed certificate: https://${host}:${port}"
    ;;

  panel-ssl-use-domain)
    # A domain hosted here that already has a real certificate is a better
    # answer than a self-signed one, and than asking a certificate authority
    # for a second certificate covering the same name.
    [[ $# -eq 2 ]] || deny "usage: panel-ssl-use-domain <domain> <port>"
    domain="$1"; port="$2"
    require_domain "$domain"
    require_port "$port"
    live_dir="/etc/letsencrypt/live/${domain}"
    [[ -f "${live_dir}/fullchain.pem" && -f "${live_dir}/privkey.pem" ]] \
      || deny "no certificate for ${domain}; issue SSL for that website first"
    install -d -o root -g spanel -m 0750 /etc/spanel
    install -m 0640 -o root -g spanel "${live_dir}/fullchain.pem" /etc/spanel/panel-fullchain.pem
    install -m 0640 -o root -g spanel "${live_dir}/privkey.pem" /etc/spanel/panel-privkey.pem
    env_set PANEL_DOMAIN "$domain"
    env_set PANEL_SSL_CERT "/etc/spanel/panel-fullchain.pem"
    env_set PANEL_SSL_KEY "/etc/spanel/panel-privkey.pem"
    env_set PANEL_SSL_MODE "domain"
    env_set PANEL_URL "https://${domain}:${port}"
    env_set ALLOWED_ORIGINS "https://${domain}:${port}"
    install_panel_cert_renewal_hook
    install_sni_renewal_hook
    sync_panel_sni_certificates >/dev/null
    allow_panel_port "$port"
    refresh_tools_nginx
    schedule_panel_restart
    echo "Panel now uses the certificate of ${domain}: https://${domain}:${port}"
    ;;

  panel-ssl-install)
    [[ $# -ge 2 && $# -le 3 ]] || deny "usage: panel-ssl-install <domain> <port> [email]"
    domain="$1"; port="$2"; email="${3:-}"
    require_domain "$domain"
    require_port "$port"
    # Webroot, not standalone: standalone needs port 80 to itself, which meant
    # stopping nginx — every website on the box went down for the ten seconds
    # certbot spent talking to Let's Encrypt, to issue a certificate for the
    # panel. The default vhost serves the challenge instead.
    install -d -o root -g spanel -m 0755 /var/www/spanel-acme/.well-known/acme-challenge
    certbot_args=(certonly --webroot -w /var/www/spanel-acme
      -d "$domain" \
      --agree-tos \
      --non-interactive \
      --keep-until-expiring \
      --deploy-hook "install -d -o root -g spanel -m 0750 /etc/spanel && install -m 0640 -o root -g spanel /etc/letsencrypt/live/${domain}/fullchain.pem /etc/spanel/panel-fullchain.pem && install -m 0640 -o root -g spanel /etc/letsencrypt/live/${domain}/privkey.pem /etc/spanel/panel-privkey.pem")
    if [[ -n "$email" ]]; then
      require_email "$email"
      certbot_args+=(--email "$email")
    else
      certbot_args+=(--register-unsafely-without-email)
    fi
    # certbot exits 1 for "certificate not yet due for renewal" even with
    # --keep-until-expiring - that is certbot telling us it did nothing, not
    # that anything is wrong. Pressing the button a second time (or reinstalling
    # the panel) hits this every time after the first real issue. The only
    # thing that actually matters is whether a usable certificate exists on
    # disk afterwards; if certbot failed and there still isn't one, that is a
    # real failure and must propagate.
    certbot "${certbot_args[@]}" || {
      rc=$?
      [[ -f "/etc/letsencrypt/live/${domain}/fullchain.pem" ]] || exit "$rc"
    }
    install -d -o root -g spanel -m 0750 /etc/spanel
    install -m 0640 -o root -g spanel "/etc/letsencrypt/live/${domain}/fullchain.pem" /etc/spanel/panel-fullchain.pem
    install -m 0640 -o root -g spanel "/etc/letsencrypt/live/${domain}/privkey.pem" /etc/spanel/panel-privkey.pem
    env_set PANEL_DOMAIN "$domain"
    env_set PANEL_PORT "$port"
    env_set PANEL_SSL_CERT "/etc/spanel/panel-fullchain.pem"
    env_set PANEL_SSL_KEY "/etc/spanel/panel-privkey.pem"
    env_set PANEL_SSL_MODE letsencrypt
    env_set PANEL_URL "https://${domain}:${port}"
    env_set ALLOWED_ORIGINS "https://${domain}:${port}"
    if [[ -n "$email" ]]; then
      env_set SSL_EMAIL "$email"
    fi
    allow_panel_port "$port"
    refresh_tools_nginx
    schedule_panel_restart
    echo "Panel SSL enabled: https://${domain}:${port}"
    ;;

  # ---- certbot ----------------------------------------------------------
  certbot-issue)
    [[ $# -ge 1 ]] || deny "usage: certbot-issue <domain> [alias-domain ...] [email]"
    domain="$1"; shift
    email=""
    domains=("$domain")
    require_domain "$domain"
    while [[ $# -gt 0 ]]; do
      if [[ "$1" == *@* ]]; then
        [[ $# -eq 1 ]] || deny "email must be the final certbot-issue argument"
        email="$1"
        shift
        break
      fi
      require_domain "$1"
      domains+=("$1")
      shift
    done
    install -d -o root -g spanel -m 0755 /var/www/spanel-acme/.well-known/acme-challenge
    if [[ -f "/etc/nginx/conf.d/${domain}.conf" ]]; then
      if grep -q "/var/lib/spanel/acme-challenges" "/etc/nginx/conf.d/${domain}.conf"; then
        cp -a "/etc/nginx/conf.d/${domain}.conf" "/etc/nginx/conf.d/${domain}.conf.bak"
        sed -i 's#/var/lib/spanel/acme-challenges#/var/www/spanel-acme#g' "/etc/nginx/conf.d/${domain}.conf"
        nginx -t && systemctl reload nginx
      elif ! grep -q "well-known/acme-challenge" "/etc/nginx/conf.d/${domain}.conf"; then
        cp -a "/etc/nginx/conf.d/${domain}.conf" "/etc/nginx/conf.d/${domain}.conf.bak"
        python3 - "$domain" <<'PY'
from pathlib import Path
import sys

domain = sys.argv[1]
path = Path(f"/etc/nginx/conf.d/{domain}.conf")
content = path.read_text(encoding="utf-8")
block = """\

    # SPANEL ACME CHALLENGE
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/spanel-acme;
        default_type text/plain;
        try_files $uri =404;
        access_log off;
        auth_basic off;
    }
"""
marker = "    client_max_body_size"
if marker in content:
    line_end = content.find("\n", content.find(marker))
    content = content[: line_end + 1] + block + content[line_end + 1 :]
else:
    content = content.replace("\n    location / {", block + "\n    location / {", 1)
path.write_text(content, encoding="utf-8")
PY
        nginx -t && systemctl reload nginx
      fi
    fi
    # --allow-subset-of-names: the panel now always asks for www.<domain> too
    # (nginx always listens on it) - a domain with no working www DNS record
    # must not turn a working bare-domain issuance into a total failure.
    args=(certonly --webroot -w /var/www/spanel-acme --cert-name "$domain" --non-interactive --agree-tos --expand --keep-until-expiring --allow-subset-of-names)
    for cert_domain in "${domains[@]}"; do
      args+=(-d "$cert_domain")
    done
    if [[ -n "$email" ]]; then
      require_email "$email"
      args+=(--email "$email")
    else
      args+=(--register-unsafely-without-email)
    fi
    # certbot exits 1 for "certificate not yet due for renewal" even with
    # --keep-until-expiring, even though nothing is wrong - it just means the
    # existing certificate is still good and it changed nothing. set -e would
    # otherwise abort here, before the nginx --install step ever runs, on
    # every re-issue request (a second click on "Cai SSL", --expand adding a
    # domain to an already-fresh cert, a panel reinstall). Only a call that
    # leaves no usable certificate on disk is a real failure.
    certbot "${args[@]}" || {
      rc=$?
      [[ -f "/etc/letsencrypt/live/${domain}/fullchain.pem" ]] || exit "$rc"
    }
    # install --nginx is only ever pointed at the primary domain, never the
    # aliases/redirects. render_vhost() always puts both "$domain" and
    # "www.$domain" in the SAME server block's server_name line (see
    # nginx._server_names), so certbot's nginx plugin matching on "$domain"
    # already wires up www too - no need to ask for it separately. Asking for
    # a redirect-domain alias here is what broke: it has no server block of
    # its own (that is SPanel's own job - see _append_certbot_redirect_vhosts,
    # which reuses this same certificate file once the panel re-renders the
    # vhost), so certbot's nginx plugin fell back to the first server block
    # it could find - the default_server tools vhost - and cloned it under
    # the alias's name, serving the wrong certificate and exposing whatever
    # that vhost has (phpMyAdmin) under an unrelated domain. Reproduced live,
    # twice: once for a redirect domain with no DNS here at all, and again
    # for one whose DNS was fixed and made it into the certificate - the
    # missing server block, not a missing SAN, was the actual cause both times.
    install_args=(install --nginx --cert-name "$domain" --non-interactive --redirect --expand -d "$domain")
    rc=0
    certbot "${install_args[@]}" || rc=$?
    # The panel can be opened on this domain now, so it needs the certificate.
    install_sni_renewal_hook
    sync_panel_sni_certificates >/dev/null
    exit "$rc"
    ;;

  certbot-renew)
    # certbot spreads scheduled renewals over up to eight minutes so every
    # server on earth does not call Let's Encrypt at midnight. That is right for
    # the timer and wrong here: somebody pressed a button and is watching.
    exec certbot renew --quiet --no-random-sleep-on-renew
    ;;
  certbot-renew-soon)
    [[ $# -le 1 ]] || deny "usage: certbot-renew-soon [days]"
    renew_ssl_soon "${1:-10}"
    ;;
  certbot-auto-renew-install)
    write_ssl_auto_renew_timer
    echo "SSL auto-renew timer installed"
    ;;
  manual-ssl-install)
    [[ $# -eq 1 ]] || deny "usage: manual-ssl-install <domain>"
    install_manual_ssl "$1"
    sync_panel_sni_certificates >/dev/null
    ;;
  manual-ssl-remove)
    [[ $# -eq 1 ]] || deny "usage: manual-ssl-remove <domain>"
    remove_manual_ssl "$1"
    sync_panel_sni_certificates >/dev/null
    ;;
  certbot-delete)
    [[ $# -eq 1 ]] || deny "usage: certbot-delete <domain>"
    delete_ssl_cert "$1"
    ;;
  certbot-dns-cloudflare-install)
    [[ $# -eq 0 ]] || deny "usage: certbot-dns-cloudflare-install"
    install_certbot_dns_cloudflare
    ;;
  cloudflare-ssl-issue)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: cloudflare-ssl-issue <zone> [email]"
    cloudflare_ssl_issue "$1" "${2:-}"
    ;;
  ssl-cert-info)
    [[ $# -eq 1 ]] || deny "usage: ssl-cert-info <cert-name>"
    ssl_cert_info "$1"
    ;;

  # ---- firewall (iptables + ipset) ---------------------------------------
  # The ufw-* / nginx-blocklist-* names are kept as aliases so an API process
  # that has not been restarted yet keeps working during an update.
  firewall-status|ufw-status)
    firewall_status
    ;;
  firewall-list|ufw-list)
    firewall_list_json
    ;;
  firewall-enable|ufw-enable)
    # Saved as on only when it can be applied: without ipset the setting said
    # on while nothing filtered.
    firewall_require_tools
    firewall_set_state enabled
    firewall_apply
    ;;
  firewall-disable|ufw-disable)
    firewall_set_state disabled
    firewall_apply
    ;;
  firewall-reload|ufw-reload)
    firewall_apply
    ;;
  firewall-apply)
    firewall_apply
    ;;
  firewall-flush)
    firewall_flush
    ;;
  firewall-migrate)
    firewall_migrate
    ;;
  firewall-repair)
    firewall_repair
    ;;
  firewall-allow-port|ufw-allow-port)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: firewall-allow-port <port> [proto]"
    firewall_add_rule allow "" "$1" "${2:-tcp}"
    ;;
  firewall-panel-allow-port|ufw-panel-allow-port)
    [[ $# -eq 1 ]] || deny "usage: firewall-panel-allow-port <port>"
    allow_panel_port "$1"
    echo "Panel port ${1} is open"
    ;;
  firewall-allow-ip|ufw-allow-ip)
    [[ $# -ge 1 && $# -le 3 ]] || deny "usage: firewall-allow-ip <ip> [port] [proto]"
    firewall_add_rule allow "$1" "${2:-}" "${3:-tcp}"
    ;;
  firewall-deny-ip|ufw-deny-ip)
    [[ $# -ge 1 && $# -le 3 ]] || deny "usage: firewall-deny-ip <ip> [port] [proto]"
    firewall_add_rule deny "$1" "${2:-}" "${3:-tcp}"
    ;;
  firewall-delete|ufw-delete)
    [[ $# -eq 1 && "$1" =~ ^[0-9]+$ ]] || deny "usage: firewall-delete <rule-id>"
    firewall_delete_rule "$1"
    ;;
  firewall-blocklist-status|nginx-blocklist-status|ufw-blocklist-status)
    firewall_blocklist_status
    ;;
  firewall-blocklist-timer-install|nginx-blocklist-timer-install|ufw-blocklist-timer-install)
    firewall_blocklist_write_timer
    echo "IP blocklist timer installed"
    ;;
  firewall-blocklist-add|nginx-blocklist-add|ufw-blocklist-add)
    [[ $# -eq 1 ]] || deny "usage: firewall-blocklist-add <url>"
    firewall_blocklist_add_url "$1"
    ;;
  firewall-blocklist-delete|nginx-blocklist-delete|ufw-blocklist-delete)
    [[ $# -eq 1 ]] || deny "usage: firewall-blocklist-delete <url>"
    firewall_blocklist_delete_url "$1"
    ;;
  firewall-blocklist-run|nginx-blocklist-run|ufw-blocklist-run)
    [[ $# -eq 0 ]] || deny "usage: firewall-blocklist-run"
    firewall_blocklist_run
    ;;

  # ---- filesystem -------------------------------------------------------
  chown-www)
    [[ $# -eq 1 ]] || deny "usage: chown-www <path>"
    target=$(require_managed_path "$1")
    chown -R www-data:www-data "$target"
    find "$target" -type d -exec chmod 755 {} +
    find "$target" -type d -exec chmod a-s {} + 2>/dev/null || true
    find "$target" -type d -exec chmod -t {} + 2>/dev/null || true
    find "$target" -type f -exec chmod 644 {} +
    protect_site_secret_tree "$target"
    ;;

  fix-permissions)
    [[ $# -ge 1 && $# -le 2 ]] || deny "usage: fix-permissions <path> [site-user]"
    target=$(require_managed_path "$1" "${2:-}")
    if [[ $# -eq 2 ]]; then
      fix_site_tree "$target" "$2"
      exit 0
    fi
    chown -R www-data:www-data "$target"
    if command -v setfacl >/dev/null 2>&1; then
      setfacl -Rb "$target" 2>/dev/null || true
      find "$target" -type d -exec setfacl -k {} + 2>/dev/null || true
    fi
    find "$target" -type d -exec chmod 755 {} +
    find "$target" -type d -exec chmod a-s {} + 2>/dev/null || true
    find "$target" -type d -exec chmod -t {} + 2>/dev/null || true
    find "$target" -type f -exec chmod 644 {} +
    protect_site_secret_tree "$target"
    ;;

  site-path-fix)
    # After a file manager operation (save, rename, move, copy, extract, new
    # file or folder): the owner and group are put right, the modes are not
    # touched. What is new was created with 644/755 already.
    [[ $# -eq 2 ]] || deny "usage: site-path-fix <path> <site-user>"
    target=$(require_managed_path "$1" "$2")
    own_site_tree "$target" "$2"
    ;;

  site-chmod)
    # Apply an explicit mode to one entry inside a managed site tree.
    # Runs as root on purpose: the site user is not a member of the site group,
    # so a chmod performed as that user has its setgid bit cleared by the
    # kernel, which would silently break group inheritance on site folders.
    [[ $# -eq 4 ]] || deny "usage: site-chmod <site-user> <site-root> <absolute-path> <mode>"
    user="$1"; root_arg="$2"; path_arg="$3"; mode_arg="$4"
    require_linux_user "$user"
    # Five digits is the fully explicit form the panel sends, so chmod applies
    # the special digit on directories instead of preserving the existing one.
    [[ "$mode_arg" =~ ^[0-7]{3,5}$ ]] || deny "invalid mode: $mode_arg"
    target=$(require_bound_managed_path "$user" "$root_arg" "$path_arg")
    [[ -L "$target" ]] && deny "refusing to chmod a symlink: $target"
    [[ -e "$target" ]] || deny "path not found: $target"
    [[ "$(stat -c '%U' "$target")" == "$user" ]] || deny "path is not owned by $user: $target"
    chmod "$mode_arg" -- "$target"
    ;;

  site-document-root-ensure)
    [[ $# -eq 3 ]] || deny "usage: site-document-root-ensure <site-user> <site-root> <relative-path>"
    user="$1"; root_arg="$2"; rel_arg="$3"
    ensure_sites_group
    require_linux_user "$user"
    root_target=$(require_managed_path "$root_arg" "$user")
    [[ "$rel_arg" =~ ^[A-Za-z0-9._-]+(/[A-Za-z0-9._-]+)*$ ]] || deny "unsafe relative path: $rel_arg"
    case "$rel_arg" in
      ""|"/"|/*|*$'\n'*|"."|".."|"./"*|"../"*|*"/."|*"/.."|*"/./"*|*"/../"*) deny "unsafe relative path: $rel_arg" ;;
    esac
    target=$(require_safe_path "$root_target" "$root_target/$rel_arg")
    mkdir -p -- "$target"
    harden_site_dir_path "$root_target" "$target" "$user"
    ;;

  site-file-write)
    [[ $# -eq 3 || $# -eq 4 ]] || deny "usage: site-file-write <site-user> <site-root> <relative-path> [0644|0640]"
    user="$1"; root_arg="$2"; rel_arg="$3"; mode_arg="${4:-0644}"
    require_linux_user "$user"
    [[ "$mode_arg" == "0644" || "$mode_arg" == "0640" ]] || deny "invalid file mode: $mode_arg"
    ensure_sites_group
    root_target=$(require_managed_path "$root_arg" "$user")
    case "$rel_arg" in
      ""|"/"|/*|*$'\n'*|".."|"../"*|*"/.."|*"/../"*) deny "unsafe relative path: $rel_arg" ;;
    esac
    python3 -c '
import grp, os, pwd, secrets, stat, sys

home_root, username, groupname, root_target, rel_arg, mode_arg, dir_mode_oct = sys.argv[1:8]
pw = pwd.getpwnam(username)
gid = grp.getgrnam(groupname).gr_gid
dir_mode = int(dir_mode_oct, 8)
req_mode = int(mode_arg, 8)
dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

home_abs = os.path.normpath(os.path.join(home_root, username))
root_abs = os.path.normpath(root_target)
if root_abs != home_abs and not root_abs.startswith(home_abs + "/"):
    sys.stderr.write("site root outside user home\n")
    sys.exit(1)

root_parts = [p for p in os.path.relpath(root_abs, home_abs).split("/") if p not in ("", ".")]
rel_parts = [p for p in rel_arg.split("/") if p not in ("", ".")]
if not rel_parts or any(p == ".." for p in rel_parts):
    sys.stderr.write("unsafe relative path\n")
    sys.exit(1)

dfd = os.open(home_root, dir_flags)
try:
    nfd = os.open(username, dir_flags, dir_fd=dfd)
    os.close(dfd)
    dfd = nfd
    for seg in root_parts:
        nfd = os.open(seg, dir_flags, dir_fd=dfd)
        os.close(dfd)
        dfd = nfd
    for seg in rel_parts[:-1]:
        created = False
        try:
            st_pre = os.lstat(seg, dir_fd=dfd)
            if stat.S_ISLNK(st_pre.st_mode) or not stat.S_ISDIR(st_pre.st_mode):
                sys.stderr.write(f"refusing symlink or non-directory parent: {seg}\n")
                sys.exit(1)
        except FileNotFoundError:
            os.mkdir(seg, dir_mode, dir_fd=dfd)
            created = True
        nfd = os.open(seg, dir_flags, dir_fd=dfd)
        st = os.fstat(nfd)
        if st.st_uid not in (0, pw.pw_uid):
            os.close(nfd)
            sys.stderr.write(f"foreign directory owner: {seg}\n")
            sys.exit(1)
        if created or st.st_uid != pw.pw_uid or st.st_gid != gid:
            os.fchown(nfd, pw.pw_uid, gid)
            os.fchmod(nfd, dir_mode)
        os.close(dfd)
        dfd = nfd

    leaf = rel_parts[-1]
    existing_mode = None
    try:
        st_leaf = os.lstat(leaf, dir_fd=dfd)
        if stat.S_ISLNK(st_leaf.st_mode):
            sys.stderr.write(f"refusing to write through a symlink: {leaf}\n")
            sys.exit(1)
        if stat.S_ISDIR(st_leaf.st_mode):
            sys.stderr.write(f"cannot write a directory: {leaf}\n")
            sys.exit(1)
        existing_mode = stat.S_IMODE(st_leaf.st_mode) & 0o777
    except FileNotFoundError:
        pass

    final_mode = existing_mode if (existing_mode is not None and mode_arg == "0644") else req_mode
    tmp_name = f".{leaf}.spanel-write-{secrets.token_hex(8)}"
    fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
    try:
        stdin_buf = sys.stdin.buffer
        while True:
            chunk = stdin_buf.read(256 * 1024)
            if not chunk:
                break
            os.write(fd, chunk)
        os.fchown(fd, pw.pw_uid, gid)
        os.fchmod(fd, final_mode)
    except Exception:
        os.close(fd)
        try:
            os.unlink(tmp_name, dir_fd=dfd)
        except OSError:
            pass
        raise
    else:
        os.close(fd)
    os.replace(tmp_name, leaf, src_dir_fd=dfd, dst_dir_fd=dfd)
finally:
    os.close(dfd)
' "$HOME_ROOT" "$user" "$SPANEL_SITES_GROUP" "$root_target" "$rel_arg" "$mode_arg" "$SITE_DIR_MODE"
    ;;

  site-file-delete)
    [[ $# -eq 3 ]] || deny "usage: site-file-delete <site-user> <site-root> <relative-path>"
    user="$1"; root_arg="$2"; rel_arg="$3"
    require_linux_user "$user"
    expected_uid=$(id -u "$user" 2>/dev/null) || deny "panel Linux user does not exist: $user"
    root_target=$(require_managed_path "$root_arg" "$user")
    case "$rel_arg" in
      ""|"/"|/*|*$'\n'*|"."|".."|"./"*|"../"*|*"/."|*"/.."|*"/./"*|*"/../"*) deny "unsafe relative path: $rel_arg" ;;
    esac
    python3 - "$HOME_ROOT" "$user" "$expected_uid" "$root_target" "$rel_arg" <<'PY'
import os
import stat
import sys

home_root, user, expected_uid_raw, root_target, rel_arg = sys.argv[1:6]
expected_uid = int(expected_uid_raw)
base = os.path.normpath(os.path.join(home_root, user))
root = os.path.normpath(root_target)
target = os.path.normpath(os.path.join(root, rel_arg))

if os.path.dirname(root) not in (base, os.path.join(base, "apps")):
    raise SystemExit("invalid site root")
if not target.startswith(root + os.sep):
    raise SystemExit("target outside site root")

rel = os.path.relpath(target, base)
if rel.startswith("..") or rel == ".":
    raise SystemExit("target outside site root")

parts = [p for p in rel.split(os.sep) if p]
if not parts:
    raise SystemExit("refusing to delete base directory")

def open_child_dir(parent_fd, name):
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)

base_fd = os.open(base, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
parent_fd = base_fd
try:
    for part in parts[:-1]:
        next_fd = open_child_dir(parent_fd, part)
        if parent_fd != base_fd:
            os.close(parent_fd)
        parent_fd = next_fd

    leaf = parts[-1]
    try:
        st = os.lstat(leaf, dir_fd=parent_fd)
    except FileNotFoundError:
        raise SystemExit(0)
    if stat.S_ISDIR(st.st_mode):
        raise SystemExit(f"refusing to delete directory via site-file-delete: {target}")
    if st.st_uid != expected_uid:
        raise SystemExit(f"refusing to delete file not owned by {user} (uid={st.st_uid}): {target}")
    os.unlink(leaf, dir_fd=parent_fd)
finally:
    try:
        if parent_fd != base_fd:
            os.close(parent_fd)
    finally:
        os.close(base_fd)
PY
    ;;

  site-file-install)
    [[ $# -eq 4 ]] || deny "usage: site-file-install <site-user> <site-root> <relative-path> <staged-path>"
    user="$1"; root_arg="$2"; rel_arg="$3"; staged_arg="$4"
    require_linux_user "$user"
    ensure_sites_group
    root_target=$(require_managed_path "$root_arg" "$user")
    case "$rel_arg" in
      ""|"/"|/*|*$'\n'*|".."|"../"*|*"/.."|*"/../"*) deny "unsafe relative path: $rel_arg" ;;
    esac
    [[ "$staged_arg" == /tmp/spanel-upload-* ]] || deny "invalid staged upload path"
    [[ ! -L "$staged_arg" ]] || deny "staged upload cannot be a symlink"
    staged=$(readlink -e -- "$staged_arg") || deny "staged upload not found"
    [[ "$staged" == /tmp/spanel-upload-* && -f "$staged" ]] || deny "invalid staged upload"
    [[ "$(stat -c '%U' -- "$staged")" == "spanel" ]] || deny "staged upload must be owned by spanel"
    target=$(require_safe_path "$root_target" "$root_target/$rel_arg")
    python3 - "$HOME_ROOT" "$user" "$SPANEL_SITES_GROUP" "$root_target" "$rel_arg" "$staged" "$SITE_DIR_MODE" <<'PY'
import grp, os, pwd, secrets, stat, sys

home_root, username, groupname, root_target, rel_arg, staged_path, dir_mode_oct = sys.argv[1:8]
pw = pwd.getpwnam(username)
spanel_pw = pwd.getpwnam("spanel")
gid = grp.getgrnam(groupname).gr_gid
dir_mode = int(dir_mode_oct, 8)
dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW

home_abs = os.path.normpath(os.path.join(home_root, username))
root_abs = os.path.normpath(root_target)
if root_abs != home_abs and not root_abs.startswith(home_abs + "/"):
    sys.stderr.write("site root outside user home\n")
    sys.exit(1)

root_parts = [p for p in os.path.relpath(root_abs, home_abs).split("/") if p not in ("", ".")]
rel_parts = [p for p in rel_arg.split("/") if p not in ("", ".")]
if not rel_parts or any(p == ".." for p in rel_parts):
    sys.stderr.write("unsafe relative path\n")
    sys.exit(1)

src_fd = os.open(staged_path, os.O_RDONLY | os.O_NOFOLLOW)
try:
    st_src = os.fstat(src_fd)
    if not stat.S_ISREG(st_src.st_mode) or st_src.st_uid != spanel_pw.pw_uid:
        sys.stderr.write("invalid staged upload file or owner\n")
        sys.exit(1)
    dfd = os.open(home_root, dir_flags)
    try:
        nfd = os.open(username, dir_flags, dir_fd=dfd)
        os.close(dfd)
        dfd = nfd
        for seg in root_parts:
            nfd = os.open(seg, dir_flags, dir_fd=dfd)
            os.close(dfd)
            dfd = nfd
        for seg in rel_parts[:-1]:
            created = False
            try:
                st_pre = os.lstat(seg, dir_fd=dfd)
                if stat.S_ISLNK(st_pre.st_mode) or not stat.S_ISDIR(st_pre.st_mode):
                    sys.stderr.write(f"refusing symlink or non-directory parent: {seg}\n")
                    sys.exit(1)
            except FileNotFoundError:
                os.mkdir(seg, dir_mode, dir_fd=dfd)
                created = True
            nfd = os.open(seg, dir_flags, dir_fd=dfd)
            st = os.fstat(nfd)
            if st.st_uid not in (0, pw.pw_uid):
                os.close(nfd)
                sys.stderr.write(f"foreign directory owner: {seg}\n")
                sys.exit(1)
            if created or st.st_uid != pw.pw_uid or st.st_gid != gid:
                os.fchown(nfd, pw.pw_uid, gid)
                os.fchmod(nfd, dir_mode)
            os.close(dfd)
            dfd = nfd

        leaf = rel_parts[-1]
        try:
            st_leaf = os.lstat(leaf, dir_fd=dfd)
            if stat.S_ISLNK(st_leaf.st_mode):
                sys.stderr.write(f"refusing to write through a symlink: {leaf}\n")
                sys.exit(1)
            if stat.S_ISDIR(st_leaf.st_mode):
                sys.stderr.write(f"cannot overwrite directory: {leaf}\n")
                sys.exit(1)
        except FileNotFoundError:
            pass

        tmp_name = f".{leaf}.spanel-install-{secrets.token_hex(8)}"
        dst_fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        try:
            while True:
                buf = os.read(src_fd, 1024 * 1024)
                if not buf:
                    break
                os.write(dst_fd, buf)
            os.fchown(dst_fd, pw.pw_uid, gid)
            os.fchmod(dst_fd, 0o644)
        except Exception:
            os.close(dst_fd)
            try:
                os.unlink(tmp_name, dir_fd=dfd)
            except OSError:
                pass
            raise
        else:
            os.close(dst_fd)
        os.replace(tmp_name, leaf, src_dir_fd=dfd, dst_dir_fd=dfd)
    finally:
        os.close(dfd)
finally:
    os.close(src_fd)
try:
    os.unlink(staged_path)
except OSError:
    pass
PY
    fix_site_tree "$target" "$user"
    install -d -o www-data -g www-data -m 0755 /var/cache/nginx/spanel-fastcgi
    find /var/cache/nginx/spanel-fastcgi -mindepth 1 -delete
    ;;

  site-populate)
    # Replace a managed site's tree from a panel-staged copy, as root, because
    # the site directory belongs to its Linux user and the panel process
    # (spanel) cannot write into it. Used by the DirectAdmin importer and the
    # full-user restore. The staged tree lives under the panel-owned import
    # staging area; symlinks and device nodes are dropped so a crafted backup
    # cannot smuggle one into the served tree.
    [[ $# -eq 3 ]] || deny "usage: site-populate <site-user> <site-root> <staged-source-dir>"
    user="$1"; root_arg="$2"; src_arg="$3"
    require_linux_user "$user"
    root_target=$(require_managed_path "$root_arg" "$user")
    case "$src_arg" in
      /var/lib/spanel/import-stage/*|/var/lib/spanel/da-import/*) : ;;
      *) deny "staged source must be under /var/lib/spanel/import-stage" ;;
    esac
    [[ ! -L "$src_arg" ]] || deny "staged source cannot be a symlink"
    src=$(readlink -e -- "$src_arg") || deny "staged source not found"
    case "$src/" in
      /var/lib/spanel/import-stage/*/|/var/lib/spanel/da-import/*/) : ;;
      *) deny "staged source escaped the import staging area" ;;
    esac
    [[ -d "$src" ]] || deny "staged source is not a directory"
    [[ "$(stat -c '%U' -- "$src")" == "spanel" ]] || deny "staged source must be owned by spanel"
    runuser -u "$user" -- mkdir -p -- "$root_target"
    find "$root_target" -mindepth 1 -maxdepth 1 -exec rm -rf -- {} +
    cp -a --no-preserve=ownership -- "$src/." "$root_target/"
    find "$root_target" \( -type l -o -type b -o -type c -o -type p -o -type s \) -delete 2>/dev/null || true
    mkdir -p -- "$root_target/public_html"
    fix_site_tree "$root_target" "$user"
    ;;

  site-archive-extract)
    [[ $# -eq 7 ]] || deny "usage: site-archive-extract <site-user> <site-root> <archive-path> <destination-path> <zip|tar.gz> <max-items> <max-bytes>"
    user="$1"; root_arg="$2"; archive_rel="$3"; destination_rel="$4"; archive_kind="$5"
    max_items="$6"; max_bytes="$7"
    require_linux_user "$user"
    [[ "$archive_kind" == "zip" || "$archive_kind" == "tar.gz" ]] || deny "unsupported archive type"
    [[ "$max_items" =~ ^[0-9]+$ && "$max_bytes" =~ ^[0-9]+$ ]] || deny "invalid archive limits"
    root_target=$(require_managed_path "$root_arg" "$user")
    archive_target=$(require_safe_path "$root_target" "$root_target/$archive_rel")
    destination_target=$(require_safe_path "$root_target" "$root_target/$destination_rel")
    [[ -f "$archive_target" && ! -L "$archive_target" ]] || deny "archive not found"
    [[ -d "$destination_target" && ! -L "$destination_target" ]] || deny "archive destination not found"
    tmp_archive=$(mktemp "/tmp/spanel-extract-XXXXXX")
    trap 'rm -f -- "$tmp_archive"' EXIT
    install -o "$user" -g "$user" -m 0600 -- "$archive_target" "$tmp_archive"
    runuser -u "$user" -- python3 - "$tmp_archive" "$archive_kind" "$destination_target" "$max_items" "$max_bytes" "$archive_target" <<'PY'
import os
import shutil
import stat
import sys
import tarfile
import zipfile

archive_path, archive_kind, destination = sys.argv[1:4]
max_items, max_bytes = int(sys.argv[4]), int(sys.argv[5])
source_archive = os.path.realpath(sys.argv[6])
destination = os.path.realpath(destination)


def safe_target(name):
    """Normalize backslash paths and resolve to a safe absolute path."""
    if "\x00" in name:
        raise ValueError("archive contains an unsafe path")
    normalized = name.replace("\\", "/")
    if normalized.startswith("/") or ":" in normalized.split("/", 1)[0]:
        raise ValueError("archive contains an absolute path")
    parts = [part for part in normalized.split("/") if part not in ("", ".")]
    if not parts or any(part == ".." for part in parts):
        raise ValueError("archive contains an unsafe path")
    target = os.path.abspath(os.path.join(destination, *parts))
    resolved = os.path.realpath(target)
    if os.path.commonpath((destination, resolved)) != destination:
        raise ValueError("archive path escapes destination")
    return target, resolved


def zip_implied_dirs(infos):
    implied = set()
    for info in infos:
        parts = [part for part in info.filename.replace("\\", "/").split("/") if part not in ("", ".")]
        for index in range(1, len(parts)):
            implied.add("/".join(parts[:index]))
    return implied


def _is_dir_entry(info, implied_dirs):
    """Return True if a ZipInfo represents a directory."""
    normalized = info.filename.replace("\\", "/")
    if info.is_dir() or normalized.endswith("/"):
        return True
    mode = (info.external_attr >> 16) & 0o170000
    if stat.S_ISDIR(mode) and info.file_size == 0:
        return True
    if info.file_size == 0 and normalized.rstrip("/") in implied_dirs:
        return True
    return False


def is_source_archive(resolved):
    return resolved == source_archive


def ensure_regular_target(target):
    if os.path.islink(target):
        raise ValueError("refusing to overwrite a symlink")
    if os.path.isdir(target):
        raise ValueError("archive file conflicts with an existing directory")


def ensure_directory_target(target):
    if os.path.islink(target):
        raise ValueError("refusing to overwrite a symlink")
    if os.path.exists(target) and not os.path.isdir(target):
        try:
            if os.path.getsize(target) == 0:
                return
        except OSError:
            pass
        raise ValueError("archive directory conflicts with an existing file")


def validate_zip():
    count = 0
    total = 0
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        implied_dirs = zip_implied_dirs(infos)
        for info in infos:
            count += 1
            if max_items and count > max_items:
                raise ValueError("archive has too many files")
            target, resolved = safe_target(info.filename)
            mode = (info.external_attr >> 16) & 0o170000
            if stat.S_ISLNK(mode):
                raise ValueError("archive symlinks are not allowed")
            if is_source_archive(resolved):
                continue
            if _is_dir_entry(info, implied_dirs):
                ensure_directory_target(target)
                continue
            ensure_regular_target(target)
            total += info.file_size
            if max_bytes and total > max_bytes:
                raise ValueError("archive is too large")


def _copy_bounded(src, target, written_box):
    if os.path.islink(target):
        raise ValueError("refusing to overwrite a symlink")
    fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    try:
        while True:
            chunk = src.read(256 * 1024)
            if not chunk:
                break
            written_box[0] += len(chunk)
            if max_bytes and written_box[0] > max_bytes:
                raise ValueError("archive exceeds maximum decompressed size")
            os.write(fd, chunk)
    except Exception:
        os.close(fd)
        try:
            os.unlink(target)
        except OSError:
            pass
        raise
    else:
        os.close(fd)


def extract_zip():
    written_box = [0]
    with zipfile.ZipFile(archive_path) as archive:
        infos = archive.infolist()
        implied_dirs = zip_implied_dirs(infos)
        for info in infos:
            target, resolved = safe_target(info.filename)
            if is_source_archive(resolved):
                continue
            if _is_dir_entry(info, implied_dirs):
                if os.path.exists(target) and not os.path.isdir(target):
                    os.unlink(target)
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            try:
                with archive.open(info) as src:
                    _copy_bounded(src, target, written_box)
            except RuntimeError as exc:
                raise ValueError("archive entry cannot be extracted") from exc


def validate_tar():
    count = 0
    total = 0
    with tarfile.open(archive_path, "r:gz") as archive:
        for member in archive:
            count += 1
            if max_items and count > max_items:
                raise ValueError("archive has too many files")
            target, resolved = safe_target(member.name)
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError("archive links and devices are not allowed")
            if is_source_archive(resolved):
                continue
            if not member.isdir() and not member.isfile():
                raise ValueError("archive contains unsupported entries")
            if member.isdir():
                ensure_directory_target(target)
                continue
            ensure_regular_target(target)
            total += member.size
            if max_bytes and total > max_bytes:
                raise ValueError("archive is too large")


def extract_tar():
    written_box = [0]
    with tarfile.open(archive_path, "r:gz") as archive:
        for member in archive:
            target, resolved = safe_target(member.name)
            if is_source_archive(resolved):
                continue
            if member.isdir():
                os.makedirs(target, exist_ok=True)
                continue
            source = archive.extractfile(member)
            if source is None:
                raise ValueError("archive entry cannot be extracted")
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with source:
                _copy_bounded(source, target, written_box)


if archive_kind == "zip":
    validate_zip()
    extract_zip()
else:
    validate_tar()
    extract_tar()
PY
    # Restore original source archive safely with O_NOFOLLOW + dir_fd so a
    # tenant-planted symlink race cannot redirect root file creation.
    python3 - "$HOME_ROOT" "$user" "$SPANEL_SITES_GROUP" "$root_target" "$archive_rel" "$tmp_archive" <<'PY'
import grp, os, pwd, secrets, stat, sys

home_root, username, groupname, root_target, archive_rel, tmp_archive = sys.argv[1:7]
pw = pwd.getpwnam(username)
gid = grp.getgrnam(groupname).gr_gid
dir_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
home_abs = os.path.normpath(os.path.join(home_root, username))
root_abs = os.path.normpath(root_target)
root_parts = [p for p in os.path.relpath(root_abs, home_abs).split("/") if p not in ("", ".")]
rel_parts = [p for p in archive_rel.split("/") if p not in ("", ".")]
if not rel_parts or any(p == ".." for p in rel_parts):
    sys.exit(1)

src_fd = os.open(tmp_archive, os.O_RDONLY | os.O_NOFOLLOW)
try:
    dfd = os.open(home_root, dir_flags)
    try:
        for seg in [username] + root_parts + rel_parts[:-1]:
            nfd = os.open(seg, dir_flags, dir_fd=dfd)
            os.close(dfd)
            dfd = nfd
        leaf = rel_parts[-1]
        try:
            st_leaf = os.lstat(leaf, dir_fd=dfd)
            if stat.S_ISLNK(st_leaf.st_mode) or stat.S_ISDIR(st_leaf.st_mode):
                sys.stderr.write("refusing symlink or directory at archive restore target\n")
                sys.exit(1)
        except FileNotFoundError:
            pass
        tmp_name = f".{leaf}.spanel-restore-{secrets.token_hex(8)}"
        dst_fd = os.open(tmp_name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=dfd)
        try:
            while True:
                buf = os.read(src_fd, 1024 * 1024)
                if not buf:
                    break
                os.write(dst_fd, buf)
            os.fchown(dst_fd, pw.pw_uid, gid)
            os.fchmod(dst_fd, 0o644)
        except Exception:
            os.close(dst_fd)
            try:
                os.unlink(tmp_name, dir_fd=dfd)
            except OSError:
                pass
            raise
        else:
            os.close(dst_fd)
        os.replace(tmp_name, leaf, src_dir_fd=dfd, dst_dir_fd=dfd)
    finally:
        os.close(dfd)
finally:
    os.close(src_fd)
PY
    own_site_tree "$destination_target" "$user"
    rm -f -- "$tmp_archive"
    trap - EXIT
    ;;

  panel-user-ensure)
    [[ $# -eq 1 ]] || deny "usage: panel-user-ensure <panel-user>"
    ensure_panel_user_home "$1"
    ;;

  user-limits-apply)
    # Apply Linux Cgroups v2 (systemd user-<UID>.slice & spanel-user-<user>.slice),
    # PHP-FPM pool limits, and optional Linux filesystem disk quota for a tenant account.
    if_changed_only=0
    if [[ $# -ge 10 && "${!#}" == "--if-changed" ]]; then
      if_changed_only=1
      set -- "${@:1:$#-1}"
    fi
    [[ $# -ge 9 && $# -le 11 ]] || deny "usage: user-limits-apply <user> <cpu_pct> <mem_high_mb> <mem_max_mb> <tasks_max> <io_read_mbps> <io_write_mbps> <iops_read> <iops_write> [storage_limit_mb] [inode_limit] [--if-changed]"
    u_name="$1"
    cpu_pct="$2"; mem_high="$3"; mem_max="$4"; tasks_max="$5"
    io_r="$6"; io_w="$7"; iops_r="$8"; iops_w="$9"
    storage_mb="${10:-0}"
    inode_limit="${11:-0}"
    require_linux_user "$u_name"
    for num_arg in "$cpu_pct" "$mem_high" "$mem_max" "$tasks_max" "$io_r" "$io_w" "$iops_r" "$iops_w" "$storage_mb" "$inode_limit"; do
      [[ "$num_arg" =~ ^[0-9]{1,9}$ ]] || deny "invalid numeric resource limit: $num_arg"
    done
    ensure_panel_user_home "$u_name"
    u_uid="$(id -u "$u_name" 2>/dev/null || true)"
    [[ "$u_uid" =~ ^[0-9]+$ && "$u_uid" -ge 1000 ]] || deny "could not resolve non-system UID for $u_name"

    slice_unit="user-${u_uid}.slice"
    slice_dir="/etc/systemd/system/${slice_unit}.d"
    install -d -o root -g root -m 0755 "$slice_dir"
    install -d -o root -g spanel -m 0750 /etc/spanel /etc/spanel/limits
    limits_env_file="/etc/spanel/limits/${u_name}.env"
    limits_env_tmp="${limits_env_file}.spanel-tmp-$$"
    cat >"$limits_env_tmp" <<EOF
CPU_PCT=${cpu_pct}
MEM_HIGH_MB=${mem_high}
MEM_MAX_MB=${mem_max}
TASKS_MAX=${tasks_max}
IO_READ_MBPS=${io_r}
IO_WRITE_MBPS=${io_w}
IOPS_READ=${iops_r}
IOPS_WRITE=${iops_w}
STORAGE_MB=${storage_mb}
INODE_LIMIT=${inode_limit}
EOF
    chown root:spanel "$limits_env_tmp"
    chmod 0640 "$limits_env_tmp"
    limits_env_changed=1
    if [[ -f "$limits_env_file" ]] && cmp -s "$limits_env_tmp" "$limits_env_file"; then
      limits_env_changed=0
      rm -f -- "$limits_env_tmp"
    else
      mv -f -- "$limits_env_tmp" "$limits_env_file"
    fi

    base_dev="$(tenant_io_base_device)"
    cgroup_tasks_max="$tasks_max"
    if (( cgroup_tasks_max > 0 && cgroup_tasks_max < 2048 )); then
      cgroup_tasks_max=2048
    fi

    slice_conf_file="${slice_dir}/50-spanel-limits.conf"
    slice_conf_tmp="${slice_conf_file}.spanel-tmp-$$"
    {
      echo "# Generated by SPanel Resource Limits for user ${u_name} (UID ${u_uid})"
      echo "[Slice]"
      echo "CPUAccounting=yes"
      echo "MemoryAccounting=yes"
      echo "TasksAccounting=yes"
      echo "IOAccounting=yes"
      if (( cpu_pct > 0 )); then
        echo "CPUQuota=${cpu_pct}%"
      else
        echo "CPUQuota="
      fi
      if (( mem_high > 0 )); then
        echo "MemoryHigh=${mem_high}M"
      else
        echo "MemoryHigh=infinity"
      fi
      if (( mem_max > 0 )); then
        echo "MemoryMax=${mem_max}M"
      else
        echo "MemoryMax=infinity"
      fi
      if (( cgroup_tasks_max > 0 )); then
        echo "TasksMax=${cgroup_tasks_max}"
      else
        echo "TasksMax=infinity"
      fi
      if [[ -n "$base_dev" ]]; then
        (( io_r > 0 )) && echo "IOReadBandwidthMax=${base_dev} ${io_r}M"
        (( io_w > 0 )) && echo "IOWriteBandwidthMax=${base_dev} ${io_w}M"
        (( iops_r > 0 )) && echo "IOReadIOPSMax=${base_dev} ${iops_r}"
        (( iops_w > 0 )) && echo "IOWriteIOPSMax=${base_dev} ${iops_w}"
      fi
    } >"$slice_conf_tmp"
    chmod 0644 "$slice_conf_tmp"
    slice_conf_changed=1
    if [[ -f "$slice_conf_file" ]] && cmp -s "$slice_conf_tmp" "$slice_conf_file"; then
      slice_conf_changed=0
      rm -f -- "$slice_conf_tmp"
    else
      mv -f -- "$slice_conf_tmp" "$slice_conf_file"
    fi

    limits_applied_file="${SPANEL_LIMITS_DIR}/${u_name}.applied"
    limits_current_digest="$(sha256sum "$limits_env_file" "$slice_conf_file" 2>/dev/null | awk '{print $1}' | paste -sd ':' -)"
    limits_applied_digest=""
    if [[ -f "$limits_applied_file" ]]; then
      limits_applied_digest="$(head -n 1 -- "$limits_applied_file" 2>/dev/null || true)"
    fi

    # Only skip with unchanged=1 when BOTH config files are unchanged AND a
    # previous full apply completed cleanly for this exact digest (Round 20 N6).
    if (( if_changed_only == 1 && limits_env_changed == 0 && slice_conf_changed == 0 )) \
      && [[ -n "$limits_current_digest" && "$limits_applied_digest" == "$limits_current_digest" ]]; then
      echo "unchanged=1"
      echo "Cgroups v2 & PHP-FPM resource limits already up to date for ${u_name} (UID ${u_uid})"
      exit 0
    fi

    rm -f -- "$limits_applied_file"
    # limits_apply_ok tracks systemd slice activation/reload steps (which use
    # non-fatal error handling so limits still apply on non-systemd containers).
    # Downstream steps (PHP-FPM pool tuning/reload, apply_kernel_quota,
    # classify_all_tenant_workers) run under set -e: any hard failure aborts
    # before writing the .applied stamp, while intentional best-effort skips
    # inside those helpers (e.g. filesystem without usrquota) still allow
    # stamping (Round 20 N6 / Round 21 R3).
    limits_apply_ok=1
    systemctl daemon-reload >/dev/null 2>&1 || limits_apply_ok=0
    systemctl start "$slice_unit" >/dev/null 2>&1 || limits_apply_ok=0
    # Apply live to active slice if running
    systemctl set-property "$slice_unit" \
      CPUAccounting=yes MemoryAccounting=yes TasksAccounting=yes IOAccounting=yes \
      CPUQuota="$( (( cpu_pct > 0 )) && printf '%s%%' "$cpu_pct" || printf '' )" \
      MemoryHigh="$( (( mem_high > 0 )) && printf '%sM' "$mem_high" || printf 'infinity' )" \
      MemoryMax="$( (( mem_max > 0 )) && printf '%sM' "$mem_max" || printf 'infinity' )" \
      TasksMax="$( (( cgroup_tasks_max > 0 )) && printf '%s' "$cgroup_tasks_max" || printf 'infinity' )" >/dev/null 2>&1 || limits_apply_ok=0

    # Tune PHP-FPM pools owned by this user to respect persisted limits. The
    # account's own masters already run inside the slice limited above; pools
    # still on a distro master get the classify hook below.
    user_pool_files=""
    for pool_file in "$SPANEL_PHP_FPM_ROOT"/*/"${u_name}"/pool.d/spanel-*.conf \
      /etc/php/*/fpm/pool.d/spanel-"${u_name}"-*.conf /etc/php/*/fpm/pool.d/spanel-"${u_name}".conf; do
      [[ -f "$pool_file" ]] || continue
      calculate_php_fpm_pool_tuning "$pool_file"
      apply_saved_user_limits_to_pool_file "$pool_file" "$u_name"
      if php_pool_file_is_legacy "$pool_file"; then
        ensure_php_fpm_cgroup_dropin "$(php_pool_file_version "$pool_file")"
      fi
      user_pool_files+="${pool_file}"$'\n'
    done
    reload_php_pool_owners <<<"$user_pool_files"

    # Disk space and inode limits through kernel quota, when quota-enable has
    # turned it on for the filesystem holding /home (see quota-status).
    apply_kernel_quota "$u_name" "$storage_mb" "$inode_limit"

    # The account's own PHP-FPM masters already run in the slice. Whatever of
    # this user still runs outside it (cron jobs, a pool left on a distro
    # master) is moved into user-<UID>.slice/spanel.scope.
    classify_all_tenant_workers

    if (( limits_apply_ok == 1 )) && [[ -n "$limits_current_digest" ]]; then
      limits_applied_tmp="${limits_applied_file}.spanel-tmp-$$"
      printf '%s\n' "$limits_current_digest" >"$limits_applied_tmp"
      chown root:spanel "$limits_applied_tmp" 2>/dev/null || true
      chmod 0640 "$limits_applied_tmp" 2>/dev/null || true
      mv -f -- "$limits_applied_tmp" "$limits_applied_file"
    fi
    echo "Applied Cgroups v2 & PHP-FPM resource limits for ${u_name} (UID ${u_uid})"
    ;;

  quota-status)
    [[ $# -eq 0 ]] || deny "usage: quota-status"
    quota_status
    ;;

  quota-enable)
    # Installs the quota tools and adds user quota to /etc/fstab for the
    # filesystem holding /home; once that is mounted, builds the quota file
    # and switches it on. Never remounts or reboots.
    [[ $# -eq 0 ]] || deny "usage: quota-enable"
    quota_enable
    ;;

  cgroup-classify-workers)
    # Move tenant processes running outside their account's slice (cron jobs,
    # pools on a distro PHP-FPM master) into user-<UID>.slice/spanel.scope, so
    # an attacked site cannot escape its limits. Processes already inside the
    # slice - the account's own PHP-FPM master and its workers - stay put.
    [[ $# -eq 0 ]] || deny "usage: cgroup-classify-workers"
    classify_all_tenant_workers
    ;;

  mysql-governor-ensure)
    # Configure MariaDB InnoDB Buffer Pool Anti-Pollution & Per-User CPU/Row Statistics (userstat=1)
    [[ $# -eq 0 ]] || deny "usage: mysql-governor-ensure"
    if [[ -d /etc/mysql/mariadb.conf.d ]]; then
      cat >/etc/mysql/mariadb.conf.d/99-spanel-governor.cnf <<'EOF'
[mysqld]
# Managed by SPanel MySQL Governor & Anti-Scraping Shield
userstat = 1
max_statement_time = 15
innodb_old_blocks_pct = 37
innodb_old_blocks_time = 1000
tmp_table_size = 32M
max_heap_table_size = 32M
EOF
      chmod 0644 /etc/mysql/mariadb.conf.d/99-spanel-governor.cnf
    fi
    mysql -e "SET GLOBAL userstat = 1; SET GLOBAL innodb_old_blocks_pct = 37; SET GLOBAL innodb_old_blocks_time = 1000;" >/dev/null 2>&1 || true
    ;;

  mysql-sizes-collect)
    # Fast physical size collection of all MariaDB/MySQL databases in /var/lib/mysql
    [[ $# -eq 0 ]] || deny "usage: mysql-sizes-collect"
    if [[ -d /var/lib/mysql ]]; then
      for db_dir in /var/lib/mysql/*/; do
        [[ -d "$db_dir" ]] || continue
        db_base="$(basename "$db_dir")"
        case "$db_base" in
          mysql|performance_schema|information_schema|sys|"#innodb_redo"|"#innodb_temp") continue ;;
        esac
        sz="$(du -sb -- "$db_dir" 2>/dev/null | awk '{print $1}')"
        [[ "$sz" =~ ^[0-9]+$ ]] && printf '%s\t%s\n' "$sz" "$db_base"
      done
    fi
    ;;

  phpmyadmin-remote-ca)
    # CA certificate (PEM on stdin) for phpMyAdmin server <index>, a remote MySQL host.
    [[ $# -eq 1 && "$1" =~ ^[0-9]{1,2}$ ]] || deny "usage: phpmyadmin-remote-ca <server-index>"
    (( 10#$1 >= 2 && 10#$1 <= 99 )) || deny "phpmyadmin-remote-ca: server index out of range"
    write_phpmyadmin_remote_ca "$((10#$1))"
    ;;

  phpmyadmin-remote-servers)
    # The full list of remote MySQL hosts phpMyAdmin offers, INDEX,HOST,PORT,TLS,CA each.
    [[ $# -le 98 ]] || deny "usage: phpmyadmin-remote-servers [INDEX,HOST,PORT,TLS,CA ...]"
    write_phpmyadmin_remote_servers "$@"
    ;;

  panel-user-password)
    [[ $# -eq 1 ]] || deny "usage: panel-user-password <panel-user>"
    set_panel_user_password "$1"
    ;;

  panel-user-delete)
    [[ $# -eq 1 ]] || deny "usage: panel-user-delete <panel-user>"
    delete_panel_user_runtime "$1"
    ;;

  sftp-account-ensure)
    [[ $# -eq 3 ]] || deny "usage: sftp-account-ensure <panel-user> <sub-account> <site-path>"
    ensure_sftp_account "$1" "$2" "$3"
    ;;

  sftp-account-password)
    [[ $# -eq 1 ]] || deny "usage: sftp-account-password <sub-account>"
    set_sftp_account_password "$1"
    ;;

  sftp-account-lock)
    [[ $# -eq 2 ]] || deny "usage: sftp-account-lock <sub-account> <lock|unlock>"
    set_sftp_account_lock "$1" "$2"
    ;;

  sftp-account-delete)
    [[ $# -eq 1 ]] || deny "usage: sftp-account-delete <sub-account>"
    delete_sftp_account "$1"
    ;;

  site-runtime-ensure)
    [[ $# -eq 3 ]] || deny "usage: site-runtime-ensure <site-user> <path> <php-version|none>"
    user="$1"; path="$2"; php_version="$3"
    require_linux_user "$user"
    target=$(require_managed_path "$path" "$user")
    ensure_panel_user_home "$user"
    if [[ -d "$target/public" && ! -e "$target/public_html" ]]; then
      mv "$target/public" "$target/public_html"
    elif [[ -d "$target/public" && -d "$target/public_html" && -z "$(find "$target/public_html" -mindepth 1 -maxdepth 1 -print -quit)" ]]; then
      rmdir "$target/public_html"
      mv "$target/public" "$target/public_html"
    fi
    mkdir -p "$target/public_html"
    harden_site_dir_path "$target" "$target/public_html" "$user"
    # Runs on every new cron job, PHP version change and update: ownership
    # only, never the modes of what is already in the site.
    own_site_tree "$target" "$user"
    ensure_php_pool "$user" "$target" "$php_version"
    ;;

  site-runtime-move)
    [[ $# -eq 4 ]] || deny "usage: site-runtime-move <site-user> <old-path> <new-path> <php-version|none>"
    user="$1"; old_path="$2"; new_path="$3"; php_version="$4"
    require_linux_user "$user"
    old_target=$(require_managed_path "$old_path")
    new_target=$(require_managed_path "$new_path" "$user")
    old_user="${old_target#${HOME_ROOT}/}"
    old_user="${old_user%%/*}"
    ensure_panel_user_home "$user"
    if [[ "$old_target" != "$new_target" ]]; then
      [[ ! -e "$new_target" && ! -L "$new_target" ]] || deny "target path already exists: $new_target"
      delete_laravel_worker_units "$old_user" "$old_target"
      delete_nodejs_worker_units "$old_user" "$old_target"
      delete_site_php_pools "$old_user" "$old_target"
      mkdir -p "$(dirname "$new_target")"
      if [[ -e "$old_target" ]]; then
        mv -- "$old_target" "$new_target"
      else
        mkdir -p "$new_target"
      fi
    fi
    if [[ -d "$new_target/public" && ! -e "$new_target/public_html" && ! -f "$new_target/artisan" ]]; then
      mv "$new_target/public" "$new_target/public_html"
    fi
    mkdir -p "$new_target/public_html"
    harden_site_dir_path "$new_target" "$new_target/public_html" "$user"
    own_site_tree "$new_target" "$user"
    ensure_php_pool "$user" "$new_target" "$php_version"
    ;;

  site-runtime-delete)
    [[ $# -eq 2 ]] || deny "usage: site-runtime-delete <site-user> <path>"
    user="$1"; path="$2"
    require_linux_user "$user"
    target=$(require_managed_path "$path" "$user")
    delete_laravel_worker_units "$user" "$target"
    delete_nodejs_worker_units "$user" "$target"
    delete_site_php_pools "$user" "$target"
    exec rm -rf "$target"
    ;;

  rm-site)
    [[ $# -eq 3 ]] || deny "usage: rm-site <site-user> <site-root> <path>"
    user="$1"; root="$2"; path="$3"
    target=$(require_bound_managed_path "$user" "$root" "$path")
    delete_no_follow "$user" "$root" "$target"
    ;;

  mkdir-site)
    [[ $# -eq 1 ]] || deny "usage: mkdir-site <path>"
    target=$(require_managed_path "$1")
    install -d -o www-data -g www-data -m 0750 "$target"
    install -d -o www-data -g www-data -m 0750 "$target/public_html"
    ;;

  site-log-read)
    [[ $# -eq 3 ]] || deny "usage: site-log-read <domain> <access|error> <lines>"
    read_site_log "$1" "$2" "$3"
    ;;

  site-logs-read-many)
    [[ $# -ge 3 ]] || deny "usage: site-logs-read-many <access|error> <lines> <domain>..."
    read_site_logs_many "$@"
    ;;

  site-log-clear)
    [[ $# -eq 2 ]] || deny "usage: site-log-clear <domain> <access|error>"
    domain="$1"; kind="$2"
    require_domain "$domain"
    [[ "$kind" == "access" || "$kind" == "error" ]] || deny "invalid log kind: $kind"
    path="/var/log/nginx/${domain}.${kind}.log"
    resolved=$(readlink -m "$path") || deny "cannot resolve log path"
    case "$resolved" in
      /var/log/nginx/*) ;;
      *) deny "log path outside /var/log/nginx: $resolved" ;;
    esac
    if [[ -f "$resolved" ]]; then
      : > "$resolved"
    fi
    ;;

  # ---- WP-CLI as www-data ----------------------------------------------
  wp)
    # Narrowed to `--info`, which is all this verb is still for: the installer
    # and the updater call it to prove the sudo trampoline works end to end
    # (install.sh:678, update.sh:1252).
    #
    # It used to take arbitrary WP-CLI argv and run it as www-data. That is the
    # widest identity on the box - usermod -aG puts www-data in EVERY site's
    # group (:3596) plus spanel-sites (:3513), and site secrets are 0640
    # group-readable, so one `wp eval` there read every tenant's wp-config.php.
    # It was reached whenever a Website row had no linux_user; services/
    # wordpress.py now derives one instead of falling back here.
    #
    # If a real need for WP-CLI as www-data ever returns, it needs its own verb
    # with a validated subcommand allowlist - not this one.
    [[ $# -eq 1 && "${1:-}" == "--info" ]] || deny "usage: wp --info (use wp-site <user> ... to act on a website)"
    exec runuser -u www-data -- env HOME=/var/www WP_CLI_PHP_ARGS='-d pcre.jit=0' php -d pcre.jit=0 /usr/local/bin/wp --info
    ;;

  wp-site)
    # WP-CLI bootstraps the target install's own wp-config.php and active
    # plugins, so this is tenant-authored PHP. It needs the same confinement
    # the terminal's wp branch applies (:5545) - without it this verb was the
    # third place the panel started an unconfined interpreter as a site user,
    # after the terminal (fixed) and cron (fixed in services/cron.py). The
    # value is built by site_open_basedir so the two branches cannot drift.
    #
    # WP-CLI has to run under the same PHP the site runs, not whatever the
    # `php` alternative happens to point at. On a server with several PHP
    # versions installed those differ, and the difference is not cosmetic: a
    # site on 8.4 was updated by the 8.3 CLI, which had no mysqli, so every
    # `wp core update` failed with "Your PHP installation appears to be
    # missing the MySQL extension" - reported as a bare 500 in the panel.
    [[ $# -ge 2 ]] || deny "usage: wp-site <site-user> [--php-version=<version>] <args...>"
    user="$1"; shift
    require_linux_user "$user"
    wp_php="php"
    if [[ "${1:-}" == --php-version=* ]]; then
      wp_php_version="${1#--php-version=}"
      require_php_version "$wp_php_version"
      wp_php="php${wp_php_version}"
      command -v "$wp_php" >/dev/null 2>&1 || deny "PHP CLI is not installed: $wp_php"
      shift
    fi
    [[ $# -ge 1 ]] || deny "usage: wp-site <site-user> [--php-version=<version>] <args...>"
    wp_site_basedir="$(site_open_basedir "$user"):/usr/local/bin:/run/mysqld:/var/run/mysqld:/etc/ssl/certs:/usr/share/ca-certificates:/dev"
    # Move into the tenant's home first. WP-CLI probes its working directory
    # during bootstrap even when --path is given, and the API unit's cwd is
    # /opt/spanel/backend - outside the basedir - so every call printed a row
    # of open_basedir warnings to stderr, which the panel shows the customer.
    # terminal-exec has always done this (cd "$target"); wp-site never did,
    # and it did not matter until the confinement above made the cwd visible.
    # Run WP-CLI inside the tenant mount-namespace jail + user-<uid>.slice cgroup
    # so tenant wp-config.php / plugins cannot traverse other tenants under /home.
    # Keep log_errors=1 (P3-3) so PHP Fatal/Parse errors are still reported on stderr
    # while _require_wp_cli_ok strips noisy PHP Warning/Notice/Deprecated lines.
    run_in_tenant_home_jail "$user" "$HOME_ROOT/$user" 300 \
      env HOME="$HOME_ROOT/$user" \
      WP_CLI_PHP_ARGS="-d pcre.jit=0 -d display_errors=0 -d log_errors=1 -d open_basedir=$wp_site_basedir" \
      "$wp_php" -d pcre.jit=0 -d display_errors=0 -d log_errors=1 -d open_basedir="$wp_site_basedir" /usr/local/bin/wp "$@"
    ;;

  # ---- crontab managed via root-owned /etc/cron.d/spanel-user-<user> ---
  cron-list)
    user="${1:-www-data}"
    if [[ "$user" != "www-data" ]]; then
      require_linux_user "$user"
      cron_file="/etc/cron.d/spanel-user-${user}"
      if [[ -f "$cron_file" ]]; then
        grep -vE '^(#|$|SHELL=|PATH=)' "$cron_file" 2>/dev/null || true
        exit 0
      fi
    fi
    exec runuser -u "$user" -- crontab -l 2>/dev/null
    ;;
  cron-write)
    # crontab content is fed via stdin
    user="${1:-www-data}"
    if [[ "$user" != "www-data" ]]; then
      require_linux_user "$user"
      ensure_cron_jail_binary
      user_home="/home/${user}"
      resolved_home="$(realpath -m -- "$user_home" 2>/dev/null || echo "$user_home")"
      cron_file="/etc/cron.d/spanel-user-${user}"
      tmp_cron="$(mktemp /etc/cron.d/.spanel-cron.XXXXXX)"
      chmod 0644 "$tmp_cron"
      chown root:root "$tmp_cron"
      # Same grammar as JAILED_COMMAND_ARG_RE in backend/app/services/cron.py:
      #   ^'[^']*('(\\'|"'")'[^']*)*'$
      # and a % after an even run of backslashes, which cron would cut at.
      q="'"
      jailed_arg_re="^${q}[^${q}]*(${q}(\\\\${q}|\"${q}\")${q}[^${q}]*)*${q}\$"
      unescaped_pct_re='(^|[^\])(\\\\)*%'
      {
        echo "# Managed by SPanel — root-enforced Mount Namespace Jail for ${user}"
        echo "SHELL=/bin/sh"
        echo "PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"
        while IFS= read -r line; do
          [[ -z "${line//[[:space:]]/}" ]] && continue
          [[ "$line" =~ ^[[:space:]]*# ]] && continue
          [[ "$line" =~ ^[[:space:]]*(SHELL|PATH)= ]] && continue
          if [[ "$line" =~ ^([0-9*,/-]+[[:space:]]+[0-9*,/-]+[[:space:]]+[0-9*,/-]+[[:space:]]+[0-9*,/-]+[[:space:]]+[0-9*,/-]+)[[:space:]]+root[[:space:]]+/usr/local/bin/spanel-cron-jail[[:space:]]+(\'?[a-z_][a-z0-9_-]{0,31}\'?)[[:space:]]+(\'[^\']+\'|/[A-Za-z0-9._/-]+)[[:space:]]+--[[:space:]]+/bin/sh[[:space:]]+-c[[:space:]]+(\'.*\')[[:space:]]+(#[[:space:]]*spanel:[a-z0-9.-]{3,253})[[:space:]]*$ ]]; then
            # Copy every capture now: the next regex test resets them.
            sched="${BASH_REMATCH[1]}"
            line_user="${BASH_REMATCH[2]//\'/}"
            cwd_word="${BASH_REMATCH[3]}"
            line_cwd="${cwd_word//\'/}"
            quoted_cmd="${BASH_REMATCH[4]}"
            marker="${BASH_REMATCH[5]}"
            if [[ "$line_user" != "$user" ]]; then
              rm -f "$tmp_cron"
              deny "cron-write: user mismatch in cron line (${line_user} != ${user})"
            fi
            resolved_cwd="$(realpath -m -- "$line_cwd" 2>/dev/null || true)"
            if [[ -z "$resolved_cwd" || ( "$resolved_cwd" != "$resolved_home" && "$resolved_cwd" != "${resolved_home}/"* ) ]]; then
              rm -f "$tmp_cron"
              deny "cron-write: working directory outside ${resolved_home}: ${line_cwd}"
            fi
            # quoted_cmd must be one shell word: single-quoted segments joined
            # only by '\'' or '"'"', so root's shell sees nothing unquoted.
            if [[ ! "$quoted_cmd" =~ $jailed_arg_re ]]; then
              rm -f "$tmp_cron"
              deny "cron-write: unquoted shell tokens outside /bin/sh -c string refused"
            fi
            if [[ "$quoted_cmd" =~ $unescaped_pct_re ]]; then
              rm -f "$tmp_cron"
              deny "cron-write: unescaped % in /bin/sh -c string refused"
            fi
            printf '%s root /usr/local/bin/spanel-cron-jail %s %s -- /bin/sh -c %s %s\n' \
              "$sched" "$line_user" "$cwd_word" "$quoted_cmd" "$marker"
          else
            rm -f "$tmp_cron"
            deny "cron-write: rejected unconfined or malformed cron line for ${user}"
          fi
        done
      } >"$tmp_cron"
      mv -f "$tmp_cron" "$cron_file"
      # Remove any user-writable crontab and deny direct crontab access so tenant cannot strip jail prefix
      crontab -r -u "$user" 2>/dev/null || true
      if ! grep -qxF "$user" /etc/cron.deny 2>/dev/null; then
        printf '%s\n' "$user" >>/etc/cron.deny 2>/dev/null || true
      fi
      exit 0
    fi
    ensure_cron_jail_binary
    exec runuser -u "$user" -- crontab -
    ;;

  # ---- service status (read-only, no privilege change needed but useful)
  service-status)
    [[ $# -eq 1 ]] || deny "usage: service-status <service>"
    is_allowed_service "$1" || deny "service not allowed: $1"
    exec systemctl status "$1" --no-pager
    ;;

  audit-anchor-write)
    [[ $# -eq 3 ]] || deny "usage: audit-anchor-write <last_id> <head_hash> <total_entries>"
    last_id="$1"; head_hash="$2"; total_entries="$3"
    [[ "$last_id" =~ ^[0-9]{1,18}$ ]] || deny "invalid audit last_id"
    [[ "$head_hash" =~ ^[0-9a-f]{64}$ ]] || deny "invalid audit head_hash"
    [[ "$total_entries" =~ ^[0-9]{1,18}$ ]] || deny "invalid audit total_entries"
    install -d -m 0750 -o root -g spanel /etc/spanel
    anchor_file="/etc/spanel/audit-chain-anchor.json"
    anchor_log="/etc/spanel/audit-chain-anchor.log"
    if [[ -f "$anchor_file" ]]; then
      prev_id="$(awk -F'[^0-9]+' '/"last_id"/ {print $2; exit}' "$anchor_file" 2>/dev/null || echo 0)"
      prev_total="$(awk -F'[^0-9]+' '/"total_entries"/ {print $2; exit}' "$anchor_file" 2>/dev/null || echo 0)"
      if [[ "$prev_id" =~ ^[0-9]+$ ]] && (( last_id < prev_id )); then
        deny "audit-anchor-write: refusing non-monotonic last_id (${last_id} < ${prev_id})"
      fi
      if [[ "$prev_total" =~ ^[0-9]+$ ]] && (( total_entries < prev_total )); then
        deny "audit-anchor-write: refusing non-monotonic total_entries (${total_entries} < ${prev_total})"
      fi
    fi
    ts_utc="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
    tmp_anchor="$(mktemp /etc/spanel/.audit-anchor.XXXXXX)"
    cat >"$tmp_anchor" <<EOF
{
  "last_id": ${last_id},
  "head_hash": "${head_hash}",
  "total_entries": ${total_entries},
  "updated_at": "${ts_utc}"
}
EOF
    chown root:spanel "$tmp_anchor"
    chmod 0640 "$tmp_anchor"
    mv -f "$tmp_anchor" "$anchor_file"
    printf '%s\tlast_id=%s\ttotal_entries=%s\thead_hash=%s\n' "$ts_utc" "$last_id" "$total_entries" "$head_hash" >>"$anchor_log"
    chown root:spanel "$anchor_log"
    chmod 0640 "$anchor_log"
    ;;

  # ---- terminal command execution as panel Linux user ------------------
  terminal-exec)
    # Execute a whitelisted command as the panel Linux user
    # Args: <site-user> <cwd> [--timeout=<sec>] [--php-version=<version>] <command> [args...]
    [[ $# -ge 3 ]] || deny "usage: terminal-exec <site-user> <cwd> [--timeout=<sec>] [--php-version=<version>] <command> [args...]"
    user="$1"; cwd_arg="$2"; shift 2
    php_version=""
    node_version=""
    terminal_timeout=""
    while [[ $# -gt 0 ]]; do
      case "${1:-}" in
        --php-version=*)
          php_version="${1#--php-version=}"
          require_php_version "$php_version"
          shift
          ;;
        --node-version=*)
          node_version="${1#--node-version=}"
          require_node_major "$node_version"
          shift
          ;;
        --timeout=*)
          terminal_timeout="${1#--timeout=}"
          [[ "$terminal_timeout" =~ ^[0-9]{1,4}$ ]] || deny "invalid terminal timeout: $terminal_timeout"
          (( 10#$terminal_timeout >= 1 && 10#$terminal_timeout <= 1800 )) || deny "terminal timeout out of range"
          shift
          ;;
        *) break ;;
      esac
    done
    [[ $# -ge 1 ]] || deny "usage: terminal-exec <site-user> <cwd> [--timeout=<sec>] [--php-version=<version>] <command> [args...]"
    cmd="$1"; shift
    require_linux_user "$user"
    id -u "$user" >/dev/null 2>&1 || deny "panel Linux user does not exist: $user"
    target=$(require_terminal_cwd "$cwd_arg" "$user")

    install -d -o "$user" -g "$user" -m 0700 "$HOME_ROOT/$user/.composer" "$HOME_ROOT/$user/.npm"
    # Validate cwd exists immediately before cd to avoid TOCTOU
    [[ -d "$target" ]] || deny "working directory does not exist: $target"
    cd "$target" || deny "failed to change to working directory: $target"
    umask 022
    terminal_path="/usr/local/bin:/usr/bin:/bin"
    if [[ -n "$node_version" ]]; then
      node_bin_dir="$(resolve_node_bin_dir "$node_version" 2>/dev/null)" \
        || deny "Node ${node_version} is not installed; run node-install ${node_version} first"
      terminal_path="${node_bin_dir}:${terminal_path}"
    elif [[ ! -x /usr/bin/node && -d /opt/spanel/node ]]; then
      for d in $(ls -1d /opt/spanel/node/* 2>/dev/null | sort -Vr); do
        if [[ -x "$d/bin/node" ]]; then
          terminal_path="$d/bin:${terminal_path}"
          break
        fi
      done
    fi
    if [[ -d "${target}/node_modules/.bin" ]]; then
      terminal_path="${target}/node_modules/.bin:${terminal_path}"
    fi
    terminal_env=(
      "HOME=$HOME_ROOT/$user"
      "COMPOSER_HOME=$HOME_ROOT/$user/.composer"
      "npm_config_cache=$HOME_ROOT/$user/.npm"
      "PATH=$terminal_path"
    )
    php_bin="php"
    if [[ -n "$php_version" ]]; then
      php_bin="php${php_version}"
      command -v "$php_bin" >/dev/null 2>&1 || deny "PHP CLI is not installed: $php_bin"
    fi

    # PHP started from the terminal was completely unconfined, while the same
    # site's PHP-FPM pool runs under open_basedir. That gap let one tenant read
    # another's files: the terminal runs as the site user, site files are
    # world-readable by design, and /home/<user> is 0751 - not listable, but
    # traversable if you know the name. `php -r "readfile('/home/other/...')"`
    # was enough. Verified on a live test server before the fix: it printed
    # /etc/passwd.
    #
    # The boundary is the tenant's own home, not one site root: a customer with
    # several sites still has to be able to work across them, and the leak
    # being closed is between customers.
    #
    # /var/lib/php/{sessions,uploads}/<user> match the pool. /tmp and
    # /usr/share/php are what composer and PEAR-era libraries expect. The
    # interpreter must also be able to read the phar it is being asked to run,
    # so the directory of each tool is appended at the call site.
    terminal_open_basedir="$(site_open_basedir "$user")"

    # open_basedir above confines PHP. It does nothing for node, npm, npx,
    # yarn or git, and nothing for `find . -maxdepth 0 -exec sh -c '<cmd>' \;`
    # either - require_terminal_path_args skips every argument matching -*, so
    # -exec walks straight through it and hands the tenant an arbitrary shell.
    # Filtering arguments cannot fix that: the tenant already runs their own
    # code as their own uid through npm lifecycle scripts and git hooks, and no
    # scanner models program text.
    #
    # So confine the filesystem instead of the arguments. In a private mount
    # namespace, /home is replaced by a tmpfs holding exactly one directory -
    # this tenant's own - so every other customer's files are simply not there
    # to read, whatever the tool. Site trees are 0644 and homes 0751 by design
    # (see the header at the top of this file), which is what made the read
    # possible; this removes the path rather than the permission.
    #
    # Outside the namespace /home is untouched, and the namespace dies with the
    # command. /etc/passwd stays readable: it is world-readable system data and
    # tools need it, and it no longer leads anywhere now the homes are gone.
    terminal_uid="$(id -u "$user" 2>/dev/null || true)"
    ensure_tenant_cgroup_scope "$user" "$terminal_uid" || true
    terminal_jail='
      set -e
      jail_user="$1"
      jail_root="$2"
      jail_cwd="$3"
      jail_uid="$4"
      jail_cg_root="$5"
      shift 5
      if [[ -n "$jail_uid" && -d "${jail_cg_root}/user.slice" ]]; then
        jail_cg_procs="${jail_cg_root}/user.slice/user-${jail_uid}.slice/spanel.scope/cgroup.procs"
        if [[ -w "$jail_cg_procs" ]]; then
          if ! echo "$$" > "$jail_cg_procs" 2>/dev/null; then
            logger -t spanel-helper -p daemon.warning "failed to move terminal jail pid $$ for ${jail_user} into ${jail_cg_procs}" 2>/dev/null || true
          fi
        else
          logger -t spanel-helper -p daemon.warning "tenant cgroup scope unavailable for ${jail_user}: ${jail_cg_procs}" 2>/dev/null || true
        fi
      fi
      jail_home="$jail_root/$jail_user"
      hold="$(mktemp -d)"
      mount --bind "$jail_home" "$hold"
      mount -t tmpfs -o mode=0755,nosuid,nodev tmpfs "$jail_root"
      mkdir -p "$jail_home"
      mount --move "$hold" "$jail_home"
      rmdir "$hold" 2>/dev/null || true
      # The parent cd-ed here before unshare, and the tmpfs briefly made that
      # directory unreachable by path. Re-enter it so the command starts where
      # the caller asked and pwd agrees with it.
      cd "$jail_cwd"
      exec "$@"
    '

    # Kill the whole process group when the budget runs out. Composer, npm and
    # WP-CLI can wedge on a slow network, and without this the API worker would
    # block on the pipe until the client gives up.
    terminal_runner=(
      unshare --mount --propagation private --
      bash -c "$terminal_jail" spanel-terminal-jail "$user" "$HOME_ROOT" "$target" "$terminal_uid" "$CGROUP_ROOT"
      runuser -u "$user" --
    )
    if [[ -n "$terminal_timeout" ]] && command -v timeout >/dev/null 2>&1; then
      terminal_runner=(
        timeout --signal=TERM --kill-after=10 "${terminal_timeout}"
        "${terminal_runner[@]}"
      )
    fi

    # Whitelist of allowed commands for terminal access. Keep this in sync with
    # ALLOWED_COMMANDS in backend/app/services/terminal.py.
    terminal_cli_open_basedir="${terminal_open_basedir}:/usr/local/bin:/usr/share/composer:/run/mysqld:/var/run/mysqld:/etc/ssl/certs:/usr/share/ca-certificates:/dev"
    case "$cmd" in
      php)
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "$php_bin" -d open_basedir="$terminal_cli_open_basedir" "$@"
        ;;
      composer)
        composer_bin="$(command -v composer || true)"
        [[ -n "$composer_bin" ]] || deny "composer not found"
        composer_real="$(readlink -f "$composer_bin" 2>/dev/null || echo "$composer_bin")"
        composer_basedir="${terminal_cli_open_basedir}:$(dirname "$composer_bin"):$(dirname "$composer_real")"
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "COMPOSER_MEMORY_LIMIT=-1" "COMPOSER_DISABLE_XDEBUG_WARN=1" "COMPOSER_NO_INTERACTION=1" "$php_bin" -d memory_limit=-1 -d error_reporting=8191 -d open_basedir="$composer_basedir" "$composer_bin" "$@"
        ;;
      wp)
        [[ -f /usr/local/bin/wp ]] || deny "wp-cli not found"
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" WP_CLI_PHP_ARGS="-d pcre.jit=0 -d open_basedir=$terminal_cli_open_basedir" "$php_bin" -d pcre.jit=0 -d open_basedir="$terminal_cli_open_basedir" /usr/local/bin/wp "$@"
        ;;
      phpunit)
        phpunit_bin="$(command -v phpunit || true)"
        if [[ -z "$phpunit_bin" && -x "$target/vendor/bin/phpunit" ]]; then
          # Projects normally ship PHPUnit in vendor/bin instead of globally.
          phpunit_bin="$target/vendor/bin/phpunit"
        fi
        [[ -n "$phpunit_bin" ]] || deny "phpunit not found (install it globally or with composer)"
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "$php_bin" -d open_basedir="${terminal_cli_open_basedir}:$(dirname "$phpunit_bin")" "$phpunit_bin" "$@"
        ;;
      node|npm|npx|yarn)
        node_cpu_cap=()
        uid_num="$(id -u "$user" 2>/dev/null || echo 1000)"
        [[ "$uid_num" =~ ^[0-9]+$ ]] || uid_num=1000
        total_cores="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"
        [[ "$total_cores" =~ ^[0-9]+$ ]] || total_cores=1
        if (( total_cores > 4 )) && command -v taskset >/dev/null 2>&1; then
          c0=$(( uid_num % total_cores ))
          c1=$(( (uid_num + 1) % total_cores ))
          c2=$(( (uid_num + 2) % total_cores ))
          c3=$(( (uid_num + 3) % total_cores ))
          if taskset -c "${c0},${c1},${c2},${c3}" true >/dev/null 2>&1; then
            node_cpu_cap=(taskset -c "${c0},${c1},${c2},${c3}")
          elif taskset -c 0-3 true >/dev/null 2>&1; then
            node_cpu_cap=(taskset -c 0-3)
          fi
        fi
        exec "${terminal_runner[@]}" "${node_cpu_cap[@]}" env "${terminal_env[@]}" \
          "UV_THREADPOOL_SIZE=4" \
          "RAYON_NUM_THREADS=4" \
          "TOKIO_WORKER_THREADS=4" \
          "NEXT_TELEMETRY_DISABLED=1" \
          "npm_config_jobs=4" \
          "$cmd" "$@"
        ;;
      git)
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "$cmd" "$@"
        ;;
      ls|cat|mkdir|rmdir|rm|cp|mv|chmod|chown|grep|find|tar|zip|unzip|diff|head|tail|less|du|df|sed|awk|wc|sort|uniq|stat|file|touch)
        require_terminal_path_args "$user" "$target" "$@"
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "$cmd" "$@"
        ;;
      pwd|echo|date|whoami|which|clear|id|uname|printenv|basename|dirname|realpath)
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "$cmd" "$@"
        ;;
      curl|wget)
        require_terminal_download_args "$user" "$target" "$@"
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "$cmd" "$@"
        ;;
      artisan)
        # Bare `artisan` is a convenience alias for `php artisan`. Laravel keeps
        # it at the project root, one level above public_html.
        if [[ ! -f artisan ]]; then
          deny "artisan not found in $target (Laravel keeps it in the site root; try 'cd ..' first)"
        fi
        exec "${terminal_runner[@]}" env "${terminal_env[@]}" "$php_bin" -d open_basedir="$terminal_cli_open_basedir" artisan "$@"
        ;;
      *)
        echo "Command not allowed: $cmd" >&2
        echo "Allowed commands: php, composer, artisan, wp, phpunit, node, npm, npx, yarn, git," >&2
        echo "  ls, cat, mkdir, rmdir, rm, cp, mv, chmod, chown, touch, grep, find, tar, zip, unzip," >&2
        echo "  diff, head, tail, less, du, df, sed, awk, wc, sort, uniq, stat, file, curl, wget," >&2
        echo "  pwd, echo, date, whoami, which, clear, id, uname, printenv, basename, dirname, realpath" >&2
        exit 126
        ;;
    esac
    ;;

  nginx-upgrade-map-ensure)
    [[ $# -eq 0 ]] || deny "usage: nginx-upgrade-map-ensure"
    ensure_proxy_upgrade_map
    echo "websocket upgrade map present"
    ;;

  # ---- managed application runtimes (node / python / docker) -----------
  site-app-verify-binds)
    [[ $# -eq 2 ]] || deny "usage: site-app-verify-binds <owner-user> <app-name>"
    user="$1"; app_name="$2"
    require_linux_user "$user"
    require_app_name "$app_name"
    compose_file="$(app_compose_file "$user" "$app_name")"
    [[ -f "$compose_file" ]] || deny "compose file not found for $app_name"
    verify_compose_bind_mounts "$compose_file" "$user" "$app_name"
    ;;

  site-app-write)
    [[ $# -ge 3 ]] || deny "usage: site-app-write <owner-user> <name> <node|python|docker|compose> [--flags]"
    user="$1"; app_name="$2"; app_runtime="$3"; shift 3
    require_linux_user "$user"
    require_app_name "$app_name"
    is_in "$app_runtime" node python docker compose || deny "invalid runtime: $app_runtime"
    app_port=""; app_memory="512"; app_node_major=""
    app_exec=""; app_arg=""; app_image=""; app_container_port="3000"; app_cpus="1"
    while [[ $# -gt 0 ]]; do
      case "${1:-}" in
        --port=*)           app_port="${1#*=}" ;;
        --memory=*)         app_memory="${1#*=}" ;;
        --node-major=*)     app_node_major="${1#*=}" ;;
        --exec=*)           app_exec="${1#*=}" ;;
        --arg=*)            app_arg="${1#*=}" ;;
        --image=*)          app_image="${1#*=}" ;;
        --container-port=*) app_container_port="${1#*=}" ;;
        --cpus=*)           app_cpus="${1#*=}" ;;
        *) deny "unknown site-app-write option: $1" ;;
      esac
      shift
    done
    require_app_port "$app_port"
    require_app_memory "$app_memory"
    require_app_cpus "$app_cpus"
    app_dir="$(ensure_app_directory "$user" "$app_name")"
    remove_legacy_app_units "$user" "$app_name"
    unit_name="$(app_unit_name "$user" "$app_name")"
    unit_path="/etc/systemd/system/${unit_name}.service"
    if [[ "$app_runtime" == "compose" ]]; then
      command -v docker >/dev/null 2>&1 || deny "Docker is not installed; run docker-install first"
      docker compose version >/dev/null 2>&1 || deny "the docker compose plugin is not installed"
      compose_file="$(app_compose_file "$user" "$app_name")"
      write_app_compose_file "$compose_file"
      ensure_compose_bind_dirs "$compose_file" "$user" "$app_dir"
      write_compose_app_unit "$unit_path" "$app_name" "$user" "$app_dir" "$compose_file" \
        "$(app_container_name "$user" "$app_name")"
      chown root:root "$unit_path"
      chmod 0644 "$unit_path"
      systemctl daemon-reload
      echo "$unit_name"
      exit 0
    fi
    env_file="$(app_env_file "$user" "$app_name")"
    write_app_env_file "$env_file"
    if [[ "$app_runtime" == "node" ]]; then
      require_node_major "$app_node_major"
      [[ "$app_arg" =~ ^[A-Za-z0-9._@/-]{1,120}$ ]] || deny "invalid start argument: $app_arg"
      write_node_app_unit "$unit_path" "$app_name" "$user" "$app_dir" "$env_file" \
        "$app_port" "$app_memory" "$app_node_major" "$app_exec" "$app_arg"
    elif [[ "$app_runtime" == "python" ]]; then
      [[ "$app_arg" =~ ^[A-Za-z0-9._:@/-]{1,120}$ ]] || deny "invalid Python start argument: $app_arg"
      write_python_app_unit "$unit_path" "$app_name" "$user" "$app_dir" "$env_file" \
        "$app_port" "$app_memory" "$app_exec" "$app_arg"
    else
      command -v docker >/dev/null 2>&1 || deny "Docker is not installed; run docker-install first"
      require_docker_image "$app_image"
      require_container_port "$app_container_port"
      container_name="$(app_container_name "$user" "$app_name")"
      write_docker_app_unit "$unit_path" "$app_name" "$user" "$container_name" "$app_dir" "$env_file" \
        "$app_port" "$app_memory" "$app_image" "$app_container_port" "$app_cpus"
    fi
    chown root:root "$unit_path"
    chmod 0644 "$unit_path"
    systemctl daemon-reload
    echo "$unit_name"
    ;;

  site-app-rename)
    # An app's directory is derived from its name, so a rename has to take the
    # customer's files with it or they are orphaned in the old path.
    [[ $# -eq 3 ]] || deny "usage: site-app-rename <owner-user> <old-name> <new-name>"
    user="$1"; app_name="$2"; app_new_name="$3"
    require_linux_user "$user"
    require_app_name "$app_name"
    require_app_name "$app_new_name"
    [[ "$app_name" != "$app_new_name" ]] || exit 0
    old_dir="$(app_directory "$user" "$app_name")"
    new_dir="$(app_directory "$user" "$app_new_name")"
    if [[ -d "$old_dir" ]]; then
      [[ -e "$new_dir" ]] && deny "a directory already exists at ${new_dir}"
      install -d -m 0750 "$(dirname "$new_dir")"
      mv -T -- "$old_dir" "$new_dir"
    fi
    ensure_app_directory "$user" "$app_new_name" >/dev/null
    old_env="$(app_env_file "$user" "$app_name")"
    [[ -f "$old_env" ]] && mv -f -- "$old_env" "$(app_env_file "$user" "$app_new_name")"
    old_compose="$(app_compose_file "$user" "$app_name")"
    [[ -f "$old_compose" ]] && mv -f -- "$old_compose" "$(app_compose_file "$user" "$app_new_name")"
    echo "$new_dir"
    ;;

  site-app-dir-ensure)
    [[ $# -eq 2 ]] || deny "usage: site-app-dir-ensure <owner-user> <name>"
    ensure_app_directory "$1" "$2"
    echo
    ;;

  site-app-export)
    # Everything an application owns, in one tar the panel can put in a backup:
    # its directory (parts of which containers own and the panel cannot read) and
    # each named volume (which live under /var/lib/docker, root's territory).
    [[ $# -eq 3 ]] || deny "usage: site-app-export <owner-user> <name> <dest-tar>"
    user="$1"; app_name="$2"; dest="$3"
    require_linux_user "$user"
    require_app_name "$app_name"
    require_backup_path "$dest"
    app_dir="$(app_directory "$user" "$app_name")"
    [[ -d "$app_dir" ]] || deny "application directory not found: $app_dir"
    stage="$(mktemp -d "${BACKUP_ROOT}/.app-export-XXXXXX")"
    trap 'rm -rf "$stage"' EXIT
    install -d -m 0700 "${stage}/volumes"
    tar -C "$app_dir" -cf "${stage}/files.tar" . 2>/dev/null || deny "could not read the application directory"
    if command -v docker >/dev/null 2>&1; then
      while IFS= read -r volume_name; do
        [[ -n "$volume_name" ]] || continue
        volume_path="/var/lib/docker/volumes/${volume_name}/_data"
        [[ -d "$volume_path" ]] || continue
        # Numeric owners: a database image expects its own uid inside the volume,
        # and that uid is the image's, not this machine's.
        tar -C "$volume_path" --numeric-owner -cf "${stage}/volumes/${volume_name}.tar" . 2>/dev/null || true
      done < <(docker volume ls --format '{{.Name}}' 2>/dev/null \
        | grep -E "^$(app_container_name "$user" "$app_name")_" || true)
    fi
    tar -C "$stage" --numeric-owner -cf "$dest" files.tar volumes
    chown spanel:spanel "$dest"
    chmod 0600 "$dest"
    rm -rf "$stage"
    trap - EXIT
    du -sb "$dest" | cut -f1
    ;;

  site-app-import)
    [[ $# -eq 3 ]] || deny "usage: site-app-import <owner-user> <name> <src-tar>"
    user="$1"; app_name="$2"; src="$3"
    require_linux_user "$user"
    require_app_name "$app_name"
    require_backup_path "$src"
    [[ -f "$src" && ! -L "$src" ]] || deny "no such export file: $src"
    app_dir="$(ensure_app_directory "$user" "$app_name")"
    stage="$(mktemp -d "${BACKUP_ROOT}/.app-import-XXXXXX")"
    trap 'rm -rf "$stage"' EXIT
    tar -C "$stage" -xf "$src" --no-same-owner
    [[ -f "${stage}/files.tar" ]] || deny "export file has no application directory"
    # No-same-owner then chown: the uid recorded in the archive may belong to a
    # different account on this machine, and a site tree is always owned by its
    # own user.
    tar -C "$app_dir" -xf "${stage}/files.tar" --no-same-owner
    chown -R "$user:$SPANEL_SITES_GROUP" "$app_dir"
    harden_site_dir "$app_dir" "$user"
    restored=0
    if command -v docker >/dev/null 2>&1; then
      for volume_tar in "${stage}/volumes"/*.tar; do
        [[ -f "$volume_tar" ]] || continue
        volume_name="$(basename "$volume_tar" .tar)"
        [[ "$volume_name" == "$(app_container_name "$user" "$app_name")_"* ]] \
          || deny "export contains a volume for another application: $volume_name"
        docker volume create "$volume_name" >/dev/null
        volume_path="/var/lib/docker/volumes/${volume_name}/_data"
        [[ -d "$volume_path" ]] || continue
        tar -C "$volume_path" -xf "$volume_tar" --numeric-owner -p
        restored=$((restored + 1))
      done
    fi
    rm -rf "$stage"
    trap - EXIT
    echo "restored ${app_name}: directory + ${restored} volume(s)"
    ;;

  site-app-volume-usage)
    # Named volumes live under /var/lib/docker, which the panel user cannot read,
    # so a customer's container data was invisible to the disk quota.
    [[ $# -eq 1 ]] || deny "usage: site-app-volume-usage <owner-user>"
    user="$1"
    require_linux_user "$user"
    command -v docker >/dev/null 2>&1 || { echo 0; exit 0; }
    total=0
    while IFS= read -r volume_name; do
      [[ -n "$volume_name" ]] || continue
      volume_path="/var/lib/docker/volumes/${volume_name}/_data"
      [[ -d "$volume_path" ]] || continue
      size="$(du -sb --one-file-system "$volume_path" 2>/dev/null | cut -f1)"
      [[ "$size" =~ ^[0-9]+$ ]] && total=$((total + size))
    done < <(docker volume ls --format '{{.Name}}' 2>/dev/null | grep -E "^spanel-${user}-" || true)
    echo "$total"
    ;;

  site-app-volume-list)
    [[ $# -eq 2 ]] || deny "usage: site-app-volume-list <owner-user> <name>"
    user="$1"; app_name="$2"
    require_linux_user "$user"
    require_app_name "$app_name"
    command -v docker >/dev/null 2>&1 || exit 0
    docker volume ls --format '{{.Name}}' 2>/dev/null \
      | grep -E "^$(app_container_name "$user" "$app_name")_" || true
    ;;

  site-app-control)
    [[ $# -eq 3 ]] || deny "usage: site-app-control <owner-user> <name> <action>"
    user="$1"; app_name="$2"; app_action="$3"
    require_linux_user "$user"
    require_app_name "$app_name"
    is_in "$app_action" start stop restart status is-active is-enabled enable disable \
      || deny "action not allowed: $app_action"
    unit_name="$(app_unit_name "$user" "$app_name")"
    [[ -f "/etc/systemd/system/${unit_name}.service" ]] || deny "application unit not found: ${unit_name}"
    exec systemctl "$app_action" "${unit_name}.service" --no-pager
    ;;

  site-app-logs)
    [[ $# -eq 2 || $# -eq 3 ]] || deny "usage: site-app-logs <owner-user> <name> [lines]"
    user="$1"; app_name="$2"; log_lines="${3:-200}"
    require_linux_user "$user"
    require_app_name "$app_name"
    [[ "$log_lines" =~ ^[0-9]{1,4}$ ]] || deny "invalid line count: $log_lines"
    unit_name="$(app_unit_name "$user" "$app_name")"
    exec journalctl -u "${unit_name}.service" -n "$log_lines" --no-pager --output short-iso
    ;;

  site-app-delete)
    [[ $# -eq 2 ]] || deny "usage: site-app-delete <owner-user> <name>"
    user="$1"; app_name="$2"
    require_linux_user "$user"
    require_app_name "$app_name"
    unit_name="$(app_unit_name "$user" "$app_name")"
    systemctl disable --now "${unit_name}.service" 2>/dev/null || true
    rm -f "/etc/systemd/system/${unit_name}.service"
    remove_legacy_app_units "$user" "$app_name"
    systemctl daemon-reload
    if command -v docker >/dev/null 2>&1; then
      compose_file="$(app_compose_file "$user" "$app_name")"
      if [[ -f "$compose_file" ]]; then
        docker compose -f "$compose_file" --project-directory "$(app_directory "$user" "$app_name")" \
          -p "$(app_container_name "$user" "$app_name")" down --volumes 2>/dev/null || true
      fi
      docker rm -f "$(app_container_name "$user" "$app_name")" 2>/dev/null || true
    fi
    rm -f "$(app_env_file "$user" "$app_name")" "$(app_compose_file "$user" "$app_name")"
    # The app's files stay put; deleting a customer's code is never implied by
    # removing its runtime.
    echo "removed ${unit_name}"
    ;;

  laravel-worker-sync)
    [[ $# -eq 10 || $# -eq 11 ]] || deny "usage: laravel-worker-sync <site-user> <site-root> <app-dir> <php-version> <workers> <queue> <tries> <timeout> <memory> <0|1> [always|if-changed]"
    is_in "${11:-always}" always if-changed || deny "invalid restart mode: ${11:-}"
    sync_laravel_worker_unit "$1" "$2" "$3" "$4" "$5" "$6" "$7" "$8" "$9" "${10}" "${11:-always}"
    ;;

  laravel-worker-status)
    [[ $# -eq 2 ]] || deny "usage: laravel-worker-status <site-user> <site-root>"
    status_laravel_worker_unit "$1" "$2"
    ;;

  laravel-worker-logs)
    [[ $# -eq 2 || $# -eq 3 ]] || deny "usage: laravel-worker-logs <site-user> <site-root> [lines]"
    user="$1"; root_arg="$2"; log_lines="${3:-150}"
    [[ "$log_lines" =~ ^[0-9]{1,4}$ ]] || deny "invalid line count: $log_lines"
    unit_base="$(laravel_worker_unit_base "$user" "$root_arg")"
    exec journalctl -u "${unit_base}@*.service" -n "$log_lines" --no-pager --output short-iso
    ;;

  laravel-worker-delete)
    [[ $# -eq 2 ]] || deny "usage: laravel-worker-delete <site-user> <site-root>"
    delete_laravel_worker_units "$1" "$2"
    echo "status=deleted"
    ;;

  nodejs-worker-sync)
    [[ $# -eq 10 || $# -eq 11 ]] || deny "usage: nodejs-worker-sync <site-user> <site-root> <app-dir> <node-major> <port> <memory-mb> <start-mode> <start-arg> <node-env> <0|1> [always|if-changed]"
    is_in "${11:-always}" always if-changed || deny "invalid restart mode: ${11:-}"
    sync_nodejs_worker_unit "$1" "$2" "$3" "$4" "$5" "$6" "$7" "$8" "$9" "${10}" "${11:-always}"
    ;;

  nodejs-worker-status)
    [[ $# -eq 2 ]] || deny "usage: nodejs-worker-status <site-user> <site-root>"
    status_nodejs_worker_unit "$1" "$2"
    ;;

  nodejs-worker-logs)
    [[ $# -eq 2 || $# -eq 3 ]] || deny "usage: nodejs-worker-logs <site-user> <site-root> [lines]"
    user="$1"; root_arg="$2"; log_lines="${3:-200}"
    [[ "$log_lines" =~ ^[0-9]{1,4}$ ]] || deny "invalid line count: $log_lines"
    unit_base="$(nodejs_worker_unit_base "$user" "$root_arg")"
    exec journalctl -u "${unit_base}.service" -n "$log_lines" --no-pager --output short-iso
    ;;

  nodejs-worker-delete)
    [[ $# -eq 2 ]] || deny "usage: nodejs-worker-delete <site-user> <site-root>"
    delete_nodejs_worker_units "$1" "$2"
    echo "status=deleted"
    ;;

  site-app-install-deps)
    # npm install for a node app, as the site user, with a hard timeout so a
    # runaway postinstall cannot hold a worker forever.
    [[ $# -eq 3 ]] || deny "usage: site-app-install-deps <owner-user> <name> <node-major>"
    user="$1"; app_name="$2"; app_node_major="$3"
    require_linux_user "$user"
    require_app_name "$app_name"
    require_node_major "$app_node_major"
    app_dir="$(ensure_app_directory "$user" "$app_name")"
    [[ -f "${app_dir}/package.json" ]] || deny "no package.json in ${app_name}"
    bin_dir="$(resolve_node_bin_dir "$app_node_major")" \
      || deny "Node ${app_node_major} is not installed; run node-install ${app_node_major} first"
    node_cpu_cap=()
    uid_num="$(id -u "$user" 2>/dev/null || echo 1000)"
    [[ "$uid_num" =~ ^[0-9]+$ ]] || uid_num=1000
    total_cores="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"
    [[ "$total_cores" =~ ^[0-9]+$ ]] || total_cores=1
    if (( total_cores > 4 )) && command -v taskset >/dev/null 2>&1; then
      c0=$(( uid_num % total_cores ))
      c1=$(( (uid_num + 1) % total_cores ))
      c2=$(( (uid_num + 2) % total_cores ))
      c3=$(( (uid_num + 3) % total_cores ))
      if taskset -c "${c0},${c1},${c2},${c3}" true >/dev/null 2>&1; then
        node_cpu_cap=(taskset -c "${c0},${c1},${c2},${c3}")
      elif taskset -c 0-3 true >/dev/null 2>&1; then
        node_cpu_cap=(taskset -c 0-3)
      fi
    fi
    run_in_tenant_home_jail "$user" "$app_dir" 900 "${node_cpu_cap[@]}" env -i \
      HOME="${HOME_ROOT}/${user}" \
      npm_config_cache="${HOME_ROOT}/${user}/.npm" \
      npm_config_jobs=4 \
      UV_THREADPOOL_SIZE=4 \
      RAYON_NUM_THREADS=4 \
      TOKIO_WORKER_THREADS=4 \
      NEXT_TELEMETRY_DISABLED=1 \
      PATH="${bin_dir}:/usr/local/bin:/usr/bin:/bin" \
      NODE_ENV=production \
      "${bin_dir}/npm" install --omit=dev --no-audit --no-fund --prefix "$app_dir"
    ;;

  site-app-python-deps)
    [[ $# -eq 2 ]] || deny "usage: site-app-python-deps <owner-user> <name>"
    user="$1"; app_name="$2"
    require_linux_user "$user"
    require_app_name "$app_name"
    app_dir="$(ensure_app_directory "$user" "$app_name")"
    venv_dir="${app_dir}/.venv"
    if [[ ! -x "${venv_dir}/bin/python" ]]; then
      run_in_tenant_home_jail "$user" "$app_dir" 180 env -i \
        HOME="${HOME_ROOT}/${user}" \
        PATH="/usr/local/bin:/usr/bin:/bin" \
        python3 -m venv "$venv_dir" \
        || deny "failed to create Python virtualenv in ${venv_dir}"
    fi
    if [[ -f "${app_dir}/requirements.txt" ]]; then
      run_in_tenant_home_jail "$user" "$app_dir" 900 env -i \
        HOME="${HOME_ROOT}/${user}" \
        PATH="${venv_dir}/bin:/usr/local/bin:/usr/bin:/bin" \
        "${venv_dir}/bin/pip" install --no-cache-dir -r "${app_dir}/requirements.txt"
    elif [[ -f "${app_dir}/pyproject.toml" ]]; then
      run_in_tenant_home_jail "$user" "$app_dir" 900 env -i \
        HOME="${HOME_ROOT}/${user}" \
        PATH="${venv_dir}/bin:/usr/local/bin:/usr/bin:/bin" \
        "${venv_dir}/bin/pip" install --no-cache-dir "$app_dir"
    else
      echo "Python virtualenv initialized at ${venv_dir} (no requirements.txt found)"
    fi
    ;;

  site-app-git-pull)
    [[ $# -eq 2 ]] || deny "usage: site-app-git-pull <owner-user> <name>"
    user="$1"; app_name="$2"
    require_linux_user "$user"
    require_app_name "$app_name"
    app_dir="$(ensure_app_directory "$user" "$app_name")"
    if [[ -d "${app_dir}/.git" ]]; then
      run_in_tenant_home_jail "$user" "$app_dir" 120 env -i \
        HOME="${HOME_ROOT}/${user}" \
        PATH="/usr/local/bin:/usr/bin:/bin" \
        git -C "$app_dir" pull --ff-only 2>&1 || true
    else
      echo "No .git repository detected in ${app_dir}; skipping git pull and proceeding with redeploy."
    fi
    ;;

  site-app-compose-ps)
    [[ $# -eq 2 ]] || deny "usage: site-app-compose-ps <owner-user> <name>"
    user="$1"; app_name="$2"
    require_linux_user "$user"
    require_app_name "$app_name"
    command -v docker >/dev/null 2>&1 || deny "Docker is not installed; run docker-install first"
    compose_file="$(app_compose_file "$user" "$app_name")"
    [[ -f "$compose_file" ]] || deny "no compose file for ${app_name}; deploy it once first"
    app_dir="$(app_directory "$user" "$app_name")"
    project="$(app_container_name "$user" "$app_name")"
    container_ids="$(timeout 60 docker compose -f "$compose_file" --project-directory "$app_dir" \
      -p "$project" ps --all --quiet 2>/dev/null || true)"
    [[ -n "$container_ids" ]] || exit 0
    # A container that keeps dying is restarted by Docker, so at any moment it
    # reads as running; only the restart count tells the panel it is looping.
    exec timeout 60 docker inspect --format \
      '{"service":"{{index .Config.Labels "com.docker.compose.service"}}","state":"{{.State.Status}}","restarts":{{.RestartCount}},"exit":{{.State.ExitCode}},"oom":{{.State.OOMKilled}},"started":"{{.State.StartedAt}}"}' \
      $container_ids
    ;;

  site-app-compose-pull)
    [[ $# -eq 2 ]] || deny "usage: site-app-compose-pull <owner-user> <name>"
    user="$1"; app_name="$2"
    require_linux_user "$user"
    require_app_name "$app_name"
    command -v docker >/dev/null 2>&1 || deny "Docker is not installed; run docker-install first"
    compose_file="$(app_compose_file "$user" "$app_name")"
    [[ -f "$compose_file" ]] || deny "no compose file for ${app_name}; deploy it once first"
    app_dir="$(app_directory "$user" "$app_name")"
    exec timeout 1800 docker compose -f "$compose_file" --project-directory "$app_dir" \
      -p "$(app_container_name "$user" "$app_name")" pull
    ;;

  site-app-exec)
    [[ $# -eq 5 ]] || deny "usage: site-app-exec <owner-user> <name> <service|__single__> <stdin-rel-path|-> <command>"
    user="$1"; app_name="$2"; exec_service="$3"; exec_stdin_rel="$4"; exec_cmd="$5"
    require_linux_user "$user"
    require_app_name "$app_name"
    if [[ "$exec_service" != "__single__" && ! "$exec_service" =~ ^[a-z0-9][a-z0-9_-]{0,30}$ ]]; then
      deny "invalid compose service name: ${exec_service}"
    fi
    [[ -n "$exec_cmd" && "${#exec_cmd}" -le 1000 ]] || deny "command must be 1-1000 characters"
    if [[ "$exec_cmd" == *$'\n'* || "$exec_cmd" == *$'\r'* ]]; then
      deny "command must be a single line"
    fi
    command -v docker >/dev/null 2>&1 || deny "Docker is not installed; run docker-install first"
    app_dir="$(app_directory "$user" "$app_name")"
    project="$(app_container_name "$user" "$app_name")"
    compose_file="$(app_compose_file "$user" "$app_name")"

    # Wrap inner command with container-side timeout when available so timing out
    # also stops the inner process instead of leaving it running after docker exits.
    _inner_sh='if command -v timeout >/dev/null 2>&1; then exec timeout -k 5 120 sh -c "$1"; else exec sh -c "$1"; fi'
    if [[ "$exec_service" == "__single__" ]]; then
      _docker_cmd=(timeout --kill-after=5 120 docker exec -i "$project" sh -c "$_inner_sh" _ "$exec_cmd")
    else
      [[ -f "$compose_file" ]] || deny "no compose file for ${app_name}; deploy it once first"
      _docker_cmd=(timeout --kill-after=5 120 docker compose -f "$compose_file" --project-directory "$app_dir" -p "$project" exec -T "$exec_service" sh -c "$_inner_sh" _ "$exec_cmd")
    fi

    if [[ "$exec_stdin_rel" != "-" ]]; then
      [[ "$exec_stdin_rel" =~ ^[A-Za-z0-9._/-]{1,200}$ ]] || deny "invalid stdin file path"
      [[ "$exec_stdin_rel" != /* && "$exec_stdin_rel" != *".."* ]] || deny "stdin path must stay inside app directory"
      _target_uid="$(id -u "$user")"
      # Open tenant file strictly via O_NOFOLLOW walk inside $app_dir, verify regular file & owner,
      # and stream fd into docker exec stdin without ever following symlinks as root.
      python3 - "$app_dir" "$exec_stdin_rel" "$_target_uid" "${_docker_cmd[@]}" <<'PY'
import fcntl, os, stat, subprocess, sys

app_dir, rel_path, expected_uid = sys.argv[1], sys.argv[2], int(sys.argv[3])
docker_argv = sys.argv[4:]
parts = [p for p in rel_path.split("/") if p and p != "."]
if not parts or any(p == ".." for p in parts):
    raise SystemExit("invalid relative stdin path")

dir_fd = os.open(app_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    cur_fd = dir_fd
    for idx, part in enumerate(parts):
        is_last = idx == len(parts) - 1
        flags = os.O_RDONLY | os.O_NOFOLLOW | (os.O_NONBLOCK if is_last else os.O_DIRECTORY)
        next_fd = os.open(part, flags, dir_fd=cur_fd)
        if cur_fd != dir_fd:
            os.close(cur_fd)
        cur_fd = next_fd
    st = os.fstat(cur_fd)
    if not stat.S_ISREG(st.st_mode):
        raise SystemExit("stdin path must be a regular file")
    if st.st_uid != expected_uid:
        raise SystemExit("stdin file must be owned by the application user")
    if st.st_size > 25 * 1024 * 1024:
        raise SystemExit("stdin file exceeds 25 MB limit")
    cur_flags = fcntl.fcntl(cur_fd, fcntl.F_GETFL)
    fcntl.fcntl(cur_fd, fcntl.F_SETFL, cur_flags & ~os.O_NONBLOCK)
    proc = subprocess.run(docker_argv, stdin=cur_fd, check=False)
    sys.exit(proc.returncode)
finally:
    try:
        if "cur_fd" in locals() and cur_fd != dir_fd:
            os.close(cur_fd)
    except OSError:
        pass
    try:
        os.close(dir_fd)
    except OSError:
        pass
PY
      exit $?
    fi
    exec "${_docker_cmd[@]}" </dev/null
    ;;

  site-app-upload-zip)
    [[ $# -ge 2 && $# -le 3 ]] || deny "usage: site-app-upload-zip <owner-user> <name> [strip-top-dir:0|1]"
    user="$1"; app_name="$2"; strip_top="${3:-1}"
    require_linux_user "$user"
    require_app_name "$app_name"
    is_in "$strip_top" 0 1 || deny "invalid strip-top-dir flag: ${strip_top}"
    app_dir="$(ensure_app_directory "$user" "$app_name")"
    exec 3<&0
    exec python3 - "$app_dir" "$user" "$SPANEL_SITES_GROUP" "$strip_top" <<'PY'
import grp
import json
import os
import posixpath
import pwd
import secrets
import stat
import sys
import tempfile
import zipfile

MAX_COMPRESSED = 200 * 1024 * 1024
MAX_UNCOMPRESSED = 1024 * 1024 * 1024
MAX_FILES = 25000
MAX_RATIO = 100.0

app_dir, username, groupname, strip_flag = sys.argv[1:5]
strip_top = strip_flag == "1"
pw = pwd.getpwnam(username)
try:
    sites_gid = grp.getgrnam(groupname).gr_gid
except KeyError:
    sites_gid = pw.pw_gid

def fail(msg):
    sys.stderr.write(msg + "\n")
    sys.exit(1)

# Verify destination app_dir without following symlinks
root_fd = os.open(app_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
try:
    rst = os.fstat(root_fd)
    if rst.st_uid != pw.pw_uid:
        fail("Application directory is not owned by the expected user.")

    # Stream caller stdin (preserved on fd 3 because heredoc uses fd 0) into a
    # private unlinked temp file enforcing compressed size cap.
    tmp = tempfile.TemporaryFile()
    try:
        total_in = 0
        with os.fdopen(3, "rb") as stdin_buf:
            while True:
                chunk = stdin_buf.read(1024 * 1024)
                if not chunk:
                    break
                total_in += len(chunk)
                if total_in > MAX_COMPRESSED:
                    fail("Zip archive exceeds 200 MB compressed size limit.")
                tmp.write(chunk)
        if total_in == 0:
            fail("Uploaded zip archive is empty.")
        tmp.seek(0)

        try:
            zf = zipfile.ZipFile(tmp, "r")
        except zipfile.BadZipFile:
            fail("Uploaded file is not a valid .zip archive.")

        with zf:
            infos = zf.infolist()
            if len(infos) > MAX_FILES:
                fail(f"Zip archive contains too many entries (limit {MAX_FILES}).")

            clean_entries = []
            total_uncomp = 0
            for info in infos:
                raw = info.filename
                if "\x00" in raw or "\\" in raw:
                    fail(f"Unsafe archive member path: {raw!r}")
                if raw.startswith("/") or (len(raw) >= 2 and raw[1] == ":"):
                    fail(f"Absolute path not allowed in zip archive: {raw!r}")
                parts = [p for p in raw.split("/") if p]
                if any(p in (".", "..") for p in parts):
                    fail(f"Path traversal ('..') not allowed in zip archive: {raw!r}")
                if not parts:
                    continue
                if parts[0] == "__MACOSX" or parts[-1] == ".DS_Store":
                    continue

                mode = (info.external_attr >> 16) & 0xFFFF
                if mode:
                    if (
                        stat.S_ISLNK(mode)
                        or stat.S_ISFIFO(mode)
                        or stat.S_ISCHR(mode)
                        or stat.S_ISBLK(mode)
                        or stat.S_ISSOCK(mode)
                    ):
                        fail(f"Special file or symlink not allowed in zip archive: {raw!r}")

                if info.file_size < 0:
                    fail(f"Invalid member size in zip archive: {raw!r}")
                total_uncomp += info.file_size
                if total_uncomp > MAX_UNCOMPRESSED:
                    fail("Uncompressed archive size exceeds 1 GB limit.")
                if info.file_size > 1024 * 1024:
                    if info.compress_size <= 0 or (info.file_size / info.compress_size) > MAX_RATIO:
                        fail(f"Suspicious compression ratio (possible zip bomb) for {raw!r}.")
                clean_entries.append((info, parts))

            if total_uncomp > 10 * 1024 * 1024 and (total_in <= 0 or (total_uncomp / total_in) > MAX_RATIO):
                fail("Suspicious overall compression ratio (possible zip bomb).")

            # Smart single wrapper folder strip
            stripped_prefix = ""
            if strip_top and clean_entries:
                top_names = {parts[0] for _i, parts in clean_entries}
                has_root_file = any(len(parts) == 1 and not info.is_dir() for info, parts in clean_entries)
                if len(top_names) == 1 and not has_root_file:
                    stripped_prefix = next(iter(top_names))

            def ensure_dir_fd(parent_fd, rel_parts):
                cur_fd = parent_fd
                opened = []
                try:
                    for seg in rel_parts:
                        try:
                            os.mkdir(seg, 0o750, dir_fd=cur_fd)
                        except FileExistsError:
                            pass
                        nxt = os.open(seg, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur_fd)
                        st = os.fstat(nxt)
                        if st.st_uid != pw.pw_uid:
                            os.fchown(nxt, pw.pw_uid, sites_gid)
                        os.fchmod(nxt, 0o750)
                        opened.append(nxt)
                        cur_fd = nxt
                    return cur_fd, opened
                except Exception:
                    for fd in reversed(opened):
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                    raise

            files_extracted = 0
            bytes_extracted = 0

            for info, parts in clean_entries:
                rel_parts = parts[1:] if stripped_prefix else parts
                if not rel_parts:
                    continue
                if info.is_dir():
                    _dfd, opened = ensure_dir_fd(root_fd, rel_parts)
                    for fd in reversed(opened):
                        os.close(fd)
                    continue

                dir_fd, opened = ensure_dir_fd(root_fd, rel_parts[:-1])
                try:
                    leaf = rel_parts[-1]
                    # Never follow a pre-existing symlink or open special files (FIFO/device/socket)
                    try:
                        lst = os.lstat(leaf, dir_fd=dir_fd)
                        if stat.S_ISLNK(lst.st_mode):
                            fail(f"Refusing to overwrite symlink in application directory: {'/'.join(rel_parts)}")
                        if stat.S_ISDIR(lst.st_mode):
                            try:
                                os.rmdir(leaf, dir_fd=dir_fd)
                            except OSError:
                                fail(f"Cannot overwrite non-empty directory with file: {'/'.join(rel_parts)}")
                        elif not stat.S_ISREG(lst.st_mode):
                            fail(f"Refusing to overwrite non-regular file in application directory: {'/'.join(rel_parts)}")
                    except FileNotFoundError:
                        pass

                    mode = (info.external_attr >> 16) & 0xFFFF
                    is_env = leaf == ".env" or leaf.startswith(".env.")
                    is_exec_sh = leaf.endswith(".sh") and bool(mode & 0o111)
                    file_mode = 0o600 if is_env else (0o755 if is_exec_sh else 0o644)

                    tmp_leaf = f".spanel-zip-{secrets.token_hex(8)}.tmp"
                    out_fd = os.open(
                        tmp_leaf,
                        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                        file_mode,
                        dir_fd=dir_fd,
                    )
                    replaced = False
                    try:
                        written = 0
                        with zf.open(info, "r") as src:
                            while True:
                                buf = src.read(65536)
                                if not buf:
                                    break
                                written += len(buf)
                                bytes_extracted += len(buf)
                                if bytes_extracted > MAX_UNCOMPRESSED:
                                    fail("Extracted bytes exceeded 1 GB limit.")
                                os.write(out_fd, buf)
                        os.fchown(out_fd, pw.pw_uid, sites_gid)
                        os.fchmod(out_fd, file_mode)
                        os.close(out_fd)
                        out_fd = -1
                        os.replace(tmp_leaf, leaf, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
                        replaced = True
                        files_extracted += 1
                    finally:
                        if out_fd >= 0:
                            try:
                                os.close(out_fd)
                            except OSError:
                                pass
                        if not replaced:
                            try:
                                os.unlink(tmp_leaf, dir_fd=dir_fd)
                            except OSError:
                                pass
                finally:
                    for fd in reversed(opened):
                        os.close(fd)

        # Post-extract smart hints (strictly O_NOFOLLOW + O_NONBLOCK to avoid FIFO hangs)
        def has_rel(rel_p, want_dir=False):
            segs = [s for s in rel_p.split("/") if s]
            cur = root_fd
            fds = []
            try:
                for i, seg in enumerate(segs):
                    last = i == len(segs) - 1
                    flags = os.O_RDONLY | os.O_NOFOLLOW | (
                        os.O_DIRECTORY if (not last or want_dir) else os.O_NONBLOCK
                    )
                    nxt = os.open(seg, flags, dir_fd=cur)
                    fds.append(nxt)
                    cur = nxt
                st = os.fstat(cur)
                return stat.S_ISDIR(st.st_mode) if want_dir else stat.S_ISREG(st.st_mode)
            except OSError:
                return False
            finally:
                for fd in reversed(fds):
                    try:
                        os.close(fd)
                    except OSError:
                        pass

        deps_subdirs = []
        needs_deps_subdir = ""
        for cand in ("backend", "server", "api", "."):
            pkg_rel = "package.json" if cand == "." else f"{cand}/package.json"
            nm_rel = "node_modules" if cand == "." else f"{cand}/node_modules"
            if has_rel(pkg_rel, want_dir=False):
                deps_subdirs.append(cand)
                if not needs_deps_subdir and not has_rel(nm_rel, want_dir=True):
                    needs_deps_subdir = cand

        init_sql_path = ""
        for sql_cand in ("infra/postgres/init.sql", "postgres/init.sql", "init.sql", "db/init.sql"):
            if has_rel(sql_cand, want_dir=False):
                init_sql_path = sql_cand
                break

        env_found = ""
        env_placeholders = False
        for env_cand in (".env", "backend/.env"):
            if has_rel(env_cand, want_dir=False):
                env_found = env_cand
                try:
                    segs = env_cand.split("/")
                    cur = root_fd
                    fds = []
                    for i, seg in enumerate(segs):
                        last = i == len(segs) - 1
                        nxt = os.open(seg, os.O_RDONLY | os.O_NOFOLLOW | (0 if last else os.O_DIRECTORY), dir_fd=cur)
                        fds.append(nxt)
                        cur = nxt
                    raw_env = os.read(cur, 32768).decode("utf-8", errors="ignore")
                    for marker in ("CHANGE_ME", "ChangeMe", "your_api_key", "REPLACE_ME"):
                        if marker in raw_env:
                            env_placeholders = True
                            break
                except OSError:
                    pass
                finally:
                    for fd in reversed(fds):
                        try:
                            os.close(fd)
                        except OSError:
                            pass
                break

        print(json.dumps({
            "ok": True,
            "files_extracted": files_extracted,
            "bytes_extracted": bytes_extracted,
            "stripped_prefix": stripped_prefix,
            "hints": {
                "deps_subdirs": deps_subdirs,
                "needs_deps_subdir": needs_deps_subdir,
                "has_init_sql": bool(init_sql_path),
                "init_sql_path": init_sql_path,
                "has_env_file": bool(env_found),
                "env_file_path": env_found,
                "env_has_placeholders": env_placeholders,
                "has_compose_file": has_rel("docker-compose.yml", want_dir=False) or has_rel("compose.yml", want_dir=False),
            },
        }))
    finally:
        tmp.close()
finally:
    os.close(root_fd)
PY
    ;;

  site-app-compose-deps)
    [[ $# -ge 3 && $# -le 4 ]] || deny "usage: site-app-compose-deps <owner-user> <name> <rel-subdir> [node-major]"
    user="$1"; app_name="$2"; rel_subdir="$3"; req_node_major="${4:-}"
    require_linux_user "$user"
    require_app_name "$app_name"
    [[ "$rel_subdir" == "." || "$rel_subdir" =~ ^[A-Za-z0-9._/-]{1,120}$ ]] || deny "invalid subdir: ${rel_subdir}"
    [[ "$rel_subdir" != /* && "$rel_subdir" != *".."* ]] || deny "unsafe subdir path: ${rel_subdir}"
    app_dir="$(ensure_app_directory "$user" "$app_name")"

    # Verify target subdir & package.json strictly with O_NOFOLLOW and owner UID check
    target_dir="$(python3 - "$app_dir" "$rel_subdir" "$(id -u "$user")" <<'PY'
import os, stat, sys
app_dir, rel_sub, exp_uid = sys.argv[1], sys.argv[2], int(sys.argv[3])
parts = [] if rel_sub in ("", ".") else [p for p in rel_sub.split("/") if p and p != "."]
if any(p == ".." for p in parts):
    raise SystemExit("unsafe subdir")
dfd = os.open(app_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
fds = [dfd]
try:
    cur = dfd
    for seg in parts:
        nxt = os.open(seg, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=cur)
        fds.append(nxt)
        cur = nxt
    st = os.fstat(cur)
    if st.st_uid != exp_uid:
        raise SystemExit("target directory is not owned by the application user")
    pfd = os.open("package.json", os.O_RDONLY | os.O_NOFOLLOW, dir_fd=cur)
    try:
        pst = os.fstat(pfd)
        if not stat.S_ISREG(pst.st_mode):
            raise SystemExit("package.json must be a regular file")
    finally:
        os.close(pfd)
    print(os.path.join(app_dir, *parts) if parts else app_dir)
finally:
    for fd in reversed(fds):
        try:
            os.close(fd)
        except OSError:
            pass
PY
)" || deny "Cannot access package.json in ${rel_subdir}"

    bin_dir=""
    if [[ -n "$req_node_major" ]]; then
      require_node_major "$req_node_major"
      bin_dir="$(resolve_node_bin_dir "$req_node_major" 2>/dev/null || true)"
    fi
    if [[ -z "$bin_dir" ]]; then
      for cand_major in 22 20 24 18; do
        bin_dir="$(resolve_node_bin_dir "$cand_major" 2>/dev/null || true)"
        [[ -n "$bin_dir" ]] && break
      done
    fi
    if [[ -z "$bin_dir" ]] && command -v npm >/dev/null 2>&1; then
      bin_dir="$(dirname "$(command -v npm)")"
    fi
    [[ -n "$bin_dir" && -x "${bin_dir}/npm" ]] || deny "Node.js / npm is not installed on this server"

    npm_subcmd="install"
    if [[ -f "${target_dir}/package-lock.json" && ! -L "${target_dir}/package-lock.json" ]]; then
      npm_subcmd="ci"
    fi

    node_cpu_cap=()
    uid_num="$(id -u "$user" 2>/dev/null || echo 1000)"
    [[ "$uid_num" =~ ^[0-9]+$ ]] || uid_num=1000
    total_cores="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"
    [[ "$total_cores" =~ ^[0-9]+$ ]] || total_cores=1
    if (( total_cores > 4 )) && command -v taskset >/dev/null 2>&1; then
      c0=$(( uid_num % total_cores ))
      c1=$(( (uid_num + 1) % total_cores ))
      c2=$(( (uid_num + 2) % total_cores ))
      c3=$(( (uid_num + 3) % total_cores ))
      if taskset -c "${c0},${c1},${c2},${c3}" true >/dev/null 2>&1; then
        node_cpu_cap=(taskset -c "${c0},${c1},${c2},${c3}")
      elif taskset -c 0-3 true >/dev/null 2>&1; then
        node_cpu_cap=(taskset -c 0-3)
      fi
    fi

    run_in_tenant_home_jail "$user" "$target_dir" 900 "${node_cpu_cap[@]}" env -i \
      HOME="${HOME_ROOT}/${user}" \
      npm_config_cache="${HOME_ROOT}/${user}/.npm" \
      npm_config_jobs=4 \
      UV_THREADPOOL_SIZE=4 \
      RAYON_NUM_THREADS=4 \
      TOKIO_WORKER_THREADS=4 \
      NEXT_TELEMETRY_DISABLED=1 \
      PATH="${bin_dir}:/usr/local/bin:/usr/bin:/bin" \
      NODE_ENV=production \
      "${bin_dir}/npm" "$npm_subcmd" --omit=dev --no-audit --no-fund --prefix "$target_dir"
    ;;

  site-app-pull)
    [[ $# -eq 1 ]] || deny "usage: site-app-pull <image>"
    command -v docker >/dev/null 2>&1 || deny "Docker is not installed; run docker-install first"
    require_docker_image "$1"
    exec timeout 900 docker pull -- "$1"
    ;;

  docker-install)
    [[ $# -eq 0 ]] || deny "usage: docker-install"
    install_docker_engine
    ;;

  docker-status)
    [[ $# -eq 0 ]] || deny "usage: docker-status"
    if ! command -v docker >/dev/null 2>&1; then
      echo "installed=no"
      exit 0
    fi
    echo "installed=yes"
    echo "version=$(docker --version 2>/dev/null | head -n1)"
    echo "active=$(systemctl is-active docker 2>/dev/null)"
    # Images are shared by every tenant on the box, so they cannot be billed to
    # one customer's quota; an administrator still has to see what they cost.
    while IFS= read -r line; do
      [[ -n "$line" ]] && echo "df=$line"
    done < <(docker system df --format '{{.Type}}|{{.Size}}|{{.Reclaimable}}' 2>/dev/null || true)
    ;;

  docker-prune)
    # Dangling layers and build cache only: nothing that a tagged image, a
    # volume or a container still refers to is touched.
    [[ $# -eq 0 ]] || deny "usage: docker-prune"
    command -v docker >/dev/null 2>&1 || deny "Docker is not installed"
    docker image prune -f 2>&1 || true
    docker builder prune -f 2>&1 || true
    echo "--- remaining ---"
    docker system df --format '{{.Type}}|{{.Size}}|{{.Reclaimable}}' 2>/dev/null || true
    ;;

  docker-firewall-guard)
    [[ $# -eq 0 ]] || deny "usage: docker-firewall-guard"
    install_docker_firewall_guard
    echo "Docker inbound guard applied"
    ;;

  node-install)
    [[ $# -eq 1 ]] || deny "usage: node-install <major>"
    install_node_major "$1"
    ;;

  node-list)
    [[ $# -eq 0 ]] || deny "usage: node-list"
    list_installed_node_majors
    ;;

  process-top)
    [[ $# -le 1 ]] || deny "usage: process-top [threads]"
    top_flags=(-b -n 1 -c)
    if [[ "${1:-}" == "threads" ]]; then
      top_flags=(-H -b -n 1 -c)
    elif [[ -n "${1:-}" ]]; then
      deny "invalid mode: $1"
    fi
    unshare --mount -- bash -c 'mount -t proc proc /proc 2>/dev/null || true; exec env LC_ALL=C COLUMNS=512 top "$@"' _ "${top_flags[@]}" 2>/dev/null \
      || exec env LC_ALL=C COLUMNS=512 top "${top_flags[@]}"
    ;;

  process-ps)
    [[ $# -eq 0 ]] || deny "usage: process-ps"
    unshare --mount -- bash -c 'mount -t proc proc /proc 2>/dev/null || true; exec env LC_ALL=C ps -eo pid,user:32,pcpu,rss,nlwp,comm,args --no-headers' 2>/dev/null \
      || exec env LC_ALL=C ps -eo pid,user:32,pcpu,rss,nlwp,comm,args --no-headers
    ;;

  process-kill)
    [[ $# -eq 1 ]] || deny "usage: process-kill <pid>"
    target_pid="$1"
    [[ "$target_pid" =~ ^[0-9]{1,10}$ ]] || deny "invalid pid: $target_pid"
    (( target_pid > 2 )) || deny "refusing to kill protected system PID: $target_pid"
    api_main_pid="$(systemctl show -p MainPID --value spanel-api 2>/dev/null || echo 0)"
    if [[ "$target_pid" == "$api_main_pid" || "$target_pid" == "$$" || "$target_pid" == "$PPID" ]]; then
      deny "refusing to kill SPanel API process: $target_pid"
    fi
    if [[ -d "/proc/${target_pid}" ]] && [[ ! -s "/proc/${target_pid}/cmdline" ]] && [[ ! -e "/proc/${target_pid}/exe" ]]; then
      deny "refusing to kill kernel thread: $target_pid"
    fi
    # Only hosting accounts' processes: anything owned by root or a system
    # account is a service, and those are restarted from System Services.
    target_uid="$(awk '$1=="Uid:"{print $2; exit}' "/proc/${target_pid}/status" 2>/dev/null || true)"
    [[ "$target_uid" =~ ^[0-9]+$ ]] || deny "No such process: $target_pid"
    if (( target_uid < 1000 || target_uid >= 65000 )); then
      deny "refusing to kill process of system account (uid ${target_uid}): $target_pid"
    fi
    if [[ "$(getent passwd "$target_uid" | cut -d: -f1)" == "spanel" ]]; then
      deny "refusing to kill SPanel process: $target_pid"
    fi
    target_comm="$(tr -d '\0\n' <"/proc/${target_pid}/comm" 2>/dev/null || true)"
    case "$target_comm" in
      systemd|systemd-*|init|kthreadd|rcu_*|kworker*|ksoftirqd*|migration*|watchdog*|dbus-daemon|sshd|mariadbd|mysqld|nginx|redis-server|cron|crond|rsyslogd|fail2ban-server|pdns_server|dovecot|exim4|rspamd*|clamd|freshclam|dockerd|containerd*)
        deny "refusing to kill protected core daemon (${target_comm}): use System Services to manage daemons"
        ;;
    esac
    kill -9 "$target_pid"
    ;;

  pg-db-create)
    pg_db_create "${1:-}" "${2:-}"
    ;;

  pg-db-password)
    pg_db_password "${1:-}"
    ;;

  pg-db-drop)
    pg_db_drop "${1:-}" "${2:-}"
    ;;

  redis-acl-set)
    redis_acl_set "${1:-}" "${2:-}"
    ;;

  redis-acl-del)
    redis_acl_del "${1:-}"
    ;;

  redis-socket-enable)
    redis_socket_enable "${1:-}" "${2:-128}"
    ;;

  redis-socket-disable)
    redis_socket_disable "${1:-}"
    ;;

  terminal-pty)
    terminal_pty_session "${1:-}" "${2:-}" "${3:-}"
    ;;

  *)
    deny "unknown command: $cmd"
    ;;
esac
