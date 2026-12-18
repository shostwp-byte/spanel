# shellcheck shell=bash
# SPanel helper module: Let's Encrypt, manual SSL & Cloudflare DNS wildcard certs.
# Sourced exclusively by spanel-helper via HELPER_ALLOWED_MODULES.

# [Extracted to helper.d/40-firewall.sh]

write_ssl_auto_renew_timer() {
  cat >/etc/systemd/system/spanel-ssl-auto-renew.service <<SERVICE
[Unit]
Description=Renew SPanel SSL certificates that expire within 10 days
After=network-online.target
Wants=network-online.target

[Service]
Type=oneshot
Environment=SUDO_USER=spanel
ExecStart=/usr/local/sbin/spanel-helper certbot-renew-soon 10
SERVICE
  cat >/etc/systemd/system/spanel-ssl-auto-renew.timer <<TIMER
[Unit]
Description=Check SPanel SSL certificates daily

[Timer]
OnCalendar=*-*-* 01:30:00
Persistent=true

[Install]
WantedBy=timers.target
TIMER
  systemctl daemon-reload
  systemctl enable --now spanel-ssl-auto-renew.timer >/dev/null 2>&1 || true
}

copy_panel_live_certificate() {
  local domain="$1"
  [[ -n "$domain" ]] || return 0
  [[ -f "/etc/letsencrypt/live/${domain}/fullchain.pem" && -f "/etc/letsencrypt/live/${domain}/privkey.pem" ]] || return 0
  install -d -o root -g spanel -m 0750 /etc/spanel
  install -m 0640 -o root -g spanel "/etc/letsencrypt/live/${domain}/fullchain.pem" /etc/spanel/panel-fullchain.pem
  install -m 0640 -o root -g spanel "/etc/letsencrypt/live/${domain}/privkey.pem" /etc/spanel/panel-privkey.pem
  if [[ -f "$ENV_FILE" ]]; then
    env_set PANEL_SSL_CERT "/etc/spanel/panel-fullchain.pem"
    env_set PANEL_SSL_KEY "/etc/spanel/panel-privkey.pem"
  fi
}

install_manual_ssl() {
  local domain="$1" base tmpdir
  require_domain "$domain"
  base="/etc/nginx/spanel/ssl/sites/${domain}"
  tmpdir="$(mktemp -d /tmp/spanel-manual-ssl.XXXXXX)"
  trap 'rm -rf "$tmpdir"' RETURN
  local payload_file="$tmpdir/payload.json"
  cat >"$payload_file"
  python3 - "$tmpdir" "$payload_file" <<'PY'
import json
import pathlib
import sys

tmpdir = pathlib.Path(sys.argv[1])
payload_file = pathlib.Path(sys.argv[2])
data = json.loads(payload_file.read_text(encoding="utf-8"))
parts = {
    "cert.crt": data.get("certificate", ""),
    "privkey.key": data.get("private_key", ""),
}
ca_bundle = data.get("ca_bundle", "")
if ca_bundle:
    parts["ca.crt"] = ca_bundle
for name, content in parts.items():
    if not content or "\x00" in content:
        raise SystemExit(f"invalid {name}")
    (tmpdir / name).write_text(content, encoding="utf-8")
PY
  install -d -o root -g spanel -m 0750 "$base"
  install -m 0640 -o root -g spanel "$tmpdir/cert.crt" "$base/cert.crt"
  install -m 0640 -o root -g spanel "$tmpdir/privkey.key" "$base/privkey.key"
  if [[ -f "$tmpdir/ca.crt" ]]; then
    install -m 0640 -o root -g spanel "$tmpdir/ca.crt" "$base/ca.crt"
    cat "$tmpdir/cert.crt" "$tmpdir/ca.crt" >"$tmpdir/fullchain.crt"
    install -m 0640 -o root -g spanel "$tmpdir/fullchain.crt" "$base/fullchain.crt"
  else
    rm -f "$base/ca.crt"
    install -m 0640 -o root -g spanel "$tmpdir/cert.crt" "$base/fullchain.crt"
  fi
  echo "Manual SSL installed for ${domain}"
}

remove_manual_ssl() {
  local domain="$1" base
  require_domain "$domain"
  base="/etc/nginx/spanel/ssl/sites/${domain}"
  rm -f "$base/cert.crt" "$base/privkey.key" "$base/ca.crt" "$base/fullchain.crt"
  rmdir "$base" 2>/dev/null || true
  echo "Manual SSL removed for ${domain}"
}

install_certbot_dns_cloudflare() {
  export DEBIAN_FRONTEND=noninteractive
  if pkg_installed python3-certbot-dns-cloudflare; then
    echo "certbot dns-cloudflare plugin already installed"
    return 0
  fi
  apt-get update --allow-releaseinfo-change
  apt-get install -y python3-certbot-dns-cloudflare
  echo "certbot dns-cloudflare plugin installed"
}

cloudflare_ssl_issue() {
  # Zone comes from argv (validated); the literal "*." is built here, never
  # taken from the caller. The token arrives on stdin so it never lands in a
  # process list or the sudo log.
  local zone="$1" email="${2:-}" ini token args
  require_domain "$zone"
  [[ -n "$email" ]] && require_email "$email"
  command -v certbot >/dev/null 2>&1 || deny "certbot is not installed"
  pkg_installed python3-certbot-dns-cloudflare \
    || deny "certbot dns-cloudflare plugin is not installed (run certbot-dns-cloudflare-install)"
  token="$(cat)"
  [[ "$token" =~ ^[A-Za-z0-9_.~-]{20,200}$ ]] || deny "cloudflare API token is missing or malformed"
  install -d -o root -g root -m 0700 /etc/spanel /etc/spanel/cloudflare
  ini="/etc/spanel/cloudflare/${zone}.ini"
  ( umask 077; printf 'dns_cloudflare_api_token = %s\n' "$token" >"$ini" )
  chown root:root "$ini"; chmod 0600 "$ini"
  args=(certonly --dns-cloudflare --dns-cloudflare-credentials "$ini"
    --dns-cloudflare-propagation-seconds 30 --cert-name "$zone"
    -d "$zone" -d "*.${zone}" --non-interactive --agree-tos --keep-until-expiring)
  if [[ -n "$email" ]]; then
    args+=(--email "$email")
  else
    args+=(--register-unsafely-without-email)
  fi
  certbot "${args[@]}"
  # The panel may be reachable on this zone now, and renewals must keep the
  # per-hostname copies fresh.
  install_sni_renewal_hook
  sync_panel_sni_certificates >/dev/null
  echo "Wildcard certificate ready: ${zone} and *.${zone}"
}

ssl_cert_info() {
  # Read-only: the panel runs as 'spanel' and cannot open /etc/letsencrypt/live,
  # so it asks the helper for a borrowed certificate's expiry and names.
  local name="$1" cert not_after sans
  require_domain "$name"
  if [[ -f "/etc/letsencrypt/live/${name}/cert.pem" ]]; then
    cert="/etc/letsencrypt/live/${name}/cert.pem"
  elif [[ -f "/etc/nginx/spanel/ssl/sites/${name}/cert.crt" ]]; then
    cert="/etc/nginx/spanel/ssl/sites/${name}/cert.crt"
  else
    deny "no certificate on this server for ${name}"
  fi
  not_after="$(openssl x509 -enddate -noout -in "$cert" 2>/dev/null | cut -d= -f2- || true)"
  sans="$( { openssl x509 -ext subjectAltName -noout -in "$cert" 2>/dev/null || true; } \
    | grep -oE 'DNS:[^,]+' | sed 's/DNS://g;s/ //g' | paste -sd, - || true)"
  if [[ -z "$sans" ]]; then
    sans="$( { openssl x509 -subject -noout -in "$cert" 2>/dev/null || true; } \
      | grep -oE 'CN ?= ?[^,/]+' | sed -E 's/CN ?= ?//' || true)"
  fi
  printf 'not_after=%s\n' "$not_after"
  printf 'sans=%s\n' "$sans"
}

delete_ssl_cert() {
  # A website that is gone should take its certificate with it. Left behind,
  # the renewal config still wakes certbot.timer twice a day and starts failing
  # the moment the domain stops pointing here - which is how a deleted site
  # turns into a permanently failed unit nobody can explain.
  local name="$1" panel_domain removed=0
  require_domain "$name"
  # The panel serves :2222 on a certificate that may well belong to a hosted
  # domain (panel-ssl-use-domain). Deleting that one drops every admin onto a
  # browser warning at the next login, so refuse even when asked directly.
  panel_domain="$(env_get PANEL_DOMAIN)"
  if [[ -n "$panel_domain" && "$panel_domain" == "$name" ]]; then
    deny "refusing to delete ${name}: the panel is served on this certificate"
  fi
  if [[ -d "/etc/letsencrypt/live/${name}" || -f "/etc/letsencrypt/renewal/${name}.conf" ]]; then
    certbot delete --cert-name "$name" --non-interactive >/dev/null 2>&1 \
      || deny "certbot could not delete the certificate for ${name}"
    echo "Deleted Let's Encrypt certificate ${name}"
    removed=1
  fi
  if [[ -d "/etc/nginx/spanel/ssl/sites/${name}" ]]; then
    remove_manual_ssl "$name" >/dev/null
    echo "Removed uploaded certificate for ${name}"
    removed=1
  fi
  [[ "$removed" -eq 1 ]] || echo "No certificate on this server for ${name}"
  # Stop answering for the domain on :2222 as well; the sync drops SNI copies
  # whose source certificate no longer exists.
  sync_panel_sni_certificates >/dev/null
}

renew_ssl_soon() {
  local days="${1:-10}" seconds cert cert_name checked=0 renewed=0 panel_domain
  [[ "$days" =~ ^[0-9]+$ && "$days" -ge 1 && "$days" -le 30 ]] || deny "usage: certbot-renew-soon [1-30 days]"
  write_ssl_auto_renew_timer
  if ! command -v certbot >/dev/null 2>&1; then
    echo "certbot is not installed"
    return 0
  fi
  seconds=$((days * 86400))
  shopt -s nullglob
  for cert in /etc/letsencrypt/live/*/cert.pem; do
    [[ -f "$cert" ]] || continue
    cert_name="$(basename "$(dirname "$cert")")"
    [[ "$cert_name" == "README" ]] && continue
    checked=$((checked + 1))
    if ! openssl x509 -checkend "$seconds" -noout -in "$cert" >/dev/null 2>&1; then
      echo "Renewing certificate: ${cert_name}"
      if certbot renew --cert-name "$cert_name" --quiet --force-renewal \
        --deploy-hook "systemctl reload nginx || true; systemctl restart spanel-api || true"; then
        renewed=$((renewed + 1))
      else
        echo "WARNING: could not renew ${cert_name}" >&2
      fi
    fi
  done
  shopt -u nullglob
  panel_domain="$(env_get PANEL_DOMAIN)"
  copy_panel_live_certificate "$panel_domain"
  if [[ "$renewed" -gt 0 ]]; then
    systemctl reload nginx >/dev/null 2>&1 || true
    systemctl restart spanel-api >/dev/null 2>&1 || true
  fi
  echo "SSL auto-renew checked ${checked} certificate(s); renewed ${renewed} certificate(s) within ${days} day(s)."
}
