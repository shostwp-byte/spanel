# shellcheck shell=bash
# SPanel helper module: MariaDB autotuning and Linux filesystem disk quotas.
# Sourced exclusively by spanel-helper via HELPER_ALLOWED_MODULES.

mariadb_tuning_value() {
  local key="$1" default="$2" value=""
  if [[ -v "$key" ]]; then
    value="${!key}"
  fi
  if [[ -z "$value" ]]; then
    value="$(env_get "$key" 2>/dev/null || true)"
  fi
  printf '%s\n' "${value:-$default}"
}

mariadb_megabytes() {
  local value="${1:-}" default="$2" number unit
  if [[ "$value" =~ ^([0-9]+)([KkMmGg]?)$ ]]; then
    number="${BASH_REMATCH[1]}"
    unit="${BASH_REMATCH[2]}"
    case "$unit" in
      [Kk]) printf '%s\n' $(((number + 1023) / 1024)) ;;
      [Gg]) printf '%s\n' $((number * 1024)) ;;
      *) printf '%s\n' "$number" ;;
    esac
    return 0
  fi
  printf '%s\n' "$default"
}

calculate_mariadb_tuning() {
  local total_mb cpu_count buffer_default buffer_mb log_file_mb tmp_mb max_connections thread_cache
  local table_open_cache open_files_limit packet_mb io_capacity
  total_mb="$(php_fpm_total_memory_mb)"
  cpu_count="$(php_fpm_cpu_count)"

  if (( total_mb <= 1024 )); then
    buffer_default=$((total_mb * 22 / 100))
    max_connections=35
    thread_cache=16
    table_open_cache=512
    tmp_mb=32
    packet_mb=64
  elif (( total_mb <= 2048 )); then
    buffer_default=$((total_mb * 25 / 100))
    max_connections=50
    thread_cache=24
    table_open_cache=512
    tmp_mb=48
    packet_mb=64
  elif (( total_mb <= 4096 )); then
    buffer_default=$((total_mb * 28 / 100))
    max_connections=80
    thread_cache=32
    table_open_cache=1024
    tmp_mb=64
    packet_mb=96
  elif (( total_mb <= 8192 )); then
    buffer_default=$((total_mb * 32 / 100))
    max_connections=120
    thread_cache=48
    table_open_cache=1024
    tmp_mb=96
    packet_mb=128
  else
    buffer_default=$((total_mb * 36 / 100))
    max_connections=180
    thread_cache=64
    table_open_cache=2048
    tmp_mb=128
    packet_mb=128
  fi

  (( buffer_default >= 128 )) || buffer_default=128
  (( buffer_default <= total_mb * 45 / 100 )) || buffer_default=$((total_mb * 45 / 100))
  buffer_mb="$(mariadb_megabytes "$(mariadb_tuning_value SPANEL_MARIADB_BUFFER_POOL_SIZE "${buffer_default}M")" "$buffer_default")"
  buffer_mb="$(positive_int_or_default "$buffer_mb" "$buffer_default" 128 "$((total_mb * 60 / 100))")"

  max_connections="$(positive_int_or_default "$(mariadb_tuning_value SPANEL_MARIADB_MAX_CONNECTIONS "$max_connections")" "$max_connections" 20 1000)"
  thread_cache="$(positive_int_or_default "$(mariadb_tuning_value SPANEL_MARIADB_THREAD_CACHE_SIZE "$thread_cache")" "$thread_cache" 8 256)"
  table_open_cache="$(positive_int_or_default "$(mariadb_tuning_value SPANEL_MARIADB_TABLE_OPEN_CACHE "$table_open_cache")" "$table_open_cache" 256 65535)"
  tmp_mb="$(mariadb_megabytes "$(mariadb_tuning_value SPANEL_MARIADB_TMP_TABLE_SIZE "${tmp_mb}M")" "$tmp_mb")"
  tmp_mb="$(positive_int_or_default "$tmp_mb" 64 16 512)"
  packet_mb="$(mariadb_megabytes "$(mariadb_tuning_value SPANEL_MARIADB_MAX_ALLOWED_PACKET "${packet_mb}M")" "$packet_mb")"
  packet_mb="$(positive_int_or_default "$packet_mb" 64 16 512)"
  log_file_mb=$((buffer_mb / 4))
  log_file_mb="$(positive_int_or_default "$(mariadb_megabytes "$(mariadb_tuning_value SPANEL_MARIADB_LOG_FILE_SIZE "${log_file_mb}M")" "$log_file_mb")" "$log_file_mb" 64 1024)"
  io_capacity=$((cpu_count * 200))
  io_capacity="$(positive_int_or_default "$(mariadb_tuning_value SPANEL_MARIADB_IO_CAPACITY "$io_capacity")" "$io_capacity" 200 4000)"
  open_files_limit=$((table_open_cache * 2 + max_connections + 512))
  open_files_limit="$(positive_int_or_default "$(mariadb_tuning_value SPANEL_MARIADB_OPEN_FILES_LIMIT "$open_files_limit")" "$open_files_limit" 2048 200000)"

  MARIADB_INNODB_BUFFER_POOL_SIZE="${buffer_mb}M"
  MARIADB_INNODB_LOG_FILE_SIZE="${log_file_mb}M"
  MARIADB_MAX_CONNECTIONS="$max_connections"
  MARIADB_THREAD_CACHE_SIZE="$thread_cache"
  MARIADB_TABLE_OPEN_CACHE="$table_open_cache"
  MARIADB_TMP_TABLE_SIZE="${tmp_mb}M"
  MARIADB_MAX_ALLOWED_PACKET="${packet_mb}M"
  MARIADB_INNODB_IO_CAPACITY="$io_capacity"
  MARIADB_OPEN_FILES_LIMIT="$open_files_limit"
}

write_mariadb_tuning() {
  calculate_mariadb_tuning
  install -d -o root -g root -m 0755 "$(dirname "$MARIADB_TUNING_CONF")"
  cat >"$MARIADB_TUNING_CONF" <<MYSQL
# SPanel auto-tunes MariaDB for small and medium VPS plans.
# Optional overrides in ${ENV_FILE}: SPANEL_MARIADB_BUFFER_POOL_SIZE,
# SPANEL_MARIADB_MAX_CONNECTIONS, SPANEL_MARIADB_THREAD_CACHE_SIZE,
# SPANEL_MARIADB_TABLE_OPEN_CACHE, SPANEL_MARIADB_TMP_TABLE_SIZE,
# SPANEL_MARIADB_MAX_ALLOWED_PACKET, SPANEL_MARIADB_LOG_FILE_SIZE,
# SPANEL_MARIADB_IO_CAPACITY, SPANEL_MARIADB_OPEN_FILES_LIMIT.
[mysqld]
innodb_buffer_pool_size = ${MARIADB_INNODB_BUFFER_POOL_SIZE}
innodb_log_file_size = ${MARIADB_INNODB_LOG_FILE_SIZE}
innodb_flush_log_at_trx_commit = 2
innodb_flush_method = O_DIRECT
innodb_io_capacity = ${MARIADB_INNODB_IO_CAPACITY}
max_connections = ${MARIADB_MAX_CONNECTIONS}
thread_cache_size = ${MARIADB_THREAD_CACHE_SIZE}
table_open_cache = ${MARIADB_TABLE_OPEN_CACHE}
tmp_table_size = ${MARIADB_TMP_TABLE_SIZE}
max_heap_table_size = ${MARIADB_TMP_TABLE_SIZE}
max_allowed_packet = ${MARIADB_MAX_ALLOWED_PACKET}
skip_name_resolve = 1
slow_query_log = 1
slow_query_log_file = /var/log/mysql/spanel-slow.log
long_query_time = 2

[server]
open_files_limit = ${MARIADB_OPEN_FILES_LIMIT}
MYSQL
}

ensure_mariadb_slow_log() {
  local log_dir="/var/log/mysql" log_file="/var/log/mysql/spanel-slow.log" log_group="mysql"
  getent group adm >/dev/null 2>&1 && log_group="adm"
  install -d -o mysql -g "$log_group" -m 0750 "$log_dir"
  touch "$log_file"
  chown mysql:"$log_group" "$log_file"
  chmod 0640 "$log_file"
}

retune_mariadb() {
  write_mariadb_tuning
  ensure_mariadb_slow_log
  mariadbd --help --verbose >/dev/null
  systemctl restart mariadb
  echo "Retuned MariaDB: innodb_buffer_pool_size=${MARIADB_INNODB_BUFFER_POOL_SIZE}, max_connections=${MARIADB_MAX_CONNECTIONS}, table_open_cache=${MARIADB_TABLE_OPEN_CACHE}."
}

# --- disk quota ---------------------------------------------------------------
# Kernel user quota on the filesystem that holds /home. The panel's own
# accounting (storage_quota.py) measures what it can see and refuses panel
# uploads past the limit; it cannot stop PHP or SFTP writing. A kernel quota
# can, and counts every file the account owns on that filesystem - its sites,
# and its PHP session/upload directories when /var/lib/php is on the same one.
#
# Turning it on installs the quota tools and adds the mount options to
# /etc/fstab. It never remounts and never reboots: options added to fstab take
# effect at the administrator's next remount or reboot, and the status says so.
QUOTA_HOME="/home"
FSTAB_FILE="/etc/fstab"
QUOTA_MODULES_CONF="${QUOTA_MODULES_CONF:-/etc/modules-load.d/spanel-quota.conf}"
QUOTA_LOCK_FILE="${QUOTA_LOCK_FILE:-/run/lock/spanel-quota-enable.lock}"
QUOTA_ROOT_PREFIX="${QUOTA_ROOT_PREFIX:-}"

quota_mount_field() {
  # spanel-api.service's ReadWritePaths=/home creates a bind mount at /home
  # inside the service's mount namespace (SOURCE=/dev/...[/home], TARGET=/home)
  # when /home is a directory on the / filesystem. Resolve back to / only when
  # findmnt reports a bind-mount subpath on the exact same block device
  # (matching MAJ:MIN) as /.
  local target="$QUOTA_HOME" mp src home_majmin root_majmin
  mp="$(findmnt -no TARGET -T "$target" 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
  src="$(findmnt -no SOURCE -T "$target" 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
  if [[ -n "$mp" && "$mp" != "/" && "$src" == *"["*"]" ]]; then
    home_majmin="$(findmnt -no MAJ:MIN -T "$target" 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
    root_majmin="$(findmnt -no MAJ:MIN -T / 2>/dev/null | head -n1 | tr -d '[:space:]' || true)"
    if [[ -n "$home_majmin" && "$home_majmin" == "$root_majmin" ]]; then
      if [[ "$1" == "TARGET" ]]; then
        echo "/"
        return 0
      fi
      target="/"
    fi
  fi
  findmnt -no "$1" -T "$target" 2>/dev/null | head -n1 | sed 's/\[.*\]$//' | tr -d '[:space:]' || true
}

# Whether a mount option string turns user quota on.
quota_options_active() {
  [[ ",$1," =~ ,(usrquota|usrjquota=[^,]+|uquota|uqnoenforce|quota), ]]
}

quota_wanted_options() {
  # quota_wanted_options <fstype>: journaled quota on ext4 (no quotacheck after
  # a crash), plain user quota on xfs.
  case "$1" in
    ext4) echo "usrjquota=aquota.user,jqfmt=vfsv1" ;;
    xfs) echo "usrquota" ;;
    *) return 1 ;;
  esac
}

fstab_quota_options() {
  # fstab_quota_options <fstab> <mountpoint>: the options column of its entry.
  awk -v mp="$2" '$1 !~ /^#/ && $2 == mp { print $4; exit }' "$1"
}

fstab_with_quota_options() {
  # fstab_with_quota_options <fstab> <mountpoint> <fstype>: the fstab with the
  # quota options added to that entry, on stdout. Exit 2 when the mount point
  # has no entry (nothing is guessed), 0 otherwise; idempotent.
  local fstab="$1" mp="$2" opts
  opts="$(quota_wanted_options "$3")" || return 1
  awk -v mp="$mp" -v add="$opts" '
    BEGIN { found = 0 }
    $1 !~ /^#/ && $2 == mp && NF >= 4 && !found {
      found = 1
      if ("," $4 "," !~ /,(usrquota|usrjquota=[^,]+|uquota|quota),/) {
        $4 = ($4 == "defaults" ? "defaults," add : $4 "," add)
        line = $1
        for (i = 2; i <= NF; i++) line = line "\t" $i
        print line
        next
      }
    }
    { print }
    END { if (!found) exit 2 }
  ' "$fstab"
}

quota_state() {
  # quota_state <fstype> <mountpoint> <options-active:yes|no> <in-fstab:yes|no> <quota-on:yes|no>
  local fstype="$1" mp="$2" active="$3" fstab="$4" on="$5"
  case "$fstype" in
    ext4|xfs) ;;
    *) echo unsupported; return 0 ;;
  esac
  if [[ "$active" == yes ]]; then
    if [[ "$fstype" == xfs || "$on" == yes ]]; then
      echo active
    else
      echo needs-quotaon
    fi
    return 0
  fi
  # XFS takes quota options only at mount time, and for / that is the kernel
  # command line, not fstab.
  if [[ "$fstype" == xfs && "$mp" == / ]]; then
    echo kernel-cmdline-required
  elif [[ "$fstab" == yes ]]; then
    echo remount-required
  else
    echo not-configured
  fi
}

quota_status() {
  local mp fstype device options active=no fstab=no on=no tools=no state hint="" qon_out=""
  mp="$(quota_mount_field TARGET)"
  fstype="$(quota_mount_field FSTYPE)"
  device="$(quota_mount_field SOURCE)"
  options="$(quota_mount_field OPTIONS)"
  quota_options_active "$options" && active=yes
  if [[ -n "$mp" && -f "$FSTAB_FILE" ]] && quota_options_active "$(fstab_quota_options "$FSTAB_FILE" "$mp")"; then
    fstab=yes
  fi
  command -v setquota >/dev/null 2>&1 && tools=yes
  if [[ "$tools" == yes && "$active" == yes && "$fstype" == ext4 ]]; then
    if [[ "$(type -t quotaon)" == "file" && -S /run/systemd/private ]] && command -v systemd-run >/dev/null 2>&1; then
      qon_out="$(systemd-run --wait --pipe --collect --quiet -p PrivateDevices=no -p ProtectKernelModules=no -- quotaon -pu "$mp" 2>/dev/null || true)"
    elif [[ "$(type -t quotaon)" == "file" && ! -d /dev/disk && -r /proc/1/ns/mnt ]] && command -v nsenter >/dev/null 2>&1; then
      qon_out="$(nsenter -t 1 -m -- quotaon -pu "$mp" 2>/dev/null || true)"
    else
      qon_out="$(quotaon -pu "$mp" 2>/dev/null || true)"
    fi
    [[ "$qon_out" == *" is on"* ]] && on=yes
  fi
  state="$(quota_state "$fstype" "$mp" "$active" "$fstab" "$on")"
  case "$state" in
    active) hint="Kernel quota enforces each account's disk and inode limits on ${mp}." ;;
    needs-quotaon) hint="Quota options are mounted on ${mp}; enable kernel quota to build the quota files and switch it on." ;;
    remount-required) hint="Quota options are in /etc/fstab for ${mp}. Reboot the server (or run mount -o remount ${mp}); SPanel will automatically finish switching kernel quota on." ;;
    kernel-cmdline-required) hint="/ is XFS: add rootflags=uquota to GRUB_CMDLINE_LINUX in /etc/default/grub, run update-grub and reboot." ;;
    not-configured) hint="Only the panel's own accounting applies; PHP and SFTP can write past the limit." ;;
    unsupported) hint="Kernel quota needs ext4 or xfs; ${mp:-/home} is on ${fstype:-an unknown filesystem}." ;;
  esac
  printf 'mode=%s\n' "$([[ "$state" == active ]] && echo kernel || echo app)"
  printf 'state=%s\nmount=%s\nfstype=%s\ndevice=%s\ntools=%s\nmounted_options=%s\nfstab_options=%s\nquota_on=%s\nhint=%s\n' \
    "$state" "$mp" "$fstype" "$device" "$tools" "$active" "$fstab" "$on" "$hint"
}

quota_enable() {
  local mp fstype options state backup tmp lock_dir lock_fd=""
  lock_dir="$(dirname "$QUOTA_LOCK_FILE")"
  if [[ "${SPANEL_QUOTA_LOCKED:-0}" != "1" && -d "$lock_dir" && -w "$lock_dir" ]] && command -v flock >/dev/null 2>&1; then
    exec {lock_fd}>"$QUOTA_LOCK_FILE"
    flock -w 300 -x "$lock_fd" || deny "another quota-enable operation is currently running"
    SPANEL_QUOTA_LOCKED=1
  fi
  mp="$(quota_mount_field TARGET)"
  fstype="$(quota_mount_field FSTYPE)"
  options="$(quota_mount_field OPTIONS)"
  [[ -n "$mp" ]] || deny "cannot find the filesystem holding ${QUOTA_HOME}"
  case "$fstype" in
    ext4|xfs) ;;
    *) deny "kernel quota needs ext4 or xfs; ${mp} is ${fstype:-unknown}" ;;
  esac
  # spanel-api.service runs with PrivateDevices=true and ProtectKernelModules=true,
  # which attaches a cgroup BPF device filter (DevicePolicy=closed), mounts
  # /usr/lib/modules read-only, and hides /dev/disk inside the service namespace.
  # Run host-level package, module, verification, and quota commands in a
  # transient unit outside the restricted cgroup when available.
  export DEBIAN_FRONTEND=noninteractive NEEDRESTART_MODE=l APT_LISTCHANGES_FRONTEND=none
  local -a host_run=()
  if [[ "$(type -t findmnt)" == "file" && -S /run/systemd/private ]] && command -v systemd-run >/dev/null 2>&1; then
    host_run=(
      systemd-run --wait --pipe --collect --quiet
      -p PrivateDevices=no -p ProtectKernelModules=no
      -p Environment=DEBIAN_FRONTEND=noninteractive
      -p Environment=NEEDRESTART_MODE=l
      -p Environment=APT_LISTCHANGES_FRONTEND=none
      --
    )
  elif [[ "$(type -t findmnt)" == "file" && ! -d /dev/disk && -r /proc/1/ns/mnt ]] && command -v nsenter >/dev/null 2>&1; then
    host_run=(nsenter -t 1 -m --)
  fi
  if ! command -v setquota >/dev/null 2>&1; then
    "${host_run[@]}" apt-get -o DPkg::Lock::Timeout=120 install -y quota >/dev/null || deny "apt-get could not install the quota tools"
  fi
  if [[ "$fstype" == ext4 ]]; then
    local mod_dir krel kmod_stamp
    krel="$(uname -r 2>/dev/null || echo unknown)"
    kmod_stamp="${QUOTA_ROOT_PREFIX}${SPANEL_DATA_DIR:-/var/lib/spanel}/quota-kmod-attempted-${krel}"
    mod_dir="$(dirname "$QUOTA_MODULES_CONF")"
    mkdir -p "$mod_dir" 2>/dev/null || true
    if [[ -d "$mod_dir" && -w "$mod_dir" ]]; then
      printf 'quota_v1\nquota_v2\n' >"$QUOTA_MODULES_CONF" 2>/dev/null || true
      chmod 0644 "$QUOTA_MODULES_CONF" 2>/dev/null || true
    fi
    # Pre-install linux-modules-extra before reboot when quota_v2 is missing on
    # a stripped cloud/virtual kernel, so quotaon succeeds right after reboot.
    # Guarded by a per-kernel stamp so boot-time reconcile attempts apt-get at
    # most once per kernel version.
    if [[ "${QUOTA_FORCE_MODULE_CHECK:-0}" == "1" || "$(type -t setquota)" == "file" ]]; then
      if command -v modinfo >/dev/null 2>&1 && [[ "${QUOTA_FORCE_MODULE_CHECK:-0}" == "1" || -d "/lib/modules/${krel}" ]]; then
        if ! "${host_run[@]}" modinfo quota_v2 >/dev/null 2>&1 && [[ ! -d /sys/module/quota_v2 ]]; then
          if [[ ! -f "$kmod_stamp" || "${QUOTA_FORCE_MODULE_INSTALL:-0}" == "1" ]]; then
            mkdir -p "$(dirname "$kmod_stamp")" 2>/dev/null || true
            : >"$kmod_stamp" 2>/dev/null || true
            "${host_run[@]}" apt-get -o DPkg::Lock::Timeout=120 update -qq >/dev/null 2>&1 || true
            "${host_run[@]}" apt-get -o DPkg::Lock::Timeout=120 install -y "linux-modules-extra-${krel}" >/dev/null 2>&1 || true
            "${host_run[@]}" depmod -a >/dev/null 2>&1 || true
          fi
          "${host_run[@]}" modprobe quota_v1 >/dev/null 2>&1 || true
          "${host_run[@]}" modprobe quota_v2 >/dev/null 2>&1 || true
        fi
      fi
    fi
  fi
  if ! quota_options_active "$options"; then
    if [[ "$fstype" == xfs && "$mp" == / ]]; then
      quota_status
      return 0
    fi
    if ! quota_options_active "$(fstab_quota_options "$FSTAB_FILE" "$mp")"; then
      tmp="$(mktemp "${FSTAB_FILE}.spanel.XXXXXX")"
      cp -p -- "$FSTAB_FILE" "$tmp" 2>/dev/null || true
      local rc=0
      fstab_with_quota_options "$FSTAB_FILE" "$mp" "$fstype" >"$tmp" || rc=$?
      if (( rc != 0 )); then
        rm -f -- "$tmp"
        (( rc == 2 )) && deny "${mp} has no entry in ${FSTAB_FILE}; add the quota options by hand"
        deny "could not prepare ${FSTAB_FILE}"
      fi
      # Refuse anything findmnt --verify cannot parse: a broken fstab is a
      # server that does not boot. mount -fav is kept as a warning when
      # findmnt --verify succeeded so unrelated pre-existing mount entries do
      # not block enabling quota on /.
      local findmnt_verified=0
      if [[ "$(findmnt --help 2>&1 || true)" == *--verify* ]]; then
        if ! "${host_run[@]}" findmnt --verify --tab-file "$tmp" >/dev/null 2>&1; then
          rm -f -- "$tmp"
          deny "the edited ${FSTAB_FILE} did not verify; nothing was changed"
        fi
        findmnt_verified=1
      fi
      if ! "${host_run[@]}" mount -fav --fstab "$tmp" >/dev/null 2>&1; then
        if (( findmnt_verified == 1 )); then
          logger -t spanel-helper -- "warning: edited ${FSTAB_FILE} reported warnings during mount -fav check; proceeding because findmnt --verify succeeded" 2>/dev/null || true
        else
          rm -f -- "$tmp"
          deny "the edited ${FSTAB_FILE} failed mount -fav check; nothing was changed"
        fi
      fi
      backup="${FSTAB_FILE}.spanel-$(date +%Y%m%d%H%M%S)"
      cp -p -- "$FSTAB_FILE" "$backup"
      sync "$tmp" 2>/dev/null || true
      if ! mv -f -- "$tmp" "$FSTAB_FILE"; then
        rm -f -- "$tmp"
        cp -p -- "$backup" "$FSTAB_FILE" 2>/dev/null || true
        deny "could not atomically replace ${FSTAB_FILE}"
      fi
      systemctl daemon-reload >/dev/null 2>&1 || true
      logger -t spanel-helper -- "quota: added user quota options for ${mp} to ${FSTAB_FILE} (backup ${backup})" 2>/dev/null || true
      echo "backup=${backup}"
    fi
    quota_status
    return 0
  fi
  if [[ "$fstype" == ext4 ]]; then
    # Journaled quota: build the quota file once, then switch it on. -m keeps
    # the filesystem mounted read-write while it is counted. Fall back to -cfum
    # when quotacheck refuses a live journaled mountpoint without --force, and
    # tolerate native ext4 superblock quota (-O quota) where quotaon works
    # directly without external aquota.user files.
    local q_err="" need_quotacheck=0
    if [[ ! -s "${QUOTA_ROOT_PREFIX}${mp%/}/aquota.user" ]]; then
      if ! "${host_run[@]}" quotacheck -cum "$mp" 2>/dev/null; then
        "${host_run[@]}" quotaoff -u "$mp" >/dev/null 2>&1 || true
        if ! q_err="$("${host_run[@]}" quotacheck -cfum "$mp" 2>&1)"; then
          need_quotacheck=1
        fi
      fi
    fi
    if [[ "$("${host_run[@]}" quotaon -pu "$mp" 2>/dev/null || true)" != *" is on"* ]]; then
      if ! q_err="$("${host_run[@]}" quotaon -u "$mp" 2>&1)"; then
        "${host_run[@]}" modprobe quota_v1 >/dev/null 2>&1 || true
        "${host_run[@]}" modprobe quota_v2 >/dev/null 2>&1 || true
        if ! q_err="$("${host_run[@]}" quotaon -u "$mp" 2>&1)"; then
          if [[ ! -f "$kmod_stamp" || "${QUOTA_FORCE_MODULE_INSTALL:-0}" == "1" ]]; then
            mkdir -p "$(dirname "$kmod_stamp")" 2>/dev/null || true
            : >"$kmod_stamp" 2>/dev/null || true
            "${host_run[@]}" apt-get -o DPkg::Lock::Timeout=120 update -qq >/dev/null 2>&1 || true
            "${host_run[@]}" apt-get -o DPkg::Lock::Timeout=120 install -y "linux-modules-extra-${krel}" >/dev/null 2>&1 || true
            "${host_run[@]}" depmod -a >/dev/null 2>&1 || true
          fi
          "${host_run[@]}" modprobe quota_v1 >/dev/null 2>&1 || true
          "${host_run[@]}" modprobe quota_v2 >/dev/null 2>&1 || true
          if ! q_err="$("${host_run[@]}" quotaon -u "$mp" 2>&1)"; then
            if (( need_quotacheck == 0 )); then
              "${host_run[@]}" quotaoff -u "$mp" >/dev/null 2>&1 || true
              "${host_run[@]}" quotacheck -cfum "$mp" >/dev/null 2>&1 || true
              if ! q_err="$("${host_run[@]}" quotaon -u "$mp" 2>&1)"; then
                local detail="${q_err//$'\n'/ }"
                deny "quotaon failed on ${mp}${detail:+: ${detail}}"
              fi
            else
              local detail="${q_err//$'\n'/ }"
              deny "quotaon failed on ${mp}${detail:+: ${detail}}"
            fi
          fi
        fi
      fi
    fi
  fi
  quota_status
}

quota_limits() {
  # quota_limits <storage_mb> <inode_limit>: "block-soft block-hard inode-soft
  # inode-hard" for setquota. Blocks are KiB; soft is 95% of hard, so the
  # account is warned (grace period) before writes start failing. 0 = no limit.
  local mb="${1:-0}" inodes="${2:-0}" bhard bsoft ihard isoft
  [[ "$mb" =~ ^[0-9]+$ ]] || mb=0
  [[ "$inodes" =~ ^[0-9]+$ ]] || inodes=0
  bhard=$(( mb * 1024 ))
  bsoft=$(( bhard * 95 / 100 ))
  ihard="$inodes"
  isoft=$(( ihard * 95 / 100 ))
  printf '%s %s %s %s\n' "$bsoft" "$bhard" "$isoft" "$ihard"
}

apply_kernel_quota() {
  # apply_kernel_quota <user> <storage_mb> <inode_limit>: no-op unless user
  # quota is mounted on the filesystem holding /home.
  local user="$1" mp limits
  command -v setquota >/dev/null 2>&1 || return 0
  quota_options_active "$(quota_mount_field OPTIONS)" || return 0
  mp="$(quota_mount_field TARGET)"
  [[ -n "$mp" ]] || return 0
  limits="$(quota_limits "$2" "$3")"
  local -a host_run=()
  if [[ "$(type -t setquota)" == "file" && -S /run/systemd/private ]] && command -v systemd-run >/dev/null 2>&1; then
    host_run=(systemd-run --wait --pipe --collect --quiet -p PrivateDevices=no -p ProtectKernelModules=no --)
  elif [[ "$(type -t setquota)" == "file" && ! -d /dev/disk && -r /proc/1/ns/mnt ]] && command -v nsenter >/dev/null 2>&1; then
    host_run=(nsenter -t 1 -m --)
  fi
  # shellcheck disable=SC2086 # four numbers, split on purpose
  "${host_run[@]}" setquota -u "$user" $limits "$mp" >/dev/null 2>&1 || \
    echo "warning: setquota failed for ${user} on ${mp}" >&2
}
