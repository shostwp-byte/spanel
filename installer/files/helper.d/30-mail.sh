# shellcheck shell=bash
# Module: /usr/local/lib/spanel-helper.d/30-mail.sh
# Sourced strictly via spanel-helper's allowlisted module loader.

# ---- Email (Exim + Dovecot + webmail, optional) --------------------------------
# The same design as OPanel's Email addon. Exim receives and sends, Dovecot
# stores mail and serves IMAP/POP3, Rspamd (with an Unbound resolver of its
# own) filters spam, and the SPanel webmail runs behind nginx on port 2096. A
# mailbox lives in its owner's home, /home/<user>/mail/<domain>/<name>, so it
# counts toward the account's disk space and goes into its backups.
#
# The panel owns the state: mail-configure takes the server-wide settings and
# the relays, mail-sync the domains, mailboxes, forwarders and relay routes.
# Nothing here is edited by hand.
#
# Turning the addon off stops the three services and closes the ports. The
# mail, the mailbox list, the DKIM keys and the packages all stay.

MAIL_EXIM_CONF="/etc/exim4/exim4.conf"
MAIL_EXIM_DIR="/etc/exim4/spanel"
MAIL_DOVECOT_CONF="/etc/dovecot/dovecot.conf"
MAIL_DOVECOT_DIR="/etc/dovecot/spanel"
MAIL_TLS_DIR="/etc/spanel-mail-tls"
MAIL_TLS_SCRIPT="/usr/local/sbin/spanel-mail-tls"
MAIL_INSTALL_LOG="/var/log/spanel-mail-install.log"
MAIL_MARKER="# Managed by SPanel (Email addon)."
WEBMAIL_HOME="/opt/SPanel-webmail"
WEBMAIL_BUNDLED_DIR="/usr/local/lib/spanel/webmail"
WEBMAIL_ENV="/etc/SPanel-webmail.env"
WEBMAIL_UNIT="/etc/systemd/system/spanel-webmail.service"
WEBMAIL_PORT="8096"
WEBMAIL_PUBLIC_PORT="2096"
WEBMAIL_IMAP_HOST="127.0.0.96"
WEBMAIL_IMAP_PORT="14143"
WEBMAIL_LO_CHAIN="SPANEL_WEBMAIL_LO"
WEBMAIL_NGINX="/etc/nginx/conf.d/00-spanel-webmail.conf"
WEBMAIL_SSO_KEY_FILE="/etc/spanel/webmail-sso.key"
WEBMAIL_MASTER_USER="spanel-webmail"
# Rspamd, the spam filter. The panel reads its history through the controller
# on loopback with the key in MAIL_RSPAMD_KEY_FILE (root:spanel 0640).
MAIL_RSPAMD_LOCAL="/etc/rspamd/local.d"
MAIL_RSPAMD_OVERRIDE="/etc/rspamd/override.d"
MAIL_RSPAMD_KEY_FILE="/etc/spanel/rspamd-controller.key"
MAIL_RSPAMD_REDIS_DB="14"
MAIL_SIEVE_DIR="/etc/dovecot/spanel-sieve"
# What mail-configure last saved (relay passwords apart), root only.
MAIL_SETTINGS_FILE="/etc/exim4/spanel/settings.json"
MAIL_UNBOUND_PORT="5335"
MAIL_UNBOUND_CONF="/etc/unbound/unbound.conf.d/spanel-mail.conf"
# Renders and checks what the Email commands below write (installer/files/
# spanel_mailtool.py, installed root-owned by install.sh and update.sh).
MAIL_TOOL_DIR="/usr/local/lib/spanel"
MAIL_TOOL="${MAIL_TOOL_DIR}/spanel_mailtool.py"
# A mailbox's autoresponder, written by mail-sync into the mailbox's home.
MAIL_VACATION_SCRIPT="spanel-vacation.sieve"
# Messages moved in and out of Junk wait here for Rspamd to learn them.
MAIL_LEARN_SPOOL="/var/spool/spanel-learn"
MAIL_QUOTA_WARNING="${MAIL_TOOL_DIR}/mail-quota-warning"

mail_port_taken() {
  # "<port> (<program>)" for each mail port some other program already holds.
  local port owner wm_imap_port="${WEBMAIL_IMAP_PORT:-14143}"
  for port in 25 465 587 143 993 110 995 "$wm_imap_port" "$WEBMAIL_PUBLIC_PORT" "$WEBMAIL_PORT"; do
    owner="$(ss -H -lntp "sport = :${port}" 2>/dev/null | grep -o 'users:(("[^"]*"' | head -n1 | sed 's/^users:(("//; s/"$//' || true)"
    [[ -n "$owner" ]] || continue
    case "${port}:${owner}" in
      25:exim4|465:exim4|587:exim4|143:dovecot|993:dovecot|110:dovecot|995:dovecot|"${wm_imap_port}:dovecot") continue ;;
      "${WEBMAIL_PUBLIC_PORT}:nginx") continue ;;
      "${WEBMAIL_PORT}:python"*) systemctl is-active --quiet spanel-webmail && continue ;;
    esac
    printf '%s (%s) ' "$port" "$owner"
  done
}

mail_install_packages() {
  local missing=() pkg
  for pkg in exim4-daemon-heavy dovecot-core dovecot-imapd dovecot-pop3d dovecot-lmtpd dovecot-sieve rspamd unbound dns-root-data git python3-venv python3-pip; do
    pkg_installed "$pkg" || missing+=("$pkg")
  done
  [[ ${#missing[@]} -gt 0 ]] || return 0
  export DEBIAN_FRONTEND=noninteractive
  # Keep apt from starting Exim, Dovecot, Rspamd and Unbound on their stock
  # settings while they install: this addon writes their configuration before
  # any runs, and a stock Unbound would take port 53 from PowerDNS.
  local policy="/usr/sbin/policy-rc.d" saved="" status=0
  if [[ -e "$policy" ]]; then
    saved="${policy}.spanel-mail"
    mv -f "$policy" "$saved"
  fi
  printf '#!/bin/sh\nexit 101\n' >"$policy"
  chmod 0755 "$policy"
  apt-get update --allow-releaseinfo-change >>"$MAIL_INSTALL_LOG" 2>&1 || true
  apt-get install -y --no-install-recommends "${missing[@]}" >>"$MAIL_INSTALL_LOG" 2>&1 || status=$?
  rm -f "$policy"
  if [[ -n "$saved" ]]; then
    mv -f "$saved" "$policy"
  fi
  [[ $status -eq 0 ]] || deny "could not install Exim, Dovecot and Rspamd (apt-get exited ${status}; see ${MAIL_INSTALL_LOG})"
}

mail_write_tls_script() {
  cat >"$MAIL_TLS_SCRIPT" <<'SCRIPT'
#!/usr/bin/env bash
# Installed by SPanel (Email addon). Copies the panel's certificate to where
# Exim, Dovecot and the webmail port read it, then the certificates of the
# mail domains' own hosts (mail.<domain>, answered by SNI), and reloads what
# needs it when anything changed. Also certbot's deploy hook for those.
set -euo pipefail
env_file="/opt/spanel/backend/.env"
tls_dir="/etc/spanel-mail-tls"
value() { sed -nE "s/^$1=//p" "$env_file" 2>/dev/null | tail -n1 | tr -d '"'; }
reload=no
status=0
cert="$(value PANEL_SSL_CERT)"
key="$(value PANEL_SSL_KEY)"
if [[ "$cert" != /* || "$key" != /* || ! -f "$cert" || ! -f "$key" ]]; then
  echo "spanel-mail-tls: the panel has no certificate configured" >&2
  status=1
elif cmp -s "$cert" "$tls_dir/fullchain.pem" && cmp -s "$key" "$tls_dir/privkey.pem"; then
  :
else
  # The panel replaces the certificate and then the key. Caught between the
  # two, the pair does not match: wait for the key rather than break TLS.
  cert_pub="$(openssl x509 -in "$cert" -noout -pubkey 2>/dev/null || true)"
  key_pub="$(openssl pkey -in "$key" -pubout 2>/dev/null || true)"
  if [[ -z "$cert_pub" || "$cert_pub" != "$key_pub" ]]; then
    echo "spanel-mail-tls: certificate and key do not match yet; leaving the current pair" >&2
  else
    install -d -o root -g Debian-exim -m 0750 "$tls_dir"
    install -m 0640 -o root -g Debian-exim "$cert" "$tls_dir/fullchain.pem.new"
    install -m 0640 -o root -g Debian-exim "$key" "$tls_dir/privkey.pem.new"
    mv -f "$tls_dir/fullchain.pem.new" "$tls_dir/fullchain.pem"
    mv -f "$tls_dir/privkey.pem.new" "$tls_dir/privkey.pem"
    echo "spanel-mail-tls: now using ${cert}"
    reload=yes
  fi
fi
# The mail domains' own certificates (mail-hosts-apply registers them).
if [[ -f /etc/exim4/spanel/tls_hosts && -f /usr/local/lib/spanel/spanel_mailtool.py ]]; then
  sni="$(python3 -I /usr/local/lib/spanel/spanel_mailtool.py sni-apply /etc/exim4/spanel/tls_hosts \
    /etc/letsencrypt/live "$tls_dir" /etc/exim4/spanel /etc/dovecot/spanel/sni.conf || echo failed)"
  if [[ "$sni" == "changed" ]]; then reload=yes; fi
fi
# Exim reads the files for each connection; Dovecot and nginx need a reload.
if [[ "$reload" == "yes" ]]; then
  if systemctl is-active --quiet dovecot; then systemctl reload dovecot || true; fi
  if systemctl is-active --quiet nginx && nginx -t >/dev/null 2>&1; then systemctl reload nginx || true; fi
fi
exit "$status"
SCRIPT
  chmod 0755 "$MAIL_TLS_SCRIPT"

  cat >/etc/systemd/system/spanel-mail-tls.service <<UNIT
[Unit]
Description=SPanel: give Exim, Dovecot and the webmail the panel's certificate
# The panel's .env changes for many reasons; each is a cheap no-op here, and a
# burst of them must not trip the start limit and stop the watching.
StartLimitIntervalSec=0

[Service]
Type=oneshot
ExecStart=${MAIL_TLS_SCRIPT}
UNIT
  cat >/etc/systemd/system/spanel-mail-tls.path <<'UNIT'
[Unit]
Description=SPanel: watch the panel's certificate for the mail services

[Path]
PathChanged=/etc/spanel/panel-fullchain.pem
PathChanged=/etc/spanel/panel-privkey.pem
PathChanged=/etc/spanel/panel-selfsigned-fullchain.pem
PathChanged=/opt/spanel/backend/.env
Unit=spanel-mail-tls.service

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
}

mail_write_settings_default() {
  # What mail-configure last saved, without the relay passwords. Made on the
  # first install; mail_write_exim_conf reads it, so a reinstall keeps the
  # administrator's limits, relays and spam settings.
  local hostname="$1"
  install -d -o root -g Debian-exim -m 0750 "$MAIL_EXIM_DIR"
  python3 - "$MAIL_SETTINGS_FILE" "$hostname" <<'PY'
import json
import os
import sys

path, hostname = sys.argv[1:3]
try:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
except (OSError, ValueError):
    data = {}
if not isinstance(data, dict):
    data = {}
data["hostname"] = hostname
fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w", encoding="utf-8") as handle:
    json.dump(data, handle, indent=2, sort_keys=True)
os.replace(path + ".new", path)
PY
}

mail_write_exim_conf() {
  # The whole of Exim's configuration, from the settings mail-configure saved:
  # rate limits, message size, the spam filter, the relays. Which domains,
  # mailboxes, forwarders and routes exist is in the maps mail-sync writes.
  local tmp
  tmp="$(mktemp "${MAIL_EXIM_CONF}.XXXXXX")"
  [[ -f "$MAIL_TOOL" ]] || deny "${MAIL_TOOL} is missing - run the SPanel update again"
  python3 - "$MAIL_SETTINGS_FILE" "$MAIL_EXIM_DIR" "$MAIL_TLS_DIR" "$tmp" "$MAIL_TOOL_DIR" <<'PY' || { rm -f "$tmp"; deny "could not write the Exim configuration"; }
import json
import sys

settings_path, M, tls_dir, out_path, tool_dir = sys.argv[1:6]
try:
    with open(settings_path, encoding="utf-8") as handle:
        raw = json.load(handle)
except (OSError, ValueError):
    raw = {}
raw = raw if isinstance(raw, dict) else {}


def whole(key, low, high, fallback):
    try:
        value = int(raw.get(key, fallback))
    except (TypeError, ValueError):
        return fallback
    return value if low <= value <= high else fallback


host = str(raw.get("hostname") or "localhost.localdomain")
auth_rate = whole("auth_rate_per_hour", 0, 100000, 300)
local_rate = whole("local_rate_per_hour", 0, 100000, 300)
domain_rate = whole("domain_rate_per_hour", 0, 100000, 500)
max_mb = whole("max_message_mb", 1, 200, 50)
spam = raw.get("spam_enabled", True) is not False

# The domain a message is sent for: the one it is DKIM-signed for, else the
# envelope sender's. The relay is chosen by it.
SEND = "${if def:acl_m_dkim{$acl_m_dkim}{${lc:$sender_address_domain}}}"
# dkim_domains maps a domain to its signing key's file (dkim/<value>.pem),
# dkim_selectors to the selector that key is published under: the two change
# together when a DKIM rotation switches keys (mail-sync).
DKIM = r"""  dkim_domain = ${lookup{$acl_m_dkim}lsearch{@@M@@/dkim_domains}{$acl_m_dkim}{}}
  dkim_selector = ${lookup{$acl_m_dkim}lsearch{@@M@@/dkim_selectors}{$value}{spanel}}
  dkim_private_key = ${lookup{$acl_m_dkim}lsearch{@@M@@/dkim_domains}{@@M@@/dkim/$value.pem}{0}}
  dkim_canon = relaxed
  dkim_strict = false
"""
# A relay's login: relay_auth names the relay for the host Exim is talking to,
# relay_credentials holds its user name and password base64-encoded, so no
# character in them needs escaping. The client_send lists use ";" because ":"
# is inside the expansion; a literal ^ is doubled for PLAIN.
CRED = r"${sg{${base64d:${lookup{${lookup{$host}lsearch{@@M@@/relay_auth}{$value}{none}}.@@PART@@}lsearch{@@M@@/relay_credentials}}}}{\N\^\N}{^^}}"
USER, PASS = CRED.replace("@@PART@@", "user"), CRED.replace("@@PART@@", "pass")

conf = r"""# Managed by SPanel (Email addon). Rewritten whenever the mail settings change:
# change them in the panel, not here. Domains, mailboxes, forwarders and relay
# routes are the maps in @@M@@, written by mail-sync.

primary_hostname = @@HOST@@
qualify_domain = @@HOST@@
smtp_banner = $smtp_active_hostname ESMTP

domainlist local_domains = @ : localhost : localhost.localdomain
domainlist virtual_domains = lsearch;@@M@@/domains
domainlist relay_to_domains =
hostlist   relay_from_hosts = <; 127.0.0.1 ; ::1

acl_smtp_mail = acl_check_mail
acl_smtp_rcpt = acl_check_rcpt
acl_smtp_data = acl_check_data
acl_not_smtp = acl_check_not_smtp

spamd_address = 127.0.0.1 11333 variant=rspamd

daemon_smtp_ports = 25 : 465 : 587
tls_on_connect_ports = 465
tls_advertise_hosts = *
# A client that asks for mail.<domain> by SNI gets that domain's own
# certificate (tls_certs and tls_keys, written by spanel-mail-tls); anyone
# else the panel's. A lookup, never a path built from what the client sent.
tls_certificate = ${lookup{${lc:$tls_in_sni}}lsearch{@@M@@/tls_certs}{$value}{@@TLS@@/fullchain.pem}}
tls_privatekey = ${lookup{${lc:$tls_in_sni}}lsearch{@@M@@/tls_keys}{$value}{@@TLS@@/privkey.pem}}

never_users = root
host_lookup =
message_size_limit = @@MAXMB@@M
smtp_accept_max = 100
smtp_accept_max_per_host = 20
ignore_bounce_errors_after = 2d
timeout_frozen_after = 7d
# PHP's mail() may set its own envelope sender (-f). A message is only ever
# signed for a domain of the calling account - see acl_check_not_smtp.
untrusted_set_sender = *
local_from_check = false
log_file_path = /var/log/exim4/%slog
log_selector = +smtp_protocol_error +smtp_syntax_error +tls_cipher +tls_sni +incoming_port +outgoing_port
spool_directory = /var/spool/exim4
keep_environment =
add_environment = <; PATH=/bin:/usr/bin

begin acl

acl_check_mail:
  deny    message = A HELO or EHLO greeting is required
          condition = ${if def:sender_helo_name {no}{yes}}
  # A signed-in mailbox sends only as an address at one of its account's
  # domains, so one customer cannot send - or have signed - mail as another.
  deny    message = This mailbox cannot send as <$sender_address>
          authenticated = *
          !condition = ${if inlisti{${lc:$sender_address_domain}}{${lookup{${lc:$authenticated_id}}lsearch{@@M@@/senders}{$value}{}}}}
  accept

acl_check_rcpt:
  accept  hosts = :
          control = dkim_disable_verify

  deny    message = Restricted characters in address
          domains = +local_domains : +virtual_domains
          local_parts = ^[.] : ^.*[@%!/|]

  deny    message = Restricted characters in address
          domains = ! +local_domains : ! +virtual_domains
          local_parts = ^[./|] : ^.*[@%!] : ^.*/\\.\\./
@@AUTHRATE@@
  accept  authenticated = *
          control = submission/sender_retain
          control = dkim_disable_verify

  # The submission ports are for signed-in mail apps only.
  deny    message = Authentication required
          condition = ${if or{{eq{$received_port}{587}}{eq{$received_port}{465}}}}

  # Anyone else - loopback included - only reaches mailboxes here.
  require message = Relay not permitted
          domains = +local_domains : +virtual_domains

  require verify = recipient

  accept

acl_check_data:
@@HOLD@@
  # The From: address must be on one of the account's domains too; a message
  # that passes is DKIM-signed for that domain on its way out.
  deny    message = The From address is not one of your mail domains
          authenticated = *
          !condition = ${if inlisti{${lc:${domain:$h_from:}}}{${lookup{${lc:$authenticated_id}}lsearch{@@M@@/senders}{$value}{}}}}
  accept  authenticated = *
          set acl_m_dkim = ${lc:${domain:$h_from:}}
@@SPAM@@
  accept

acl_check_not_smtp:
  # Mail from a website's PHP (sendmail): limited per Linux user, and signed
  # only for a domain the calling account owns.
@@LOCALRATE@@
  warn    condition = ${if inlisti{${lc:${domain:$h_from:}}}{${lookup{$sender_ident}lsearch{@@M@@/local_senders}{$value}{}}}}
          set acl_m_dkim = ${lc:${domain:$h_from:}}
  accept

begin routers

# Outgoing relays (smarthosts). relay_routes maps a sending domain to a relay,
# "*" to the server's default relay and "direct" to delivery without one;
# relay_hosts and relay_transports say where each relay is and how to reach it.
relay:
  driver = manualroute
  domains = ! +local_domains : ! +virtual_domains
  condition = ${if !eq{${lookup{@@SEND@@}lsearch*{@@M@@/relay_routes}{$value}{direct}}}{direct}}
  address_data = ${lookup{@@SEND@@}lsearch*{@@M@@/relay_routes}}
  route_data = ${lookup{$address_data}lsearch{@@M@@/relay_hosts}}
  transport = ${lookup{$address_data}lsearch{@@M@@/relay_transports}{$value}{relay_smtp}}
  host_find_failed = defer
  same_domain_copy_routing = yes
  no_more

dnslookup:
  driver = dnslookup
  domains = ! +local_domains : ! +virtual_domains
  transport = remote_smtp
  ignore_target_hosts = <; 0.0.0.0 ; 127.0.0.0/8 ; ::1
  no_more

# Forwarders. An address that is also a mailbox lists itself among the
# targets; Exim hands an address redirected to itself on to the next router,
# which delivers the copy.
virtual_forward:
  driver = redirect
  domains = +virtual_domains
  data = ${lookup{${lc:$local_part@$domain}}lsearch{@@M@@/aliases}}
  forbid_file
  forbid_pipe
  allow_fail
  allow_defer

virtual_mailbox:
  driver = accept
  domains = +virtual_domains
  local_part_suffix = +*
  local_part_suffix_optional
  condition = ${lookup{${lc:$local_part}@${lc:$domain}}lsearch{@@M@@/mailboxes}{yes}{no}}
  transport = dovecot_lmtp

virtual_catchall:
  driver = redirect
  domains = +virtual_domains
  data = ${lookup{${lc:$domain}}lsearch{@@M@@/catchall}}
  forbid_file
  forbid_pipe

virtual_unknown:
  driver = redirect
  domains = +virtual_domains
  allow_fail
  data = :fail: No such mailbox here

system_aliases:
  driver = redirect
  domains = +local_domains
  allow_fail
  allow_defer
  data = ${lookup{$local_part}lsearch{/etc/aliases}}
  forbid_file
  forbid_pipe

root_mail:
  driver = accept
  domains = +local_domains
  local_parts = root
  transport = root_spool

local_user:
  driver = accept
  domains = +local_domains
  check_local_user
  transport = local_spool
  cannot_route_message = Unknown user

begin transports

remote_smtp:
  driver = smtp
  helo_data = @@HOST@@
@@DKIM@@
# One transport for each way of reaching a relay. A relay with a login is in
# relay_auth by its host, which is what makes Exim sign in to it - and only
# ever over TLS whose certificate checks out, unless the relay is "no TLS".
relay_smtp:
  driver = smtp
  helo_data = @@HOST@@
  hosts_require_tls = *
  tls_verify_certificates = system
  tls_verify_hosts = *
  tls_sni = $host
  hosts_require_auth = ${lookup{$host}lsearch{@@M@@/relay_auth}{*}{}}
@@DKIM@@
relay_smtps:
  driver = smtp
  helo_data = @@HOST@@
  protocol = smtps
  hosts_require_tls = *
  tls_verify_certificates = system
  tls_verify_hosts = *
  tls_sni = $host
  hosts_require_auth = ${lookup{$host}lsearch{@@M@@/relay_auth}{*}{}}
@@DKIM@@
relay_smtp_plain:
  driver = smtp
  helo_data = @@HOST@@
  hosts_require_auth = ${lookup{$host}lsearch{@@M@@/relay_auth}{*}{}}
@@DKIM@@
dovecot_lmtp:
  driver = lmtp
  socket = /run/dovecot/lmtp-exim
  batch_max = 200

local_spool:
  driver = appendfile
  file = /var/mail/$local_part_data
  delivery_date_add
  envelope_to_add
  return_path_add
  group = mail
  mode = 0660
  mode_fail_narrower = false

root_spool:
  driver = appendfile
  file = /var/mail/root
  user = mail
  group = mail
  mode = 0600
  delivery_date_add
  envelope_to_add
  return_path_add

begin retry

*   *   F,2h,15m; G,16h,1h,1.5; F,4d,6h

begin rewrite

begin authenticators

# Dovecot checks mailbox passwords. Only offered over TLS, or on loopback where
# the webmail talks to it. A webmail single sign-on logs in as "mailbox*master";
# what counts as the sender is the mailbox.
dovecot_plain:
  driver = dovecot
  public_name = PLAIN
  server_socket = /run/dovecot/auth-client
  server_set_id = ${sg{$auth1}{\N\*.*$\N}{}}
  server_advertise_condition = ${if or{{def:tls_in_cipher}{match_ip{$sender_host_address}{<; 127.0.0.1 ; ::1}}}}

dovecot_login:
  driver = dovecot
  public_name = LOGIN
  server_socket = /run/dovecot/auth-client
  server_set_id = ${sg{$auth1}{\N\*.*$\N}{}}
  server_advertise_condition = ${if or{{def:tls_in_cipher}{match_ip{$sender_host_address}{<; 127.0.0.1 ; ::1}}}}

# Signing in to a relay: PLAIN first, LOGIN for relays that offer only that.
relay_plain:
  driver = plaintext
  public_name = PLAIN
  client_send = <; ^@@USER@@^@@PASS@@

relay_login:
  driver = plaintext
  public_name = LOGIN
  client_send = <; ; @@USER@@ ; @@PASS@@
"""

# The sending limits, refusing or (auto-hold) freezing: the mail tool's.
sys.path.insert(0, tool_dir)
import spanel_mailtool  # noqa: E402

rate_acls = spanel_mailtool.render_rate_acls(auth_rate, local_rate, domain_rate,
                                             raw.get("auto_hold_on_rate_exceed", True) is not False)
auth_block, local_block, hold_block = rate_acls["rcpt"], rate_acls["not_smtp"], rate_acls["data"]
spam_block = ""
if spam:
    spam_block = r"""
  # Rspamd: SPF, DKIM and DMARC checks, DNS blocklists, greylisting and Bayes.
  accept  condition = ${if >{$message_size}{20M}}
  warn    remove_header = X-Spam-Status : X-Spam-Score : X-Spam-Flag : X-Spam-Bar : X-Spam-Report
  # ":true" - if Rspamd does not answer, mail is delivered unscanned.
  warn    spam = nobody:true
  defer   message = Greylisted, please try again later
          condition = ${if eq{$spam_action}{greylist}}
  defer   message = Please try again later
          condition = ${if eq{$spam_action}{soft reject}}
  deny    message = This message was rejected as spam (score $spam_score)
          condition = ${if eq{$spam_action}{reject}}
  warn    condition = ${if def:spam_score}
          add_header = X-Spam-Score: $spam_score
  warn    condition = ${if or{{eq{$spam_action}{add header}}{eq{$spam_action}{rewrite subject}}}}
          add_header = X-Spam-Status: Yes, score=$spam_score
"""

conf = (conf.replace("@@AUTHRATE@@", auth_block)
            .replace("@@HOLD@@", hold_block)
            .replace("@@LOCALRATE@@", local_block)
            .replace("@@SPAM@@", spam_block)
            .replace("@@DKIM@@", DKIM)
            .replace("@@USER@@", USER)
            .replace("@@PASS@@", PASS)
            .replace("@@SEND@@", SEND)
            .replace("@@HOST@@", host)
            .replace("@@MAXMB@@", str(max_mb))
            .replace("@@TLS@@", tls_dir)
            .replace("@@M@@", M))
with open(out_path, "w", encoding="utf-8") as handle:
    handle.write(conf)
PY
  chmod 0644 "$tmp"
  if ! exim4 -C "$tmp" -bV >/dev/null 2>>"$MAIL_INSTALL_LOG"; then
    rm -f "$tmp"
    deny "the Exim configuration SPanel wrote does not load (see ${MAIL_INSTALL_LOG})"
  fi
  mv -f "$tmp" "$MAIL_EXIM_CONF"
  awk -F' = ' '$1 == "primary_hostname" { print $2; exit }' "$MAIL_EXIM_CONF" >/etc/mailname
}

mail_ensure_maps() {
  # Every map Exim and Dovecot read exists, even empty: a missing one is a
  # lookup error, and a lookup error defers mail.
  install -d -o root -g Debian-exim -m 0750 "$MAIL_EXIM_DIR" "$MAIL_EXIM_DIR/dkim"
  install -d -o root -g dovecot -m 0750 "$MAIL_DOVECOT_DIR"
  local list
  for list in domains mailboxes aliases catchall senders local_senders dkim_domains dkim_selectors \
      relay_routes relay_hosts relay_transports relay_auth relay_credentials ratelimits \
      tls_hosts tls_certs tls_keys; do
    [[ -f "$MAIL_EXIM_DIR/$list" ]] || install -m 0640 -o root -g Debian-exim /dev/null "$MAIL_EXIM_DIR/$list"
  done
  [[ -f /etc/exim4/spanel_ratelimits ]] || install -m 0640 -o root -g Debian-exim /dev/null /etc/exim4/spanel_ratelimits
  for list in users denied; do
    [[ -f "$MAIL_DOVECOT_DIR/$list" ]] || install -m 0640 -o root -g dovecot /dev/null "$MAIL_DOVECOT_DIR/$list"
  done
  # The single-relay files of the first version of this addon.
  rm -f "$MAIL_EXIM_DIR"/relay-router "$MAIL_EXIM_DIR"/relay-transport "$MAIL_EXIM_DIR"/relay-auth \
    "$MAIL_EXIM_DIR"/relay-credentials "$MAIL_EXIM_DIR"/relay-info "$MAIL_EXIM_DIR"/spam-acl
}

mail_write_unbound_conf() {
  # Rspamd's own recursive resolver. Spamhaus and the URI blocklists answer
  # "blocked" to queries from public resolvers (8.8.8.8, 1.1.1.1 - what a VPS
  # usually has), which silently turns the DNS blocklists off. It listens on
  # a port of its own, so the system's resolver and PowerDNS are left alone.
  install -d -o root -g root -m 0755 /etc/unbound/unbound.conf.d
  cat >"$MAIL_UNBOUND_CONF" <<EOF
${MAIL_MARKER} A resolver for Rspamd only.
server:
  interface: 127.0.0.1
  port: ${MAIL_UNBOUND_PORT}
  do-ip6: no
  access-control: 127.0.0.0/8 allow
  access-control: 0.0.0.0/0 refuse
  hide-identity: yes
  hide-version: yes
  prefetch: yes
EOF
  chmod 0644 "$MAIL_UNBOUND_CONF"
  # The package's hook registers 127.0.0.1 as the system's resolver where
  # resolvconf is installed; this resolver is Rspamd's alone.
  systemctl disable --now unbound-resolvconf.service >/dev/null 2>&1 || true
  systemctl mask unbound-resolvconf.service >/dev/null 2>&1 || true
  # The DNSSEC trust anchor the package's config points at is made on the
  # service's first start - which the install held back, so a stock Unbound
  # could not take port 53 from PowerDNS. Made here instead.
  # The package's own start hook copies it from dns-root-data.
  if [[ ! -s /var/lib/unbound/root.key && -x /usr/libexec/unbound-helper ]]; then
    /usr/libexec/unbound-helper root_trust_anchor_update >>"$MAIL_INSTALL_LOG" 2>&1 || true
  fi
  if command -v unbound-checkconf >/dev/null 2>&1; then
    unbound-checkconf >>"$MAIL_INSTALL_LOG" 2>&1 || deny "the Unbound configuration SPanel wrote does not load (see ${MAIL_INSTALL_LOG})"
  fi
}

mail_unbound_answers() {
  # A real recursion, not a root server's address: those come from Unbound's
  # built-in hints and prove nothing about reaching the internet's DNS.
  # An address in the answer, not just output: on a timeout dig +short prints
  # ";; communications error ..." to stdout.
  local answer
  answer="$(dig +short +time=4 +tries=1 -p "$MAIL_UNBOUND_PORT" @127.0.0.1 example.com A 2>/dev/null || true)"
  [[ "$answer" =~ (^|$'\n')[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}($|$'\n') ]]
}

mail_write_rspamd_resolver() {
  # "local": Rspamd asks Unbound. "system": the provider blocks DNS to anyone
  # but its own resolvers, so Rspamd asks those - and Spamhaus refuses them,
  # which the panel says.
  if [[ "$1" == "local" ]]; then
    cat >"$MAIL_RSPAMD_LOCAL/options.inc" <<EOF
${MAIL_MARKER} DNS blocklists need a resolver of their own.
dns {
  nameserver = ["127.0.0.1:${MAIL_UNBOUND_PORT}"];
}
EOF
  else
    cat >"$MAIL_RSPAMD_LOCAL/options.inc" <<EOF
${MAIL_MARKER} This server cannot reach DNS servers directly, so Rspamd
# uses the system's resolver; DNS blocklists such as Spamhaus refuse it.
EOF
  fi
  chmod 0644 "$MAIL_RSPAMD_LOCAL/options.inc"
  printf '%s\n' "$1" >"$MAIL_EXIM_DIR/resolver"
}

mail_write_dovecot_conf() {
  local tmp listen="*" wm_imap_host="${WEBMAIL_IMAP_HOST:-127.0.0.96}" wm_imap_port="${WEBMAIL_IMAP_PORT:-14143}"
  # "::" on a machine without IPv6 stops Dovecot from starting at all.
  if [[ -s /proc/net/if_inet6 ]]; then listen="*, ::"; fi
  if [[ -f "$MAIL_DOVECOT_CONF" && ! -f "${MAIL_DOVECOT_CONF}.spanel-orig" ]] \
     && ! grep -qF "$MAIL_MARKER" "$MAIL_DOVECOT_CONF"; then
    cp -a "$MAIL_DOVECOT_CONF" "${MAIL_DOVECOT_CONF}.spanel-orig"
  fi
  tmp="$(mktemp "${MAIL_DOVECOT_CONF}.XXXXXX")"
  cat >"$tmp" <<EOF
${MAIL_MARKER} Rewritten each time the addon is installed:
# edits here are lost. The mailboxes are in ${MAIL_DOVECOT_DIR}/users.
# The distribution's own file is kept as dovecot.conf.spanel-orig.

protocols = imap pop3 lmtp
listen = ${listen}
login_greeting = Ready.

# Passwords only over TLS; only the SPanel-webmail loopback channel counts as trusted.
disable_plaintext_auth = yes
login_trusted_networks = ${wm_imap_host}/32
auth_mechanisms = plain login
auth_username_format = %Lu
# The webmail's single sign-on: "mailbox*${WEBMAIL_MASTER_USER}" with the master password.
auth_master_user_separator = *

ssl = required
ssl_cert = <${MAIL_TLS_DIR}/fullchain.pem
ssl_key = <${MAIL_TLS_DIR}/privkey.pem
ssl_dh = </usr/share/dovecot/dh.pem
ssl_min_protocol = TLSv1.2
ssl_prefer_server_ciphers = yes

# Each mailbox is stored as the Linux user that owns it, in that user's home.
mail_location = maildir:~/Maildir
first_valid_uid = 1000
mail_plugins = \$mail_plugins quota

namespace inbox {
  inbox = yes
  mailbox Drafts {
    auto = subscribe
    special_use = \\Drafts
  }
  mailbox Sent {
    auto = subscribe
    special_use = \\Sent
  }
  mailbox Junk {
    auto = subscribe
    special_use = \\Junk
  }
  mailbox Trash {
    auto = subscribe
    special_use = \\Trash
  }
}

passdb {
  driver = passwd-file
  args = ${MAIL_DOVECOT_DIR}/masters
  master = yes
  pass = yes
}
# Suspended mailboxes: refused before any password is checked. It comes after
# the master passdb, whose pass = yes looks the mailbox up here as well, so a
# single sign-on cannot open a suspended mailbox either.
passdb {
  driver = passwd-file
  args = username_format=%Lu ${MAIL_DOVECOT_DIR}/denied
  deny = yes
}
passdb {
  driver = passwd-file
  args = scheme=SHA512-CRYPT ${MAIL_DOVECOT_DIR}/users
}
userdb {
  driver = passwd-file
  args = ${MAIL_DOVECOT_DIR}/users
}

plugin {
  quota = count:Mailbox
  quota_vsizes = yes
  quota_grace = 10%%
  # Mail the spam filter marked goes to Junk, before anything of the mailbox's own.
  sieve_before = ${MAIL_SIEVE_DIR}/spam-to-junk.sieve
  # Then the mailbox's autoresponder, which mail-sync writes into its home
  # from the panel's list; a mailbox without one has no such file.
  sieve_before2 = ~/${MAIL_VACATION_SCRIPT}

  # Spam training: moved into Junk is spam, moved out of it (not to Trash) ham.
  sieve_plugins = sieve_imapsieve sieve_extprograms
  sieve_global_extensions = +vnd.dovecot.pipe +vnd.dovecot.environment
  sieve_pipe_bin_dir = ${MAIL_SIEVE_DIR}/bin
  imapsieve_mailbox1_name = Junk
  imapsieve_mailbox1_causes = COPY APPEND
  imapsieve_mailbox1_before = file:${MAIL_SIEVE_DIR}/learn-spam.sieve
  imapsieve_mailbox2_name = *
  imapsieve_mailbox2_from = Junk
  imapsieve_mailbox2_causes = COPY
  imapsieve_mailbox2_before = file:${MAIL_SIEVE_DIR}/learn-ham.sieve

  # The mailbox is told when it is filling up.
  quota_warning = storage=95%% quota-warning 95 %u
  quota_warning2 = storage=80%% quota-warning 80 %u
}

protocol imap {
  mail_plugins = \$mail_plugins imap_quota imap_sieve
  mail_max_userip_connections = 20
}

# Run as user dovecot. Every mailbox's processes run as its owner, so the
# socket is open to all; the script checks what it is asked and warns a
# mailbox at most once a day per level.
service quota-warning {
  executable = script ${MAIL_QUOTA_WARNING}
  user = dovecot
  unix_listener quota-warning {
    mode = 0666
  }
}
protocol lmtp {
  postmaster_address = postmaster@%d
  mail_plugins = \$mail_plugins sieve
}
# A full mailbox is refused at RCPT, so the sender hears it at once.
lmtp_rcpt_check_quota = yes

service auth {
  unix_listener auth-client {
    mode = 0660
    group = Debian-exim
  }
}
service lmtp {
  unix_listener lmtp-exim {
    mode = 0660
    group = Debian-exim
  }
}
service imap-login {
  inet_listener imap {
    port = 143
  }
  inet_listener imap_webmail {
    address = ${wm_imap_host}
    port = ${wm_imap_port}
  }
  inet_listener imaps {
    port = 993
    ssl = yes
  }
}
service pop3-login {
  inet_listener pop3 {
    port = 110
  }
  inet_listener pop3s {
    port = 995
    ssl = yes
  }
}

# The certificate of each mail domain's own host (mail.<domain>), by SNI;
# written by spanel-mail-tls.
!include_try ${MAIL_DOVECOT_DIR}/sni.conf
EOF
  chmod 0644 "$tmp"
  if ! doveconf -c "$tmp" -n >/dev/null 2>>"$MAIL_INSTALL_LOG"; then
    rm -f "$tmp"
    deny "the Dovecot configuration SPanel wrote does not load (see ${MAIL_INSTALL_LOG})"
  fi
  mv -f "$tmp" "$MAIL_DOVECOT_CONF"
}

mail_env_value() {
  [[ -f "$WEBMAIL_ENV" ]] || return 0
  sed -nE "s/^$1=//p" "$WEBMAIL_ENV" | tail -n1
}

mail_apply_webmail_lo_guard() {
  # Isolate the trusted 127.0.0.96 loopback channel so only UID SPanel-webmail
  # can initiate TCP connections from or to 127.0.0.96 (preventing local tenant
  # PHP/cron/terminal processes from spoofing IMAP ID x-originating-ip).
  local wm_uid wm_imap_host="${WEBMAIL_IMAP_HOST:-127.0.0.96}" wm_imap_port="${WEBMAIL_IMAP_PORT:-14143}" chain="${WEBMAIL_LO_CHAIN:-SPANEL_WEBMAIL_LO}"
  if command -v ip >/dev/null 2>&1 && ! ip -4 addr show dev lo 2>/dev/null | grep -qE "inet 127\\.0\\.0\\.1/8|inet ${wm_imap_host//./\\.}/"; then
    ip addr add "${wm_imap_host}/32" dev lo 2>/dev/null || true
  fi
  wm_uid="$(id -u SPanel-webmail 2>/dev/null || true)"
  if [[ "$wm_uid" =~ ^[0-9]+$ ]] && command -v iptables >/dev/null 2>&1; then
    iptables -w -N "$chain" 2>/dev/null || true
    iptables -w -F "$chain"
    iptables -w -A "$chain" -p tcp --syn -s "${wm_imap_host}/32" -m owner ! --uid-owner "$wm_uid" -j REJECT --reject-with tcp-reset
    iptables -w -A "$chain" -p tcp --syn -d "${wm_imap_host}/32" --dport "$wm_imap_port" -m owner ! --uid-owner "$wm_uid" -j REJECT --reject-with tcp-reset
    iptables -w -A "$chain" -p tcp --syn -d "${wm_imap_host}/32" -m owner ! --uid-owner "$wm_uid" -j REJECT --reject-with tcp-reset
    iptables -w -C OUTPUT -o lo -j "$chain" 2>/dev/null || iptables -w -I OUTPUT 1 -o lo -j "$chain"
  fi
}

mail_remove_webmail_lo_guard() {
  local chain="${WEBMAIL_LO_CHAIN:-SPANEL_WEBMAIL_LO}"
  command -v iptables >/dev/null 2>&1 || return 0
  while iptables -w -C OUTPUT -o lo -j "$chain" 2>/dev/null; do
    iptables -w -D OUTPUT -o lo -j "$chain" || break
  done
  iptables -w -F "$chain" 2>/dev/null || true
  iptables -w -X "$chain" 2>/dev/null || true
}

mail_install_webmail() {
  local bundled_src="" candidate auth_secret sso_secret master_password
  if [[ -d "$WEBMAIL_HOME" && ! -f "$WEBMAIL_HOME/.spanel" ]]; then
    deny "${WEBMAIL_HOME} already exists and was not set up by SPanel - the Email addon will not take it over"
  fi
  id -u SPanel-webmail >/dev/null 2>&1 \
    || useradd --system --home-dir "$WEBMAIL_HOME" --no-create-home --shell /usr/sbin/nologin --user-group SPanel-webmail
  install -d -o root -g root -m 0755 "$WEBMAIL_HOME"
  touch "$WEBMAIL_HOME/.spanel"

  for candidate in "${WEBMAIL_BUNDLED_DIR}/backend" "/opt/spanel-source/installer/files/webmail/backend"; do
    if [[ -d "$candidate" && ! -L "$candidate" && "$(stat -c '%u' "$candidate" 2>/dev/null || echo 0)" == "0" ]] \
       && [[ -f "${candidate}/main.py" && ! -L "${candidate}/main.py" && -f "${candidate}/requirements.txt" && ! -L "${candidate}/requirements.txt" ]]; then
      bundled_src="$candidate"
      break
    fi
  done

  if [[ -n "$bundled_src" ]]; then
    # Remove any previous broken git checkout (e.g. spanel.git) before installing bundled webmail
    [[ -d "$WEBMAIL_HOME/src/.git" ]] && rm -rf "$WEBMAIL_HOME/src"
    install -d -o root -g root -m 0755 "$WEBMAIL_HOME/src" "$WEBMAIL_HOME/src/backend"
    install -m 0755 -o root -g root "${bundled_src}/main.py" "$WEBMAIL_HOME/src/backend/main.py"
    install -m 0644 -o root -g root "${bundled_src}/requirements.txt" "$WEBMAIL_HOME/src/backend/requirements.txt"
  elif [[ ! -f "$WEBMAIL_HOME/src/backend/main.py" ]]; then
    deny "bundled SPanel Webmail files not found in ${WEBMAIL_BUNDLED_DIR} - run spanel-update first"
  fi

  if [[ ! -x "$WEBMAIL_HOME/venv/bin/python" || ! -x "$WEBMAIL_HOME/venv/bin/pip" ]] \
     || ! "$WEBMAIL_HOME/venv/bin/python" -m pip --version >/dev/null 2>&1; then
    rm -rf "$WEBMAIL_HOME/venv"
    python3 -m venv "$WEBMAIL_HOME/venv" >>"$MAIL_INSTALL_LOG" 2>&1 \
      || deny "could not create the webmail's Python environment (see ${MAIL_INSTALL_LOG})"
  fi
  if ! "$WEBMAIL_HOME/venv/bin/python" -m pip --version >/dev/null 2>&1; then
    "$WEBMAIL_HOME/venv/bin/python" -m ensurepip --upgrade >>"$MAIL_INSTALL_LOG" 2>&1 || true
  fi
  chown -R SPanel-webmail:SPanel-webmail "$WEBMAIL_HOME/venv" 2>/dev/null || true
  if command -v runuser >/dev/null 2>&1; then
    runuser -u SPanel-webmail -- "$WEBMAIL_HOME/venv/bin/python" -m pip install --quiet --disable-pip-version-check --only-binary :all: \
      -r "$WEBMAIL_HOME/src/backend/requirements.txt" >>"$MAIL_INSTALL_LOG" 2>&1 \
      || deny "could not install the webmail's Python packages (see ${MAIL_INSTALL_LOG})"
  else
    "$WEBMAIL_HOME/venv/bin/python" -m pip install --quiet --disable-pip-version-check --only-binary :all: \
      -r "$WEBMAIL_HOME/src/backend/requirements.txt" >>"$MAIL_INSTALL_LOG" 2>&1 \
      || deny "could not install the webmail's Python packages (see ${MAIL_INSTALL_LOG})"
  fi
  chown -R root:root "$WEBMAIL_HOME/venv" 2>/dev/null || true
  install -d -o SPanel-webmail -g SPanel-webmail -m 0750 "$WEBMAIL_HOME/data"

  # Secrets survive a reinstall: a new AUTH_SECRET would sign everybody out,
  # and a new master password must reach Dovecot and the webmail together.
  auth_secret="$(mail_env_value AUTH_SECRET)"
  [[ -n "$auth_secret" ]] || auth_secret="$(openssl rand -hex 32)"
  sso_secret="$(mail_env_value SSO_SECRET)"
  [[ -n "$sso_secret" ]] || sso_secret="$(openssl rand -hex 32)"
  master_password="$(mail_env_value SSO_MASTER_PASSWORD)"
  [[ -n "$master_password" ]] || master_password="$(openssl rand -hex 24)"

  # Each file is made with its final mode while still empty, then filled.
  local wm_imap_host="${WEBMAIL_IMAP_HOST:-127.0.0.96}" wm_imap_port="${WEBMAIL_IMAP_PORT:-14143}"
  install -m 0640 -o root -g SPanel-webmail /dev/null "${WEBMAIL_ENV}.new"
  cat >"${WEBMAIL_ENV}.new" <<EOF
${MAIL_MARKER} Rewritten each time the addon is installed.
AUTH_SECRET=${auth_secret}
# Dovecot and Exim on this server, over dedicated loopback channel.
IMAP_HOST=${wm_imap_host}
IMAP_PORT=${wm_imap_port}
IMAP_SOURCE_IP=${wm_imap_host}
IMAP_SECURE=false
SMTP_HOST=127.0.0.1
SMTP_PORT=587
SMTP_SECURE=false
ENABLE_CADDY_AUTOMATION=false
# Single sign-on from SPanel.
SSO_SECRET=${sso_secret}
SSO_MASTER_USER=${WEBMAIL_MASTER_USER}
SSO_MASTER_PASSWORD=${master_password}
SSO_MASTER_SEPARATOR=*
EOF
  mv -f "${WEBMAIL_ENV}.new" "$WEBMAIL_ENV"

  install -d -o root -g spanel -m 0750 /etc/spanel
  install -m 0640 -o root -g spanel /dev/null "${WEBMAIL_SSO_KEY_FILE}.new"
  printf '%s\n' "$sso_secret" >"${WEBMAIL_SSO_KEY_FILE}.new"
  mv -f "${WEBMAIL_SSO_KEY_FILE}.new" "$WEBMAIL_SSO_KEY_FILE"

  install -m 0640 -o root -g dovecot /dev/null "${MAIL_DOVECOT_DIR}/masters.new"
  printf '%s:{SHA512-CRYPT}%s\n' "$WEBMAIL_MASTER_USER" \
    "$(printf '%s\n' "$master_password" | openssl passwd -6 -stdin)" >"${MAIL_DOVECOT_DIR}/masters.new"
  mv -f "${MAIL_DOVECOT_DIR}/masters.new" "${MAIL_DOVECOT_DIR}/masters"

  if declare -F mail_apply_webmail_lo_guard >/dev/null 2>&1; then
    mail_apply_webmail_lo_guard
  fi

  cat >"$WEBMAIL_UNIT" <<UNIT
[Unit]
Description=SPanel Webmail (Email addon)
After=network-online.target dovecot.service exim4.service
Wants=network-online.target

[Service]
Type=simple
User=SPanel-webmail
Group=SPanel-webmail
WorkingDirectory=${WEBMAIL_HOME}/src/backend
EnvironmentFile=${WEBMAIL_ENV}
Environment=DATA_DIR=${WEBMAIL_HOME}/data
Environment=HOST=127.0.0.1
Environment=PORT=${WEBMAIL_PORT}
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStartPre=+/usr/local/sbin/spanel-helper mail-webmail-lo-guard
ExecStart=${WEBMAIL_HOME}/venv/bin/python ${WEBMAIL_HOME}/src/backend/main.py
Restart=always
RestartSec=5
PrivateTmp=true
ProtectSystem=full
NoNewPrivileges=true
ReadWritePaths=${WEBMAIL_HOME}/data

[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
}

mail_webmail_proxy_block() {
  # The location blocks every webmail server block shares.
  cat <<'NGINX'
    client_max_body_size 50m;

    # The webmail's own administration (domains, S3, a separate password) is
    # not for customers: SPanel manages all of it.
    location ^~ /admin { return 404; }
    location ^~ /api/admin/ { return 404; }

    location = /api/auth/login {
        limit_req zone=spanel_webmail_login burst=5 nodelay;
        limit_req_status 429;
        proxy_pass http://127.0.0.1:8096;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Host "";
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
    }

    location / {
        proxy_pass http://127.0.0.1:8096;
        proxy_http_version 1.1;
        proxy_set_header Host $http_host;
        proxy_set_header X-Forwarded-Host "";
        # Overwritten, not appended: the webmail reads the last address.
        proxy_set_header X-Forwarded-For $remote_addr;
        proxy_set_header X-Forwarded-Proto https;
        proxy_read_timeout 300s;
        proxy_send_timeout 300s;
    }
NGINX
}

mail_write_webmail_nginx() {
  local conf off prev_conf="" tmp_conf=""
  # Server blocks set aside when the addon was last turned off come back.
  for off in "${WEBMAIL_NGINX%.conf}"*.conf.off; do
    [[ -f "$off" ]] || continue
    mv -f "$off" "${off%.off}"
  done
  conf="$WEBMAIL_NGINX"
  mkdir -p "$(dirname "$conf")"
  if [[ -f "$conf" ]]; then
    prev_conf="$(mktemp "${conf}.bak.XXXXXX")"
    cp -p -- "$conf" "$prev_conf"
  fi
  tmp_conf="$(mktemp "${conf}.tmp.XXXXXX")"
  {
    printf '%s Rewritten each time the addon is installed.\n' "$MAIL_MARKER"
    printf '# The webmail on the panel'"'"'s own name and certificate.\n'
    printf 'map $binary_remote_addr $spanel_webmail_login_key {\n'
    printf '    "~^(?s)(?P<spanel_v6_net64>.{8}).{8}$" $spanel_v6_net64;\n'
    printf '    default $binary_remote_addr;\n'
    printf '}\n'
    printf 'limit_req_zone $spanel_webmail_login_key zone=spanel_webmail_login:10m rate=10r/m;\n'
    printf 'server {\n'
    printf '    listen %s ssl;\n' "$WEBMAIL_PUBLIC_PORT"
    printf '    server_name _;\n'
    printf '    ssl_certificate %s/fullchain.pem;\n' "$MAIL_TLS_DIR"
    printf '    ssl_certificate_key %s/privkey.pem;\n' "$MAIL_TLS_DIR"
    printf '    ssl_protocols TLSv1.2 TLSv1.3;\n'
    mail_webmail_proxy_block
    printf '}\n'
  } >"$tmp_conf"
  chmod 0644 "$tmp_conf"
  mv -f -- "$tmp_conf" "$conf"
  nginx_ipv6_apply >/dev/null 2>&1 || true
  if ! nginx -t >>"$MAIL_INSTALL_LOG" 2>&1; then
    if [[ -n "$prev_conf" && -f "$prev_conf" ]]; then
      mv -f -- "$prev_conf" "$conf"
      nginx -t >/dev/null 2>&1 && systemctl reload nginx || true
    else
      rm -f -- "$conf"
    fi
    deny "nginx refused the webmail's server block on port ${WEBMAIL_PUBLIC_PORT} (see ${MAIL_INSTALL_LOG})"
  fi
  rm -f -- "$prev_conf"
  systemctl reload nginx
}

mail_first_line() {
  # The greeting a TCP service on loopback sends first, or nothing.
  timeout 5 bash -c "exec 3<>/dev/tcp/127.0.0.1/$1; head -n1 <&3" 2>/dev/null | tr -d '\r' || true
}

install_mail() {
  local hostname="$1" other taken greeting waited
  require_domain "$hostname"
  if command -v flock >/dev/null 2>&1; then
    exec 9>/run/spanel-mail-install.lock
    if ! flock -w 300 9; then
      deny "another Email addon installation is already running - wait for it to finish"
    fi
  fi
  for other in postfix sendmail opensmtpd; do
    if systemctl is-active --quiet "$other" 2>/dev/null; then
      deny "${other} is already running here - stop it before installing the Email addon"
    fi
  done
  taken="$(mail_port_taken)"
  if [[ -n "${taken// /}" ]]; then
    deny "these mail ports are already in use: ${taken% } - stop what holds them before installing the Email addon"
  fi

  mail_install_packages
  mail_ensure_maps
  mail_write_settings_default "$hostname"

  mail_write_tls_script
  "$MAIL_TLS_SCRIPT" >>"$MAIL_INSTALL_LOG" 2>&1 \
    || deny "the panel has no certificate the mail server could use - set up the panel's HTTPS first"
  systemctl enable --now spanel-mail-tls.path >/dev/null 2>&1 || true

  mail_write_exim_conf
  mail_write_sieve
  mail_write_quota_warning
  mail_write_dovecot_conf
  mail_write_learn_service
  mail_write_unbound_conf
  mail_write_rspamd_conf
  mail_install_webmail

  systemctl enable dovecot exim4 spanel-webmail >/dev/null 2>&1 || true
  systemctl restart dovecot 2>>"$MAIL_INSTALL_LOG" || deny "Dovecot did not start - journalctl -u dovecot -n 50 says why"
  systemctl restart exim4 2>>"$MAIL_INSTALL_LOG" || deny "Exim did not start - journalctl -u exim4 -n 50 says why"
  systemctl restart spanel-webmail 2>>"$MAIL_INSTALL_LOG" || deny "the webmail did not start - journalctl -u spanel-webmail -n 50 says why"
  mail_apply_spam_service

  # Proof, not process lists: each service has to answer.
  waited=0
  greeting=""
  while (( waited < 20 )); do
    greeting="$(mail_first_line 25)"
    [[ "$greeting" == 220* ]] && break
    sleep 1
    waited=$((waited + 1))
  done
  [[ "$greeting" == 220* ]] || deny "Exim is running but does not answer SMTP on port 25"
  greeting="$(mail_first_line 143)"
  [[ "$greeting" == "* OK"* ]] || deny "Dovecot is running but does not answer IMAP on port 143"
  [[ -S /run/dovecot/lmtp-exim ]] || deny "Dovecot is running but Exim's delivery socket /run/dovecot/lmtp-exim is missing"
  waited=0
  while (( waited < 40 )); do
    curl -fsS -m 3 "http://127.0.0.1:${WEBMAIL_PORT}/api/auth/me" >/dev/null 2>&1 && break
    sleep 1
    waited=$((waited + 1))
  done
  curl -fsS -m 3 "http://127.0.0.1:${WEBMAIL_PORT}/api/auth/me" >/dev/null 2>&1 \
    || deny "the webmail is running but does not answer on 127.0.0.1:${WEBMAIL_PORT} - journalctl -u spanel-webmail -n 50 says why"

  mail_write_webmail_nginx

  install -d -m 0750 "$FIREWALL_ADDON_PORTS_DIR"
  printf '25 tcp\n465 tcp\n587 tcp\n143 tcp\n993 tcp\n110 tcp\n995 tcp\n%s tcp\n' "$WEBMAIL_PUBLIC_PORT" \
    >"$FIREWALL_ADDON_PORTS_DIR/mail.ports"
  firewall_apply >/dev/null
  echo "Email installed: Exim answers on 25/465/587, Dovecot on 143/993/110/995, and the webmail on port ${WEBMAIL_PUBLIC_PORT}. Mail server name: ${hostname}."
}

remove_mail() {
  local conf
  if command -v flock >/dev/null 2>&1; then
    exec 9>/run/spanel-mail-install.lock
    flock -w 120 9 || deny "another Email addon operation is currently running - wait for it to finish"
  fi
  systemctl disable --now rspamd >/dev/null 2>&1 || true
  systemctl disable --now unbound >/dev/null 2>&1 || true
  systemctl disable --now spanel-webmail >/dev/null 2>&1 || true
  systemctl disable --now exim4 >/dev/null 2>&1 || true
  systemctl disable --now dovecot >/dev/null 2>&1 || true
  systemctl disable --now spanel-mail-tls.path >/dev/null 2>&1 || true
  systemctl disable --now spanel-mail-learn.timer >/dev/null 2>&1 || true
  for conf in /etc/nginx/conf.d/00-spanel-webmail*.conf; do
    [[ -f "$conf" ]] || continue
    mv -f "$conf" "${conf}.off"
  done
  if nginx -t >/dev/null 2>&1; then systemctl reload nginx >/dev/null 2>&1 || true; fi
  rm -f "$FIREWALL_ADDON_PORTS_DIR/mail.ports"
  mail_remove_webmail_lo_guard
  firewall_apply >/dev/null
  echo "Email stopped: Exim, Dovecot, Rspamd and the webmail are off and the mail ports are closed. Mail, mailboxes, DKIM keys and settings are kept."
}

mail_status() {
  local installed=no exim=no dovecot=no webmail=no port_open=no hostname="" rspamd=no unbound=no spam_filter=no
  if pkg_installed exim4-daemon-heavy && pkg_installed dovecot-imapd && [[ -x "$WEBMAIL_HOME/venv/bin/python" ]]; then
    installed=yes
  fi
  if systemctl is-active --quiet exim4 2>/dev/null; then exim=yes; fi
  if systemctl is-active --quiet dovecot 2>/dev/null; then dovecot=yes; fi
  if systemctl is-active --quiet spanel-webmail 2>/dev/null; then webmail=yes; fi
  if systemctl is-active --quiet rspamd 2>/dev/null; then rspamd=yes; fi
  if systemctl is-active --quiet unbound 2>/dev/null; then unbound=yes; fi
  if [[ -f "$FIREWALL_ADDON_PORTS_DIR/mail.ports" ]]; then port_open=yes; fi
  if [[ -f "$MAIL_EXIM_CONF" ]]; then
    hostname="$(awk -F' = ' '$1 == "primary_hostname" { print $2; exit }' "$MAIL_EXIM_CONF")"
    if grep -q '^  warn    spam = nobody:true' "$MAIL_EXIM_CONF"; then spam_filter=yes; fi
  fi
  echo "installed=${installed}"
  echo "exim=${exim}"
  echo "dovecot=${dovecot}"
  echo "webmail=${webmail}"
  echo "port_open=${port_open}"
  echo "hostname=${hostname}"
  echo "rspamd=${rspamd}"
  echo "unbound=${unbound}"
  echo "spam_filter=${spam_filter}"
  echo "resolver=$(cat "$MAIL_EXIM_DIR/resolver" 2>/dev/null || echo local)"
}

mail_sync() {
  # The whole mail state, as JSON on stdin, from the panel:
  #   {"domains": [{"domain", "catch_all"}],
  #    "mailboxes": [{"local", "domain", "user", "hash", "quota_mb", "enabled"}],
  #    "forwarders": [{"address", "to": [...]}],
  #    "senders": {mailbox: [domains it may send as]},
  #    "local_senders": {linux user: [domains its PHP mail is signed for]},
  #    "relay_routes": {domain: relay id or "direct"}, "default_relay": id,
  #    "autoresponders": [{"address", "subject", "body", "start", "end", "days"}]}
  # Every field is checked again here and nothing is written unless all of it
  # passes. Writes what Exim and Dovecot read, makes missing mail directories
  # and DKIM keys, writes each mailbox's autoresponder (a Sieve vacation in
  # its home), and prints each domain's DKIM public key. Neither service
  # needs a reload: both notice a changed file on the next lookup.
  [[ -f "$MAIL_EXIM_CONF" ]] || deny "the Email addon is not installed"
  local payload status=0
  # The maps below name each domain's DKIM key by file and selector; an Exim
  # configuration from before that would sign with the wrong domain.
  if ! grep -q 'dkim_selectors' "$MAIL_EXIM_CONF"; then
    mail_ensure_maps
    mail_write_exim_conf
    mail_exim_reload || true
  fi
  payload="$(mktemp)"
  head -c 8000000 >"$payload"
  python3 - "$payload" "$MAIL_EXIM_DIR" "$MAIL_DOVECOT_DIR" "$MAIL_TOOL_DIR" "$MAIL_VACATION_SCRIPT" <<'PY' || status=$?
import base64
import grp
import json
import os
import pwd
import re
import stat
import subprocess
import sys

payload_path, exim_dir, dovecot_dir, tool_dir, vacation_name = sys.argv[1:6]

DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
LOCAL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9._-]{0,62}[a-z0-9])?$")
REMOTE_RE = re.compile(r"^[A-Za-z0-9._%+=-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)+$")
USER_RE = re.compile(r"^[a-z_][a-z0-9_-]{2,31}$")
RELAY_RE = re.compile(r"^(?:direct|[a-z0-9][a-z0-9-]{0,31})$")
HASH_RE = re.compile(r"^\{SHA512-CRYPT\}\$6\$(rounds=[0-9]{4,9}\$)?[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}$")
RESERVED = {
    "root", "daemon", "bin", "sys", "sync", "games", "man", "lp", "mail", "news", "uucp", "proxy",
    "www-data", "backup", "list", "irc", "_apt", "nobody", "spanel", "spanel-sites", "spanel-sftp",
    "spanel-sftp-site", "mysql", "redis", "nginx",
}


def fail(message):
    print(f"spanel-helper: mail-sync: {message}", file=sys.stderr)
    sys.exit(1)


try:
    with open(payload_path, encoding="utf-8") as handle:
        data = json.load(handle)
except (OSError, ValueError):
    fail("expects the mail state as JSON on stdin")
if not isinstance(data, dict):
    fail("expects a JSON object")


def linux_user(value, what):
    user = str(value or "")
    if not USER_RE.fullmatch(user) or user in RESERVED or user.startswith("sftp_"):
        fail(f"invalid owner for {what}: {user!r}")
    try:
        account = pwd.getpwnam(user)
    except KeyError:
        fail(f"no Linux user {user} for {what}")
    if account.pw_uid < 1000 or account.pw_dir != f"/home/{user}":
        fail(f"{user} is not a panel account")
    return account


def remote(value):
    value = str(value or "").strip()
    if not REMOTE_RE.fullmatch(value) or ".." in value or len(value) > 254:
        fail(f"invalid address: {value!r}")
    return value.lower()


def domain_list(values, owner):
    clean = []
    for value in values or []:
        value = str(value or "").strip().lower()
        if not DOMAIN_RE.fullmatch(value):
            fail(f"invalid domain for {owner}: {value!r}")
        if value not in clean:
            clean.append(value)
    return clean


sys.path.insert(0, tool_dir)
try:
    import spanel_mailtool
except ImportError:
    fail(f"{tool_dir}/spanel_mailtool.py is missing - run the SPanel update again")

domains, catchall, selectors = [], {}, {}
for item in data.get("domains") or []:
    name = str((item or {}).get("domain") or "").strip().lower()
    if not DOMAIN_RE.fullmatch(name):
        fail(f"invalid domain: {name!r}")
    if name in domains:
        fail(f"domain listed twice: {name}")
    domains.append(name)
    target = str(item.get("catch_all") or "").strip()
    if target:
        catchall[name] = remote(target)
    # The selector its mail is signed with; "spanel" is the key every domain
    # had before DKIM rotation.
    try:
        selectors[name] = spanel_mailtool.check_selector(item.get("dkim_selector") or "spanel")
    except spanel_mailtool.ToolError as exc:
        fail(str(exc))
domain_set = set(domains)

boxes, seen = [], set()
for item in data.get("mailboxes") or []:
    local = str(item.get("local") or "")
    domain = str(item.get("domain") or "")
    secret = str(item.get("hash") or "")
    if not LOCAL_RE.fullmatch(local) or ".." in local:
        fail(f"invalid mailbox name: {local!r}")
    if domain not in domain_set:
        fail(f"mailbox outside a mail domain: {local}@{domain}")
    if not HASH_RE.fullmatch(secret):
        fail(f"invalid password hash for {local}@{domain}")
    account = linux_user(item.get("user"), f"{local}@{domain}")
    quota = item.get("quota_mb") or 0
    if not isinstance(quota, int) or not 0 <= quota <= 1048576:
        fail(f"invalid quota for {local}@{domain}")
    address = f"{local}@{domain}"
    if address in seen:
        fail(f"{address} is listed twice")
    seen.add(address)
    boxes.append({
        "address": address, "local": local, "domain": domain, "user": account.pw_name,
        "uid": account.pw_uid, "gid": account.pw_gid, "hash": secret, "quota": quota,
        "enabled": bool(item.get("enabled", True)), "gen": str(item.get("gen") or ""),
    })

aliases = {}
for item in data.get("forwarders") or []:
    address = remote(item.get("address"))
    local, _, domain = address.partition("@")
    if domain not in domain_set or not LOCAL_RE.fullmatch(local):
        fail(f"forwarder outside a mail domain: {address}")
    targets = [remote(target) for target in (item.get("to") or [])]
    if not 1 <= len(targets) <= 50:
        fail(f"forwarder {address} needs 1 to 50 destinations")
    if address in aliases:
        fail(f"forwarder listed twice: {address}")
    if address in seen and address not in targets:
        # The mailbox keeps a copy: Exim hands an address redirected to itself
        # on to the mailbox router.
        targets.append(address)
    aliases[address] = targets

senders = {}
for key, values in (data.get("senders") or {}).items():
    if key not in seen:
        fail(f"sender that is not a mailbox: {key!r}")
    senders[key] = domain_list(values, key)
local_senders = {}
for key, values in (data.get("local_senders") or {}).items():
    local_senders[linux_user(key, "PHP mail").pw_name] = domain_list(values, key)

routes = []
for name, value in (data.get("relay_routes") or {}).items():
    name, value = str(name).lower(), str(value or "")
    if name not in domain_set or not RELAY_RE.fullmatch(value):
        fail(f"invalid relay route {name!r}: {value!r}")
    routes.append(f"{name}: {value}")
default_relay = str(data.get("default_relay") or "")
if default_relay:
    if not RELAY_RE.fullmatch(default_relay) or default_relay == "direct":
        fail(f"invalid default relay {default_relay!r}")
    routes.append(f"*: {default_relay}")

# Autoresponders, rendered (and checked again) by the mail tool.
vacations = {}
if data.get("autoresponders"):
    try:
        vacations = spanel_mailtool.vacation_scripts(data.get("autoresponders"))
    except spanel_mailtool.ToolError as exc:
        fail(str(exc))
    for address in vacations:
        if address not in seen:
            fail(f"autoresponder for {address}, which is not a mailbox")

exim_gid = grp.getgrnam("Debian-exim").gr_gid
dovecot_gid = grp.getgrnam("dovecot").gr_gid
spanel_gid = grp.getgrnam("spanel").gr_gid


def open_dir(parent_fd, name, uid, gid, mode):
    """A directory under parent_fd, made if missing, never through a symlink.

    Levels below a mailbox belong to its owner, who could swap one for a link
    to anywhere; opening relative to the parent with O_NOFOLLOW, then changing
    ownership through the descriptor, means root only ever touches what it
    opened.
    """
    try:
        os.mkdir(name, 0o700, dir_fd=parent_fd)
    except FileExistsError:
        pass
    fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    os.fchown(fd, uid, gid)
    os.fchmod(fd, mode)
    return fd


def put_vacation(box_fd, box):
    """The mailbox's autoresponder script, or none. The mailbox directory is
    its owner's, who could plant a link or a FIFO under either name: nothing
    is followed or read that is not a plain file, and a failure is that
    mailbox's alone - it never stops the sync of everyone else."""
    script = vacations.get(box["address"])
    try:
        if script is None:
            for name in (vacation_name, vacation_name[:-len(".sieve")] + ".svbin"):
                try:
                    os.unlink(name, dir_fd=box_fd)
                except FileNotFoundError:
                    pass
            return
        wanted = script.encode()
        try:
            fd = os.open(vacation_name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=box_fd)
            try:
                if stat.S_ISREG(os.fstat(fd).st_mode) and os.read(fd, len(wanted) + 1) == wanted:
                    return
            finally:
                os.close(fd)
        except OSError:
            pass
        tmp = "." + vacation_name + ".new"
        try:
            os.unlink(tmp, dir_fd=box_fd)
        except FileNotFoundError:
            pass
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o640, dir_fd=box_fd)
        try:
            os.fchown(fd, box["uid"], spanel_gid)
            os.fchmod(fd, 0o640)
            os.write(fd, wanted)
        finally:
            os.close(fd)
        os.replace(tmp, vacation_name, src_dir_fd=box_fd, dst_dir_fd=box_fd)
    except OSError as exc:
        print(f"spanel-helper: mail-sync: autoresponder of {box['address']} not written: {exc}", file=sys.stderr)


for box in boxes:
    # /home/<user> is root's (the SFTP chroot); mail/ and mail/<domain>/ are
    # root's too, so the customer cannot rearrange them. From the mailbox down
    # the directories are the owner's, with group spanel (setgid) so the panel
    # can read them for backups and disk usage.
    home_fd = os.open(f"/home/{box['user']}", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    fds = [home_fd]
    try:
        fds.append(open_dir(fds[-1], "mail", 0, spanel_gid, 0o751))
        fds.append(open_dir(fds[-1], box["domain"], 0, spanel_gid, 0o751))
        fds.append(open_dir(fds[-1], box["local"], box["uid"], spanel_gid, 0o2750))
        fds.append(open_dir(fds[-1], "Maildir", box["uid"], spanel_gid, 0o2750))
        for part in ("cur", "new", "tmp"):
            os.close(open_dir(fds[-1], part, box["uid"], spanel_gid, 0o2750))
        put_vacation(fds[3], box)
    finally:
        for fd in reversed(fds):
            os.close(fd)

dkim = {}
for domain in domains:
    # "spanel" is dkim/<domain>.pem, as before rotation; another selector's
    # key is dkim/<selector>/<domain>.pem.
    key_path = os.path.join(exim_dir, "dkim", spanel_mailtool.dkim_key_name(domain, selectors[domain]) + ".pem")
    os.makedirs(os.path.dirname(key_path), mode=0o750, exist_ok=True)
    os.chown(os.path.dirname(key_path), 0, exim_gid)
    if not os.path.exists(key_path):
        fd = os.open(key_path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
        os.fchown(fd, 0, exim_gid)
        os.close(fd)
        subprocess.run(["openssl", "genrsa", "-out", key_path + ".new", "2048"],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.chown(key_path + ".new", 0, exim_gid)
        os.chmod(key_path + ".new", 0o640)
        os.replace(key_path + ".new", key_path)
    der = subprocess.run(["openssl", "rsa", "-in", key_path, "-pubout", "-outform", "DER"],
                         check=True, capture_output=True).stdout
    dkim[domain] = base64.b64encode(der).decode()


def write(path, lines, gid):
    try:
        before = os.stat(path).st_mtime_ns // 1_000_000_000
    except FileNotFoundError:
        before = None
    tmp = path + ".new"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o640)
    try:
        os.fchown(fd, 0, gid)
        os.fchmod(fd, 0o640)
        os.write(fd, "".join(line + "\n" for line in lines).encode())
    finally:
        os.close(fd)
    os.replace(tmp, path)
    # Dovecot reloads its passwd-files when the mtime (in whole seconds) or
    # the size changed. A new password is a hash of the same length, so a
    # rewrite in the same second as the last one would never be seen.
    if before is not None and os.stat(path).st_mtime_ns // 1_000_000_000 <= before:
        bumped = (before + 1) * 1_000_000_000
        os.utime(path, ns=(bumped, bumped))


E = lambda name: os.path.join(exim_dir, name)  # noqa: E731
write(E("domains"), [f"{d}: {d}" for d in domains], exim_gid)
write(E("mailboxes"), [f"{b['address']}: {b['user']}" for b in sorted(boxes, key=lambda b: b["address"])], exim_gid)
write(E("aliases"), [f"{a}: {', '.join(t)}" for a, t in sorted(aliases.items())], exim_gid)
write(E("catchall"), [f"{d}: {t}" for d, t in sorted(catchall.items())], exim_gid)
write(E("senders"), [f"{a}: {' : '.join(d)}" for a, d in sorted(senders.items()) if d], exim_gid)
write(E("local_senders"), [f"{u}: {' : '.join(d)}" for u, d in sorted(local_senders.items()) if d], exim_gid)
dkim_domain_lines, dkim_selector_lines = spanel_mailtool.dkim_maps({d: selectors[d] for d in dkim})
write(E("dkim_domains"), dkim_domain_lines, exim_gid)
write(E("dkim_selectors"), dkim_selector_lines, exim_gid)
write(E("relay_routes"), sorted(routes), exim_gid)

users, denied = [], []
for box in sorted(boxes, key=lambda b: b["address"]):
    home = f"/home/{box['user']}/mail/{box['domain']}/{box['local']}"
    users.append(f"{box['address']}:{box['hash']}:{box['uid']}:{box['gid']}::{home}::userdb_quota_rule=*:storage={box['quota']}M")
    if not box["enabled"]:
        denied.append(f"{box['address']}:")
previously_denied = set()
try:
    with open(os.path.join(dovecot_dir, "denied"), encoding="utf-8") as handle:
        previously_denied = {line.split(":", 1)[0] for line in handle if line.strip()}
except OSError:
    pass
write(os.path.join(dovecot_dir, "users"), users, dovecot_gid)
write(os.path.join(dovecot_dir, "denied"), denied, dovecot_gid)
# A mailbox suspended just now loses the IMAP and POP3 sessions it still has
# open; new sign-ins are refused by the deny passdb.
for line in denied:
    address = line.split(":", 1)[0]
    if address not in previously_denied:
        subprocess.run(["doveadm", "kick", address], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

webmail_data = "/opt/SPanel-webmail/data"
if os.path.isdir(webmail_data) and not os.path.islink(webmail_data):
    gen_map = {box["address"]: box["gen"] for box in boxes if box.get("enabled") and box.get("gen")}
    try:
        webmail_gid = grp.getgrnam("SPanel-webmail").gr_gid
    except KeyError:
        webmail_gid = 0
    gen_tmp = os.path.join(webmail_data, ".mailbox_generations.json.new")
    gen_dst = os.path.join(webmail_data, "mailbox_generations.json")
    try:
        fd = os.open(gen_tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o640)
        try:
            os.fchown(fd, 0, webmail_gid)
            os.fchmod(fd, 0o640)
            os.write(fd, json.dumps(gen_map).encode("utf-8"))
        finally:
            os.close(fd)
        os.replace(gen_tmp, gen_dst)
    except OSError:
        pass
    sess_dir = os.path.join(webmail_data, "sessions")
    if os.path.isdir(sess_dir) and not os.path.islink(sess_dir):
        active_addrs = {box["address"] for box in boxes if box.get("enabled")}
        for fname in os.listdir(sess_dir):
            if not fname.endswith(".json"):
                continue
            spath = os.path.join(sess_dir, fname)
            try:
                with open(spath, encoding="utf-8") as sfh:
                    sdata = json.load(sfh)
                semail = str(sdata.get("email") or "").strip().lower()
                sgen = str(sdata.get("gen") or "").strip()
                if semail not in active_addrs or (sgen and gen_map.get(semail) and sgen != gen_map.get(semail)):
                    os.unlink(spath)
            except Exception:
                pass

print(json.dumps({"domains": domains, "mailboxes": len(boxes), "forwarders": len(aliases), "dkim": dkim,
                  "autoresponders": len(vacations)}))
PY
  rm -f "$payload"
  [[ $status -eq 0 ]] || exit "$status"
  # Cheap, and a second chance if the path unit missed a certificate change.
  "$MAIL_TLS_SCRIPT" >/dev/null 2>&1 || true
}

mail_write_sieve() {
  # Readable by every mailbox owner: Sieve runs as the mail's Linux user.
  install -d -o root -g root -m 0755 "$MAIL_SIEVE_DIR"
  cat >"$MAIL_SIEVE_DIR/spam-to-junk.sieve" <<'SIEVE'
# Managed by SPanel (Email addon). Mail the spam filter marked goes to Junk.
require ["fileinto", "mailbox"];
if header :contains "X-Spam-Status" "Yes" {
  fileinto :create "Junk";
  stop;
}
SIEVE
  chmod 0644 "$MAIL_SIEVE_DIR/spam-to-junk.sieve"
  # Spam training (IMAPSieve): a message moved into Junk is learnt as spam,
  # one moved out of it (anywhere but Trash) as ham. The pipe programs run as
  # the mailbox's owner and only queue the message for spanel-mail-learn.
  cat >"$MAIL_SIEVE_DIR/learn-spam.sieve" <<'SIEVE'
# Managed by SPanel (Email addon). Moved into Junk: Rspamd learns it as spam.
require ["vnd.dovecot.pipe", "copy", "imapsieve"];
pipe :copy "spanel-learn-spam";
SIEVE
  cat >"$MAIL_SIEVE_DIR/learn-ham.sieve" <<'SIEVE'
# Managed by SPanel (Email addon). Moved out of Junk: Rspamd learns it as ham,
# unless it went to Trash.
require ["vnd.dovecot.pipe", "copy", "imapsieve", "environment", "variables"];
if environment :matches "imap.mailbox" "*" {
  set "mailbox" "${1}";
}
if string "${mailbox}" "Trash" {
  stop;
}
pipe :copy "spanel-learn-ham";
SIEVE
  install -d -o root -g root -m 0755 "$MAIL_SIEVE_DIR/bin"
  local kind
  for kind in spam ham; do
    printf '#!/bin/sh\n# Managed by SPanel (Email addon). Runs as the mailbox owner: queues the message.\nexec /usr/bin/python3 -I %s learn-enqueue %s\n' \
      "$MAIL_TOOL" "$kind" >"$MAIL_SIEVE_DIR/bin/spanel-learn-${kind}"
    chmod 0755 "$MAIL_SIEVE_DIR/bin/spanel-learn-${kind}"
  done
  chmod 0644 "$MAIL_SIEVE_DIR"/learn-spam.sieve "$MAIL_SIEVE_DIR"/learn-ham.sieve
  # Compiled here, as root: the mailbox owners could not write the result.
  sievec "$MAIL_SIEVE_DIR/spam-to-junk.sieve" >>"$MAIL_INSTALL_LOG" 2>&1 \
    || deny "could not compile the spam Sieve script (see ${MAIL_INSTALL_LOG})"
  chmod 0644 "$MAIL_SIEVE_DIR"/spam-to-junk.svbin
  # The learn scripts need the pipe extension, which only the IMAPSieve
  # configuration enables: Dovecot compiles them itself when first used.
  rm -f "$MAIL_SIEVE_DIR"/learn-spam.svbin "$MAIL_SIEVE_DIR"/learn-ham.svbin
}

mail_write_learn_service() {
  # The spool mailbox owners queue messages into (they can add files but not
  # list or read anyone else's), and the root service that hands them to
  # Rspamd's controller with its key.
  install -d -o root -g root -m 1733 "$MAIL_LEARN_SPOOL"
  cat >/etc/systemd/system/spanel-mail-learn.service <<UNIT
[Unit]
Description=SPanel: hand messages moved in and out of Junk to Rspamd
After=rspamd.service

[Service]
Type=oneshot
ExecStart=/usr/bin/python3 -I ${MAIL_TOOL} learn-process ${MAIL_LEARN_SPOOL} ${MAIL_RSPAMD_KEY_FILE}
UNIT
  # Every minute rather than on a change of the directory: a file a mailbox
  # owner leaves there must not make the service run back to back.
  cat >/etc/systemd/system/spanel-mail-learn.timer <<UNIT
[Unit]
Description=SPanel: hand the spam-training queue to Rspamd every minute

[Timer]
OnBootSec=2min
OnUnitActiveSec=1min
AccuracySec=15s

[Install]
WantedBy=timers.target
UNIT
  rm -f /etc/systemd/system/spanel-mail-learn.path
  systemctl daemon-reload
  systemctl enable --now spanel-mail-learn.timer >/dev/null 2>&1 || true
}

mail_write_quota_warning() {
  # Dovecot runs this as user dovecot when a mailbox crosses 80% or 95% of its
  # quota; the mail tool checks the mailbox exists and mails it once a day.
  install -d -o root -g root -m 0755 "$MAIL_TOOL_DIR"
  printf '#!/bin/sh\n# Managed by SPanel (Email addon): warns a mailbox that is filling up.\nexec /usr/bin/python3 -I %s quota-warning "$@"\n' \
    "$MAIL_TOOL" >"$MAIL_QUOTA_WARNING"
  chmod 0755 "$MAIL_QUOTA_WARNING"
  install -d -o dovecot -g dovecot -m 0750 /var/lib/spanel-mail /var/lib/spanel-mail/quota-warnings
}

mail_rspamd_group() {
  if getent group _rspamd >/dev/null; then printf '_rspamd'; else printf 'root'; fi
}

mail_write_rspamd_conf() {
  local key group header rewrite reject greylist subject_tag
  group="$(mail_rspamd_group)"
  install -d -o root -g spanel -m 0750 /etc/spanel
  if [[ ! -s "$MAIL_RSPAMD_KEY_FILE" ]]; then
    # Made 0640 while still empty, then filled.
    install -m 0640 -o root -g spanel /dev/null "$MAIL_RSPAMD_KEY_FILE"
    openssl rand -hex 24 >"$MAIL_RSPAMD_KEY_FILE"
  fi
  chown root:spanel "$MAIL_RSPAMD_KEY_FILE"
  chmod 0640 "$MAIL_RSPAMD_KEY_FILE"
  key="$(tr -d '[:space:]' <"$MAIL_RSPAMD_KEY_FILE")"
  read -r header rewrite reject greylist subject_tag < <(python3 - "$MAIL_SETTINGS_FILE" <<'PY'
import json
import re
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        raw = json.load(handle)
except (OSError, ValueError):
    raw = {}
raw = raw if isinstance(raw, dict) else {}


def score(key, fallback):
    try:
        value = float(raw.get(key, fallback))
    except (TypeError, ValueError):
        return fallback
    return value if 1 <= value <= 100 else fallback


header = score("spam_header_score", 6.0)
reject = score("spam_reject_score", 15.0)
if reject <= header:
    reject = header + 1
rewrite = score("spam_rewrite_score", min(reject - 0.5, header + 2.0))
if rewrite < header or rewrite >= reject:
    rewrite = min(reject - 0.5, header + 2.0)
raw_tag = str(raw.get("spam_subject_tag") or "[SPAM]").strip()
tag = re.sub(r'[^A-Za-z0-9_\-\[\]()*:! ]+', '', raw_tag)[:32].strip() or "[SPAM]"
print(f"{header:g}", f"{rewrite:g}", f"{reject:g}", "yes" if raw.get("greylisting", True) is not False else "no", tag)
PY
)
  [[ -n "${subject_tag:-}" ]] || subject_tag="[SPAM]"
  install -d -m 0755 "$MAIL_RSPAMD_LOCAL" "$MAIL_RSPAMD_OVERRIDE"

  # override.d, not local.d: local.d would merge with the stock secure_ip list,
  # which lets anything on loopback - customers' PHP included - in without a
  # password.
  install -m 0640 -o root -g "$group" /dev/null "$MAIL_RSPAMD_OVERRIDE/worker-controller.inc"
  cat >"$MAIL_RSPAMD_OVERRIDE/worker-controller.inc" <<EOF
${MAIL_MARKER}
# The panel reads Rspamd's history and statistics here with the key in ${MAIL_RSPAMD_KEY_FILE}.
bind_socket = "127.0.0.1:11334";
password = "${key}";
enable_password = "${key}";
secure_ip = [];
EOF
  cat >"$MAIL_RSPAMD_LOCAL/worker-normal.inc" <<EOF
${MAIL_MARKER}
# Exim asks this worker about each message from outside.
bind_socket = "127.0.0.1:11333";
count = 1;
EOF
  # Exim talks to the normal worker directly; the milter proxy is not needed.
  cat >"$MAIL_RSPAMD_OVERRIDE/worker-proxy.inc" <<EOF
${MAIL_MARKER}
enabled = false;
EOF
  cat >"$MAIL_RSPAMD_LOCAL/redis.conf" <<EOF
${MAIL_MARKER}
# Greylisting, the Bayes filter and the scan history keep their state in the
# server's own Redis, in a database of Rspamd's own (the panel uses 0).
servers = "127.0.0.1:6379";
db = "${MAIL_RSPAMD_REDIS_DB}";
EOF
  cat >"$MAIL_RSPAMD_LOCAL/history_redis.conf" <<EOF
${MAIL_MARKER}
nrows = 2000;
EOF
  cat >"$MAIL_RSPAMD_LOCAL/actions.conf" <<EOF
${MAIL_MARKER}
reject = ${reject};
add_header = ${header};
greylist = $([[ "$greylist" == "yes" ]] && echo 4 || echo null);
rewrite_subject = ${rewrite};
subject = "${subject_tag} %s";
EOF
  cat >"$MAIL_RSPAMD_LOCAL/greylist.conf" <<EOF
${MAIL_MARKER}
enabled = $([[ "$greylist" == "yes" ]] && echo true || echo false);
EOF
  cat >"$MAIL_RSPAMD_LOCAL/classifier-bayes.conf" <<EOF
${MAIL_MARKER}
autolearn = true;
EOF
  # Exim signs outgoing mail itself; Rspamd only scans what arrives.
  cat >"$MAIL_RSPAMD_LOCAL/dkim_signing.conf" <<EOF
${MAIL_MARKER}
enabled = false;
EOF
  cat >"$MAIL_RSPAMD_LOCAL/arc.conf" <<EOF
${MAIL_MARKER}
enabled = false;
EOF
  mail_write_rspamd_resolver "$(cat "$MAIL_EXIM_DIR/resolver" 2>/dev/null || echo local)"
  local list
  for list in spanel-allow-senders spanel-allow-domains spanel-block-senders spanel-block-domains; do
    [[ -f "$MAIL_RSPAMD_LOCAL/${list}.map" ]] || install -m 0644 -o root -g root /dev/null "$MAIL_RSPAMD_LOCAL/${list}.map"
  done
  # The allowlist & blocklist: envelope sender or From header, as an address or a domain.
  # A score rather than an early "accept": Rspamd leaves early verdicts out of
  # its history, and an allowed/blocked message must still show in the log.
  cat >"$MAIL_RSPAMD_LOCAL/multimap.conf" <<EOF
${MAIL_MARKER}
SPANEL_ALLOW_SENDER {
  type = "from";
  filter = "email:addr";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-allow-senders.map";
  score = -50.0;
  description = "Sender on the SPanel allowlist";
}
SPANEL_ALLOW_SENDER_MIME {
  type = "header";
  header = "From";
  filter = "email:addr";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-allow-senders.map";
  score = -50.0;
  description = "From address on the SPanel allowlist";
}
SPANEL_ALLOW_DOMAIN {
  type = "from";
  filter = "email:domain";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-allow-domains.map";
  score = -50.0;
  description = "Sender domain on the SPanel allowlist";
}
SPANEL_ALLOW_DOMAIN_MIME {
  type = "header";
  header = "From";
  filter = "email:domain";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-allow-domains.map";
  score = -50.0;
  description = "From domain on the SPanel allowlist";
}
SPANEL_BLOCK_SENDER {
  type = "from";
  filter = "email:addr";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-block-senders.map";
  score = 50.0;
  description = "Sender on the SPanel blocklist";
}
SPANEL_BLOCK_SENDER_MIME {
  type = "header";
  header = "From";
  filter = "email:addr";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-block-senders.map";
  score = 50.0;
  description = "From address on the SPanel blocklist";
}
SPANEL_BLOCK_DOMAIN {
  type = "from";
  filter = "email:domain";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-block-domains.map";
  score = 50.0;
  description = "Sender domain on the SPanel blocklist";
}
SPANEL_BLOCK_DOMAIN_MIME {
  type = "header";
  header = "From";
  filter = "email:domain";
  map = "file://${MAIL_RSPAMD_LOCAL}/spanel-block-domains.map";
  score = 50.0;
  description = "From domain on the SPanel blocklist";
}
EOF
  chmod 0644 "$MAIL_RSPAMD_LOCAL"/worker-normal.inc "$MAIL_RSPAMD_OVERRIDE"/worker-proxy.inc \
    "$MAIL_RSPAMD_LOCAL"/redis.conf "$MAIL_RSPAMD_LOCAL"/history_redis.conf "$MAIL_RSPAMD_LOCAL"/greylist.conf \
    "$MAIL_RSPAMD_LOCAL"/actions.conf "$MAIL_RSPAMD_LOCAL"/multimap.conf "$MAIL_RSPAMD_LOCAL"/classifier-bayes.conf \
    "$MAIL_RSPAMD_LOCAL"/dkim_signing.conf "$MAIL_RSPAMD_LOCAL"/arc.conf
  if ! rspamadm configtest >>"$MAIL_INSTALL_LOG" 2>&1; then
    deny "the Rspamd configuration SPanel wrote does not load (see ${MAIL_INSTALL_LOG})"
  fi
}

mail_spam_enabled() {
  python3 - "$MAIL_SETTINGS_FILE" <<'PY'
import json
import sys

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        raw = json.load(handle)
except (OSError, ValueError):
    raw = {}
print("no" if isinstance(raw, dict) and raw.get("spam_enabled") is False else "yes")
PY
}

mail_apply_spam_service() {
  # The filter on: Unbound and Rspamd running and answering. Off: stopped.
  local waited
  if [[ "$(mail_spam_enabled)" == "yes" ]]; then
    systemctl enable unbound rspamd >/dev/null 2>&1 || true
    systemctl restart unbound 2>>"$MAIL_INSTALL_LOG" || deny "Unbound did not start - journalctl -u unbound -n 50 says why"
    waited=0
    while (( waited < 3 )); do
      mail_unbound_answers && break
      sleep 2
      waited=$((waited + 1))
    done
    if mail_unbound_answers; then
      mail_write_rspamd_resolver local
    else
      # Many providers let DNS out only to their own resolvers, as they do
      # port 25. Unbound is no use then: off, and Rspamd asks the system's.
      systemctl disable --now unbound >/dev/null 2>&1 || true
      mail_write_rspamd_resolver system
    fi
    if systemctl is-active --quiet rspamd; then
      systemctl reload rspamd 2>>"$MAIL_INSTALL_LOG" || systemctl restart rspamd
    else
      systemctl restart rspamd 2>>"$MAIL_INSTALL_LOG" || deny "Rspamd did not start - journalctl -u rspamd -n 50 says why"
    fi
    waited=0
    while (( waited < 60 )); do
      mail_rspamd_answers && break
      sleep 1
      waited=$((waited + 1))
    done
    mail_rspamd_answers || deny "Rspamd is running but does not answer on 127.0.0.1:11333 and 11334"
  else
    systemctl disable --now rspamd unbound >/dev/null 2>&1 || true
  fi
}

mail_configure() {
  # The server-wide mail settings and the relays, as JSON on stdin:
  #   {"auth_rate_per_hour", "local_rate_per_hour", "max_message_mb",
  #    "spam_enabled", "spam_header_score", "spam_reject_score", "greylisting",
  #    "allow_senders": [...], "allow_domains": [...],
  #    "relays": [{"id", "host", "port", "tls", "username", "password"}]}
  # Saves them (passwords apart, in relay_credentials), then rewrites Exim's
  # and Rspamd's configuration and reloads them. Which domain uses which relay
  # is mail-sync's.
  [[ -f "$MAIL_EXIM_CONF" ]] || deny "the Email addon is not installed"
  if command -v flock >/dev/null 2>&1; then
    exec 9>/run/spanel-mail-install.lock
    flock -w 120 9 || deny "another Email addon operation is currently running - wait for it to finish"
  fi
  local payload status=0 previous
  payload="$(mktemp)"
  head -c 2000000 >"$payload"
  previous="$(mktemp)"
  cp -a "$MAIL_SETTINGS_FILE" "$previous" 2>/dev/null || : >"$previous"
  python3 - "$payload" "$MAIL_SETTINGS_FILE" "$MAIL_EXIM_DIR" "$MAIL_RSPAMD_LOCAL" <<'PY' || status=$?
import base64
import grp
import ipaddress
import json
import os
import re
import sys

payload_path, settings_path, exim_dir, rspamd_dir = sys.argv[1:5]
HOST_RE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
ADDRESS_RE = re.compile(r"^[A-Za-z0-9._%+=-]{1,64}@[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
DOMAIN_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+$")
TRANSPORT = {"starttls": "relay_smtp", "ssl": "relay_smtps", "none": "relay_smtp_plain"}


def fail(message):
    print(f"spanel-helper: {message}", file=sys.stderr)
    sys.exit(1)


try:
    with open(payload_path, encoding="utf-8") as handle:
        data = json.load(handle)
except (OSError, ValueError):
    fail("mail-configure expects its settings as JSON on stdin")
if not isinstance(data, dict):
    fail("mail-configure expects a JSON object")
try:
    with open(settings_path, encoding="utf-8") as handle:
        saved = json.load(handle)
except (OSError, ValueError):
    saved = {}
saved = saved if isinstance(saved, dict) else {}


def whole(key, low, high):
    try:
        value = int(data.get(key))
    except (TypeError, ValueError):
        fail(f"{key} must be a whole number")
    if not low <= value <= high:
        fail(f"{key} must be between {low} and {high}")
    return value


def score(key):
    try:
        value = float(data.get(key))
    except (TypeError, ValueError):
        fail(f"{key} must be a number")
    if not 1 <= value <= 100:
        fail(f"{key} must be between 1 and 100")
    return value


def whole_opt(key, low, high, fallback):
    if data.get(key) is None:
        return fallback
    return whole(key, low, high)


def score_opt(key, fallback):
    if data.get(key) is None:
        return fallback
    return score(key)


header_val = score("spam_header_score")
reject_val = score("spam_reject_score")
if reject_val <= header_val:
    fail("the reject score must be higher than the Junk score")
rewrite_val = score_opt("spam_rewrite_score", min(reject_val - 0.5, header_val + 2.0))
if not (header_val <= rewrite_val < reject_val):
    rewrite_val = min(reject_val - 0.5, header_val + 2.0)
raw_subject_tag = str(data.get("spam_subject_tag") or saved.get("spam_subject_tag") or "[SPAM]").strip()
subject_tag = re.sub(r'[^A-Za-z0-9_\-\[\]()*:! ]+', '', raw_subject_tag)[:32].strip() or "[SPAM]"

domain_rate_default = whole_opt("domain_rate_per_hour", 0, 100000, int(saved.get("domain_rate_per_hour", 500) or 500))
raw_domain_limits = data.get("domain_rate_limits")
if raw_domain_limits is None:
    raw_domain_limits = saved.get("domain_rate_limits") or {}
if not isinstance(raw_domain_limits, dict):
    fail("domain_rate_limits must be an object mapping domain to hourly rate")
domain_rate_limits = {}
ratelimit_lines = []
for dom_key, dom_val in sorted(raw_domain_limits.items()):
    dom_clean = str(dom_key).strip().lower()
    if not DOMAIN_RE.fullmatch(dom_clean):
        fail(f"invalid domain in domain_rate_limits: {dom_key!r}")
    try:
        lim_int = int(dom_val)
    except (TypeError, ValueError):
        fail(f"invalid rate limit for {dom_clean}")
    if not 1 <= lim_int <= 100000:
        fail(f"rate limit for {dom_clean} must be between 1 and 100000")
    domain_rate_limits[dom_clean] = lim_int
    ratelimit_lines.append(f"{dom_clean}: {lim_int}")
if domain_rate_default > 0:
    ratelimit_lines.append(f"*: {domain_rate_default}")

settings = {
    "hostname": saved.get("hostname") or "localhost.localdomain",
    "auth_rate_per_hour": whole("auth_rate_per_hour", 0, 100000),
    "local_rate_per_hour": whole("local_rate_per_hour", 0, 100000),
    "domain_rate_per_hour": domain_rate_default,
    "auto_hold_on_rate_exceed": bool(data.get("auto_hold_on_rate_exceed", saved.get("auto_hold_on_rate_exceed", True))),
    "domain_rate_limits": domain_rate_limits,
    "max_message_mb": whole("max_message_mb", 1, 200),
    "spam_enabled": bool(data.get("spam_enabled", True)),
    "spam_header_score": header_val,
    "spam_rewrite_score": rewrite_val,
    "spam_reject_score": reject_val,
    "spam_subject_tag": subject_tag,
    "greylisting": bool(data.get("greylisting", True)),
}

senders = [str(item).strip().lower() for item in data.get("allow_senders") or []]
domains = [str(item).strip().lower() for item in data.get("allow_domains") or []]
block_senders = [str(item).strip().lower() for item in data.get("block_senders") or []]
block_domains = [str(item).strip().lower() for item in data.get("block_domains") or []]
if len(senders) > 5000 or len(domains) > 5000 or len(block_senders) > 5000 or len(block_domains) > 5000:
    fail("the allowlist and blocklist are limited to 5000 senders and 5000 domains each")
for item in senders:
    if not ADDRESS_RE.fullmatch(item):
        fail(f"invalid sender address on the allowlist: {item!r}")
for item in domains:
    if not DOMAIN_RE.fullmatch(item):
        fail(f"invalid domain on the allowlist: {item!r}")
for item in block_senders:
    if not ADDRESS_RE.fullmatch(item):
        fail(f"invalid sender address on the blocklist: {item!r}")
for item in block_domains:
    if not DOMAIN_RE.fullmatch(item):
        fail(f"invalid domain on the blocklist: {item!r}")

relays = data.get("relays") or []
if not isinstance(relays, list) or len(relays) > 20:
    fail("at most 20 relays")
hosts, transports, auth, credentials = [], [], [], []
seen_ids, seen_auth_hosts = set(), set()
for relay in relays:
    if not isinstance(relay, dict):
        fail("a relay must be an object")
    rid = str(relay.get("id") or "")
    host = str(relay.get("host") or "").strip().lower().rstrip(".")
    tls = str(relay.get("tls") or "starttls")
    try:
        port = int(relay.get("port") or 587)
    except (TypeError, ValueError):
        port = 0
    if not ID_RE.fullmatch(rid) or rid == "direct" or rid in seen_ids:
        fail(f"invalid relay id {rid!r}")
    seen_ids.add(rid)
    try:
        ipaddress.IPv4Address(host)
        if tls != "none":
            fail("a relay reached over TLS is named, not an IP address: its certificate is checked against the name")
    except ValueError:
        if not HOST_RE.fullmatch(host):
            fail(f"invalid relay host {host!r}")
    if not 1 <= port <= 65535 or tls not in TRANSPORT:
        fail(f"invalid port or TLS for relay {rid}")
    hosts.append(f"{rid}: {host}::{port} byname")
    transports.append(f"{rid}: {TRANSPORT[tls]}")
    user, secret = str(relay.get("username") or ""), str(relay.get("password") or "")
    if user:
        for label, value in (("user name", user), ("password", secret)):
            if not value or len(value) > 512 or any(ord(char) < 32 or ord(char) == 127 for char in value) \
                    or value != value.strip():
                fail(f"invalid {label} for relay {rid}")
        if host in seen_auth_hosts:
            fail(f"two relays sign in to {host}: one host carries one login")
        seen_auth_hosts.add(host)
        auth.append(f"{host}: {rid}")
        credentials.append(f"{rid}.user: {base64.b64encode(user.encode()).decode()}")
        credentials.append(f"{rid}.pass: {base64.b64encode(secret.encode()).decode()}")

gid = grp.getgrnam("Debian-exim").gr_gid


def write(path, text, mode, group):
    fd = os.open(path + ".new", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    try:
        os.fchown(fd, 0, group)
        os.fchmod(fd, mode)
        os.write(fd, text.encode())
    finally:
        os.close(fd)
    os.replace(path + ".new", path)


def lines(items):
    return "".join(item + "\n" for item in items)


write(os.path.join(exim_dir, "relay_hosts"), lines(hosts), 0o640, gid)
write(os.path.join(exim_dir, "relay_transports"), lines(transports), 0o640, gid)
write(os.path.join(exim_dir, "relay_auth"), lines(auth), 0o640, gid)
write(os.path.join(exim_dir, "relay_credentials"), lines(credentials), 0o640, gid)
write(os.path.join(exim_dir, "ratelimits"), lines(ratelimit_lines), 0o640, gid)
if os.path.isdir("/etc/exim4"):
    write("/etc/exim4/spanel_ratelimits", lines(ratelimit_lines), 0o640, gid)
write(os.path.join(rspamd_dir, "spanel-allow-senders.map"), lines(sorted(set(senders))), 0o644, 0)
write(os.path.join(rspamd_dir, "spanel-allow-domains.map"), lines(sorted(set(domains))), 0o644, 0)
write(os.path.join(rspamd_dir, "spanel-block-senders.map"), lines(sorted(set(block_senders))), 0o644, 0)
write(os.path.join(rspamd_dir, "spanel-block-domains.map"), lines(sorted(set(block_domains))), 0o644, 0)
settings["relays"] = sorted(seen_ids)
write(settings_path, json.dumps(settings, indent=2, sort_keys=True), 0o600, 0)
print(f"{len(hosts)} relays")
PY
  rm -f "$payload"
  if [[ $status -ne 0 ]]; then
    rm -f "$previous"
    exit "$status"
  fi
  if ! ( mail_write_exim_conf ) || ! ( mail_write_rspamd_conf ); then
    # A setting the services refuse leaves the previous ones in force.
    cp -a "$previous" "$MAIL_SETTINGS_FILE"
    rm -f "$previous"
    ( mail_write_exim_conf ) >/dev/null 2>&1 || true
    ( mail_write_rspamd_conf ) >/dev/null 2>&1 || true
    deny "the mail server refused these settings (see ${MAIL_INSTALL_LOG}); the previous ones are still in force"
  fi
  rm -f "$previous"
  mail_apply_spam_service
  if systemctl is-active --quiet exim4; then
    systemctl reload exim4 2>/dev/null || systemctl restart exim4
    # Mail that waited under the old settings is tried again now.
    setsid exim4 -qf >/dev/null 2>&1 < /dev/null &
  fi
  echo "Mail settings applied."
}

mail_reconfigure() {
  # An update brought a newer helper: Exim's and Dovecot's configuration and
  # the Sieve scripts are written again from what is saved, so a server
  # installed before a feature gets it without reinstalling the addon.
  # Nothing to do where the addon was never installed.
  if [[ ! -f "$MAIL_EXIM_CONF" ]] || ! grep -qF "$MAIL_MARKER" "$MAIL_EXIM_CONF"; then
    echo "The Email addon is not installed; nothing to reconfigure."
    return 0
  fi
  if command -v flock >/dev/null 2>&1; then
    exec 9>/run/spanel-mail-install.lock
    flock -w 120 9 || deny "another Email addon operation is currently running - wait for it to finish"
  fi
  mail_ensure_maps
  mail_write_tls_script
  "$MAIL_TLS_SCRIPT" >/dev/null 2>&1 || true
  mail_write_exim_conf
  mail_write_sieve
  mail_write_quota_warning
  if [[ -f "$WEBMAIL_HOME/.spanel" ]]; then
    mail_apply_webmail_lo_guard
  fi
  mail_write_dovecot_conf
  mail_write_learn_service
  if systemctl is-active --quiet dovecot; then
    systemctl reload dovecot 2>/dev/null || systemctl restart dovecot
    if command -v ss >/dev/null 2>&1 && ! ss -H -lnt "sport = :${WEBMAIL_IMAP_PORT:-14143}" 2>/dev/null | grep -q .; then
      systemctl restart dovecot 2>/dev/null || true
    fi
  fi
  if [[ -f "$WEBMAIL_HOME/.spanel" ]]; then
    local candidate webmail_changed=0 req_changed=0
    local wm_imap_host="${WEBMAIL_IMAP_HOST:-127.0.0.96}" wm_imap_port="${WEBMAIL_IMAP_PORT:-14143}"
    if [[ -f "$WEBMAIL_ENV" ]] && (
      [[ "$(mail_env_value IMAP_HOST)" != "$wm_imap_host" ]] ||
      [[ "$(mail_env_value IMAP_PORT)" != "$wm_imap_port" ]] ||
      [[ "$(mail_env_value IMAP_SOURCE_IP)" != "$wm_imap_host" ]]
    ); then
      local auth_secret sso_secret master_password
      auth_secret="$(mail_env_value AUTH_SECRET)"
      [[ -n "$auth_secret" ]] || auth_secret="$(openssl rand -hex 32)"
      sso_secret="$(mail_env_value SSO_SECRET)"
      [[ -n "$sso_secret" ]] || sso_secret="$(openssl rand -hex 32)"
      master_password="$(mail_env_value SSO_MASTER_PASSWORD)"
      [[ -n "$master_password" ]] || master_password="$(openssl rand -hex 24)"
      install -m 0640 -o root -g SPanel-webmail /dev/null "${WEBMAIL_ENV}.new"
      cat >"${WEBMAIL_ENV}.new" <<EOF
${MAIL_MARKER} Rewritten each time the addon is installed.
AUTH_SECRET=${auth_secret}
# Dovecot and Exim on this server, over dedicated loopback channel.
IMAP_HOST=${wm_imap_host}
IMAP_PORT=${wm_imap_port}
IMAP_SOURCE_IP=${wm_imap_host}
IMAP_SECURE=false
SMTP_HOST=127.0.0.1
SMTP_PORT=587
SMTP_SECURE=false
ENABLE_CADDY_AUTOMATION=false
# Single sign-on from SPanel.
SSO_SECRET=${sso_secret}
SSO_MASTER_USER=${WEBMAIL_MASTER_USER}
SSO_MASTER_PASSWORD=${master_password}
SSO_MASTER_SEPARATOR=*
EOF
      mv -f "${WEBMAIL_ENV}.new" "$WEBMAIL_ENV"
      webmail_changed=1
    fi
    if [[ -f "$WEBMAIL_UNIT" ]] && ! grep -q 'mail-webmail-lo-guard' "$WEBMAIL_UNIT" 2>/dev/null; then
      cat >"$WEBMAIL_UNIT" <<UNIT
[Unit]
Description=SPanel Webmail (Email addon)
After=network-online.target dovecot.service exim4.service
Wants=network-online.target

[Service]
Type=simple
User=SPanel-webmail
Group=SPanel-webmail
WorkingDirectory=${WEBMAIL_HOME}/src/backend
EnvironmentFile=${WEBMAIL_ENV}
Environment=DATA_DIR=${WEBMAIL_HOME}/data
Environment=HOST=127.0.0.1
Environment=PORT=${WEBMAIL_PORT}
Environment=PYTHONDONTWRITEBYTECODE=1
ExecStartPre=+/usr/local/sbin/spanel-helper mail-webmail-lo-guard
ExecStart=${WEBMAIL_HOME}/venv/bin/python ${WEBMAIL_HOME}/src/backend/main.py
Restart=always
RestartSec=5
PrivateTmp=true
ProtectSystem=full
NoNewPrivileges=true
ReadWritePaths=${WEBMAIL_HOME}/data

[Install]
WantedBy=multi-user.target
UNIT
      systemctl daemon-reload
      webmail_changed=1
    fi
    for candidate in "${WEBMAIL_BUNDLED_DIR}/backend" "/opt/spanel-source/installer/files/webmail/backend"; do
      if [[ -d "$candidate" && ! -L "$candidate" && "$(stat -c '%u' "$candidate" 2>/dev/null || echo 0)" == "0" ]] \
         && [[ -f "${candidate}/main.py" && ! -L "${candidate}/main.py" && -f "${candidate}/requirements.txt" && ! -L "${candidate}/requirements.txt" ]]; then
        install -d -o root -g root -m 0755 "$WEBMAIL_HOME/src" "$WEBMAIL_HOME/src/backend"
        if ! cmp -s "${candidate}/main.py" "$WEBMAIL_HOME/src/backend/main.py" 2>/dev/null; then
          install -m 0755 -o root -g root "${candidate}/main.py" "$WEBMAIL_HOME/src/backend/main.py"
          webmail_changed=1
        fi
        if ! cmp -s "${candidate}/requirements.txt" "$WEBMAIL_HOME/src/backend/requirements.txt" 2>/dev/null; then
          local pip_ok=0
          if [[ -x "$WEBMAIL_HOME/venv/bin/python" ]]; then
            chown -R SPanel-webmail:SPanel-webmail "$WEBMAIL_HOME/venv" 2>/dev/null || true
            if command -v runuser >/dev/null 2>&1; then
              runuser -u SPanel-webmail -- "$WEBMAIL_HOME/venv/bin/python" -m pip install --quiet --disable-pip-version-check --only-binary :all: \
                -r "${candidate}/requirements.txt" >>"$MAIL_INSTALL_LOG" 2>&1 && pip_ok=1
            else
              "$WEBMAIL_HOME/venv/bin/python" -m pip install --quiet --disable-pip-version-check --only-binary :all: \
                -r "${candidate}/requirements.txt" >>"$MAIL_INSTALL_LOG" 2>&1 && pip_ok=1
            fi
            chown -R root:root "$WEBMAIL_HOME/venv" 2>/dev/null || true
          fi
          if [[ "$pip_ok" -eq 1 ]]; then
            install -m 0644 -o root -g root "${candidate}/requirements.txt" "$WEBMAIL_HOME/src/backend/requirements.txt"
            req_changed=1
            webmail_changed=1
          fi
        fi
        break
      fi
    done
    if [[ "$webmail_changed" -eq 1 ]]; then
      systemctl is-active --quiet spanel-webmail && systemctl restart spanel-webmail 2>/dev/null || true
    fi
    if [[ -f "$WEBMAIL_NGINX" ]] && (
      ! grep -q 'zone=spanel_webmail_login' "$WEBMAIL_NGINX" 2>/dev/null ||
      ! grep -q 'spanel_webmail_login_key' "$WEBMAIL_NGINX" 2>/dev/null ||
      ! grep -q 'X-Forwarded-Host ""' "$WEBMAIL_NGINX" 2>/dev/null
    ); then
      mail_write_webmail_nginx
    fi
  fi
  if systemctl is-active --quiet exim4; then systemctl reload exim4 2>/dev/null || systemctl restart exim4; fi
  echo "Mail configuration rewritten."
}

require_dkim_selector() {
  [[ "$1" =~ ^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$ ]] || deny "invalid DKIM selector: $1"
}

mail_dkim_key() {
  # The key file of a domain's selector: "spanel" is dkim/<domain>.pem, the
  # key every domain had before rotation; any other is dkim/<selector>/<domain>.pem.
  if [[ "$2" == "spanel" ]]; then
    printf '%s/dkim/%s.pem' "$MAIL_EXIM_DIR" "$1"
  else
    printf '%s/dkim/%s/%s.pem' "$MAIL_EXIM_DIR" "$2" "$1"
  fi
}

mail_dkim_active_selector() {
  awk -F': ' -v d="$1" '$1 == d { print $2; exit }' "$MAIL_EXIM_DIR/dkim_selectors" 2>/dev/null || true
}

mail_dkim() {
  # The DKIM public key (base64, one line) of a domain's selector for its DNS
  # record, making the key pair first when there is none. A rotation makes
  # the next selector's key this way, long before Exim signs with it.
  local domain="$1" selector="${2:-spanel}" key tmp
  require_domain "$domain"
  require_dkim_selector "$selector"
  key="$(mail_dkim_key "$domain" "$selector")"
  install -d -o root -g Debian-exim -m 0750 "$MAIL_EXIM_DIR/dkim" "$(dirname "$key")"
  if [[ ! -f "$key" ]]; then
    tmp="$(mktemp "$(dirname "$key")/.${domain}.XXXXXX")"
    chown root:Debian-exim "$tmp"
    chmod 0640 "$tmp"
    openssl genrsa -out "$tmp" 2048 >/dev/null 2>&1 || { rm -f "$tmp"; deny "could not create a DKIM key for ${domain}"; }
    chown root:Debian-exim "$tmp"
    chmod 0640 "$tmp"
    mv -f "$tmp" "$key"
  fi
  openssl rsa -in "$key" -pubout -outform DER 2>/dev/null | base64 -w0
  echo
}

mail_dkim_drop() {
  # A retired (or abandoned) selector's key goes. Never the one Exim signs with.
  local domain="$1" selector="$2" key
  require_domain "$domain"
  require_dkim_selector "$selector"
  if [[ "$(mail_dkim_active_selector "$domain")" == "$selector" ]] \
     || { [[ "$selector" == "spanel" ]] && [[ -z "$(mail_dkim_active_selector "$domain")" ]]; }; then
    deny "${selector} is the key ${domain} is signed with"
  fi
  key="$(mail_dkim_key "$domain" "$selector")"
  rm -f -- "$key"
  # A selector's own directory goes once empty; never dkim/ itself.
  if [[ "$selector" != "spanel" ]]; then rmdir -- "$(dirname "$key")" 2>/dev/null || true; fi
  echo "removed DKIM key ${selector} of ${domain}"
}

mail_dkim_export() {
  # Every DKIM key of a domain, for its owner's backup: {"selector": "PEM"}.
  local domain="$1"
  require_domain "$domain"
  python3 - "$MAIL_EXIM_DIR/dkim" "$domain" <<'PY'
import json
import os
import re
import sys

base, domain = sys.argv[1:3]
SELECTOR_RE = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
keys = {}
candidates = [("spanel", os.path.join(base, f"{domain}.pem"))]
try:
    names = sorted(os.listdir(base))
except OSError:
    names = []
for name in names:
    if SELECTOR_RE.fullmatch(name) and os.path.isdir(os.path.join(base, name)):
        candidates.append((name, os.path.join(base, name, f"{domain}.pem")))
for selector, path in candidates:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except OSError:
        continue
    with os.fdopen(fd, encoding="ascii", errors="replace") as handle:
        text = handle.read(20000)
    if "PRIVATE KEY-----" in text:
        keys[selector] = text
print(json.dumps(keys))
PY
}

mail_dkim_import() {
  # A DKIM private key from a backup, PEM on stdin, for a domain's selector:
  # checked to be an RSA key of 1024 to 4096 bits, then put in place and its
  # public key printed, as mail-dkim does.
  local domain="$1" selector="$2" key tmp bits
  require_domain "$domain"
  require_dkim_selector "$selector"
  key="$(mail_dkim_key "$domain" "$selector")"
  install -d -o root -g Debian-exim -m 0750 "$MAIL_EXIM_DIR/dkim" "$(dirname "$key")"
  tmp="$(mktemp "$(dirname "$key")/.${domain}.XXXXXX")"
  chown root:Debian-exim "$tmp"
  chmod 0640 "$tmp"
  head -c 16384 >"$tmp"
  bits="$(openssl rsa -in "$tmp" -noout -text 2>/dev/null | sed -nE 's/^Private-Key: \(([0-9]+) bit.*/\1/p' | head -n1 || true)"
  if [[ ! "$bits" =~ ^[0-9]+$ ]] || (( bits < 1024 || bits > 4096 )) || ! openssl rsa -in "$tmp" -check -noout >/dev/null 2>&1; then
    rm -f "$tmp"
    deny "not an RSA private key of 1024 to 4096 bits"
  fi
  mv -f "$tmp" "$key"
  openssl rsa -in "$key" -pubout -outform DER 2>/dev/null | base64 -w0
  echo
}

mail_log_tail() {
  local lines="$1"
  [[ "$lines" =~ ^[0-9]{1,4}$ ]] && (( lines >= 1 && lines <= 5000 )) || deny "invalid line count: $lines"
  tail -n "$lines" /var/log/exim4/mainlog 2>/dev/null || true
}

mail_queue_count() {
  exim4 -bpc 2>/dev/null || echo 0
}

require_queue_id() {
  # Exim's message ids: the 4.97+ form (Ubuntu 24.04) and the older one.
  [[ "$1" =~ ^[0-9A-Za-z]{6}-([0-9A-Za-z]{11}-[0-9A-Za-z]{4}|[0-9A-Za-z]{6}-[0-9A-Za-z]{2})$ ]] \
    || deny "invalid message id: $1"
}

mail_queue_list() {
  # The queue as `exim -bp` prints it, at most 4 MB of it; the panel parses it.
  exim4 -bp 2>/dev/null | head -c 4000000 || true
}

mail_queue_show() {
  # One message's envelope and headers (exim -Mvh), never its body.
  require_queue_id "$1"
  exim4 -Mvh "$1" 2>/dev/null | head -c 200000 || deny "no message ${1} in the queue"
}

mail_queue_action() {
  # retry | freeze | thaw | delete, for up to 100 messages.
  local action="$1" id flag
  shift
  [[ $# -ge 1 && $# -le 100 ]] || deny "usage: mail-queue-action <retry|freeze|thaw|delete> <id>..."
  for id in "$@"; do require_queue_id "$id"; done
  case "$action" in
    freeze) flag=-Mf ;;
    thaw) flag=-Mt ;;
    delete) flag=-Mrm ;;
    retry)
      # A delivery can take minutes: in the background, as exim4 -qf does.
      setsid timeout 600 exim4 -M "$@" >/dev/null 2>&1 < /dev/null &
      echo "retrying $# message(s)"
      return 0
      ;;
    *) deny "invalid queue action: $action" ;;
  esac
  # Exim says per message what it did (or that the message is gone).
  exim4 "$flag" "$@" 2>&1 | head -c 20000 || true
}

mail_queue_retry_all() {
  # Every message, frozen ones included, tried again now.
  setsid timeout 1800 exim4 -qff >/dev/null 2>&1 < /dev/null &
  echo "retrying the whole queue"
}

mail_rspamd_log() {
  local lines="$1"
  [[ "$lines" =~ ^[0-9]{1,4}$ ]] && (( lines >= 1 && lines <= 5000 )) || deny "invalid line count: $lines"
  tail -n "$lines" /var/log/rspamd/rspamd.log 2>/dev/null || true
}

mail_purge_webmail_sessions() {
  local target="$1" sess_dir="${WEBMAIL_HOME}/data/sessions"
  [[ -d "$sess_dir" && ! -L "$sess_dir" ]] || return 0
  python3 - "$sess_dir" "$target" <<'PY' 2>/dev/null || true
import json
import os
import sys

sess_dir, target = sys.argv[1], sys.argv[2].strip().lower()
if not target or not os.path.isdir(sess_dir):
    sys.exit(0)
is_domain = "@" not in target
for name in os.listdir(sess_dir):
    if not name.endswith(".json"):
        continue
    path = os.path.join(sess_dir, name)
    try:
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        email_addr = str(data.get("email") or "").strip().lower()
        if (is_domain and email_addr.endswith("@" + target)) or (not is_domain and email_addr == target):
            os.unlink(path)
    except Exception:
        pass
PY
}

mail_purge_domain() {
  # A mail domain removed in the panel: its mail, from its owner's home, and
  # its DKIM key. mail/ and mail/<domain>/ are root's, so the path cannot be
  # redirected; rm does not follow links inside it.
  local user="$1" domain="$2" dir
  require_linux_user "$user"
  require_domain "$domain"
  mail_purge_webmail_sessions "$domain"
  dir="/home/${user}/mail/${domain}"
  if [[ -L "$dir" ]]; then
    rm -f -- "$dir"
  elif [[ -d "$dir" ]]; then
    rm -rf --one-file-system -- "$dir"
  fi
  rm -f -- "$MAIL_EXIM_DIR/dkim/${domain}.pem" "$MAIL_EXIM_DIR"/dkim/*/"${domain}.pem"
  echo "mail data removed: ${domain}"
}

mail_move_domain() {
  # Move a mail domain's maildirs from one Linux user's home to another's on
  # website ownership transfer. mail/ and mail/<domain>/ are root:spanel 0751;
  # each mailbox inside is owned by <new_user>:spanel.
  local old_user="$1" new_user="$2" domain="$3" src_dir dst_dir
  require_linux_user "$old_user"
  require_linux_user "$new_user"
  require_domain "$domain"
  [[ "$old_user" != "$new_user" ]] || return 0
  id -u "$new_user" >/dev/null 2>&1 || deny "no Linux user $new_user"
  mail_purge_webmail_sessions "$domain"
  src_dir="/home/${old_user}/mail/${domain}"
  dst_dir="/home/${new_user}/mail/${domain}"
  [[ -d "$src_dir" && ! -L "$src_dir" ]] || return 0
  [[ ! -L "/home/${old_user}/mail" ]] || deny "/home/${old_user}/mail cannot be a symlink"
  [[ ! -L "/home/${new_user}/mail" ]] || deny "/home/${new_user}/mail cannot be a symlink"
  install -d -o root -g spanel -m 0751 "/home/${new_user}/mail"
  if [[ -e "$dst_dir" || -L "$dst_dir" ]]; then
    deny "destination mail directory already exists: ${dst_dir}"
  fi
  mv -- "$src_dir" "$dst_dir"
  chown root:spanel "$dst_dir"
  chmod 0751 "$dst_dir"
  find "$dst_dir" \( -type l -o -type b -o -type c -o -type p -o -type s \) -delete 2>/dev/null || true
  find "$dst_dir" -mindepth 1 -exec chown -h "${new_user}:spanel" {} +
  echo "mail data moved: ${domain} (${old_user} -> ${new_user})"
}

mail_rspamd_answers() {
  local key
  key="$(tr -d '[:space:]' <"$MAIL_RSPAMD_KEY_FILE" 2>/dev/null)"
  [[ -n "$key" ]] || return 1
  [[ "$(curl -fsS -m 3 -H "Password: ${key}" http://127.0.0.1:11334/ping 2>/dev/null)" == pong* ]] \
    && [[ -n "$(ss -H -lnt 'sport = :11333' 2>/dev/null)" ]]
}

mail_exim_reload() {
  exim4 -bV >/dev/null 2>>"$MAIL_INSTALL_LOG" || return 1
  if systemctl is-active --quiet exim4; then
    systemctl reload exim4 2>/dev/null || systemctl restart exim4
  fi
}

mail_relay_test() {
  # Send one message to the given address now, and print what Exim logged
  # for it: delivered, deferred with the remote server's answer, or failed.
  # The log never holds the smarthost password.
  local to="$1" hostname msgid qid
  require_email "$to"
  [[ -f "$MAIL_EXIM_CONF" ]] || deny "the Email addon is not installed"
  hostname="$(awk -F' = ' '$1 == "primary_hostname" { print $2; exit }' "$MAIL_EXIM_CONF")"
  msgid="spanel-test-$(date +%s)-$(openssl rand -hex 4)@${hostname}"
  printf 'From: SPanel <postmaster@%s>\nTo: <%s>\nSubject: SPanel mail test\nDate: %s\nMessage-ID: <%s>\n\nThis is a test message sent from the SPanel on %s.\n' \
    "$hostname" "$to" "$(date -R)" "$msgid" "$hostname" \
    | exim4 -odq -oi -f "postmaster@${hostname}" -- "$to" >/dev/null 2>&1 || true
  qid="$(grep -a "id=${msgid}" /var/log/exim4/mainlog | tail -n1 | awk '{ print $3 }')"
  [[ -n "$qid" ]] || deny "Exim did not accept the test message"
  # -M delivers now even if an earlier failure set a retry time: a test after
  # fixing a password must try again, not report the old failure.
  timeout 90 exim4 -M "$qid" >/dev/null 2>&1 || true
  # Everything Exim said about it after accepting it: the remote server's own
  # answer ("535 ... not accepted") is on the authenticator lines, not the
  # delivery line.
  grep -a " ${qid} " /var/log/exim4/mainlog | grep -avE " (<=|Completed|removed by)" | tail -n 8 | cut -c1-600
}

mail_box_path() {
  # /home/<user>/mail/<domain>/<name>, checked piece by piece.
  local user="$1" domain="$2" name="$3"
  require_linux_user "$user"
  require_domain "$domain"
  [[ "$name" =~ ^[a-z0-9]([a-z0-9._-]{0,62}[a-z0-9])?$ && "$name" != *..* ]] || deny "invalid mailbox name: $name"
  printf '/home/%s/mail/%s/%s' "$user" "$domain" "$name"
}

mail_delete_box() {
  # The mailbox's mail goes with it. Its parents are root's, so the path
  # cannot be redirected; rm does not follow links inside it.
  local box
  box="$(mail_box_path "$1" "$2" "$3")"
  mail_purge_webmail_sessions "${3}@${2}"
  if [[ -L "$box" ]]; then
    rm -f -- "$box"
  elif [[ -d "$box" ]]; then
    rm -rf --one-file-system -- "$box"
  fi
  rmdir -- "/home/$1/mail/$2" 2>/dev/null || true
  echo "deleted ${3}@${2}"
}

mail_import() {
  # Put a mailbox's mail back from a backup, replacing what it holds now.
  # The staged copy is the panel's; it is copied into a directory only root
  # can enter, made the owner's there, and only then renamed into place, so
  # the owner never gets a directory root is still writing into.
  local user="$1" domain="$2" name="$3" src_arg="$4" box src parent work
  box="$(mail_box_path "$user" "$domain" "$name")"
  case "$src_arg" in
    /var/lib/spanel/import-stage/*) : ;;
    *) deny "staged source must be under /var/lib/spanel/import-stage" ;;
  esac
  [[ ! -L "$src_arg" ]] || deny "staged source cannot be a symlink"
  src=$(readlink -e -- "$src_arg") || deny "staged source not found"
  case "$src/" in
    /var/lib/spanel/import-stage/*/) : ;;
    *) deny "staged source escaped the import staging area" ;;
  esac
  [[ -d "$src" ]] || deny "staged source is not a directory"
  [[ "$(stat -c '%U' -- "$src")" == "spanel" ]] || deny "staged source must be owned by spanel"
  id -u "$user" >/dev/null 2>&1 || deny "no Linux user $user"
  parent="$(dirname "$box")"
  install -d -o root -g spanel -m 0751 "/home/${user}/mail" "$parent"
  work="$(mktemp -d "${parent}/.restore-XXXXXX")"
  chmod 0700 "$work"
  cp -a --no-preserve=ownership -- "$src/." "$work/"
  find "$work" \( -type l -o -type b -o -type c -o -type p -o -type s \) -delete 2>/dev/null || true
  # Modes first and the top directory's owner last: until then only root can
  # enter, so nothing inside can be swapped for a link while root works on it.
  find "$work" -mindepth 1 -type d -exec chmod 2750 {} +
  find "$work" -type f -exec chmod 0640 {} +
  find "$work" -mindepth 1 -exec chown -h "${user}:spanel" {} +
  chown "${user}:spanel" "$work"
  chmod 2750 "$work"
  if [[ -e "$box" || -L "$box" ]]; then
    rm -rf --one-file-system -- "$box"
  fi
  mv -T -- "$work" "$box"
  echo "restored ${name}@${domain}"
}

mail_webmail_host() {
  # webmail.<domain> on ports 80/443, with its own Let's Encrypt certificate.
  local domain="$1" email="${2:-}" name conf args rc=0
  require_domain "$domain"
  name="webmail.${domain}"
  conf="/etc/nginx/conf.d/00-spanel-webmail-${domain}.conf"
  [[ -f "$WEBMAIL_NGINX" ]] || deny "the Email addon is not installed"
  if ! grep -q 'zone=spanel_webmail_login' "$WEBMAIL_NGINX" 2>/dev/null \
     || ! grep -q 'spanel_webmail_login_key' "$WEBMAIL_NGINX" 2>/dev/null \
     || ! grep -q 'X-Forwarded-Host ""' "$WEBMAIL_NGINX" 2>/dev/null; then
    mail_write_webmail_nginx
  fi
  local prev_conf=""
  if [[ -f "$conf" ]]; then
    prev_conf="$(mktemp "${conf}.bak.XXXXXX")"
    cp -p -- "$conf" "$prev_conf"
  fi
  install -d -o root -g spanel -m 0755 /var/www/spanel-acme/.well-known/acme-challenge
  if [[ ! -f "/etc/letsencrypt/live/${name}/fullchain.pem" ]]; then
    cat >"$conf" <<NGINX
${MAIL_MARKER} webmail.${domain}, waiting for its certificate.
server {
    listen 80;
    server_name ${name};
    location ^~ /.well-known/acme-challenge/ {
        root /var/www/spanel-acme;
        default_type text/plain;
        try_files \$uri =404;
    }
    location / { return 404; }
}
NGINX
    nginx_ipv6_apply >/dev/null 2>&1 || true
    if ! nginx -t >/dev/null 2>&1; then
      if [[ -n "$prev_conf" && -f "$prev_conf" ]]; then mv -f -- "$prev_conf" "$conf"; else rm -f "$conf"; fi
      deny "nginx refused the server block for ${name}"
    fi
    systemctl reload nginx
    args=(certonly --webroot -w /var/www/spanel-acme --cert-name "$name" -d "$name"
          --non-interactive --agree-tos --keep-until-expiring --deploy-hook "systemctl reload nginx")
    if [[ -n "$email" ]]; then
      require_email "$email"
      args+=(--email "$email")
    else
      args+=(--register-unsafely-without-email)
    fi
    certbot "${args[@]}" >>"$MAIL_INSTALL_LOG" 2>&1 || rc=$?
    if [[ ! -f "/etc/letsencrypt/live/${name}/fullchain.pem" ]]; then
      if [[ -n "$prev_conf" && -f "$prev_conf" ]]; then mv -f -- "$prev_conf" "$conf"; else rm -f "$conf"; fi
      nginx -t >/dev/null 2>&1 && systemctl reload nginx
      deny "no certificate for ${name} (certbot exited ${rc}) - point ${name} at this server first"
    fi
  fi
  {
    printf '%s webmail.%s\n' "$MAIL_MARKER" "$domain"
    printf 'server {\n    listen 80;\n    server_name %s;\n' "$name"
    printf '    location ^~ /.well-known/acme-challenge/ {\n        root /var/www/spanel-acme;\n        default_type text/plain;\n        try_files $uri =404;\n    }\n'
    printf '    location / { return 301 https://$host$request_uri; }\n}\n'
    printf 'server {\n    listen 443 ssl;\n    server_name %s;\n' "$name"
    printf '    ssl_certificate /etc/letsencrypt/live/%s/fullchain.pem;\n' "$name"
    printf '    ssl_certificate_key /etc/letsencrypt/live/%s/privkey.pem;\n' "$name"
    printf '    ssl_protocols TLSv1.2 TLSv1.3;\n'
    mail_webmail_proxy_block
    printf '}\n'
  } >"$conf"
  nginx_ipv6_apply >/dev/null 2>&1 || true
  if ! nginx -t >/dev/null 2>&1; then
    if [[ -n "$prev_conf" && -f "$prev_conf" ]]; then mv -f -- "$prev_conf" "$conf"; else rm -f "$conf"; fi
    nginx -t >/dev/null 2>&1 && systemctl reload nginx
    deny "nginx refused the server block for ${name}"
  fi
  rm -f -- "$prev_conf"
  systemctl reload nginx
  echo "https://${name}"
}

mail_webmail_host_remove() {
  local domain="$1"
  require_domain "$domain"
  rm -f "/etc/nginx/conf.d/00-spanel-webmail-${domain}.conf" "/etc/nginx/conf.d/00-spanel-webmail-${domain}.conf.off"
  if nginx -t >/dev/null 2>&1; then systemctl reload nginx; fi
  echo "removed webmail.${domain}"
}

mail_webmail_hosts() {
  # The domains whose webmail.<domain> is served, one per line.
  local conf domain
  for conf in /etc/nginx/conf.d/00-spanel-webmail-*.conf; do
    [[ -f "$conf" ]] || continue
    grep -q "listen 443 ssl" "$conf" || continue
    domain="${conf#/etc/nginx/conf.d/00-spanel-webmail-}"
    printf '%s\n' "${domain%.conf}"
  done
}

# ---- A mail domain's own hosts: mail., mta-sts., autoconfig., autodiscover. ----
# One Let's Encrypt certificate named mail.<domain> covers the hosts the panel
# turned on (the same webroot flow as webmail.<domain>). nginx serves them;
# Exim and Dovecot answer mail.<domain> with it by SNI (tls_hosts, read by
# spanel-mail-tls, which certbot also runs on every renewal).
MAIL_HOSTS_DOCS="/var/www/spanel-mailhosts"
MAIL_TLS_HOSTS="${MAIL_EXIM_DIR}/tls_hosts"

mail_hosts_conf() {
  printf '/etc/nginx/conf.d/00-spanel-mailhosts-%s.conf' "$1"
}

mail_cert_covers() {
  # Whether the live certificate <name> covers every host in the comma list.
  local cert="/etc/letsencrypt/live/$1/fullchain.pem" host answer
  [[ -f "$cert" ]] || return 1
  for host in ${2//,/ }; do
    answer="$(openssl x509 -in "$cert" -noout -checkhost "$host" 2>/dev/null || true)"
    [[ "$answer" == *"does match"* ]] || return 1
  done
}

mail_hosts_register() {
  # "<host>: <certificate name>" in tls_hosts, or the host taken out ("" name).
  local host="$1" name="$2" tmp
  install -d -o root -g Debian-exim -m 0750 "$MAIL_EXIM_DIR"
  [[ -f "$MAIL_TLS_HOSTS" ]] || install -m 0640 -o root -g Debian-exim /dev/null "$MAIL_TLS_HOSTS"
  tmp="$(mktemp "${MAIL_TLS_HOSTS}.XXXXXX")"
  awk -F': ' -v h="$host" '$1 != h' "$MAIL_TLS_HOSTS" >"$tmp" || true
  [[ -z "$name" ]] || printf '%s: %s\n' "$host" "$name" >>"$tmp"
  chown root:Debian-exim "$tmp"
  chmod 0640 "$tmp"
  mv -f "$tmp" "$MAIL_TLS_HOSTS"
}

mail_hosts_apply() {
  # A mail domain's hosts, as JSON on stdin (checked by the mail tool):
  #   {"domain", "hosts": ["mail", "mta-sts", "autoconfig", "autodiscover"], "email",
  #    "mta_sts": {"mode": "testing"|"enforce"|"none", "max_age"} or null}
  # Issues (or extends) the certificate, writes what the hosts serve and the
  # nginx server blocks, and registers mail.<domain> for SNI. Prints the
  # names served.
  [[ -f "$WEBMAIL_NGINX" ]] || deny "the Email addon is not installed"
  [[ -f "$MAIL_TOOL" ]] || deny "${MAIL_TOOL} is missing - run the SPanel update again"
  local payload domain cert_name email names conf docs tmp host rc=0 had_tls=no
  local -a args
  payload="$(mktemp)"
  head -c 200000 >"$payload"
  # The tool's own sentence says what is wrong with the request.
  read -r domain cert_name email names < <(python3 -I "$MAIL_TOOL" mail-hosts-fields <"$payload") \
    || { rm -f "$payload"; exit 1; }
  require_domain "$domain"
  conf="$(mail_hosts_conf "$domain")"
  docs="${MAIL_HOSTS_DOCS}/${domain}"
  install -d -o root -g spanel -m 0755 /var/www/spanel-acme/.well-known/acme-challenge
  install -d -o root -g root -m 0755 "$MAIL_HOSTS_DOCS" "$docs"
  [[ -f "$conf" ]] && grep -q 'listen 443 ssl' "$conf" && had_tls=yes
  tmp="$(mktemp)"
  if ! mail_cert_covers "$cert_name" "$names"; then
    # Port 80 for the challenge first, for every name.
    python3 -I "$MAIL_TOOL" mailhosts-nginx "$docs" http <"$payload" >"$tmp" || { rm -f "$payload" "$tmp"; deny "could not write the mail hosts' server block"; }
    [[ "$had_tls" == "yes" ]] && cp -a "$conf" "${conf}.previous"
    install -m 0644 "$tmp" "$conf"
    nginx_ipv6_apply >/dev/null 2>&1 || true
    if ! nginx -t >/dev/null 2>&1; then
      if [[ "$had_tls" == "yes" ]]; then mv -f "${conf}.previous" "$conf"; else rm -f "$conf"; fi
      rm -f "$payload" "$tmp"
      deny "nginx refused the server block for the mail hosts of ${domain}"
    fi
    systemctl reload nginx
    args=(certonly --webroot -w /var/www/spanel-acme --cert-name "$cert_name" --expand
          --non-interactive --agree-tos --keep-until-expiring --deploy-hook "$MAIL_TLS_SCRIPT")
    for host in ${names//,/ }; do args+=(-d "$host"); done
    if [[ "$email" != "-" ]]; then
      require_email "$email"
      args+=(--email "$email")
    else
      args+=(--register-unsafely-without-email)
    fi
    certbot "${args[@]}" >>"$MAIL_INSTALL_LOG" 2>&1 || rc=$?
    if ! mail_cert_covers "$cert_name" "$names"; then
      if [[ "$had_tls" == "yes" ]]; then mv -f "${conf}.previous" "$conf"; else rm -f "$conf"; fi
      nginx -t >/dev/null 2>&1 && systemctl reload nginx
      rm -f "$payload" "$tmp"
      deny "no certificate for ${names//,/, } (certbot exited ${rc}) - point each of them at this server first"
    fi
    rm -f "${conf}.previous"
  fi
  # What the hosts serve: the MTA-STS policy, autoconfig and autodiscover.
  python3 -I "$MAIL_TOOL" mailhost-docs "$docs" <"$payload" >/dev/null || { rm -f "$payload" "$tmp"; exit 1; }
  python3 -I "$MAIL_TOOL" mailhosts-nginx "$docs" https <"$payload" >"$tmp" || { rm -f "$payload" "$tmp"; deny "could not write the mail hosts' server block"; }
  cp -a "$conf" "${conf}.previous" 2>/dev/null || true
  install -m 0644 "$tmp" "$conf"
  rm -f "$payload" "$tmp"
  nginx_ipv6_apply >/dev/null 2>&1 || true
  if ! nginx -t >/dev/null 2>&1; then
    if [[ -f "${conf}.previous" ]]; then mv -f "${conf}.previous" "$conf"; else rm -f "$conf"; fi
    nginx -t >/dev/null 2>&1 && systemctl reload nginx
    deny "nginx refused the server block for the mail hosts of ${domain}"
  fi
  rm -f "${conf}.previous"
  systemctl reload nginx
  mail_hosts_register "mail.${domain}" "$cert_name"
  "$MAIL_TLS_SCRIPT" >/dev/null 2>&1 || true
  printf '%s\n' "${names//,/ }"
}

mail_hosts_remove() {
  # The hosts of a mail domain stop being served; their certificate goes.
  local domain="$1"
  require_domain "$domain"
  rm -f "$(mail_hosts_conf "$domain")" "$(mail_hosts_conf "$domain").previous"
  rm -rf --one-file-system -- "${MAIL_HOSTS_DOCS:?}/${domain}"
  if [[ -f "$MAIL_TLS_HOSTS" ]]; then mail_hosts_register "mail.${domain}" ""; fi
  certbot delete --non-interactive --cert-name "mail.${domain}" >>"$MAIL_INSTALL_LOG" 2>&1 || true
  rm -rf --one-file-system -- "${MAIL_TLS_DIR:?}/mail.${domain}"
  "$MAIL_TLS_SCRIPT" >/dev/null 2>&1 || true
  if nginx -t >/dev/null 2>&1; then systemctl reload nginx; fi
  echo "mail hosts of ${domain} removed"
}
