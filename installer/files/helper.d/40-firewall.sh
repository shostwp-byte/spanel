# shellcheck shell=bash
# Module: /usr/local/lib/spanel-helper.d/40-firewall.sh
# Sourced strictly via spanel-helper's allowlisted module loader.

##############################################################################
# Firewall engine: iptables + ipset
#
# Single source of truth is $FIREWALL_RULES_FILE (TSV) plus the parsed URL
# blocklist in $FIREWALL_BLOCKLIST_WORK. Every apply rebuilds the SPANEL-INPUT
# chain and reloads the ipsets from those files, so the runtime state can
# always be recreated from disk (including after a reboot).
#
# Chain layout (jumped to from INPUT position 1):
#   lo                              -> RETURN   (fall through to other tools)
#   allow sets (ip, ip+port)        -> RETURN
#   deny sets (ip, ip+port)         -> DROP
#   URL blocklist set               -> DROP
#   ESTABLISHED,RELATED             -> RETURN
#   protected + user open ports     -> RETURN
#   ICMP / ICMPv6                   -> RETURN
#   [when enabled] everything else  -> DROP
#
# RETURN (not ACCEPT) keeps the chain cooperative: fail2ban and any other
# INPUT rules still get to inspect packets SPanel allows.
##############################################################################

FW_SETS_V4=(spanel-allow4 spanel-allowp4 spanel-deny4 spanel-denyp4 spanel-block4)
FW_SETS_V6=(spanel-allow6 spanel-allowp6 spanel-deny6 spanel-denyp6 spanel-block6)

firewall_require_tools() {
  command -v iptables >/dev/null 2>&1 || deny "iptables is not installed"
  command -v ipset >/dev/null 2>&1 || deny "ipset is not installed (apt-get install -y ipset)"
}

firewall_has_ipv6() {
  command -v ip6tables >/dev/null 2>&1 && ip6tables -S INPUT >/dev/null 2>&1
}

ensure_firewall_dir() {
  ensure_spanel_data_dir
  install -d -o root -g root -m 0750 "$FIREWALL_DIR"
  [[ -f "$FIREWALL_RULES_FILE" ]] || { : >"$FIREWALL_RULES_FILE"; chmod 0640 "$FIREWALL_RULES_FILE"; }
  [[ -f "$FIREWALL_STATE_FILE" ]] || printf 'enabled\n' >"$FIREWALL_STATE_FILE"
}

firewall_state() {
  ensure_firewall_dir
  local value
  value="$(head -n 1 "$FIREWALL_STATE_FILE" 2>/dev/null | tr -d '[:space:]')"
  [[ "$value" == "disabled" ]] && echo "disabled" || echo "enabled"
}

firewall_set_state() {
  ensure_firewall_dir
  [[ "$1" == "enabled" || "$1" == "disabled" ]] || deny "invalid firewall state: $1"
  printf '%s\n' "$1" >"$FIREWALL_STATE_FILE"
}

# Ports that must never be closed by the panel: SSH (from sshd), the panel
# port, and the standard web/mail ports.
firewall_protected_ports() {
  local panel_port ssh_ports
  panel_port="$(env_get PANEL_PORT)"; panel_port="${panel_port:-$DEFAULT_PANEL_PORT}"
  ssh_ports="$(sshd -T 2>/dev/null | awk '$1 == "port" { print $2 }' || true)"
  if [[ -z "$ssh_ports" ]]; then
    # `sshd -T` fails on a config it cannot validate. Falling back to the raw
    # config keeps a custom SSH port from being closed on us.
    ssh_ports="$(awk 'tolower($1) == "port" && $2 ~ /^[0-9]+$/ { print $2 }' \
      /etc/ssh/sshd_config /etc/ssh/sshd_config.d/*.conf 2>/dev/null || true)"
  fi
  {
    printf '%s\n' "${FIREWALL_PROTECTED_PORTS[@]}"
    printf '%s\n' $ssh_ports
    printf '%s\n' "$panel_port"
  } | grep -E '^[0-9]{1,5}$' | sort -un
}

# ---- ipset ----------------------------------------------------------------

firewall_set_spec() {
  # echo the create spec for a set name
  case "$1" in
    *allowp4|*denyp4) echo "hash:net,port family inet hashsize 1024 maxelem 262144" ;;
    *allowp6|*denyp6) echo "hash:net,port family inet6 hashsize 1024 maxelem 262144" ;;
    *4) echo "hash:net family inet hashsize 4096 maxelem 1048576" ;;
    *6) echo "hash:net family inet6 hashsize 4096 maxelem 1048576" ;;
    *) deny "unknown ipset: $1" ;;
  esac
}

firewall_ensure_sets() {
  local name
  for name in "${FW_SETS_V4[@]}"; do
    # shellcheck disable=SC2046
    ipset create "$name" $(firewall_set_spec "$name") -exist
  done
  if firewall_has_ipv6; then
    for name in "${FW_SETS_V6[@]}"; do
      # shellcheck disable=SC2046
      ipset create "$name" $(firewall_set_spec "$name") -exist
    done
  fi
}

# Load a set atomically: fill a temporary set, then swap it in. Keeps the
# running firewall consistent even while a 100k-entry blocklist is loading.
firewall_load_set() {
  local name="$1" spec tmp file entry
  spec="$(firewall_set_spec "$name")"
  tmp="${name}-tmp"
  file="$(mktemp)"
  {
    printf 'create %s %s\n' "$tmp" "$spec"
    printf 'flush %s\n' "$tmp"
    # A blocklist can run to hundreds of thousands of addresses, and bash reads
    # them one at a time; awk does the same work in a fraction of the time, and
    # this runs on every firewall change.
    awk -v set="$tmp" 'NF { print "add " set " " $0 " -exist" }'
  } >"$file"
  ipset destroy "$tmp" 2>/dev/null || true
  if ! ipset restore -! <"$file"; then
    rm -f "$file"
    ipset destroy "$tmp" 2>/dev/null || true
    deny "failed to load firewall set $name"
  fi
  rm -f "$file"
  # shellcheck disable=SC2046
  ipset create "$name" $spec -exist
  ipset swap "$tmp" "$name"
  ipset destroy "$tmp" 2>/dev/null || true
}

firewall_is_ipv6() {
  [[ "$1" == *:* ]]
}

# ---- rules file -----------------------------------------------------------
# TSV columns: id <TAB> action <TAB> ip <TAB> port <TAB> protocol
# ip is empty for port-only rules; port is empty for whole-host rules.

firewall_rules() {
  ensure_firewall_dir
  grep -E '^[0-9]+\b' "$FIREWALL_RULES_FILE" 2>/dev/null || true
}

firewall_next_id() {
  local max
  max="$(firewall_rules | cut -f1 | sort -n | tail -n 1)"
  echo $(( ${max:-0} + 1 ))
}

firewall_add_rule() {
  local action="$1" ip="$2" port="${3:-}" protocol="${4:-tcp}" id existing
  case "$action" in allow|deny) ;; *) deny "invalid firewall action: $action" ;; esac
  if [[ -n "$ip" ]]; then
    ip="$(require_ip_or_cidr_normalized "$ip")"
  fi
  if [[ -n "$port" ]]; then
    require_port "$port"
    require_proto "$protocol"
  else
    protocol=""
  fi
  [[ -n "$ip" || -n "$port" ]] || deny "a firewall rule needs an IP or a port"
  if [[ -z "$ip" && "$action" == "deny" ]]; then
    deny "closing a port for every source is not supported; the firewall denies unlisted ports already"
  fi
  if [[ -z "$ip" && -n "$port" ]]; then
    local protected
    protected="$(firewall_protected_ports | tr '\n' ' ')"
    case " $protected " in *" $port "*) echo "Port ${port} is already open as a protected panel port"; return 0 ;; esac
  fi
  existing="$(firewall_rules | awk -F'\t' -v a="$action" -v i="$ip" -v p="$port" -v pr="$protocol" '$2==a && $3==i && $4==p && $5==pr { print $1; exit }')"
  if [[ -n "$existing" ]]; then
    echo "Rule already exists (#${existing})"
    firewall_apply >/dev/null
    return 0
  fi
  id="$(firewall_next_id)"
  printf '%s\t%s\t%s\t%s\t%s\n' "$id" "$action" "$ip" "$port" "$protocol" >>"$FIREWALL_RULES_FILE"
  firewall_apply >/dev/null
  echo "Rule #${id} added"
}

firewall_delete_rule() {
  local id="$1" tmp
  [[ "$id" =~ ^[0-9]+$ ]] || deny "invalid rule id: $id"
  [[ -n "$(firewall_rules | awk -F'\t' -v id="$id" '$1 == id')" ]] || deny "rule #${id} not found"
  tmp="$(mktemp)"
  firewall_rules | awk -F'\t' -v id="$id" '$1 != id' >"$tmp"
  install -m 0640 -o root -g root "$tmp" "$FIREWALL_RULES_FILE"
  rm -f "$tmp"
  firewall_apply >/dev/null
  echo "Rule #${id} deleted"
}

# ---- apply ----------------------------------------------------------------

firewall_sync_sets() {
  local rules
  rules="$(firewall_rules)"
  firewall_ensure_sets

  local want_v6=0
  firewall_has_ipv6 && want_v6=1

  # Manual allow/deny rules
  local action ip port protocol entry
  local -a allow4=() allow6=() allowp4=() allowp6=() deny4=() deny6=() denyp4=() denyp6=()
  while IFS=$'\t' read -r _id action ip port protocol; do
    [[ -n "$ip" ]] || continue
    if [[ -n "$port" ]]; then
      entry="${ip},${protocol}:${port}"
      if firewall_is_ipv6 "$ip"; then
        [[ "$action" == "allow" ]] && allowp6+=("$entry") || denyp6+=("$entry")
      else
        [[ "$action" == "allow" ]] && allowp4+=("$entry") || denyp4+=("$entry")
      fi
    else
      if firewall_is_ipv6 "$ip"; then
        [[ "$action" == "allow" ]] && allow6+=("$ip") || deny6+=("$ip")
      else
        [[ "$action" == "allow" ]] && allow4+=("$ip") || deny4+=("$ip")
      fi
    fi
  done <<<"$rules"

  printf '%s\n' "${allow4[@]:-}"  | firewall_load_set spanel-allow4
  printf '%s\n' "${allowp4[@]:-}" | firewall_load_set spanel-allowp4
  printf '%s\n' "${deny4[@]:-}"   | firewall_load_set spanel-deny4
  printf '%s\n' "${denyp4[@]:-}"  | firewall_load_set spanel-denyp4
  if (( want_v6 )); then
    printf '%s\n' "${allow6[@]:-}"  | firewall_load_set spanel-allow6
    printf '%s\n' "${allowp6[@]:-}" | firewall_load_set spanel-allowp6
    printf '%s\n' "${deny6[@]:-}"   | firewall_load_set spanel-deny6
    printf '%s\n' "${denyp6[@]:-}"  | firewall_load_set spanel-denyp6
  fi

  # URL blocklists
  local block4 block6
  block4="$(mktemp)"; block6="$(mktemp)"
  if [[ -s "$FIREWALL_BLOCKLIST_WORK" ]]; then
    grep -v ':' "$FIREWALL_BLOCKLIST_WORK" | sed '/^[[:space:]]*$/d' >"$block4" || true
    grep ':'    "$FIREWALL_BLOCKLIST_WORK" | sed '/^[[:space:]]*$/d' >"$block6" || true
  fi
  firewall_load_set spanel-block4 <"$block4"
  (( want_v6 )) && firewall_load_set spanel-block6 <"$block6"
  rm -f "$block4" "$block6"
}

firewall_apply_family() {
  local ipt="$1" fam="$2" state="$3"
  local sa sap sd sdp sb icmp
  if [[ "$fam" == "6" ]]; then
    sa=spanel-allow6; sap=spanel-allowp6; sd=spanel-deny6; sdp=spanel-denyp6; sb=spanel-block6
    icmp="ipv6-icmp"
  else
    sa=spanel-allow4; sap=spanel-allowp4; sd=spanel-deny4; sdp=spanel-denyp4; sb=spanel-block4
    icmp="icmp"
  fi

  "$ipt" -N "$FIREWALL_CHAIN" 2>/dev/null || true
  "$ipt" -F "$FIREWALL_CHAIN"

  "$ipt" -A "$FIREWALL_CHAIN" -i lo -j RETURN
  "$ipt" -A "$FIREWALL_CHAIN" -m conntrack --ctstate INVALID -j DROP

  "$ipt" -A "$FIREWALL_CHAIN" -m set --match-set "$sa" src -j RETURN
  "$ipt" -A "$FIREWALL_CHAIN" -p tcp -m set --match-set "$sap" src,dst -j RETURN
  "$ipt" -A "$FIREWALL_CHAIN" -p udp -m set --match-set "$sap" src,dst -j RETURN

  "$ipt" -A "$FIREWALL_CHAIN" -m set --match-set "$sd" src -j DROP
  "$ipt" -A "$FIREWALL_CHAIN" -p tcp -m set --match-set "$sdp" src,dst -j DROP
  "$ipt" -A "$FIREWALL_CHAIN" -p udp -m set --match-set "$sdp" src,dst -j DROP
  "$ipt" -A "$FIREWALL_CHAIN" -m set --match-set "$sb" src -j DROP

  # Below the deny sets, not above them. With this RETURN first, a blocked
  # address kept using any connection it had already opened: the packets were
  # ESTABLISHED, so they left the chain before reaching the DROP. An attacker
  # holding an HTTP keep-alive carried on for as long as it liked, and the
  # operator watched an address they had just blocked go on hitting the access
  # log. Seen in the field: 140.245.105.90 kept POSTing /wp-login.php down two
  # open connections for half an hour after the /19 containing it was denied.
  #
  # The cost is a few ipset lookups per packet on established connections.
  # ipset hashes are O(1), so that is not a throughput question - it is the
  # price of "blocked" meaning blocked.
  "$ipt" -A "$FIREWALL_CHAIN" -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN

  # ICMPv6 carries neighbour discovery; dropping it breaks IPv6 entirely.
  "$ipt" -A "$FIREWALL_CHAIN" -p "$icmp" -j RETURN

  local port
  while read -r port; do
    [[ -n "$port" ]] || continue
    "$ipt" -A "$FIREWALL_CHAIN" -p tcp --dport "$port" -j RETURN
    if [[ "$port" == "443" ]]; then
      "$ipt" -A "$FIREWALL_CHAIN" -p udp --dport 443 -j RETURN
    fi
  done < <(firewall_protected_ports)

  # Ports an addon opens while it is on - DNS Manager's 53, over TCP and UDP.
  # The addon writes its file when installed and deletes it when removed, so
  # turning it off closes the port and the operator's own rules never change.
  local addon_port addon_proto
  while read -r addon_port addon_proto; do
    [[ "$addon_port" =~ ^[0-9]+$ && "$addon_proto" =~ ^(tcp|udp)$ ]] || continue
    "$ipt" -A "$FIREWALL_CHAIN" -p "$addon_proto" --dport "$addon_port" -j RETURN
  done < <(cat "$FIREWALL_ADDON_PORTS_DIR"/*.ports 2>/dev/null || true)

  local _id action ip proto
  while IFS=$'\t' read -r _id action ip port proto; do
    [[ "$action" == "allow" && -z "$ip" && -n "$port" ]] || continue
    "$ipt" -A "$FIREWALL_CHAIN" -p "${proto:-tcp}" --dport "$port" -j RETURN
  done <<<"$(firewall_rules)"

  if [[ "$state" == "enabled" ]]; then
    "$ipt" -A "$FIREWALL_CHAIN" -j DROP
    "$ipt" -C INPUT -j "$FIREWALL_CHAIN" 2>/dev/null || "$ipt" -I INPUT 1 -j "$FIREWALL_CHAIN"
  else
    # Keep the chain (and its counters) around but stop consulting it.
    while "$ipt" -C INPUT -j "$FIREWALL_CHAIN" 2>/dev/null; do
      "$ipt" -D INPUT -j "$FIREWALL_CHAIN" || break
    done
  fi
}

firewall_kill_blocked_connections() {
  # A DROP rule stops packets; it does not close a socket. Without this, an
  # address that has just been blocked keeps an established connection sitting
  # there until some timeout notices - the attacker's requests stop arriving,
  # but nginx still holds the worker, and nothing tells the operator the block
  # took effect. Blocking is meant to be the answer to an attack in progress,
  # so the connection has to go now.
  #
  # Walk the open sockets rather than the sets: the URL blocklist holds six
  # figures of addresses and a server holds hundreds of connections, so testing
  # each peer against the sets is the cheap direction. `ipset test` is O(1).
  command -v ss >/dev/null 2>&1 || return 0
  command -v ipset >/dev/null 2>&1 || return 0

  # Address-only sets. The denyp/blockp sets are keyed on ip,port, so testing
  # them with an address alone always misses - it would be one wasted process
  # per connection per set. A connection blocked by an ip,port rule still
  # stops carrying traffic; it just is not closed early.
  local peer ip set killed=0
  local -a sets=(spanel-deny4 spanel-block4)
  if firewall_has_ipv6; then
    sets+=(spanel-deny6 spanel-block6)
  fi

  while read -r peer; do
    [[ -n "$peer" ]] || continue
    # peer is addr:port, and an IPv6 address arrives as [::1]:443.
    ip="${peer%:*}"
    ip="${ip#[}"
    ip="${ip%]}"
    [[ -n "$ip" ]] || continue
    # Never a loopback peer. The filter chain RETURNs for -i lo before any deny
    # set is consulted, so a loopback connection is by definition not one the
    # firewall is blocking - killing it can only be collateral damage.
    #
    # It was. Public blocklists carry reserved ranges, and spanel-block4 on a
    # live server holds 127.0.0.1 among its 186k entries. So every block ran
    # `ss -K dst 127.0.0.1` and closed every local connection on the machine:
    # MariaDB over TCP, Redis, phpMyAdmin, and - how it was found - the panel's
    # own reply to whoever had just asked for the block, which reached them as
    # "Connection reset by peer" after the rule had already been added.
    case "$ip" in
      127.*|::1) continue ;;
    esac
    for set in "${sets[@]}"; do
      if ipset test "$set" "$ip" >/dev/null 2>&1; then
        # Best effort: -K needs CONFIG_INET_DIAG_DESTROY, which not every
        # kernel has. A failure here leaves the DROP rule doing its job.
        ss -K dst "$ip" >/dev/null 2>&1 && killed=$((killed + 1))
        break
      fi
    done
  done < <(ss -tnH state established 2>/dev/null | awk '{print $NF}' | sort -u)

  [[ "$killed" -gt 0 ]] && echo "Closed ${killed} connection(s) from blocked addresses"
  return 0
}

firewall_apply() {
  local state
  firewall_require_tools
  ensure_firewall_dir
  state="$(firewall_state)"
  firewall_sync_sets
  firewall_apply_family iptables 4 "$state"
  if firewall_has_ipv6; then
    firewall_apply_family ip6tables 6 "$state"
  fi
  firewall_write_boot_unit
  # Never let a Docker guard failure abort the main firewall apply.
  install_docker_firewall_guard || echo "WARNING: could not apply the Docker inbound guard" >&2
  if declare -F mail_apply_webmail_lo_guard >/dev/null 2>&1 && [[ -f "${FIREWALL_ADDON_PORTS_DIR:-}/mail.ports" ]]; then
    mail_apply_webmail_lo_guard || true
  fi
  if [[ "$state" == "enabled" ]]; then
    firewall_kill_blocked_connections || true
  fi
  echo "Firewall applied (${state})"
}

firewall_flush() {
  local ipt name
  for ipt in iptables ip6tables; do
    command -v "$ipt" >/dev/null 2>&1 || continue
    while "$ipt" -C INPUT -j "$FIREWALL_CHAIN" 2>/dev/null; do
      "$ipt" -D INPUT -j "$FIREWALL_CHAIN" || break
    done
    "$ipt" -F "$FIREWALL_CHAIN" 2>/dev/null || true
    "$ipt" -X "$FIREWALL_CHAIN" 2>/dev/null || true
  done
  if command -v ipset >/dev/null 2>&1; then
    for name in "${FW_SETS_V4[@]}" "${FW_SETS_V6[@]}"; do
      ipset destroy "$name" 2>/dev/null || true
    done
  fi
  echo "Firewall rules removed from the running kernel"
}

firewall_write_boot_unit() {
  local unit=/etc/systemd/system/spanel-firewall.service tmp
  tmp="$(mktemp)"
  cat >"$tmp" <<'UNIT'
[Unit]
Description=SPanel firewall (iptables + ipset)
After=network-pre.target
Wants=network-pre.target
Before=network.target nginx.service

[Service]
Type=oneshot
RemainAfterExit=yes
Environment=SUDO_USER=spanel
ExecStart=/usr/local/sbin/spanel-helper firewall-apply
ExecStop=/usr/local/sbin/spanel-helper firewall-flush

[Install]
WantedBy=multi-user.target
UNIT
  if ! cmp -s "$tmp" "$unit" 2>/dev/null; then
    install -m 0644 -o root -g root "$tmp" "$unit"
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  rm -f "$tmp"
  systemctl is-enabled spanel-firewall.service >/dev/null 2>&1 \
    || systemctl enable spanel-firewall.service >/dev/null 2>&1 || true
}

# ---- status ---------------------------------------------------------------

firewall_set_count() {
  ipset list "$1" -t 2>/dev/null | awk -F': ' '/Number of entries/ { print $2; exit }'
}

firewall_status() {
  ensure_firewall_dir
  local state active="no" protected
  state="$(firewall_state)"
  if command -v iptables >/dev/null 2>&1 && iptables -C INPUT -j "$FIREWALL_CHAIN" 2>/dev/null; then
    active="yes"
  fi
  protected="$(firewall_protected_ports | tr '\n' ',' | sed 's/,$//')"

  echo "Status: ${state}"
  echo "Engine: iptables + ipset"
  echo "Chain active: ${active}"
  echo "IPv6: $(firewall_has_ipv6 && echo yes || echo no)"
  echo "Default incoming: deny (unlisted ports)"
  echo "Protected ports (tcp): ${protected}"
  echo ""
  echo "Rules:"
  if [[ -n "$(firewall_rules)" ]]; then
    firewall_rules | awk -F'\t' '{
      target = ($4 == "") ? "any port" : $4 "/" $5
      src = ($3 == "") ? "any" : $3
      printf "  [%s] %-5s %-22s from %s\n", $1, toupper($2), target, src
    }'
  else
    echo "  (none)"
  fi
  echo ""
  echo "Sets:"
  local name count
  for name in "${FW_SETS_V4[@]}"; do
    count="$(firewall_set_count "$name")"
    [[ -n "$count" ]] && printf '  %-18s %s entries\n' "$name" "$count"
  done
  if firewall_has_ipv6; then
    for name in "${FW_SETS_V6[@]}"; do
      count="$(firewall_set_count "$name")"
      [[ -n "$count" ]] && printf '  %-18s %s entries\n' "$name" "$count"
    done
  fi
}

firewall_list_json() {
  ensure_firewall_dir
  local protected state active="false"
  state="$(firewall_state)"
  protected="$(firewall_protected_ports | tr '\n' ' ')"
  if command -v iptables >/dev/null 2>&1 && iptables -C INPUT -j "$FIREWALL_CHAIN" 2>/dev/null; then
    active="true"
  fi
  firewall_rules | python3 -c '
import json, sys

rules = []
for line in sys.stdin:
    parts = line.rstrip("\n").split("\t")
    if len(parts) < 5 or not parts[0].isdigit():
        continue
    rid, action, ip, port, proto = parts[:5]
    rules.append({
        "id": int(rid),
        "number": int(rid),
        "action": action.upper(),
        "to": f"{port}/{proto}" if port else "any",
        "from": ip or "any",
        "port": port or None,
        "protocol": proto or None,
        "ip": ip or None,
        "zone": "UserZone",
        "protected": False,
    })

protected = [p for p in sys.argv[1].split() if p.isdigit()]
for port in protected:
    rules.append({
        "id": 0,
        "number": 0,
        "action": "ALLOW",
        "to": f"{port}/tcp",
        "from": "any",
        "port": port,
        "protocol": "tcp",
        "ip": None,
        "zone": "PanelZone",
        "protected": True,
    })

print(json.dumps({
    "state": sys.argv[2],
    "active": sys.argv[3] == "true",
    "engine": "iptables+ipset",
    "rules": rules,
}))
' "$protected" "$state" "$active"
}

# ---- legacy cleanup -------------------------------------------------------

# Copy any surviving UFW user rules into the new rules file so an upgrade does
# not silently close ports the admin opened by hand.
firewall_import_ufw_rules() {
  command -v ufw >/dev/null 2>&1 || return 0
  local protected imported=0
  protected="$(firewall_protected_ports | tr '\n' ' ')"
  while IFS=$'\t' read -r action ip port proto; do
    [[ -n "$action" ]] || continue
    if [[ -z "$ip" && -n "$port" ]]; then
      case " $protected " in *" $port "*) continue ;; esac
    fi
    # Subshell: firewall_add_rule calls deny() on bad input, which exits.
    if ( firewall_add_rule "$action" "$ip" "$port" "$proto" ) >/dev/null 2>&1; then
      imported=$((imported + 1))
    fi
  done < <(ufw status numbered 2>/dev/null | python3 -c '
import re, sys

# "ufw status numbered" lines look like:
#   [ 1] 22/tcp        ALLOW IN    Anywhere        # spanel:PanelZone
#   [ 3] 3306/tcp      ALLOW IN    10.0.0.5
# Application profiles ("Nginx Full"), v6 duplicates and OUT rules are skipped:
# the ports they cover are protected ports in the new chain.
LINE = re.compile(
    r"^(?:\[\s*\d+\]\s*)?(.+?)\s{2,}(ALLOW|DENY)(?:\s+(IN|OUT))?\s{2,}(.+?)\s*$",
    re.I,
)

for raw in sys.stdin:
    line = raw.rstrip()
    m = LINE.match(line)
    if not m:
        continue
    target, action, direction, source = m.group(1).strip(), m.group(2).lower(), (m.group(3) or "IN").upper(), m.group(4).strip()
    if direction != "IN":
        continue
    source = re.sub(r"\s*#.*$", "", source).strip()
    if "(v6)" in target or "(v6)" in source:
        continue
    if source.lower().startswith("anywhere"):
        source = ""
    port, proto = "", "tcp"
    pm = re.match(r"^(\d{1,5})(?:/(tcp|udp))?$", target)
    if pm:
        port, proto = pm.group(1), pm.group(2) or "tcp"
    elif target.lower() != "anywhere":
        # Application profile or port range: not portable to a single rule.
        continue
    if not port and not source:
        continue
    print("\t".join([action, source, port, proto]))
')
  [[ "$imported" -gt 0 ]] && echo "Imported ${imported} rule(s) from UFW" || true
  return 0
}

firewall_purge_ufw() {
  command -v ufw >/dev/null 2>&1 || return 0
  echo "Removing UFW ..."
  ufw --force disable >/dev/null 2>&1 || true
  ufw --force reset >/dev/null 2>&1 || true
  systemctl disable --now ufw >/dev/null 2>&1 || true
  systemctl mask ufw >/dev/null 2>&1 || true
  DEBIAN_FRONTEND=noninteractive apt-get purge -y ufw >/dev/null 2>&1 || true
  rm -rf /etc/ufw /lib/ufw 2>/dev/null || true
  rm -f /etc/systemd/system/spanel-firewall-blocklist.service \
        /etc/systemd/system/spanel-firewall-blocklist.timer 2>/dev/null || true
  systemctl daemon-reload >/dev/null 2>&1 || true
}

# Strip the Nginx geo-map blocklist from every managed vhost. The
# ip-blocklist-server.conf stub is kept (emptied) so any hand-written vhost
# that still includes it does not break Nginx.
firewall_purge_nginx_blocklist() {
  install -d -o root -g root -m 0755 "$NGINX_SPANEL_DIR"
  cat >"$NGINX_BLOCKLIST_SERVER_CONF" <<'CONF'
# Managed by SPanel. IP blocking moved to iptables + ipset; this file is kept
# empty so older vhosts that still include it keep loading.
CONF
  chown root:root "$NGINX_BLOCKLIST_SERVER_CONF"
  chmod 0644 "$NGINX_BLOCKLIST_SERVER_CONF"

  local changed=0 conf
  for conf in "$NGINX_CONF_DIR"/*.conf; do
    [[ -f "$conf" ]] || continue
    if grep -q 'ip-blocklist-server\.conf' "$conf"; then
      sed -i '/ip-blocklist-server\.conf/d' "$conf"
      changed=1
    fi
  done
  [[ -f "$NGINX_BLOCKLIST_CONF" || -f "$NGINX_BLOCKLIST_RULES" ]] && changed=1
  rm -f "$NGINX_BLOCKLIST_CONF" "$NGINX_BLOCKLIST_RULES" 2>/dev/null || true
  if (( changed )) && nginx -t >/dev/null 2>&1; then
    systemctl reload nginx >/dev/null 2>&1 || true
  fi
  return 0
}

# A server that updated straight from a release older than the iptables
# firewall ran that release's updater, which knew nothing of it: UFW still
# filters, ipset may be missing, and the panel's chain was never applied -
# "on" as a setting, off in fact. This does what the missing update step
# would have: install the tools, take over from UFW, apply.
firewall_repair() {
  if ! command -v ipset >/dev/null 2>&1 || ! command -v iptables >/dev/null 2>&1; then
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=120 update --allow-releaseinfo-change >/dev/null 2>&1 || true
    DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=120 install -y iptables ipset >/dev/null 2>&1 \
      || deny "could not install iptables and ipset (apt-get install -y iptables ipset)"
  fi
  firewall_migrate
}

firewall_migrate() {
  firewall_require_tools
  local first_run=0
  [[ -f "$FIREWALL_STATE_FILE" ]] || first_run=1
  ensure_firewall_dir
  firewall_import_ufw_rules || true

  if (( first_run )); then
    # Inherit whatever was enforcing traffic before the migration. Switching a
    # box that had no active firewall to default-deny would cut off services
    # SPanel does not know about (mail, game servers, custom daemons). A box
    # with blocklist URLs configured was relying on IP blocking through Nginx,
    # so that one is switched on.
    local was_enforcing=0
    if command -v ufw >/dev/null 2>&1 && grep -qi 'active' <<<"$(ufw status 2>/dev/null | head -n 1 || true)"; then
      was_enforcing=1
    fi
    if [[ -s "$FIREWALL_BLOCKLIST_URLS" ]]; then
      was_enforcing=1
    fi
    if (( was_enforcing )); then
      firewall_set_state enabled
    else
      firewall_set_state disabled
      echo "No active firewall detected; rules are staged but not enforced."
      echo "Turn them on from the panel Firewall page or: spanel-helper firewall-enable"
    fi
  fi

  firewall_purge_ufw
  firewall_purge_nginx_blocklist
  firewall_apply
}

require_url() {
  local value="$1"
  [[ "$value" =~ ^https?://[^[:space:]]+$ ]] || deny "invalid URL: $value"
}

firewall_blocklist_urls() {
  ensure_spanel_data_dir
  touch "$FIREWALL_BLOCKLIST_URLS"
  sed '/^[[:space:]]*$/d' "$FIREWALL_BLOCKLIST_URLS" | sort -u
}

firewall_blocklist_write_timer() {
  local changed=0 tmp
  tmp="$(mktemp)"
  cat >"$tmp" <<'SERVICE'
[Unit]
Description=Refresh SPanel IP blocklists (iptables + ipset)
After=network-online.target spanel-firewall.service
Wants=network-online.target

[Service]
Type=oneshot
Environment=SUDO_USER=spanel
ExecStart=/usr/local/sbin/spanel-helper firewall-blocklist-run
SERVICE
  if ! cmp -s "$tmp" /etc/systemd/system/spanel-blocklist.service 2>/dev/null; then
    install -m 0644 -o root -g root "$tmp" /etc/systemd/system/spanel-blocklist.service
    changed=1
  fi
  cat >"$tmp" <<'TIMER'
[Unit]
Description=Refresh SPanel IP blocklists daily

[Timer]
OnCalendar=*-*-* 01:00:00
RandomizedDelaySec=1800
Persistent=true

[Install]
WantedBy=timers.target
TIMER
  if ! cmp -s "$tmp" /etc/systemd/system/spanel-blocklist.timer 2>/dev/null; then
    install -m 0644 -o root -g root "$tmp" /etc/systemd/system/spanel-blocklist.timer
    changed=1
  fi
  rm -f "$tmp"
  # Retire the Nginx-era units.
  if [[ -f /etc/systemd/system/spanel-firewall-blocklist.timer ]]; then
    systemctl disable --now spanel-firewall-blocklist.timer >/dev/null 2>&1 || true
    rm -f /etc/systemd/system/spanel-firewall-blocklist.service \
          /etc/systemd/system/spanel-firewall-blocklist.timer
    changed=1
  fi
  (( changed )) && systemctl daemon-reload >/dev/null 2>&1
  systemctl enable --now spanel-blocklist.timer >/dev/null 2>&1 || true
  return 0
}

write_http_flood_nginx_conf() {
  ensure_nginx_conf_dir_writable
  if [[ ! -f "$NGINX_HTTP_FLOOD_ZONES" ]]; then
    cat >"$NGINX_HTTP_FLOOD_ZONES" <<'CONF'
# Managed by SPanel. Shared zones for per-website HTTP flood protection.
map $cookie_spanel_http_flood_ok $spanel_http_flood_key {
    default $binary_remote_addr;
    1 "";
}
limit_conn_zone $spanel_http_flood_key zone=spanel_conn_flood:10m;
CONF
  fi
  cat >"$NGINX_HTTP_FLOOD_CONF" <<'CONF'
# Managed by SPanel. Shared zones for per-website HTTP flood protection.
include /etc/nginx/spanel/http-flood-zones.conf;
CONF
  rm -f "$NGINX_HTTP_FLOOD_LEGACY_CONF" "$NGINX_HTTP_FLOOD_SERVER_CONF" 2>/dev/null || true
  chown root:root "$NGINX_HTTP_FLOOD_CONF" "$NGINX_HTTP_FLOOD_ZONES"
  chmod 0644 "$NGINX_HTTP_FLOOD_CONF" "$NGINX_HTTP_FLOOD_ZONES"
}

save_http_flood_zones() {
  local tmp backup=""
  ensure_nginx_conf_dir_writable
  tmp="$(mktemp)"
  cat >"$tmp"
  if [[ $(wc -c <"$tmp") -gt 131072 ]]; then
    rm -f "$tmp"
    deny "HTTP flood zones are too large"
  fi
  if file_has_nul "$tmp"; then
    rm -f "$tmp"
    deny "HTTP flood zones cannot contain NUL bytes"
  fi
  if [[ -f "$NGINX_HTTP_FLOOD_ZONES" ]]; then
    backup="${NGINX_HTTP_FLOOD_ZONES}.bak.$(date +%s)"
    cp "$NGINX_HTTP_FLOOD_ZONES" "$backup"
  fi
  install -m 0644 -o root -g root "$tmp" "$NGINX_HTTP_FLOOD_ZONES"
  rm -f "$tmp"
  write_http_flood_nginx_conf
  if ! nginx -t; then
    if [[ -n "$backup" && -f "$backup" ]]; then
      mv -f "$backup" "$NGINX_HTTP_FLOOD_ZONES"
    else
      cat >"$NGINX_HTTP_FLOOD_ZONES" <<'CONF'
# Managed by SPanel. Shared zones for per-website HTTP flood protection.
map $cookie_spanel_http_flood_ok $spanel_http_flood_key {
    default $binary_remote_addr;
    1 "";
}
limit_conn_zone $spanel_http_flood_key zone=spanel_conn_flood:10m;
CONF
    fi
    deny "Nginx rejected HTTP flood zones"
  fi
  rm -f "$backup" 2>/dev/null || true
  systemctl reload nginx
  echo "HTTP flood zones saved"
}

firewall_blocklist_status() {
  ensure_spanel_data_dir
  touch "$FIREWALL_BLOCKLIST_URLS"
  echo "URLs:"
  if [[ -s "$FIREWALL_BLOCKLIST_URLS" ]]; then
    firewall_blocklist_urls | sed 's/^/  /'
  else
    echo "  (none)"
  fi
  echo ""
  echo "Engine:"
  echo "  iptables + ipset"
  echo "Sets:"
  printf '  spanel-block4      %s entries\n' "$(firewall_set_count spanel-block4)"
  if firewall_has_ipv6; then
    printf '  spanel-block6      %s entries\n' "$(firewall_set_count spanel-block6)"
  fi
  echo ""
  echo "Networks:"
  if [[ -s "$FIREWALL_BLOCKLIST_WORK" ]]; then
    local total shown
    total="$(sed '/^[[:space:]]*$/d' "$FIREWALL_BLOCKLIST_WORK" | wc -l | tr -d '[:space:]')"
    shown=50
    echo "  ${total} network(s), showing first ${shown}:"
    sed '/^[[:space:]]*$/d' "$FIREWALL_BLOCKLIST_WORK" | head -n "$shown" | sed 's/^/  /'
    if (( total > shown )); then
      echo "  ... $((total - shown)) more"
    fi
  else
    echo "  (none)"
  fi
  echo ""
  echo "Timer:"
  systemctl is-enabled spanel-blocklist.timer 2>/dev/null || true
  systemctl list-timers spanel-blocklist.timer --no-pager 2>/dev/null || true
}

firewall_blocklist_run() {
  ensure_spanel_data_dir
  ensure_firewall_dir
  touch "$FIREWALL_BLOCKLIST_URLS"
  local tmp fetched count url
  tmp="$(mktemp)"
  fetched="$(mktemp)"
  while IFS= read -r url; do
    [[ -n "$url" ]] || continue
    require_url "$url"
    curl -fsSL --connect-timeout 10 --max-time 60 "$url" >>"$fetched" || echo "WARNING: could not fetch $url" >&2
    printf '\n' >>"$fetched"
  done < <(firewall_blocklist_urls)
  python3 - "$fetched" "$tmp" <<'PY'
import ipaddress
import re
import sys

seen = set()
networks = []
for raw in open(sys.argv[1], encoding="utf-8", errors="ignore"):
    line = re.split(r"[\s#;,]+", raw.strip(), 1)[0]
    if not line:
        continue
    try:
        value = str(ipaddress.ip_network(line, strict=False))
    except ValueError:
        continue
    if value not in seen:
        seen.add(value)
        networks.append(value)

with open(sys.argv[2], "w", encoding="utf-8") as handle:
    for value in networks:
        handle.write(value + "\n")
PY
  install -m 0640 -o root -g root "$tmp" "$FIREWALL_BLOCKLIST_WORK"
  count="$(sed '/^[[:space:]]*$/d' "$FIREWALL_BLOCKLIST_WORK" | wc -l | tr -d '[:space:]')"
  rm -f "$tmp" "$fetched"
  firewall_apply >/dev/null
  firewall_blocklist_write_timer
  echo "IP blocklist refreshed: ${count} network(s) loaded into ipset"
}

firewall_blocklist_add_url() {
  local url="$1"
  require_url "$url"
  ensure_spanel_data_dir
  touch "$FIREWALL_BLOCKLIST_URLS"
  if ! grep -Fxq -- "$url" "$FIREWALL_BLOCKLIST_URLS"; then
    printf '%s\n' "$url" >>"$FIREWALL_BLOCKLIST_URLS"
  fi
  sort -u -o "$FIREWALL_BLOCKLIST_URLS" "$FIREWALL_BLOCKLIST_URLS"
  firewall_blocklist_write_timer
  echo "IP blocklist URL added"
}

firewall_blocklist_delete_url() {
  local url="$1"
  require_url "$url"
  ensure_spanel_data_dir
  touch "$FIREWALL_BLOCKLIST_URLS"
  grep -Fxv -- "$url" "$FIREWALL_BLOCKLIST_URLS" >"${FIREWALL_BLOCKLIST_URLS}.tmp" || true
  mv -f "${FIREWALL_BLOCKLIST_URLS}.tmp" "$FIREWALL_BLOCKLIST_URLS"
  firewall_blocklist_write_timer
  echo "IP blocklist URL removed"
}
