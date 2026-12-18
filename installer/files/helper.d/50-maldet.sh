# shellcheck shell=bash
# Module: /usr/local/lib/spanel-helper.d/50-maldet.sh
# Sourced strictly via spanel-helper's allowlisted module loader.

# --- Linux Malware Detect (LMD / maldet) ------------------------------------
MALDET_BIN="/usr/local/sbin/maldet"
MALDET_HOME="/usr/local/maldetect"
MALDET_CONF="${MALDET_HOME}/conf.maldet"
MALDET_TARBALL_URL="https://www.rfxn.com/downloads/maldetect-current.tar.gz"

maldet_write_conf() {
  # Panel-owned settings on top of whatever the rfxn installer shipped. The
  # panel drives scheduling and never auto-quarantines, so its cron is off.
  [[ -f "$MALDET_CONF" ]] || return 0
  local key val kv
  for kv in \
    "quarantine_hits=0" "quarantine_clean=0" "quarantine_suspend_user=0" \
    "scan_clamscan=1" "scan_ignore_root=0" "scan_find_h10k_alert=0" \
    "autoupdate_signatures=1" "autoupdate_version=1" "cron_daily_scan=0" \
    "email_alert=0" "default_monitor_mode=users"
  do
    key="${kv%%=*}"; val="${kv#*=}"
    if grep -qE "^${key}=" "$MALDET_CONF"; then
      sed -i -E "s#^${key}=.*#${key}=\"${val}\"#" "$MALDET_CONF"
    else
      printf '%s="%s"\n' "$key" "$val" >>"$MALDET_CONF"
    fi
  done
  # The panel owns the schedule; disarm the installer's daily cron.
  [[ -f /etc/cron.daily/maldet ]] && chmod a-x /etc/cron.daily/maldet
  maldet_write_ignores
  return 0
}

# Paths a server scan must not walk. A scan of "/" otherwise reads the scan
# engine's own signature database, and a signature database is a file full of
# malware patterns: /var/lib/clamav/rfxn.yara was reported INFECTED by every
# server scan because it is the file that defines what "infected" means. The
# rest is storage rather than code - InnoDB pages and compressed archives are
# never executed and the engine cannot usefully read inside either, so they
# only add gigabytes of I/O and false matches on stored text.
MALDET_IGNORE_PATHS=(
  /usr/local/maldetect
  /usr/local/sbin/maldet
  /var/lib/clamav
  /var/lib/mysql
  /var/lib/spanel/backups
  /proc
  /sys
  /dev
  /run
)

maldet_write_ignores() {
  # Append-only: an admin's own entries are never removed, and re-running this
  # on every update is a no-op once the paths are present.
  local f="${MALDET_HOME}/ignore_paths" p
  [[ -d "$MALDET_HOME" ]] || return 0
  for p in "${MALDET_IGNORE_PATHS[@]}" /home/*/spanel_backups; do
    [[ "$p" == /home/*/spanel_backups && ! -d "$p" ]] && continue
    grep -qxF "$p" "$f" 2>/dev/null || printf '%s\n' "$p" >>"$f"
  done
  return 0
}

install_maldet_engine() {
  export DEBIAN_FRONTEND=noninteractive
  # clamscan is the scan engine; the resident daemon is deliberately not
  # enabled - maldet runs clamscan one-shot so the ~1.3GB of signatures are
  # only resident during a scan.
  if ! command -v clamscan >/dev/null 2>&1; then
    apt-get update --allow-releaseinfo-change
    apt-get install -y clamav || deny "could not install the clamav package (scan engine)"
  fi
  freshclam >/dev/null 2>&1 || true
  command -v wget >/dev/null 2>&1 || command -v curl >/dev/null 2>&1 || apt-get install -y wget
  # inotifywait is what maldet's Level 2 monitor runs; Debian does not ship it.
  command -v inotifywait >/dev/null 2>&1 || apt-get install -y inotify-tools || true

  if [[ ! -x "$MALDET_BIN" ]]; then
    local tmp tarball
    tmp="$(mktemp -d /tmp/spanel-maldet.XXXXXX)"
    tarball="${tmp}/maldetect.tar.gz"
    if command -v wget >/dev/null 2>&1; then
      wget -q --timeout=30 -O "$tarball" "$MALDET_TARBALL_URL" || { rm -rf "$tmp"; deny "could not download LMD from rfxn.com (offline? use the panel button later)"; }
    else
      curl -fsSL --connect-timeout 15 --max-time 120 "$MALDET_TARBALL_URL" -o "$tarball" || { rm -rf "$tmp"; deny "could not download LMD from rfxn.com (offline? use the panel button later)"; }
    fi
    [[ "$(file -b "$tarball" 2>/dev/null)" == *[Gg]zip* ]] || { rm -rf "$tmp"; deny "the LMD download is not a gzip archive"; }
    tar -xzf "$tarball" -C "$tmp" || { rm -rf "$tmp"; deny "could not unpack the LMD archive"; }
    local srcdir
    srcdir="$(find "$tmp" -maxdepth 1 -type d -name 'maldetect-*' | head -n1)"
    [[ -n "$srcdir" && -x "$srcdir/install.sh" ]] || { rm -rf "$tmp"; deny "LMD archive layout not recognised"; }
    ( cd "$srcdir" && ./install.sh ) || { rm -rf "$tmp"; deny "the LMD installer failed"; }
    rm -rf "$tmp"
  fi
  [[ -x "$MALDET_BIN" ]] || deny "maldet is still not present after install"
  maldet_write_conf
  # The rfxn installer enables maldet.service (the inotify monitor). SPanel
  # owns Level 2: keep it off until the admin turns it on.
  systemctl disable --now maldet >/dev/null 2>&1 || true
  "$MALDET_BIN" -u --force >/dev/null 2>&1 || true
  echo "LMD installed at ${MALDET_HOME}; ClamAV engine present (daemon not enabled)."
}

maldet_monitor_running() {
  local pid
  if [[ -f "${MALDET_HOME}/tmp/inotifywait.pid" ]]; then
    pid="$(cat "${MALDET_HOME}/tmp/inotifywait.pid" 2>/dev/null)"
    [[ -n "$pid" ]] && kill -0 "$pid" 2>/dev/null && return 0
  fi
  # Fallback: any inotifywait watching /home is maldet's monitor.
  pgrep -f "inotifywait.*(/home|maldet)" >/dev/null 2>&1
}

write_inotify_sysctl() {
  cat >/etc/sysctl.d/60-spanel-inotify.conf <<'SYSCTL'
# Raised by SPanel so the LMD real-time monitor can watch every site file.
fs.inotify.max_user_watches = 524288
fs.inotify.max_user_instances = 1024
SYSCTL
  sysctl --system >/dev/null 2>&1 || true
}

run_maldet_scan() {
  # run_maldet_scan <job-id> <all|recent> <days> <path>...
  local job="$1" mode="$2" days="$3"; shift 3
  [[ "$job" =~ ^[0-9a-f]{8,64}$ ]] || deny "invalid scan job id"
  [[ "$mode" == "all" || "$mode" == "recent" ]] || deny "scan mode must be all|recent"
  [[ "$days" =~ ^[0-9]{1,4}$ ]] || deny "scan days must be an integer"
  [[ -x "$MALDET_BIN" ]] || deny "maldet is not installed"
  install -d -o spanel -g spanel -m 0750 "$MALWARE_JOBS_DIR"
  local out="${MALWARE_JOBS_DIR}/${job}.maldet.out"
  local rep="${MALWARE_JOBS_DIR}/${job}.maldet.report"
  rm -f "$out" "$rep"

  local -a targets=()
  local p resolved
  for p in "$@"; do
    resolved="$(readlink -m -- "$p")"
    case "$resolved" in
      /) targets+=("/") ;;
      /home|/home/*) [[ -d "$resolved" ]] && targets+=("$resolved") ;;
      *) deny "scan path must be / or under /home: $resolved" ;;
    esac
  done
  [[ ${#targets[@]} -gt 0 ]] || deny "no valid scan path"

  local -a co=()
  # A whole-machine scan skips the kernel/pkg-cache noise; a /home scan does not
  # need it. maldet takes one -co per override.
  if [[ " ${targets[*]} " == *" / "* ]]; then
    local ignore
    ignore="$(printf '%s\n' "${MALWARE_SCAN_PRUNE[@]}" | paste -sd, -)"
    co=(-co "scan_ignore=${ignore}")
  fi

  # Foreground on purpose: -b daemonises and the helper would return before the
  # report exists. The panel already runs this call in a background job.
  local rc=0
  if [[ "$mode" == "recent" ]]; then
    nice -n 19 ionice -c3 "$MALDET_BIN" "${co[@]}" -r "${targets[0]}" "$days" >"$out" 2>&1 || rc=$?
  else
    nice -n 19 ionice -c3 "$MALDET_BIN" "${co[@]}" -a "${targets[@]}" >"$out" 2>&1 || rc=$?
  fi

  local scanid
  scanid="$(grep -oE '[0-9]{6}-[0-9]{4}\.[0-9]+' "$out" | head -n1)"
  if [[ -z "$scanid" && -f "${MALDET_HOME}/sess/session.last" ]]; then
    scanid="$(cat "${MALDET_HOME}/sess/session.last" 2>/dev/null)"
  fi
  # The report body is the session file maldet wrote, not `maldet -e` output.
  : >"$rep"
  if [[ -n "$scanid" && -f "${MALDET_HOME}/sess/session.${scanid}" ]]; then
    cat "${MALDET_HOME}/sess/session.${scanid}" >>"$rep"
  fi
  chown spanel:spanel "$out" "$rep" 2>/dev/null || true
  chmod 0640 "$out" "$rep" 2>/dev/null || true
  printf 'scanid=%s\n' "${scanid:-none}"
  printf 'exit=%s\n' "$rc"
}

maldet_scan_progress() {
  # maldet_scan_progress <job-id>: how far a running maldet scan has got.
  # With the ClamAV engine maldet prints nothing between "scan ... in
  # progress" and the end - four hours on a whole server - so the panel sat at
  # 0%. clamscan reads maldet's file list one line at a time; the read offset
  # of that list, in /proc/<pid>/fdinfo (root only), says how many files are
  # behind it. Prints numbers only, never a path.
  local job="$1"
  [[ "$job" =~ ^[0-9a-f]{8,64}$ ]] || deny "invalid scan job id"
  local out="${MALWARE_JOBS_DIR}/${job}.maldet.out"
  local stage="none" total="" scanned=0 pid="" list clam fd pos
  if [[ -f "$out" ]]; then
    stage="starting"
    grep -q 'building file list' "$out" && stage="listing"
    total="$(grep -oE 'found [0-9]+ files' "$out" | tail -n1 | tr -dc '0-9' || true)"
    [[ -n "$total" ]] && stage="scanning"
    grep -qE 'processing scan results|scan completed' "$out" && stage="results"
    pid="$(grep -oE '^maldet\([0-9]+\)' "$out" | head -n1 | tr -dc '0-9' || true)"
  fi
  if [[ "$stage" == "scanning" && -n "$pid" ]]; then
    list="${MALDET_HOME}/tmp/.find.${pid}"
    for clam in $(pgrep -P "$pid" -x clamscan 2>/dev/null || true); do
      for fd in /proc/"$clam"/fd/*; do
        [[ "$(readlink "$fd" 2>/dev/null || true)" == "$list" ]] || continue
        pos="$(awk '/^pos:/ {print $2}' "/proc/${clam}/fdinfo/${fd##*/}" 2>/dev/null || true)"
        if [[ "$pos" =~ ^[0-9]+$ ]]; then
          scanned="$(head -c "$pos" "$list" 2>/dev/null | wc -l || true)"
        fi
      done
    done
  fi
  printf 'stage=%s\ntotal=%s\nscanned=%s\n' "$stage" "${total:-0}" "${scanned:-0}"
}
