# shellcheck shell=bash
# Module: /usr/local/lib/spanel-helper.d/20-dns.sh
# Sourced strictly via spanel-helper's allowlisted module loader.

# ---- DNS Manager (PowerDNS, optional) -----------------------------------------
# The panel edits zones through PowerDNS's HTTP API on loopback, with the key in
# PDNS_API_KEY_FILE (root:spanel 0640): no call to this helper per record.
# Turning the addon off stops the service and closes port 53; the zone database,
# the key and the package all stay, so turning it on again serves every zone.

dns_listen_addresses() {
  # Loopback for the panel's own checks, then every global address. Never the
  # wildcard: systemd-resolved holds 127.0.0.53:53 and a 0.0.0.0 bind collides.
  local list="127.0.0.1" addr
  while read -r addr; do
    [[ -n "$addr" ]] && list+=", ${addr}"
  done < <(ip -o addr show scope global 2>/dev/null | awk '{ split($4, a, "/"); print a[1] }')
  printf '%s\n' "$list"
}

dns_port_53_users() {
  # Whatever listens on port 53 apart from PowerDNS and resolved's stub.
  local listing
  listing="$( { ss -H -lnup 'sport = :53'; ss -H -lntp 'sport = :53'; } 2>/dev/null || true)"
  printf '%s\n' "$listing" | grep -o 'users:(("[^"]*"' | sed 's/^users:(("//; s/"$//' \
    | grep -v -x -e 'systemd-resolve' -e 'pdns_server' | sort -u | tr '\n' ' ' || true
}

dns_api_answers() {
  curl -fsS -m 3 -H "X-API-Key: $1" "http://127.0.0.1:${PDNS_API_PORT}/api/v1/servers/localhost" >/dev/null 2>&1
}

# Zone transfers to secondary nameservers: off unless the panel turned them
# on (dns-transfers). On, PowerDNS sends NOTIFY for primary zones and answers
# AXFR only to the addresses a zone's ALLOW-AXFR-FROM lists, loopback else.
PDNS_TRANSFERS_STATE="/etc/powerdns/spanel-transfers"

dns_transfer_lines() {
  if [[ "$1" == "on" ]]; then
    printf '%s\n' "# Zone transfers: only to each zone's ALLOW-AXFR-FROM (set in the panel)." \
      "disable-axfr=no" "allow-axfr-ips=127.0.0.1/32,::1/128" "primary=yes"
  else
    printf '%s\n' "# Authoritative only: no zone transfers." "disable-axfr=yes"
  fi
}

dns_transfers() {
  # dns-transfers <on|off>: rewrite the transfer lines of pdns.conf and
  # restart PowerDNS; the previous file comes back if it does not start.
  local state="$1" backup key
  [[ "$state" == "on" || "$state" == "off" ]] || deny "usage: dns-transfers <on|off>"
  [[ -f "$PDNS_CONF" ]] || deny "DNS Manager is not installed"
  backup="$(mktemp)"
  cp -a "$PDNS_CONF" "$backup"
  python3 - "$PDNS_CONF" <<'PY' || { rm -f "$backup"; deny "could not rewrite ${PDNS_CONF}"; }
import sys

path = sys.argv[1]
with open(path, encoding="utf-8") as handle:
    lines = handle.read().splitlines()
drop = ("disable-axfr=", "allow-axfr-ips=", "primary=", "master=", "# Zone transfers:", "# Authoritative only:")
kept = [line for line in lines if not line.startswith(drop)]
with open(path, "w", encoding="utf-8") as handle:
    handle.write("\n".join(kept) + "\n")
PY
  dns_transfer_lines "$state" >>"$PDNS_CONF"
  if ! systemctl restart pdns 2>/dev/null; then
    cp -a "$backup" "$PDNS_CONF"
    rm -f "$backup"
    systemctl restart pdns 2>/dev/null || true
    deny "PowerDNS did not start with zone transfers ${state}; the previous configuration is back"
  fi
  rm -f "$backup"
  printf '%s\n' "$state" >"$PDNS_TRANSFERS_STATE"
  key="$(tr -d '[:space:]' <"$PDNS_API_KEY_FILE" 2>/dev/null || true)"
  local waited=0
  while (( waited < 20 )); do
    dns_api_answers "$key" && break
    sleep 1
    waited=$((waited + 1))
  done
  echo "Zone transfers ${state}."
}

install_dns() {
  export DEBIAN_FRONTEND=noninteractive
  local others
  others="$(dns_port_53_users)"
  if [[ -n "${others// /}" ]]; then
    deny "port 53 is already in use by: ${others% } - stop it before installing DNS Manager"
  fi
  # PowerDNS already running on a setup SPanel did not write is somebody's
  # DNS: rewriting its configuration would take their zones off the air.
  if systemctl is-active --quiet pdns 2>/dev/null && [[ ! -f "$PDNS_CONF" ]]; then
    deny "PowerDNS is already running here with its own configuration - DNS Manager will not take it over"
  fi

  if ! pkg_installed pdns-server || ! pkg_installed pdns-backend-sqlite3; then
    # Keep apt from starting PowerDNS on its stock settings while it installs:
    # those bind 0.0.0.0:53, collide with systemd-resolved, and the failed start
    # in the package script fails the whole install.
    local policy="/usr/sbin/policy-rc.d" saved="" status=0
    if [[ -e "$policy" ]]; then
      saved="${policy}.spanel-dns"
      mv -f "$policy" "$saved"
    fi
    printf '#!/bin/sh\nexit 101\n' >"$policy"
    chmod 0755 "$policy"
    # apt's output goes to a log, so a failure below reads as one sentence
    # in the panel instead of a screen of "Restarting services...".
    apt-get update --allow-releaseinfo-change >>"$PDNS_INSTALL_LOG" 2>&1 || true
    # Without the recommended pdns-backend-bind: its pdns.d/bind.conf carries
    # bind-* settings that are fatal to a server not loading that backend.
    apt-get install -y --no-install-recommends pdns-server pdns-backend-sqlite3 >>"$PDNS_INSTALL_LOG" 2>&1 || status=$?
    rm -f "$policy"
    if [[ -n "$saved" ]]; then
      mv -f "$saved" "$policy"
    fi
    if [[ $status -ne 0 ]]; then
      deny "could not install PowerDNS (apt-get exited ${status}; see ${PDNS_INSTALL_LOG})"
    fi
  fi
  # Installed some other way (by hand, or by an earlier version of this addon
  # that let apt add its recommendations): set its bind.conf aside. PowerDNS
  # only reads *.conf there, so the renamed file is kept but inert.
  if [[ -f /etc/powerdns/pdns.d/bind.conf ]]; then
    mv -f /etc/powerdns/pdns.d/bind.conf /etc/powerdns/pdns.d/bind.conf.spanel-disabled
  fi

  # The zone database: made once, never replaced.
  install -d -o pdns -g pdns -m 0750 /var/lib/powerdns
  if [[ ! -s "$PDNS_DB" ]]; then
    [[ -f "$PDNS_SCHEMA" ]] || deny "the PowerDNS SQLite schema is missing: ${PDNS_SCHEMA}"
    python3 - "$PDNS_DB" "$PDNS_SCHEMA" <<'PY' || deny "could not create the PowerDNS database"
import sqlite3
import sys

connection = sqlite3.connect(sys.argv[1])
with open(sys.argv[2], encoding="utf-8") as schema:
    connection.executescript(schema.read())
connection.commit()
connection.close()
PY
  fi
  chown pdns:pdns "$PDNS_DB"
  chmod 0640 "$PDNS_DB"

  install -d -o root -g spanel -m 0750 /etc/spanel
  if [[ ! -s "$PDNS_API_KEY_FILE" ]]; then
    # Made 0640 while still empty, then filled: the key is never readable by
    # anyone else, even for a moment.
    install -m 0640 -o root -g spanel /dev/null "$PDNS_API_KEY_FILE"
    openssl rand -hex 32 >"$PDNS_API_KEY_FILE"
  fi
  chown root:spanel "$PDNS_API_KEY_FILE"
  chmod 0640 "$PDNS_API_KEY_FILE"

  local key listen
  key="$(tr -d '[:space:]' <"$PDNS_API_KEY_FILE")"
  listen="$(dns_listen_addresses)"
  install -d -m 0755 /etc/powerdns/pdns.d
  cat >"$PDNS_CONF" <<EOF
# Managed by SPanel (DNS Manager addon); rewritten each time the addon is installed.
launch=gsqlite3
gsqlite3-database=${PDNS_DB}
# Loopback and this server's own addresses. One that has gone after an IP
# change is skipped rather than stopping the whole server.
local-address=${listen}
local-address-nonexist-fail=no
local-port=53
# The panel edits zones through this API, on loopback only.
api=yes
api-key=${key}
webserver=yes
webserver-address=127.0.0.1
webserver-port=${PDNS_API_PORT}
webserver-allow-from=127.0.0.1/32
version-string=anonymous
$(dns_transfer_lines "$(cat "$PDNS_TRANSFERS_STATE" 2>/dev/null || echo off)")
EOF
  chown root:pdns "$PDNS_CONF"
  chmod 0640 "$PDNS_CONF"

  systemctl enable pdns >/dev/null 2>&1 || true
  systemctl restart pdns 2>/dev/null || deny "PowerDNS did not start - journalctl -u pdns -n 50 says why"
  local waited=0
  while (( waited < 20 )); do
    dns_api_answers "$key" && break
    sleep 1
    waited=$((waited + 1))
  done
  dns_api_answers "$key" || deny "PowerDNS is running but its API does not answer on 127.0.0.1:${PDNS_API_PORT}"

  # REFUSED is an answer: it proves PowerDNS itself holds port 53, not merely
  # that the process is alive.
  local reply
  reply="$(dig +time=2 +tries=1 @127.0.0.1 spanel-probe.invalid SOA 2>/dev/null || true)"
  [[ "$reply" == *"status: REFUSED"* ]] || deny "PowerDNS is running but does not answer DNS queries on port 53"

  install -d -m 0750 "$FIREWALL_ADDON_PORTS_DIR"
  printf '53 tcp\n53 udp\n' >"$FIREWALL_ADDON_PORTS_DIR/dns.ports"
  firewall_apply >/dev/null
  echo "DNS Manager installed: PowerDNS answers on ${listen}, and port 53 is open over TCP and UDP."
}

remove_dns() {
  systemctl disable --now pdns >/dev/null 2>&1 || true
  rm -f "$FIREWALL_ADDON_PORTS_DIR/dns.ports"
  firewall_apply >/dev/null
  echo "DNS Manager stopped: PowerDNS is off and port 53 is closed. The zones are kept in ${PDNS_DB}."
}

dns_status() {
  local installed=no running=no api=no port_open=no listen=""
  if pkg_installed pdns-server; then installed=yes; fi
  if systemctl is-active --quiet pdns 2>/dev/null; then running=yes; fi
  if [[ -s "$PDNS_API_KEY_FILE" ]] && dns_api_answers "$(tr -d '[:space:]' <"$PDNS_API_KEY_FILE")"; then api=yes; fi
  if [[ -f "$FIREWALL_ADDON_PORTS_DIR/dns.ports" ]]; then port_open=yes; fi
  if [[ -f "$PDNS_CONF" ]]; then
    listen="$(awk -F= '$1 == "local-address" { print $2; exit }' "$PDNS_CONF")"
  fi
  echo "installed=${installed}"
  echo "running=${running}"
  echo "api=${api}"
  echo "port_open=${port_open}"
  echo "listen=${listen}"
}
