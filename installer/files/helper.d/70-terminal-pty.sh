# PR-18: Interactive PTY Web Terminal confined in systemd Mount Namespace.
# Sourced by spanel-helper.sh from /usr/local/lib/spanel-helper.d/70-terminal-pty.sh.

terminal_pty_session() {
  local linux_user="${1:-}"
  local target_cwd="${2:-}"
  local php_ver="${3:-}"

  [[ "$linux_user" =~ ^[a-z_][a-z0-9_-]{0,31}$ ]] || deny "invalid linux user for terminal-pty"
  id "$linux_user" >/dev/null 2>&1 || deny "linux user not found: $linux_user"

  local home_dir="/home/${linux_user}"
  [[ -d "$home_dir" ]] || deny "home directory missing: $home_dir"

  local resolved_cwd
  if [[ -n "$target_cwd" ]]; then
    resolved_cwd="$(realpath -m -- "$target_cwd" 2>/dev/null || echo "")"
  else
    resolved_cwd="$home_dir"
  fi
  if [[ "$resolved_cwd" != "$home_dir" && "$resolved_cwd" != "${home_dir}/"* ]]; then
    deny "terminal cwd escapes user home"
  fi
  [[ -d "$resolved_cwd" ]] || resolved_cwd="$home_dir"

  local uid
  uid="$(id -u "$linux_user")"
  local path_env="/usr/local/bin:/usr/bin:/bin"
  if [[ -n "$php_ver" && "$php_ver" =~ ^[0-9]+\.[0-9]+$ && -x "/usr/bin/php${php_ver}" ]]; then
    path_env="/usr/local/bin:/usr/bin:/bin"
  fi

  command -v systemd-run >/dev/null 2>&1 || deny "systemd-run is required for interactive PTY isolation"

  exec systemd-run \
    --pty \
    --pipe \
    --wait \
    --collect \
    --quiet \
    --uid="$linux_user" \
    --gid="$linux_user" \
    --working-directory="$resolved_cwd" \
    --property="Slice=user-${uid}.slice" \
    --property="PrivateTmp=yes" \
    --property="ProtectProc=invisible" \
    --property="ProcSubset=pid" \
    --property="NoNewPrivileges=yes" \
    --property="InaccessiblePaths=/root /etc/spanel /opt/spanel" \
    --property="TemporaryFileSystem=/home:ro" \
    --property="BindPaths=${home_dir}" \
    --setenv="TERM=xterm-256color" \
    --setenv="HOME=${home_dir}" \
    --setenv="USER=${linux_user}" \
    --setenv="LOGNAME=${linux_user}" \
    --setenv="PATH=${path_env}" \
    /bin/bash --login
}
