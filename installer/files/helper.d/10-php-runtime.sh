# shellcheck shell=bash
# SPanel helper module: PHP versions, extensions, ionCube, ini & PHP-FPM pools.
# Sourced exclusively by spanel-helper via HELPER_ALLOWED_MODULES.

# official ionCube Loader binary bundle. The list is the security boundary:
# backend/app/services/php.py keeps the same list; a test holds the two together.
PHP_EXTENSION_WHITELIST=(apcu bcmath bz2 curl enchant gd gmp igbinary imagick imap intl ioncube ldap mailparse mbstring memcached mongodb msgpack mysql opcache pgsql redis soap sqlite3 ssh2 tidy uuid xml xsl yaml zip)
IONCUBE_SUPPORTED_VERSIONS=(5.6 7.4 8.1 8.2 8.3 8.4 8.5)

install_php_extension() {
  # install_php_extension <version> <extension>
  local version="$1" ext="$2"
  require_php_version "$version"
  [[ "$ext" =~ ^[a-z0-9]{2,20}$ ]] || deny "invalid PHP extension name"
  [[ " ${PHP_EXTENSION_WHITELIST[*]} " == *" ${ext} "* ]] || deny "PHP extension not offered by the panel: $ext"
  [[ -f "${PHP_ETC_ROOT}/${version}/fpm/php-fpm.conf" ]] || deny "PHP ${version} is not installed"
  if [[ "$ext" == "ioncube" ]]; then
    install_ioncube_loader "$version" strict
    if systemctl is-active --quiet "php${version}-fpm" 2>/dev/null; then
      systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm"
    else
      systemctl start "php${version}-fpm" 2>/dev/null || true
    fi
    reload_user_php_fpm_masters "$version"
    echo "ionCube Loader is ready; php${version}-fpm reloaded."
    return 0
  fi
  local pkg="php${version}-${ext}"
  export DEBIAN_FRONTEND=noninteractive
  if pkg_installed "$pkg"; then
    echo "$pkg is already installed."
  else
    if ! apt-cache show "$pkg" >/dev/null 2>&1; then
      apt-get update --allow-releaseinfo-change >/dev/null 2>&1 || true
      apt-cache show "$pkg" >/dev/null 2>&1 || deny "$pkg is not in the package repositories"
    fi
    apt-get install -y "$pkg" || deny "apt-get could not install $pkg"
    # Out of autoremove's reach, as install.sh does for the default set.
    apt-mark manual "$pkg" >/dev/null 2>&1 || true
  fi
  # A module whose .so did not land is reported, not hidden: PHP would print
  # "Unable to load dynamic library" on every run.
  # Read whole, then matched: `| grep -q` exits at the first match and, under
  # pipefail, the SIGPIPE it leaves php with would turn "found" into "not".
  local load_errors
  load_errors="$("php${version}" -v 2>&1 | grep -i 'unable to load' || true)"
  if [[ -n "$load_errors" ]]; then
    head -n 3 <<<"$load_errors" >&2
    deny "$pkg is installed but PHP ${version} cannot load it"
  fi
  systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm"
  reload_user_php_fpm_masters "$version"
  echo "$pkg is ready; php${version}-fpm reloaded."
}

install_php_version() {
  local version="$1"
  export DEBIAN_FRONTEND=noninteractive
  require_php_version "$version"
  if [[ -f "${PHP_ETC_ROOT}/${version}/fpm/php-fpm.conf" ]]; then
    echo "PHP $version is already installed; ensuring SPanel extension set..."
  fi
  if ! apt-cache show "php${version}-fpm" >/dev/null 2>&1; then
    if ! grep -q "ondrej/php" /etc/apt/sources.list.d/*.list 2>/dev/null; then
      echo "Adding ondrej/php PPA for PHP $version..."
      apt-get update --allow-releaseinfo-change
      apt-get install -y software-properties-common || true
      add-apt-repository -y ppa:ondrej/php 2>/dev/null || true
    fi
    apt-get update --allow-releaseinfo-change
  fi
  echo "Installing PHP $version..."
  local packages=(
    "php${version}-fpm"
    "php${version}-cli"
    "php${version}-mysql"
    "php${version}-sqlite3"
    "php${version}-curl"
    "php${version}-gd"
    "php${version}-mbstring"
    "php${version}-xml"
    "php${version}-zip"
    "php${version}-opcache"
    "php${version}-intl"
    "php${version}-bcmath"
    "php${version}-redis"
    "php${version}-imagick"
    "php${version}-imap"
  )
  local available_packages=() missing_packages=() package
  for package in "${packages[@]}"; do
    if apt-cache show "$package" >/dev/null 2>&1; then
      available_packages+=("$package")
    else
      missing_packages+=("$package")
    fi
  done
  if [[ ${#missing_packages[@]} -gt 0 ]]; then
    echo "Skipping PHP packages not available in repo: ${missing_packages[*]}"
  fi
  [[ ${#available_packages[@]} -gt 0 ]] || deny "No package found for PHP ${version}"
  apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install -y "${available_packages[@]}" || { echo "Failed to install PHP $version"; return 1; }
  install_ioncube_loader "$version" best_effort
  # Enable and start/reload PHP-FPM and any per-account PHP-FPM masters
  systemctl enable "php${version}-fpm" 2>/dev/null || true
  if systemctl is-active --quiet "php${version}-fpm" 2>/dev/null; then
    "php-fpm${version}" -t >/dev/null 2>&1 && systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm" 2>/dev/null || true
  else
    systemctl start "php${version}-fpm" 2>/dev/null || true
  fi
  reload_user_php_fpm_masters "$version"
  echo "PHP $version installed successfully"
}

upgrade_php_version() {
  local version="$1"
  export DEBIAN_FRONTEND=noninteractive APT_LISTCHANGES_FRONTEND=none
  require_php_version "$version"
  [[ -f "${PHP_ETC_ROOT}/${version}/fpm/php-fpm.conf" ]] || deny "PHP ${version} is not installed"
  apt-get update --allow-releaseinfo-change -qq >/dev/null 2>&1 || true
  local installed_pkgs=() pkg
  while IFS= read -r pkg; do
    [[ -n "$pkg" ]] && installed_pkgs+=("$pkg")
  done < <(dpkg-query -W -f='${Package}\t${Status}\n' "php${version}-*" "php${version}" 2>/dev/null | awk -F'\t' '$2 == "install ok installed" {print $1}')
  if [[ ${#installed_pkgs[@]} -gt 0 ]]; then
    apt-mark unhold "${installed_pkgs[@]}" >/dev/null 2>&1 || true
    apt-get -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold install --only-upgrade -y "${installed_pkgs[@]}" || \
      deny "Failed to upgrade PHP ${version} packages"
  fi
  install_ioncube_loader "$version" best_effort
  if command -v "php-fpm${version}" >/dev/null 2>&1; then
    "php-fpm${version}" -t >/dev/null 2>&1 || deny "php-fpm${version} configuration test failed after upgrade"
  fi
  if systemctl is-active --quiet "php${version}-fpm" 2>/dev/null; then
    systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm"
  else
    systemctl start "php${version}-fpm" 2>/dev/null || true
  fi
  reload_user_php_fpm_masters "$version"
  echo "PHP ${version} packages safely upgraded and php${version}-fpm reloaded"
}

harden_php_security() {
  local version="$1" mode="${2:-strict}" conf_dir target tmp disabled_funcs
  require_php_version "$version"
  conf_dir="/etc/php/${version}/fpm/conf.d"
  [[ -d "$conf_dir" ]] || deny "PHP FPM config directory not found: $conf_dir"
  target="${conf_dir}/98-spanel-security.ini"
  case "$mode" in
    off|disable|disabled|0)
      rm -f -- "$target"
      if command -v "php-fpm${version}" >/dev/null 2>&1; then
        "php-fpm${version}" -t >/dev/null 2>&1 || true
      fi
      systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm" 2>/dev/null || true
      reload_user_php_fpm_masters "$version"
      echo "PHP ${version} anti-PHP2SHELL hardening disabled"
      return 0
      ;;
    balanced)
      disabled_funcs="passthru,system,pcntl_exec,pcntl_fork,posix_kill,posix_mkfifo,posix_setpgid,posix_setsid,posix_setuid,show_source,highlight_file"
      ;;
    strict|on|enable|enabled|1|*)
      disabled_funcs="exec,passthru,shell_exec,system,proc_open,popen,pcntl_exec,pcntl_fork,posix_kill,posix_mkfifo,posix_setpgid,posix_setsid,posix_setuid,show_source,highlight_file"
      ;;
  esac
  tmp="$(mktemp "${conf_dir}/.98-spanel-security.ini.XXXXXX")" || deny "cannot create temporary PHP security config"
  cat >"$tmp" <<INI
; Managed by SPanel Smart Security Guard (Anti-PHP2SHELL & RCE Hardening)
; Applied to PHP-FPM web pools only; PHP-CLI stays unrestricted for Composer/WP-CLI.
cgi.fix_pathinfo = 0
expose_php = Off
allow_url_include = Off
enable_dl = Off
disable_functions = ${disabled_funcs}
INI
  chown root:root "$tmp"
  chmod 0644 "$tmp"
  mv -f -- "$tmp" "$target"
  if command -v "php-fpm${version}" >/dev/null 2>&1; then
    if ! "php-fpm${version}" -t >/dev/null 2>&1; then
      rm -f -- "$target"
      deny "php-fpm${version} configuration test failed when applying security hardening"
    fi
  fi
  if systemctl is-active --quiet "php${version}-fpm" 2>/dev/null; then
    systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm"
  fi
  reload_user_php_fpm_masters "$version"
  echo "PHP ${version} anti-PHP2SHELL hardening (${mode}) applied: ${target}"
}

uninstall_php_version() {
  local version="$1"
  export DEBIAN_FRONTEND=noninteractive
  require_php_version "$version"
  if [[ "$version" == "8.4" ]]; then
    deny "cannot uninstall default PHP version 8.4"
  fi
  if [[ ! -f "${PHP_ETC_ROOT}/${version}/fpm/php-fpm.conf" ]] && ! dpkg -l "php${version}-*" >/dev/null 2>&1; then
    echo "PHP $version is not installed; nothing to remove."
    return 0
  fi
  shopt -s nullglob
  local pools=("${PHP_ETC_ROOT}/${version}"/fpm/pool.d/spanel-*.conf "$SPANEL_PHP_FPM_ROOT/$version"/*/pool.d/spanel-*.conf)
  shopt -u nullglob
  if [[ ${#pools[@]} -gt 0 ]]; then
    deny "cannot uninstall PHP ${version}: ${#pools[@]} website pool(s) still use this PHP version"
  fi
  echo "Stopping php${version}-fpm..."
  systemctl disable --now "php${version}-fpm" 2>/dev/null || true
  # Per-account masters of this version have no pool left (checked above);
  # anything still registered is leftover.
  local leftover
  for leftover in "$SPANEL_PHP_FPM_ROOT/$version"/*/; do
    [[ -d "$leftover" ]] || continue
    systemctl disable --now "$(user_php_fpm_unit "$version" "$(basename "$leftover")")" >/dev/null 2>&1 || true
  done
  rm -rf -- "${SPANEL_PHP_FPM_ROOT:?}/${version}" "${SYSTEMD_UNIT_DIR}/spanel-php${version}-fpm@.service" "${SYSTEMD_UNIT_DIR}/spanel-php${version}-fpm@"*.service.d
  systemctl daemon-reload >/dev/null 2>&1 || true
  echo "Removing PHP $version packages..."
  local installed_pkgs=() pkg
  while IFS= read -r pkg; do
    [[ -n "$pkg" ]] && installed_pkgs+=("$pkg")
  done < <(dpkg-query -W -f='${Package}\t${Status}\n' "php${version}-*" "php${version}" 2>/dev/null | awk -F'\t' '$2 == "install ok installed" {print $1}')
  if [[ ${#installed_pkgs[@]} -gt 0 ]]; then
    apt-get remove --purge -y "${installed_pkgs[@]}" || deny "Failed to uninstall PHP $version"
  fi
  rm -rf -- "${PHP_ETC_ROOT:?}/${version}"
  rm -f -- "${IONCUBE_TARGET_DIR}/ioncube_loader_lin_${version}.so" "${IONCUBE_TARGET_DIR}/ioncube_loader_lin_${version}_ts.so"
  echo "PHP $version uninstalled successfully"
}

ioncube_resolve_arch() {
  local arch="${SPANEL_HOST_ARCH:-$(dpkg --print-architecture 2>/dev/null || uname -m)}"
  case "$arch" in
    amd64|x86_64)
      IONCUBE_ARCH_KEY="x86-64"
      IONCUBE_ARCHIVE_URL="https://downloads.ioncube.com/loader_downloads/ioncube_loaders_lin_x86-64.tar.gz"
      return 0
      ;;
    arm64|aarch64)
      IONCUBE_ARCH_KEY="aarch64"
      IONCUBE_ARCHIVE_URL="https://downloads.ioncube.com/loader_downloads/ioncube_loaders_lin_aarch64.tar.gz"
      return 0
      ;;
    *)
      IONCUBE_ARCH_KEY="$arch"
      IONCUBE_ARCHIVE_URL=""
      return 1
      ;;
  esac
}

resolve_php_cli_bin() {
  local ver="$1"
  if [[ -x "${PHP_CLI_BIN_DIR}/php${ver}" ]]; then
    echo "${PHP_CLI_BIN_DIR}/php${ver}"
  else
    command -v "php${ver}" 2>/dev/null || true
  fi
}

resolve_php_fpm_bin() {
  local ver="$1"
  if [[ -x "${PHP_FPM_SBIN_DIR}/php-fpm${ver}" ]]; then
    echo "${PHP_FPM_SBIN_DIR}/php-fpm${ver}"
  else
    command -v "php-fpm${ver}" 2>/dev/null || true
  fi
}

neutralize_php_tune_jit_for_ioncube() {
  # PHP 8.1+ refuses to enable OPcache JIT alongside ionCube Loader and emits a
  # warning on every CLI / worker startup when opcache.jit_buffer_size > 0.
  local version="$1" tune_file conf_dir tmp
  for tune_file in "${PHP_ETC_ROOT}/${version}/fpm/conf.d/95-spanel-tune.ini" "${PHP_ETC_ROOT}/${version}/cli/conf.d/95-spanel-tune.ini"; do
    [[ -f "$tune_file" ]] || continue
    if ! awk -F= '
      /^[[:space:]]*opcache\.jit[[:space:]]*=/ {
        v = tolower($2); gsub(/[[:space:]]/, "", v)
        if (v != "off" && v != "0" && v != "disable" && v != "disabled") found = 1
      }
      /^[[:space:]]*opcache\.jit_buffer_size[[:space:]]*=/ {
        v = tolower($2); gsub(/[[:space:]]/, "", v)
        if (v != "0" && v != "0m" && v != "0k") found = 1
      }
      END { exit(found ? 0 : 1) }
    ' "$tune_file"; then
      continue
    fi
    conf_dir="$(dirname "$tune_file")"
    tmp="$(mktemp "${conf_dir}/.95-spanel-tune.ini.XXXXXX")" || continue
    if awk '
      /^[[:space:]]*opcache\.jit[[:space:]]*=/ { print "opcache.jit = off"; next }
      /^[[:space:]]*opcache\.jit_buffer_size[[:space:]]*=/ { print "opcache.jit_buffer_size = 0"; next }
      { print }
    ' "$tune_file" >"$tmp"; then
      chmod 0644 "$tmp"
      [[ "$(id -u)" -eq 0 ]] && chown root:root "$tmp"
      mv -f -- "$tmp" "$tune_file"
    else
      rm -f -- "$tmp"
    fi
  done
}

ensure_ioncube_archive() {
  # ensure_ioncube_archive <arch_key> <url> <loader_member>
  local arch_key="$1" url="$2" loader_member="$3" cache_archive tmp_dl
  if [[ "$(id -u)" -eq 0 ]]; then
    install -d -o root -g root -m 0755 "$IONCUBE_CACHE_DIR"
  else
    install -d -m 0755 "$IONCUBE_CACHE_DIR"
  fi
  cache_archive="${IONCUBE_CACHE_DIR}/ioncube_loaders_lin_${arch_key}.tar.gz"

  if [[ -n "$(find "$cache_archive" -maxdepth 0 -type f -size +0c -mmin -720 2>/dev/null || true)" ]] \
    && tar -tzf "$cache_archive" "$loader_member" >/dev/null 2>&1; then
    return 0
  fi

  _download_ioncube_locked() {
    if [[ -n "$(find "$cache_archive" -maxdepth 0 -type f -size +0c -mmin -720 2>/dev/null || true)" ]] \
      && tar -tzf "$cache_archive" "$loader_member" >/dev/null 2>&1; then
      return 0
    fi
    if ! command -v curl >/dev/null 2>&1 || ! command -v tar >/dev/null 2>&1; then
      apt-get install -y ca-certificates curl tar >/dev/null
    fi
    tmp_dl="${IONCUBE_CACHE_DIR}/.ioncube_${arch_key}.$$.tmp"
    if curl -fsSL --retry 3 --retry-delay 2 --connect-timeout 15 --max-time 300 "$url" -o "$tmp_dl" \
      && [[ -s "$tmp_dl" ]] \
      && tar -tzf "$tmp_dl" >/dev/null 2>&1; then
      chmod 0644 "$tmp_dl"
      [[ "$(id -u)" -eq 0 ]] && chown root:root "$tmp_dl"
      mv -f -- "$tmp_dl" "$cache_archive"
      return 0
    fi
    rm -f -- "$tmp_dl"
    if [[ -s "$cache_archive" ]] && tar -tzf "$cache_archive" "$loader_member" >/dev/null 2>&1; then
      echo "Warning: using cached ionCube archive after download failure" >&2
      return 0
    fi
    return 1
  }

  if command -v flock >/dev/null 2>&1; then
    (
      flock -w 120 9 || exit 1
      _download_ioncube_locked
    ) 9>"${IONCUBE_CACHE_DIR}/.download.lock"
    return $?
  fi
  _download_ioncube_locked
}

install_ioncube_loader() {
  # install_ioncube_loader <version> [strict|best_effort]
  local version="$1" mode="${2:-best_effort}"
  local cli_bin fpm_bin ts_suffix loader_name loader_member cache_archive
  local tmp loader target tmp_so loader_ini_dir dup_ini ini_tmp cli_out fpm_out
  require_php_version "$version"

  if [[ " ${IONCUBE_SUPPORTED_VERSIONS[*]} " != *" ${version} "* ]]; then
    if [[ "$mode" == "strict" ]]; then
      deny "ionCube Loader is not available for PHP ${version} (upstream ionCube supports PHP 5.6, 7.4, and 8.1-8.5)"
    fi
    echo "Skipping ionCube Loader for PHP ${version}: not released by upstream ionCube"
    return 0
  fi

  if ! ioncube_resolve_arch; then
    if [[ "$mode" == "strict" ]]; then
      deny "ionCube Loader is not supported on CPU architecture: ${IONCUBE_ARCH_KEY}"
    fi
    echo "Skipping ionCube Loader: unsupported architecture ${IONCUBE_ARCH_KEY}"
    return 0
  fi

  cli_bin="$(resolve_php_cli_bin "$version")"
  ts_suffix=""
  if [[ -n "$cli_bin" ]]; then
    if [[ "$("$cli_bin" -n -r 'echo PHP_ZTS ? "1" : "0";' 2>/dev/null || echo 0)" == "1" ]]; then
      ts_suffix="_ts"
    fi
  fi
  loader_name="ioncube_loader_lin_${version}${ts_suffix}.so"
  loader_member="ioncube/${loader_name}"

  if ! ensure_ioncube_archive "$IONCUBE_ARCH_KEY" "$IONCUBE_ARCHIVE_URL" "$loader_member"; then
    if [[ "$mode" == "strict" ]]; then
      deny "failed to download or verify ionCube Loader archive"
    fi
    echo "Warning: skipping ionCube Loader for PHP ${version} (download failed)" >&2
    return 0
  fi

  cache_archive="${IONCUBE_CACHE_DIR}/ioncube_loaders_lin_${IONCUBE_ARCH_KEY}.tar.gz"
  tmp="$(mktemp -d)" || deny "cannot create ionCube temporary directory"
  if ! tar -xzf "$cache_archive" -C "$tmp" "$loader_member" 2>/dev/null; then
    rm -rf -- "$tmp"
    if [[ "$mode" == "strict" ]]; then
      deny "ionCube archive does not contain ${loader_name}"
    fi
    echo "Skipping ionCube Loader: no loader found for PHP ${version}"
    return 0
  fi
  loader="${tmp}/${loader_member}"
  if [[ ! -s "$loader" ]]; then
    rm -rf -- "$tmp"
    if [[ "$mode" == "strict" ]]; then
      deny "extracted ionCube Loader binary is empty for PHP ${version}"
    fi
    echo "Skipping ionCube Loader: empty loader binary for PHP ${version}"
    return 0
  fi

  if [[ "$(id -u)" -eq 0 ]]; then
    install -d -o root -g root -m 0755 "$IONCUBE_TARGET_DIR"
  else
    install -d -m 0755 "$IONCUBE_TARGET_DIR"
  fi
  target="${IONCUBE_TARGET_DIR}/${loader_name}"
  tmp_so="${IONCUBE_TARGET_DIR}/.${loader_name}.tmp.$$"
  if [[ "$(id -u)" -eq 0 ]]; then
    install -m 0644 -o root -g root "$loader" "$tmp_so"
  else
    install -m 0644 "$loader" "$tmp_so"
  fi
  mv -f -- "$tmp_so" "$target"
  rm -rf -- "$tmp"

  shopt -s nullglob
  for loader_ini_dir in "${PHP_ETC_ROOT}/${version}/cli/conf.d" "${PHP_ETC_ROOT}/${version}/fpm/conf.d"; do
    [[ -d "$loader_ini_dir" ]] || continue
    for dup_ini in "${loader_ini_dir}"/*ioncube*.ini; do
      [[ "$(basename "$dup_ini")" == "00-ioncube.ini" ]] && continue
      rm -f -- "$dup_ini"
    done
    ini_tmp="$(mktemp "${loader_ini_dir}/.00-ioncube.ini.XXXXXX")" || deny "cannot write temporary 00-ioncube.ini"
    printf 'zend_extension=%s\n' "$target" >"$ini_tmp"
    chmod 0644 "$ini_tmp"
    [[ "$(id -u)" -eq 0 ]] && chown root:root "$ini_tmp"
    mv -f -- "$ini_tmp" "${loader_ini_dir}/00-ioncube.ini"
  done
  shopt -u nullglob

  neutralize_php_tune_jit_for_ioncube "$version"

  if [[ -n "$cli_bin" ]]; then
    cli_out="$(PHP_INI_SCAN_DIR="${PHP_ETC_ROOT}/${version}/cli/conf.d" "$cli_bin" -v 2>&1 || true)"
    if ! grep -qi 'ioncube' <<<"$cli_out" || grep -qiE 'unable to load|cannot open shared object|undefined symbol|already loaded' <<<"$cli_out"; then
      rm -f -- "${PHP_ETC_ROOT}/${version}/cli/conf.d/00-ioncube.ini" "${PHP_ETC_ROOT}/${version}/fpm/conf.d/00-ioncube.ini"
      if [[ "$mode" == "strict" ]]; then
        deny "ionCube Loader failed CLI validation for PHP ${version}"
      fi
      echo "Warning: ionCube Loader failed CLI validation for PHP ${version}; rolled back 00-ioncube.ini" >&2
      return 0
    fi
  fi

  fpm_bin="$(resolve_php_fpm_bin "$version")"
  if [[ -n "$fpm_bin" && -f "${PHP_ETC_ROOT}/${version}/fpm/php-fpm.conf" ]]; then
    if ! fpm_out="$(PHP_INI_SCAN_DIR="${PHP_ETC_ROOT}/${version}/fpm/conf.d" "$fpm_bin" -t --fpm-config "${PHP_ETC_ROOT}/${version}/fpm/php-fpm.conf" 2>&1)"; then
      rm -f -- "${PHP_ETC_ROOT}/${version}/cli/conf.d/00-ioncube.ini" "${PHP_ETC_ROOT}/${version}/fpm/conf.d/00-ioncube.ini"
      if [[ "$mode" == "strict" ]]; then
        echo "$fpm_out" | head -n 3 >&2
        deny "php-fpm${version} configuration test failed with ionCube Loader"
      fi
      echo "Warning: php-fpm${version} test failed with ionCube Loader; rolled back 00-ioncube.ini" >&2
      return 0
    fi
  fi

  echo "ionCube Loader enabled for PHP ${version}"
}

ioncube_is_healthy() {
  local version="$1" fpm_ini cli_ini so_path cli_bin cli_out dup_count
  fpm_ini="${PHP_ETC_ROOT}/${version}/fpm/conf.d/00-ioncube.ini"
  cli_ini="${PHP_ETC_ROOT}/${version}/cli/conf.d/00-ioncube.ini"
  [[ -f "$fpm_ini" && -f "$cli_ini" ]] || return 1
  so_path="$(awk -F= '/^[[:space:]]*zend_extension[[:space:]]*=/ { gsub(/^[[:space:]"]+|[[:space:]"]+$/, "", $2); print $2; exit }' "$fpm_ini")"
  [[ -n "$so_path" && -s "$so_path" ]] || return 1
  shopt -s nullglob
  local fpm_dups=("${PHP_ETC_ROOT}/${version}/fpm/conf.d"/*ioncube*.ini)
  local cli_dups=("${PHP_ETC_ROOT}/${version}/cli/conf.d"/*ioncube*.ini)
  shopt -u nullglob
  dup_count=$(( ${#fpm_dups[@]} + ${#cli_dups[@]} ))
  (( dup_count == 2 )) || return 1
  if [[ -f "${PHP_ETC_ROOT}/${version}/fpm/conf.d/95-spanel-tune.ini" ]]; then
    if awk -F= '
      /^[[:space:]]*opcache\.jit[[:space:]]*=/ {
        v = tolower($2); gsub(/[[:space:]]/, "", v)
        if (v != "off" && v != "0" && v != "disable" && v != "disabled") found = 1
      }
      /^[[:space:]]*opcache\.jit_buffer_size[[:space:]]*=/ {
        v = tolower($2); gsub(/[[:space:]]/, "", v)
        if (v != "0" && v != "0m" && v != "0k") found = 1
      }
      END { exit(found ? 0 : 1) }
    ' "${PHP_ETC_ROOT}/${version}/fpm/conf.d/95-spanel-tune.ini"; then
      return 1
    fi
  fi
  cli_bin="$(resolve_php_cli_bin "$version")"
  if [[ -n "$cli_bin" ]]; then
    cli_out="$(PHP_INI_SCAN_DIR="${PHP_ETC_ROOT}/${version}/cli/conf.d" "$cli_bin" -v 2>&1 || true)"
    grep -qi 'ioncube' <<<"$cli_out" || return 1
    ! grep -qiE 'unable to load|cannot open shared object|undefined symbol|already loaded|jit is incompatible' <<<"$cli_out" || return 1
  fi
  return 0
}

sync_ioncube_loaders() {
  # Backfill or repair ionCube Loader across every installed supported PHP
  # version without re-downloading when already healthy.
  if ! ioncube_resolve_arch; then
    echo "Skipping ionCube sync: unsupported architecture ${IONCUBE_ARCH_KEY}"
    return 0
  fi
  local ver synced=0 already_ok=0
  for ver in "${IONCUBE_SUPPORTED_VERSIONS[@]}"; do
    [[ -f "${PHP_ETC_ROOT}/${ver}/fpm/php-fpm.conf" ]] || continue
    if ioncube_is_healthy "$ver"; then
      already_ok=$((already_ok + 1))
      continue
    fi
    install_ioncube_loader "$ver" best_effort
    if [[ -f "${PHP_ETC_ROOT}/${ver}/fpm/conf.d/00-ioncube.ini" ]]; then
      if systemctl is-active --quiet "php${ver}-fpm" 2>/dev/null; then
        systemctl reload "php${ver}-fpm" 2>/dev/null || systemctl restart "php${ver}-fpm" 2>/dev/null || true
      fi
      reload_user_php_fpm_masters "$ver"
      synced=$((synced + 1))
    fi
  done
  echo "ionCube sync complete: ${synced} enabled/repaired, ${already_ok} already healthy."
}

validate_php_config_file() {
  local file="$1" line key value
  while IFS= read -r line || [[ -n "$line" ]]; do
    [[ -z "$line" ]] && continue
    case "$line" in *$'\r'*) deny "PHP config contains a carriage return" ;; esac
    [[ "$line" == *"="* ]] || deny "invalid PHP config line: $line"
    key="$(printf '%s' "${line%%=*}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    value="$(printf '%s' "${line#*=}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    case "$key" in
      display_errors|expose_php)
        [[ "$value" == "On" || "$value" == "Off" ]] || deny "invalid $key value"
        ;;
      memory_limit|upload_max_filesize|post_max_size|realpath_cache_size)
        [[ "$value" =~ ^[0-9]{1,6}[KkMmGg]?$ ]] || deny "invalid PHP size value for $key"
        ;;
      max_execution_time|max_input_time)
        [[ "$value" =~ ^[0-9]{1,4}$ ]] || deny "invalid integer value for $key"
        (( 10#$value >= 1 && 10#$value <= 3600 )) || deny "$key out of range"
        ;;
      max_input_vars)
        [[ "$value" =~ ^[0-9]{1,7}$ ]] || deny "invalid integer value for $key"
        (( 10#$value >= 100 && 10#$value <= 1000000 )) || deny "max_input_vars out of range"
        ;;
      max_file_uploads)
        [[ "$value" =~ ^[0-9]{1,4}$ ]] || deny "invalid integer value for $key"
        (( 10#$value >= 1 && 10#$value <= 1000 )) || deny "max_file_uploads out of range"
        ;;
      opcache.memory_consumption)
        [[ "$value" =~ ^[0-9]{1,4}$ ]] || deny "invalid integer value for $key"
        (( 10#$value >= 16 && 10#$value <= 4096 )) || deny "opcache.memory_consumption out of range"
        ;;
      opcache.interned_strings_buffer)
        [[ "$value" =~ ^[0-9]{1,3}$ ]] || deny "invalid integer value for $key"
        (( 10#$value >= 4 && 10#$value <= 512 )) || deny "opcache.interned_strings_buffer out of range"
        ;;
      opcache.max_accelerated_files)
        [[ "$value" =~ ^[0-9]{1,7}$ ]] || deny "invalid integer value for $key"
        (( 10#$value >= 200 && 10#$value <= 1000000 )) || deny "opcache.max_accelerated_files out of range"
        ;;
      opcache.revalidate_freq|realpath_cache_ttl)
        [[ "$value" =~ ^[0-9]{1,5}$ ]] || deny "invalid integer value for $key"
        (( 10#$value >= 0 && 10#$value <= 86400 )) || deny "$key out of range"
        ;;
      opcache.validate_timestamps)
        [[ "$value" == "0" || "$value" == "1" ]] || deny "invalid opcache.validate_timestamps value"
        ;;
      date.timezone)
        [[ "$value" =~ ^[A-Za-z_][A-Za-z0-9_+-]*(/[A-Za-z0-9_+-]+){0,2}$ && ${#value} -le 64 ]] || deny "invalid date.timezone value"
        ;;
      *)
        deny "unsupported PHP config directive: $key"
        ;;
    esac
  done <"$file"
}

validate_php_tune_file() {
  # A separate allowlist from the panel's PHP config page: these are the keys
  # the tuner is allowed to size from the machine, and nothing else reaches a
  # file that root writes into PHP's configuration directory.
  local file="$1" line key value
  while IFS= read -r line; do
    line="${line%%;*}"
    line="$(printf '%s' "$line" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    [[ -n "$line" ]] || continue
    [[ "$line" == *=* ]] || deny "invalid PHP tuning line: $line"
    key="$(printf '%s' "${line%%=*}" | sed 's/[[:space:]]*$//')"
    value="$(printf '%s' "${line#*=}" | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')"
    case "$key" in
      memory_limit|realpath_cache_size)
        [[ "$value" =~ ^[0-9]{1,6}[KkMmGg]?$ ]] || deny "invalid size for $key"
        ;;
      realpath_cache_ttl|opcache.memory_consumption|opcache.interned_strings_buffer|opcache.max_accelerated_files|opcache.revalidate_freq)
        [[ "$value" =~ ^[0-9]{1,7}$ ]] || deny "invalid integer for $key"
        ;;
      opcache.enable|opcache.enable_cli|opcache.validate_timestamps|opcache.save_comments)
        [[ "$value" =~ ^[01]$ ]] || deny "$key must be 0 or 1"
        ;;
      opcache.jit)
        # Named modes, or the four-digit form PHP also accepts.
        [[ "$value" =~ ^(disable|off|on|tracing|function|[0-9]{4})$ ]] || deny "invalid opcache.jit value"
        ;;
      opcache.jit_buffer_size)
        [[ "$value" =~ ^[0-9]{1,6}[KkMmGg]?$ ]] || deny "invalid size for opcache.jit_buffer_size"
        ;;
      expose_php|zlib.output_compression)
        [[ "$value" =~ ^(On|Off|0|1)$ ]] || deny "$key must be On or Off"
        ;;
      *)
        deny "unsupported PHP tuning directive: $key"
        ;;
    esac
  done <"$file"
}

write_php_tune() {
  local version="$1" conf_dir target tmp size
  require_php_version "$version"
  conf_dir="/etc/php/${version}/fpm/conf.d"
  [[ -d "$conf_dir" ]] || deny "PHP FPM config directory not found: $conf_dir"
  target="${conf_dir}/95-spanel-tune.ini"
  tmp="$(mktemp "${conf_dir}/.95-spanel-tune.ini.XXXXXX")" || deny "cannot create temporary PHP tuning file"
  if ! cat >"$tmp"; then
    rm -f -- "$tmp"
    deny "failed to read PHP tuning file"
  fi
  size="$(wc -c <"$tmp" | tr -d '[:space:]')"
  if (( size <= 0 || size > 8192 )); then
    rm -f -- "$tmp"
    deny "PHP tuning file size out of range"
  fi
  validate_php_tune_file "$tmp"
  chown root:root "$tmp"
  chmod 0644 "$tmp"
  mv -f -- "$tmp" "$target"
  # The CLI reads its own directory; opcache settings there are harmless and
  # realpath cache helps WP-CLI too.
  if [[ -d "/etc/php/${version}/cli/conf.d" ]]; then
    install -m 0644 -o root -g root "$target" "/etc/php/${version}/cli/conf.d/95-spanel-tune.ini"
  fi
  systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm"
  reload_user_php_fpm_masters "$version"
  echo "PHP ${version} tuned: ${target}"
}

write_php_opcache_switch() {
  # Its own file, read after the tuning one and before the administrator's:
  # regenerating the tuning file must not turn opcache back on for somebody who
  # turned it off deliberately.
  local version="$1" enabled="$2" conf_dir target
  require_php_version "$version"
  [[ "$enabled" =~ ^[01]$ ]] || deny "opcache switch must be 0 or 1"
  conf_dir="/etc/php/${version}/fpm/conf.d"
  [[ -d "$conf_dir" ]] || deny "PHP FPM config directory not found: $conf_dir"
  target="${conf_dir}/96-spanel-opcache.ini"
  cat >"$target" <<INI
; Generated by SPanel. OPcache on/off for PHP ${version}.
; Read after 95-spanel-tune.ini, so this wins over the tuner.
opcache.enable = ${enabled}
INI
  chown root:root "$target"
  chmod 0644 "$target"
  if [[ -d "/etc/php/${version}/cli/conf.d" ]]; then
    install -m 0644 -o root -g root "$target" "/etc/php/${version}/cli/conf.d/96-spanel-opcache.ini"
  fi
  systemctl reload "php${version}-fpm" 2>/dev/null || systemctl restart "php${version}-fpm"
  reload_user_php_fpm_masters "$version"
  echo "OPcache PHP ${version}: $([[ "$enabled" == "1" ]] && echo enabled || echo disabled)"
}

write_php_config() {
  local version="$1" conf_dir target tmp size
  require_php_version "$version"
  conf_dir="/etc/php/${version}/fpm/conf.d"
  target="${conf_dir}/99-spanel.ini"
  [[ -d "$conf_dir" ]] || deny "PHP FPM config directory not found: $conf_dir"
  tmp="$(mktemp "${conf_dir}/.99-spanel.ini.XXXXXX")" || deny "cannot create temporary PHP config"
  if ! cat >"$tmp"; then
    rm -f -- "$tmp"
    deny "failed to read PHP config"
  fi
  size="$(wc -c <"$tmp" | tr -d '[:space:]')"
  if (( size <= 0 || size > 8192 )); then
    rm -f -- "$tmp"
    deny "PHP config size out of range"
  fi
  validate_php_config_file "$tmp"
  chown root:root "$tmp"
  chmod 0644 "$tmp"
  mv -f -- "$tmp" "$target"
  systemctl restart "php${version}-fpm"
  reload_user_php_fpm_masters "$version"
  echo "PHP ${version} config updated: ${target}"
}

site_root_hash() {
  printf '%s' "$1" | sha256sum | awk '{print substr($1, 1, 12)}'
}

site_php_pool_glob() {
  local user="$1" target="$2"
  require_linux_user "$user"
  target=$(readlink -m "$target") || deny "cannot resolve $target"
  printf 'spanel-%s-%s-*' "$user" "$(site_root_hash "$target")"
}

# --- PHP-FPM pool naming (site_users.php_fpm_pool_name / php_fpm_socket) -----
php_pool_name() {
  # php_pool_name <user> <resolved-site-root> <php-version>
  printf 'spanel-%s-%s-%s\n' "$1" "$(site_root_hash "$2")" "${3//./_}"
}

user_php_fpm_unit() {
  # user_php_fpm_unit <php-version> <user>
  printf 'spanel-php%s-fpm@%s.service\n' "$1" "$2"
}

user_php_fpm_dir() {
  # user_php_fpm_dir <php-version> <user>
  printf '%s/%s/%s\n' "$SPANEL_PHP_FPM_ROOT" "$1" "$2"
}

user_php_fpm_socket() {
  # user_php_fpm_socket <user> <pool-name>
  printf '%s/%s/%s.sock\n' "$SPANEL_PHP_RUN_ROOT" "$1" "$2"
}

legacy_php_pool_file() {
  # legacy_php_pool_file <php-version> <pool-name>
  printf '%s/%s/fpm/pool.d/%s.conf\n' "$PHP_ETC_ROOT" "$1" "$2"
}

# Every SPanel pool file on the box, one per line: pools of the per-account
# masters first, then pools the distro master still serves.
managed_php_pool_files() {
  local f
  for f in "$SPANEL_PHP_FPM_ROOT"/*/*/pool.d/spanel-*.conf "$PHP_ETC_ROOT"/*/fpm/pool.d/spanel-*.conf; do
    [[ -f "$f" ]] && printf '%s\n' "$f"
  done
  return 0
}

php_pool_file_is_legacy() {
  [[ "$1" == "$PHP_ETC_ROOT"/* ]]
}

php_pool_file_version() {
  local f="$1"
  if php_pool_file_is_legacy "$f"; then
    f="${f#"$PHP_ETC_ROOT"/}"
  else
    f="${f#"$SPANEL_PHP_FPM_ROOT"/}"
  fi
  printf '%s\n' "${f%%/*}"
}

php_pool_file_user() {
  awk -F= '/^[[:space:]]*user[[:space:]]*=/ { gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit }' "$1"
}

php_pool_listen() {
  awk -F= '/^[[:space:]]*listen[[:space:]]*=/ { gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $2; exit }' "$1"
}

# The systemd unit serving a pool file: the distro master for a legacy pool,
# the account's own master otherwise.
php_pool_file_unit() {
  local f="$1" ver user
  ver="$(php_pool_file_version "$f")"
  if php_pool_file_is_legacy "$f"; then
    printf 'php%s-fpm.service\n' "$ver"
    return 0
  fi
  user="${f#"$SPANEL_PHP_FPM_ROOT"/"$ver"/}"
  user="${user%%/*}"
  user_php_fpm_unit "$ver" "$user"
}

# Pool names, counted once. A pool that is moving between the two layouts
# exists in both for a moment and is still one pool to size against.
php_fpm_unique_pool_count() {
  managed_php_pool_files | awk -F/ '{print $NF}' | sort -u | grep -c . || true
}

# Writes stdin to <path> when it differs from what is there; prints "changed"
# when it wrote, so callers know whether systemd needs a daemon-reload.
write_file_if_changed() {
  local path="$1" mode="$2" tmp
  tmp="$(mktemp "${path%/*}/.spanel-write.XXXXXX")" || deny "cannot write ${path}"
  cat >"$tmp"
  if [[ -f "$path" ]] && cmp -s "$tmp" "$path"; then
    rm -f -- "$tmp"
    return 0
  fi
  chmod "$mode" "$tmp"
  mv -f -- "$tmp" "$path"
  echo changed
}

render_user_php_fpm_unit() {
  # render_user_php_fpm_unit <php-version>: the template, one per PHP version.
  # No RuntimeDirectory=: two versions of one account share the socket
  # directory, and systemd would delete it under the other when one stops.
  local ver="$1"
  cat <<UNIT
# Generated by SPanel. One PHP ${ver} FPM master per hosting account; the
# instance name is the Linux user. Slice=user-<uid>.slice comes from the
# instance drop-in, so the master and its workers start inside the account's
# resource limits. The distro php${ver}-fpm.service is left alone.
[Unit]
Description=SPanel PHP ${ver} FastCGI Process Manager for %i
Documentation=man:php-fpm${ver}(8)
After=network.target
ConditionPathExists=${SPANEL_PHP_FPM_ROOT}/${ver}/%i/php-fpm.conf
StartLimitIntervalSec=300
StartLimitBurst=5

[Service]
Type=notify
Environment=PHP_INI_SCAN_DIR=${PHP_ETC_ROOT}/${ver}/fpm/conf.d
ExecStartPre=/usr/bin/install -d -m 0755 -o root -g root ${SPANEL_PHP_RUN_ROOT}
ExecStartPre=/usr/bin/install -d -m 0750 -o root -g www-data ${SPANEL_PHP_RUN_ROOT}/%i
ExecStartPre=${PHP_FPM_SBIN_DIR}/php-fpm${ver} --test --fpm-config ${SPANEL_PHP_FPM_ROOT}/${ver}/%i/php-fpm.conf
ExecStart=${PHP_FPM_SBIN_DIR}/php-fpm${ver} --nodaemonize --fpm-config ${SPANEL_PHP_FPM_ROOT}/${ver}/%i/php-fpm.conf
ExecReload=/bin/kill -USR2 \$MAINPID
Restart=on-failure
RestartSec=2s

[Install]
WantedBy=multi-user.target
UNIT
}

render_user_php_fpm_slice_dropin() {
  # render_user_php_fpm_slice_dropin <uid>
  cat <<DROPIN
# Generated by SPanel: run this account's PHP inside its own slice.
[Service]
Slice=user-${1}.slice
DROPIN
}

render_user_php_fpm_conf() {
  # render_user_php_fpm_conf <php-version> <user>
  local ver="$1" user="$2" dir
  dir="$(user_php_fpm_dir "$ver" "$user")"
  cat <<CONF
; Generated by SPanel: PHP ${ver} FPM master for ${user}.
; Pools are the files in ${dir}/pool.d. php.ini and conf.d are the
; distro's (PHP_INI_SCAN_DIR in the unit), so PHP settings stay server-wide.
[global]
pid = ${SPANEL_PHP_RUN_ROOT}/${user}/php${ver}-fpm.pid
error_log = ${PHP_LOG_DIR}/spanel-fpm-${user}-${ver}.log
log_level = notice
emergency_restart_threshold = 10
emergency_restart_interval = 1m
process_control_timeout = 10s
include = ${dir}/pool.d/*.conf
CONF
}

render_php_pool_conf() {
  # render_php_pool_conf <pool-name> <user> <site-root> <listen-socket>
  # Sizing comes from calculate_php_fpm_pool_tuning, which must run first.
  local pool_name="$1" user="$2" target="$3" listen="$4"
  # Per-user dirs for sessions/uploads. Sharing /tmp across pools lets one
  # site read another's session files (mode 0600 helps but only inside the
  # same uid; uploads land world-writable on tmpfs). Using 0700 dirs owned
  # by the pool's Linux user contains the data inside the site's trust
  # boundary - and, being owned by that user, counts against its disk quota.
  local sess_dir="/var/lib/php/sessions/${user}"
  local upload_dir="/var/lib/php/uploads/${user}"
  local _sec_hash
  if declare -F site_root_hash >/dev/null 2>&1; then
    _sec_hash="$(site_root_hash "${target}")"
  else
    _sec_hash="$(printf '%s' "${target}" | sha256sum | awk '{print substr($1, 1, 12)}')"
  fi
  local sec_key="spanel-${user}-${_sec_hash}"
  local sec_file="/etc/spanel/php-pool-security/${sec_key}.env"
  if [[ ! -f "$sec_file" && -f "/etc/spanel/php-pool-security/${pool_name}.env" ]]; then
    sec_file="/etc/spanel/php-pool-security/${pool_name}.env"
  fi
  local open_basedir_enabled="1"
  local custom_df_mode="default"
  local custom_df_val=""
  if [[ -f "$sec_file" && ! -L "$sec_file" ]]; then
    local _k _v
    while IFS='=' read -r _k _v; do
      case "$_k" in
        OPEN_BASEDIR_ENABLED)
          [[ "$_v" == "0" || "$_v" == "1" ]] && open_basedir_enabled="$_v"
          ;;
        DISABLE_FUNCTIONS_MODE)
          [[ "$_v" == "default" || "$_v" == "custom" || "$_v" == "none" ]] && custom_df_mode="$_v"
          ;;
        DISABLE_FUNCTIONS)
          custom_df_val="$_v"
          ;;
      esac
    done < "$sec_file"
  fi
  local redis_dir="/home/${user}/.redis"
  local open_basedir_line="php_admin_value[open_basedir] = ${target}:${sess_dir}:${upload_dir}:${redis_dir}:/usr/share/php"
  if [[ "$open_basedir_enabled" == "0" ]]; then
    open_basedir_line="; open_basedir disabled by SPanel per-site policy"
  fi
  local disable_funcs_line=""
  if [[ "$custom_df_mode" == "none" ]]; then
    disable_funcs_line="php_admin_value[disable_functions] = "
  elif [[ "$custom_df_mode" == "custom" && -n "$custom_df_val" ]]; then
    disable_funcs_line="php_admin_value[disable_functions] = ${custom_df_val}"
  fi
  cat <<POOL
[${pool_name}]
user = ${user}
group = ${user}
listen = ${listen}
listen.owner = www-data
listen.group = www-data
listen.mode = 0660
listen.backlog = 64
; SPanel auto-tunes these values from RAM, CPU and managed pool count.
; Optional overrides: SPANEL_PHP_FPM_WORKER_MB, SPANEL_PHP_FPM_MAX_CHILDREN,
; SPANEL_PHP_FPM_IDLE_TIMEOUT, SPANEL_PHP_FPM_MAX_REQUESTS,
; SPANEL_PHP_FPM_REQUEST_TERMINATE_TIMEOUT.
pm = ${PHP_FPM_PM_MODE}
pm.max_children = ${PHP_FPM_MAX_CHILDREN}
pm.process_idle_timeout = ${PHP_FPM_PROCESS_IDLE_TIMEOUT}s
pm.max_requests = ${PHP_FPM_MAX_REQUESTS}
request_terminate_timeout = ${PHP_FPM_REQUEST_TERMINATE_TIMEOUT}s
request_slowlog_timeout = 5s
slowlog = /var/log/php/spanel-slow-${pool_name}.log
chdir = /
${open_basedir_line}
php_admin_value[upload_tmp_dir] = ${upload_dir}
php_admin_value[session.save_path] = ${sess_dir}
${disable_funcs_line}
POOL
}

ensure_php_fpm_logrotate() {
  # The per-account masters log beside the slowlogs, which never had a rule.
  # copytruncate: nothing to signal, and one rule covers every master.
  local rule
  rule="$(cat <<ROTATE
# Managed by SPanel.
${PHP_LOG_DIR}/spanel-fpm-*.log ${PHP_LOG_DIR}/spanel-slow-*.log {
    su root root
    weekly
    rotate 4
    missingok
    notifempty
    compress
    delaycompress
    copytruncate
}
ROTATE
)"
  [[ -d /etc/logrotate.d ]] || return 0
  printf '%s\n' "$rule" | write_file_if_changed /etc/logrotate.d/spanel-php-fpm 0644 >/dev/null
}

# Brings the account's master for one PHP version in line with its pool.d:
# stopped and removed when there is no pool left, otherwise written, tested
# and started or reloaded. Returns non-zero when the master is not serving,
# which the caller turns into a fallback to the distro master.
sync_user_php_fpm_master() {
  local ver="$1" user="$2" dir unit dropin_dir uid daemon_reload=0 needs_restart=0
  local pools=()
  dir="$(user_php_fpm_dir "$ver" "$user")"
  unit="$(user_php_fpm_unit "$ver" "$user")"
  dropin_dir="${SYSTEMD_UNIT_DIR}/${unit}.d"
  shopt -s nullglob
  pools=("$dir"/pool.d/*.conf)
  shopt -u nullglob
  if (( ${#pools[@]} == 0 )); then
    systemctl disable --now "$unit" >/dev/null 2>&1 || true
    rm -rf -- "$dir" "$dropin_dir"
    rmdir -- "${SPANEL_PHP_FPM_ROOT}/${ver}" 2>/dev/null || true
    systemctl daemon-reload >/dev/null 2>&1 || true
    return 0
  fi
  [[ -x "${PHP_FPM_SBIN_DIR}/php-fpm${ver}" ]] || return 1
  uid="$(id -u "$user" 2>/dev/null || true)"
  [[ "$uid" =~ ^[0-9]+$ ]] || return 1
  (( uid >= 1000 )) || return 1
  install -d -m 0755 "$dropin_dir"
  if [[ "$(render_user_php_fpm_unit "$ver" | write_file_if_changed "${SYSTEMD_UNIT_DIR}/spanel-php${ver}-fpm@.service" 0644)" == changed ]]; then
    daemon_reload=1
  fi
  if [[ "$(render_user_php_fpm_slice_dropin "$uid" | write_file_if_changed "${dropin_dir}/10-spanel-slice.conf" 0644)" == changed ]]; then
    # Slice= only takes effect on a fresh start.
    daemon_reload=1
    needs_restart=1
  fi
  render_user_php_fpm_conf "$ver" "$user" | write_file_if_changed "${dir}/php-fpm.conf" 0644 >/dev/null
  ensure_php_fpm_logrotate || true
  if (( daemon_reload )); then
    systemctl daemon-reload >/dev/null 2>&1 || true
  fi
  # Test before touching a running master: USR2 with a broken config takes
  # down every site of the account, a refused test takes down none.
  PHP_INI_SCAN_DIR="${PHP_ETC_ROOT}/${ver}/fpm/conf.d" \
    "${PHP_FPM_SBIN_DIR}/php-fpm${ver}" --test --fpm-config "${dir}/php-fpm.conf" >/dev/null 2>&1 || return 1
  if systemctl is-active --quiet "$unit" 2>/dev/null; then
    if (( needs_restart )); then
      systemctl restart "$unit" >/dev/null 2>&1 || return 1
    else
      systemctl reload "$unit" >/dev/null 2>&1 || systemctl restart "$unit" >/dev/null 2>&1 || return 1
    fi
  else
    systemctl enable "$unit" >/dev/null 2>&1 || true
    # restart, not start: it also clears a failed state left by an earlier try.
    systemctl restart "$unit" >/dev/null 2>&1 || return 1
  fi
  systemctl is-active --quiet "$unit" 2>/dev/null
}

# Reloads every running per-account master of one PHP version, for changes
# they share with the distro master: php.ini, conf.d, extensions, binaries.
reload_user_php_fpm_masters() {
  local ver="$1" dir user unit
  for dir in "$SPANEL_PHP_FPM_ROOT/$ver"/*/; do
    [[ -f "${dir}php-fpm.conf" ]] || continue
    user="$(basename "$dir")"
    unit="$(user_php_fpm_unit "$ver" "$user")"
    systemctl is-active --quiet "$unit" 2>/dev/null || continue
    systemctl reload "$unit" >/dev/null 2>&1 || systemctl restart "$unit" >/dev/null 2>&1 || true
  done
  return 0
}

# Reload (or for per-account masters, re-sync) the units serving the pool
# files named on stdin, each once.
reload_php_pool_owners() {
  local f unit ver user seen=" "
  while IFS= read -r f; do
    [[ -n "$f" ]] || continue
    unit="$(php_pool_file_unit "$f")"
    [[ "$seen" == *" ${unit} "* ]] && continue
    seen+="${unit} "
    ver="$(php_pool_file_version "$f")"
    if php_pool_file_is_legacy "$f"; then
      systemctl reload "php${ver}-fpm" 2>/dev/null || true
    else
      user="${unit#spanel-php"${ver}"-fpm@}"
      user="${user%.service}"
      sync_user_php_fpm_master "$ver" "$user" || \
        echo "warning: ${unit} is not running; see journalctl -u ${unit}" >&2
    fi
  done
  return 0
}

# Pools still in the distro pool.d whose site already runs on its account's
# master, once no vhost points at the old socket any more. Until the vhost is
# rewritten the old pool is what serves the site, so it stays.
prune_legacy_php_pools() {
  local refs f name ver user sock versions=" " removed=0
  refs="$(mktemp)"
  cat "$NGINX_CONF_DIR"/*.conf 2>/dev/null | grep -oE "$PHP_FPM_SOCKET_GREP" | sort -u >"$refs" || true
  # No sockets at all means nginx is unconfigured or unreadable, not that no
  # site needs its pool. Same refusal as the orphan cleanup.
  if [[ ! -s "$refs" ]]; then
    rm -f -- "$refs"
    return 0
  fi
  for f in "$PHP_ETC_ROOT"/*/fpm/pool.d/spanel-*.conf; do
    [[ -f "$f" ]] || continue
    name="$(basename "$f" .conf)"
    ver="$(php_pool_file_version "$f")"
    user="$(php_pool_file_user "$f" || true)"
    [[ -n "$user" ]] || continue
    [[ -f "$(user_php_fpm_dir "$ver" "$user")/pool.d/${name}.conf" ]] || continue
    sock="$(php_pool_listen "$f" || true)"
    if [[ -n "$sock" ]] && grep -qxF "$sock" "$refs"; then
      continue
    fi
    rm -f -- "$f"
    echo "retired legacy pool ${name} (PHP ${ver})"
    removed=$((removed + 1))
    [[ "$versions" == *" ${ver} "* ]] || versions+="${ver} "
  done
  rm -f -- "$refs"
  for ver in $versions; do
    systemctl reload "php${ver}-fpm" 2>/dev/null || true
  done
  return 0
}

positive_int_or_default() {
  local value="${1:-}" default="$2" min="${3:-1}" max="${4:-}"
  if [[ ! "$value" =~ ^[0-9]+$ ]]; then
    value="$default"
  fi
  if (( value < min )); then
    value="$min"
  fi
  if [[ -n "$max" ]] && (( value > max )); then
    value="$max"
  fi
  printf '%s\n' "$value"
}

php_fpm_tuning_value() {
  local key="$1" default="$2" value=""
  if [[ -v "$key" ]]; then
    value="${!key}"
  fi
  if [[ -z "$value" ]]; then
    value="$(env_get "$key" 2>/dev/null || true)"
  fi
  printf '%s\n' "${value:-$default}"
}

php_fpm_total_memory_mb() {
  local total
  total="$(awk '/^MemTotal:/ { print int($2 / 1024); exit }' /proc/meminfo 2>/dev/null || true)"
  positive_int_or_default "$total" 1024 256 1048576
}

php_fpm_cpu_count() {
  local count
  count="$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)"
  positive_int_or_default "$count" 1 1 256
}

php_fpm_pool_count() {
  local current_pool="${1:-}" count files
  count="$(php_fpm_unique_pool_count)"
  [[ "$count" =~ ^[0-9]+$ ]] || count=0
  # A pool about to be written counts too - unless it is already on disk in
  # either layout under the same name. Read whole, then matched: `| grep -q`
  # under pipefail turns an early match into a failure.
  files="$(managed_php_pool_files)"
  if [[ -n "$current_pool" && ! -f "$current_pool" && $'\n'"$files"$'\n' != *"/$(basename "$current_pool")"$'\n'* ]]; then
    count=$((count + 1))
  fi
  if (( count < 1 )); then
    count=1
  fi
  printf '%s\n' "$count"
}

calculate_php_fpm_pool_tuning() {
  local current_pool="${1:-}" total_mb php_budget_mb cpu_count pool_count worker_mb
  local global_children pool_children cpu_cap profile_cap forced_children idle_default requests_default
  local active_pool_divisor pool_floor
  total_mb="$(php_fpm_total_memory_mb)"
  cpu_count="$(php_fpm_cpu_count)"
  pool_count="$(php_fpm_pool_count "$current_pool")"
  worker_mb="$(positive_int_or_default "$(php_fpm_tuning_value SPANEL_PHP_FPM_WORKER_MB "$PHP_FPM_DEFAULT_WORKER_MB")" "$PHP_FPM_DEFAULT_WORKER_MB" 32 1024)"
  # Workers come off total RAM, not off RAM minus a reserve for MariaDB and
  # friends. Three separate things already hold this number down: worker_mb
  # bills a worker at 128 MB when a measured WordPress worker is nearer 24 MB
  # RSS, pm=ondemand means a worker exists only while it is serving, and
  # cpu_cap/profile_cap below are what actually bound a small box. Taking a
  # further 20-45% off the top on top of all three left every server about a
  # third short of what it could serve - a 6 GB box was sized at 34 workers
  # when the caps would have allowed 48.
  php_budget_mb="$total_mb"
  if (( php_budget_mb < worker_mb )); then
    php_budget_mb="$worker_mb"
  fi

  global_children=$((php_budget_mb / worker_mb))
  (( global_children >= 1 )) || global_children=1

  active_pool_divisor=1
  while (( active_pool_divisor * active_pool_divisor < pool_count )); do
    active_pool_divisor=$((active_pool_divisor + 1))
  done
  pool_children=$((global_children / active_pool_divisor))
  (( pool_children >= 1 )) || pool_children=1

  cpu_cap=$((cpu_count * 4))
  if (( total_mb >= 3072 )); then
    cpu_cap=$((cpu_count * 6))
  fi
  if (( total_mb >= 8192 )); then
    cpu_cap=$((cpu_count * 8))
  fi
  (( cpu_cap >= 2 )) || cpu_cap=2
  (( cpu_cap <= 96 )) || cpu_cap=96

  if (( total_mb <= 1024 )); then
    pool_floor=1
    profile_cap=4
    idle_default=10
    requests_default=300
  elif (( total_mb <= 2048 )); then
    pool_floor=2
    profile_cap=8
    idle_default=15
    requests_default=400
  elif (( total_mb <= 4096 )); then
    pool_floor=3
    profile_cap=14
    idle_default=20
    requests_default=500
  elif (( total_mb <= 8192 )); then
    pool_floor=4
    profile_cap=24
    idle_default=30
    requests_default=750
  else
    pool_floor=6
    profile_cap=48
    idle_default=45
    requests_default=1000
  fi

  (( pool_children >= pool_floor )) || pool_children="$pool_floor"
  (( pool_children <= cpu_cap )) || pool_children="$cpu_cap"
  (( pool_children <= profile_cap )) || pool_children="$profile_cap"
  forced_children="$(php_fpm_tuning_value SPANEL_PHP_FPM_MAX_CHILDREN "")"
  if [[ -n "$forced_children" ]]; then
    pool_children="$(positive_int_or_default "$forced_children" "$pool_children" 1 512)"
  fi

  PHP_FPM_PM_MODE="ondemand"
  PHP_FPM_MAX_CHILDREN="$pool_children"
  PHP_FPM_PROCESS_IDLE_TIMEOUT="$(positive_int_or_default "$(php_fpm_tuning_value SPANEL_PHP_FPM_IDLE_TIMEOUT "$idle_default")" "$idle_default" 5 300)"
  PHP_FPM_MAX_REQUESTS="$(positive_int_or_default "$(php_fpm_tuning_value SPANEL_PHP_FPM_MAX_REQUESTS "$requests_default")" "$requests_default" 50 10000)"
  PHP_FPM_REQUEST_TERMINATE_TIMEOUT="$(positive_int_or_default "$(php_fpm_tuning_value SPANEL_PHP_FPM_REQUEST_TERMINATE_TIMEOUT "$PHP_FPM_DEFAULT_REQUEST_TERMINATE_TIMEOUT")" "$PHP_FPM_DEFAULT_REQUEST_TERMINATE_TIMEOUT" 30 3600)"
}

php_fpm_set_directive() {
  local file="$1" key="$2" value="$3" key_re
  key_re="${key//./\\.}"
  if grep -Eq "^[;[:space:]]*${key_re}[[:space:]]*=" "$file"; then
    sed -i -E "s|^[;[:space:]]*${key_re}[[:space:]]*=.*|${key} = ${value}|" "$file"
  else
    printf '%s = %s\n' "$key" "$value" >>"$file"
  fi
}

apply_php_fpm_tuning_to_pool_file() {
  local pool_file="$1"
  php_fpm_set_directive "$pool_file" "pm" "$PHP_FPM_PM_MODE"
  php_fpm_set_directive "$pool_file" "pm.max_children" "$PHP_FPM_MAX_CHILDREN"
  php_fpm_set_directive "$pool_file" "pm.process_idle_timeout" "${PHP_FPM_PROCESS_IDLE_TIMEOUT}s"
  php_fpm_set_directive "$pool_file" "pm.max_requests" "$PHP_FPM_MAX_REQUESTS"
  php_fpm_set_directive "$pool_file" "request_terminate_timeout" "${PHP_FPM_REQUEST_TERMINATE_TIMEOUT}s"
}

apply_saved_user_limits_to_pool_file() {
  local pool_file="$1" u_name="$2"
  local limits_file="/etc/spanel/limits/${u_name}.env"
  [[ -f "$limits_file" && -f "$pool_file" ]] || return 0
  local cpu_pct=0 mem_high=0 mem_max=0 tasks_max=0 max_c per_worker_mb max_spare
  cpu_pct="$(awk -F= '$1=="CPU_PCT"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
  mem_high="$(awk -F= '$1=="MEM_HIGH_MB"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
  mem_max="$(awk -F= '$1=="MEM_MAX_MB"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
  tasks_max="$(awk -F= '$1=="TASKS_MAX"{print $2; exit}' "$limits_file" 2>/dev/null || echo 0)"
  [[ "$cpu_pct" =~ ^[0-9]+$ ]] || cpu_pct=0
  [[ "$mem_high" =~ ^[0-9]+$ ]] || mem_high=0
  [[ "$mem_max" =~ ^[0-9]+$ ]] || mem_max=0
  [[ "$tasks_max" =~ ^[0-9]+$ ]] || tasks_max=0

  max_c="${PHP_FPM_MAX_CHILDREN:-8}"
  [[ "$max_c" =~ ^[0-9]+$ ]] || max_c=8
  if (( tasks_max > 0 && tasks_max < max_c * 2 )); then
    max_c=$(( tasks_max / 2 ))
    (( max_c < 2 )) && max_c=2
  fi
  if (( mem_max > 0 )); then
    local mem_cap=$(( mem_max / 64 ))
    (( mem_cap < 2 )) && mem_cap=2
    (( mem_cap < max_c )) && max_c="$mem_cap"
    per_worker_mb=$(( mem_max / 2 ))
    (( per_worker_mb < 128 )) && per_worker_mb=128
    (( per_worker_mb > 1024 )) && per_worker_mb=1024
    php_fpm_set_directive "$pool_file" "php_admin_value[memory_limit]" "${per_worker_mb}M"
  fi
  php_fpm_set_directive "$pool_file" "pm.max_children" "$max_c"
  php_fpm_set_directive "$pool_file" "listen.backlog" "64"
  if (( cpu_pct > 0 || mem_max > 0 || mem_high > 0 || tasks_max > 0 )); then
    max_spare=2
    (( max_c < max_spare )) && max_spare="$max_c"
    php_fpm_set_directive "$pool_file" "pm" "dynamic"
    php_fpm_set_directive "$pool_file" "pm.start_servers" "1"
    php_fpm_set_directive "$pool_file" "pm.min_spare_servers" "1"
    php_fpm_set_directive "$pool_file" "pm.max_spare_servers" "$max_spare"
  fi
}

ensure_php_fpm_cgroup_dropin() {
  local fpm_ver="$1" dropin_dir
  [[ "$fpm_ver" =~ ^[0-9]+\.[0-9]+$ ]] || return 0
  dropin_dir="${SYSTEMD_UNIT_DIR}/php${fpm_ver}-fpm.service.d"
  install -d -m 0755 "$dropin_dir"
  cat >"${dropin_dir}/50-spanel-cgroup.conf" <<'DROPIN'
[Service]
ExecStartPost=-/usr/local/sbin/spanel-helper cgroup-classify-workers
ExecReload=-/usr/local/sbin/spanel-helper cgroup-classify-workers
DROPIN
  chmod 0644 "${dropin_dir}/50-spanel-cgroup.conf"
}

# Whole disk under / ("/dev/sda" for "/dev/sda1"), or nothing when / is not
# on a plain block device (LVM, a container overlay). cgroup IO limits are
# per device, and the panel's limits mean "the disk the sites live on".
tenant_io_base_device() {
  local root_dev base_dev
  root_dev="$(findmnt -no SOURCE / 2>/dev/null | head -n1 || true)"
  if [[ "$root_dev" == /dev/nvme* || "$root_dev" == /dev/mmcblk* ]]; then
    base_dev="$(echo "$root_dev" | sed -E 's/p[0-9]+$//')"
  elif [[ "$root_dev" == /dev/* ]]; then
    base_dev="$(echo "$root_dev" | sed -E 's/[0-9]+$//')"
  else
    base_dev=""
  fi
  [[ -n "$base_dev" && -b "$base_dev" ]] || base_dev=""
  printf '%s\n' "$base_dev"
}

# io.max line for a cgroup: "<maj:min> rbps=.. wbps=.. riops=.. wiops=..",
# MB/s and IOPS from the limits file, 0 meaning no limit ("max").
render_io_max_line() {
  local majmin="$1" r_mbps="${2:-0}" w_mbps="${3:-0}" r_iops="${4:-0}" w_iops="${5:-0}" v
  for v in r_mbps w_mbps r_iops w_iops; do
    [[ "${!v}" =~ ^[0-9]+$ ]] || printf -v "$v" '0'
  done
  [[ "$majmin" =~ ^[0-9]+:[0-9]+$ ]] || return 1
  printf '%s rbps=%s wbps=%s riops=%s wiops=%s\n' "$majmin" \
    "$( (( r_mbps > 0 )) && echo $(( r_mbps * 1048576 )) || echo max )" \
    "$( (( w_mbps > 0 )) && echo $(( w_mbps * 1048576 )) || echo max )" \
    "$( (( r_iops > 0 )) && echo "$r_iops" || echo max )" \
    "$( (( w_iops > 0 )) && echo "$w_iops" || echo max )"
}

# Whether a process with this /proc/<pid>/cgroup content still needs moving
# into user-<uid>.slice/spanel.scope. A process already anywhere inside the
# account's slice - its own PHP-FPM master and workers, an SSH session - is
# under the slice's limits; moving it out of a systemd unit's cgroup would
# only leave systemd with a unit it no longer controls.
tenant_process_needs_scope() {
  local cg_current="$1" uid="$2"
  [[ "$cg_current" == *"spanel-app-"* ]] && return 1
  [[ "$cg_current" == *"/user-${uid}.slice/"* ]] && return 1
  return 0
}

# What still runs outside the account's slice gets moved in after the fact:
# pools left on the distro php-fpm master, cron jobs (cron.service), anything
# started by root on the account's behalf. PHP served by the per-account
# masters never needs this - it starts inside the slice.
classify_all_tenant_workers() {
  [[ -d /sys/fs/cgroup/user.slice ]] || return 0
  echo "+cpu +memory +io +pids" >/sys/fs/cgroup/user.slice/cgroup.subtree_control 2>/dev/null || true
  local pid uid uname comm slice_unit cg_slice cg_scope cg_current limits_file io_dev io_majmin io_line
  local cpu_pct mem_high mem_max tasks_max io_r io_w iops_r iops_w
  local prepared=" "
  io_dev="$(tenant_io_base_device)"
  io_majmin=""
  if [[ -n "$io_dev" ]]; then
    io_majmin="$(lsblk -dno MAJ:MIN "$io_dev" 2>/dev/null | tr -d '[:space:]' || true)"
  fi
  while read -r pid uid uname comm; do
    [[ "$pid" =~ ^[0-9]+$ && "$uid" =~ ^[0-9]+$ ]] || continue
    (( uid >= 1000 && uid < 65000 )) || continue
    [[ "$uname" == "spanel" ]] && continue
    limits_file="/etc/spanel/limits/${uname}.env"
    if [[ ! -f "$limits_file" ]]; then
      case "$comm" in
        php-fpm*|php*|lsphp*) ;;
        *) continue ;;
      esac
    fi
    cg_current="$(cat "/proc/${pid}/cgroup" 2>/dev/null || true)"
    tenant_process_needs_scope "$cg_current" "$uid" || continue
    slice_unit="user-${uid}.slice"
    cg_slice="${CGROUP_ROOT}/user.slice/${slice_unit}"
    cg_scope="${cg_slice}/spanel.scope"
    # Limits are written once per account per scan, not once per process.
    if [[ "$prepared" != *" ${uid} "* ]]; then
      prepared+="${uid} "
      ensure_tenant_cgroup_scope "$uname" "$uid" "$io_majmin" || true
    fi
    if [[ -w "${cg_scope}/cgroup.procs" ]]; then
      echo "$pid" >"${cg_scope}/cgroup.procs" 2>/dev/null || true
    fi
  done < <(ps -eo pid=,uid=,user:32=,comm= 2>/dev/null || true)
}

# The distro masters only need the classify hook while they still serve a
# tenant pool; the per-account masters start in the slice on their own.
legacy_php_pool_versions() {
  local f ver versions=" "
  for f in "$PHP_ETC_ROOT"/*/fpm/pool.d/spanel-*.conf; do
    [[ -f "$f" ]] || continue
    ver="$(php_pool_file_version "$f")"
    [[ "$versions" == *" ${ver} "* ]] || versions+="${ver} "
  done
  printf '%s\n' "$versions"
}

retune_php_fpm_pools() {
  local pool_file php_version pool_user count=0 files
  files="$(managed_php_pool_files)"
  while IFS= read -r pool_file; do
    [[ -n "$pool_file" && -f "$pool_file" ]] || continue
    calculate_php_fpm_pool_tuning "$pool_file"
    apply_php_fpm_tuning_to_pool_file "$pool_file"
    pool_user="$(php_pool_file_user "$pool_file" || true)"
    if [[ -n "$pool_user" ]]; then
      ensure_php_runtime_dirs "$pool_user"
      apply_saved_user_limits_to_pool_file "$pool_file" "$pool_user"
      usermod -aG "$pool_user" www-data 2>/dev/null || true
    fi
    count=$((count + 1))
  done <<<"$files"
  for php_version in $(legacy_php_pool_versions); do
    ensure_php_fpm_cgroup_dropin "$php_version"
  done
  reload_php_pool_owners <<<"$files"
  # Boot runs this too, which makes it the place a pool left behind by an
  # interrupted move is finally retired.
  prune_legacy_php_pools >/dev/null || true
  classify_all_tenant_workers
  echo "Retuned ${count} SPanel PHP-FPM pool(s)."
}
