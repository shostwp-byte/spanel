import React, { useEffect, useState } from 'react';
import { Copy, ExternalLink, GitBranch, RefreshCw, ShieldAlert, Trash2, UploadCloud, Zap } from 'lucide-react';
import { t } from '../i18n.js';
import { confirmDialog } from './ui/ConfirmDialog.jsx';
import { SectionCard } from './ui/SectionCard.jsx';
import { StatusBadge } from './ui/StatusBadge.jsx';

export function WpStagingCard({ site, request, setNotice, initialStaging = null }) {
  const [staging, setStaging] = useState(initialStaging);
  const [subpath, setSubpath] = useState('staging');
  const [disableIndexing, setDisableIndexing] = useState(true);
  const [syncFiles, setSyncFiles] = useState(true);
  const [syncDatabase, setSyncDatabase] = useState(true);
  const [createSnapshot, setCreateSnapshot] = useState(true);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setStaging(initialStaging);
    if (!site?.id || !request || initialStaging !== null) return undefined;
    let cancelled = false;
    request(`/wordpress-manager/instances/${site.id}/staging`, { silent: true })
      .then(data => {
        if (!cancelled && data) setStaging(data.exists ? data.staging : null);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [site?.id, initialStaging]);

  if (!site || site.app_type !== 'wordpress') return null;

  async function handleCreate(e) {
    e.preventDefault();
    if (!request) return;
    setBusy(true);
    try {
      const res = await request(`/wordpress-manager/instances/${site.id}/staging`, {
        method: 'POST',
        body: JSON.stringify({
          subpath: (subpath || 'staging').trim(),
          disable_indexing: disableIndexing,
        }),
      });
      if (res?.staging) {
        setStaging(res.staging);
        setNotice?.(t('Staging environment created at {url}.', { url: res.staging.url }));
      }
    } finally {
      setBusy(false);
    }
  }

  async function handlePushToLive() {
    if (!request || !staging) return;
    const parts = [
      t('Push staging changes to live site "{domain}"?', { domain: site.domain }),
    ];
    if (syncDatabase) {
      parts.push(
        t('Warning: Syncing the database will overwrite live orders, comments, and content created since staging was cloned.')
      );
    }
    if (createSnapshot) {
      parts.push(t('A recovery snapshot will be created before overwriting.'));
    } else {
      parts.push(t('No automatic pre-push snapshot will be created.'));
    }
    const ok = await confirmDialog(
      parts.join(' '),
      { tone: 'danger', title: t('Push Staging to Live') },
    );
    if (!ok) return;
    setBusy(true);
    try {
      const res = await request(`/wordpress-manager/instances/${site.id}/staging/push-to-live`, {
        method: 'POST',
        body: JSON.stringify({
          sync_files: syncFiles,
          sync_database: syncDatabase,
          create_backup_snapshot: createSnapshot,
        }),
      });
      if (res?.pushed) {
        setStaging(res.staging);
        setNotice?.(t('Pushed staging to live and purged page cache.'));
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleDelete() {
    if (!request || !staging) return;
    const ok = await confirmDialog(
      t('Delete staging environment "{url}"?', { url: staging.url }),
      { tone: 'danger', title: t('Delete Staging') },
    );
    if (!ok) return;
    setBusy(true);
    try {
      const res = await request(`/wordpress-manager/instances/${site.id}/staging`, { method: 'DELETE' });
      if (res) {
        setStaging(null);
        setNotice?.(t('Staging environment removed.'));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionCard
      title={t('WordPress Staging & Push-to-Live')}
      actions={
        <StatusBadge tone={staging ? 'success' : 'neutral'} dot>
          {staging ? t('Staging Active') : t('No Staging')}
        </StatusBadge>
      }
    >
      {!staging ? (
        <form onSubmit={handleCreate} className="sp-ui-stack-sm">
          <p className="hint" style={{ margin: 0 }}>
            {t('Clone your live WordPress site into an isolated staging copy to test updates safely before pushing to live.')}
          </p>
          <div className="sp-ui-inline-row" style={{ flexWrap: 'wrap', gap: '10px' }}>
            <input
              type="text"
              value={subpath}
              onChange={e => setSubpath(e.target.value)}
              placeholder="staging"
              aria-label={t('Staging subpath')}
              style={{ maxWidth: '180px' }}
              disabled={busy}
            />
            <label className="sp-ui-inline-row" style={{ fontSize: '13px' }}>
              <input
                type="checkbox"
                checked={disableIndexing}
                onChange={e => setDisableIndexing(e.target.checked)}
                disabled={busy}
              />
              <span>{t('Discourage search engines (noindex)')}</span>
            </label>
            <button type="submit" disabled={busy || !request}>
              <GitBranch size={14} />
              <span>{t('Create Staging')}</span>
            </button>
          </div>
        </form>
      ) : (
        <div className="sp-ui-stack-sm">
          <div className="sp-ui-kv-row">
            <span className="sp-ui-muted">{t('Staging URL')}</span>
            <a href={staging.url} target="_blank" rel="noopener noreferrer" className="sp-ui-inline-row">
              <strong>{staging.url}</strong>
              <ExternalLink size={13} />
            </a>
          </div>
          {staging.last_pushed_at && (
            <div className="sp-ui-kv-row">
              <span className="sp-ui-muted">{t('Last Push-to-Live')}</span>
              <span>{new Date(staging.last_pushed_at).toLocaleString()}</span>
            </div>
          )}
          <div className="sp-ui-inline-row" style={{ flexWrap: 'wrap', gap: '12px', paddingTop: '4px' }}>
            <label className="sp-ui-inline-row" style={{ fontSize: '13px' }}>
              <input type="checkbox" checked={syncFiles} onChange={e => setSyncFiles(e.target.checked)} disabled={busy} />
              <span>{t('Sync Files')}</span>
            </label>
            <label className="sp-ui-inline-row" style={{ fontSize: '13px' }}>
              <input type="checkbox" checked={syncDatabase} onChange={e => setSyncDatabase(e.target.checked)} disabled={busy} />
              <span>{t('Sync Database')}</span>
            </label>
            <label className="sp-ui-inline-row" style={{ fontSize: '13px' }}>
              <input type="checkbox" checked={createSnapshot} onChange={e => setCreateSnapshot(e.target.checked)} disabled={busy} />
              <span>{t('Auto-Snapshot before Push')}</span>
            </label>
          </div>
          <div className="sp-ui-inline-row" style={{ flexWrap: 'wrap', gap: '8px', paddingTop: '6px' }}>
            <button
              type="button"
              disabled={busy || (!syncFiles && !syncDatabase)}
              onClick={handlePushToLive}
            >
              <UploadCloud size={14} />
              <span>{t('Push to Live')}</span>
            </button>
            <button
              type="button"
              className="secondary-light"
              disabled={busy}
              onClick={handleDelete}
            >
              <Trash2 size={14} />
              <span>{t('Delete Staging')}</span>
            </button>
          </div>
        </div>
      )}
    </SectionCard>
  );
}

export function PhpSecurityCard({ site, request, setNotice, initialSecurity = null }) {
  const [sec, setSec] = useState(initialSecurity);
  const [openBasedir, setOpenBasedir] = useState(initialSecurity ? Boolean(initialSecurity.open_basedir_enabled) : true);
  const [disabledSet, setDisabledSet] = useState(new Set(initialSecurity?.disabled_functions || []));
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (initialSecurity) {
      setSec(initialSecurity);
      setOpenBasedir(Boolean(initialSecurity.open_basedir_enabled));
      setDisabledSet(new Set(initialSecurity.disabled_functions || []));
      return undefined;
    }
    setSec(null);
    if (!site?.id || !request || !['wordpress', 'php', 'laravel'].includes(site.app_type)) return undefined;
    let cancelled = false;
    request(`/websites/${site.id}/php-security`, { silent: true })
      .then(data => {
        if (!cancelled && data) {
          setSec(data);
          setOpenBasedir(Boolean(data.open_basedir_enabled));
          setDisabledSet(new Set(data.disabled_functions || []));
        }
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [site?.id, initialSecurity]);

  if (!site || !['wordpress', 'php', 'laravel'].includes(site.app_type) || !sec) return null;

  const globalLockedSet = new Set(sec.global_disabled_functions || []);

  function toggleFunc(fn) {
    if (!sec.can_edit || busy) return;
    setDisabledSet(prev => {
      const next = new Set(prev);
      if (next.has(fn)) next.delete(fn);
      else next.add(fn);
      return next;
    });
  }

  async function save(useDefaults = false) {
    if (!request || !sec.can_edit) return;
    setBusy(true);
    try {
      const res = await request(`/websites/${site.id}/php-security`, {
        method: 'PUT',
        body: JSON.stringify({
          open_basedir_enabled: openBasedir,
          disabled_functions: Array.from(disabledSet),
          use_server_default_disabled_functions: useDefaults,
        }),
      });
      if (res) {
        setSec(res);
        setOpenBasedir(Boolean(res.open_basedir_enabled));
        setDisabledSet(new Set(res.disabled_functions || []));
        setNotice?.(t('PHP-FPM security policy updated.'));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <SectionCard
      title={t('PHP-FPM Isolation & Disabled Functions')}
      actions={
        <StatusBadge tone={openBasedir ? 'success' : 'warning'} dot>
          {openBasedir ? t('open_basedir Active') : t('open_basedir Off (+Performance)')}
        </StatusBadge>
      }
    >
      <div className="sp-ui-stack-sm">
        <div className="sp-ui-kv-row">
          <label className="sp-ui-inline-row">
            <input
              type="checkbox"
              checked={openBasedir}
              disabled={!sec.can_edit || busy}
              onChange={e => setOpenBasedir(e.target.checked)}
            />
            <span>{t('Enforce PHP open_basedir restriction')}</span>
          </label>
          <span className="hint" style={{ margin: 0 }}>
            {t('Disable only for trusted internal apps needing maximum PHP throughput.')}
          </span>
        </div>

        <div>
          <div style={{ fontSize: '12.5px', fontWeight: 600, marginBottom: '8px', display: 'flex', alignItems: 'center', gap: '6px' }}>
            <ShieldAlert size={14} />
            <span>{t('Disabled PHP Functions ({n}/{total} blocked)', { n: new Set([...disabledSet, ...globalLockedSet]).size, total: (sec.controllable_functions || []).length })}</span>
          </div>
          {globalLockedSet.size > 0 && (
            <p className="hint" style={{ margin: '0 0 8px' }}>
              {t('Functions marked as Global are locked server-wide by PHP-FPM Hardening ({mode}) and cannot be re-enabled per site.', { mode: sec.global_hardening_mode || 'strict' })}
            </p>
          )}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
            {(sec.controllable_functions || []).map(fn => {
              const lockedGlobally = globalLockedSet.has(fn);
              const blocked = lockedGlobally || disabledSet.has(fn);
              return (
                <button
                  key={fn}
                  type="button"
                  disabled={!sec.can_edit || busy || lockedGlobally}
                  onClick={() => toggleFunc(fn)}
                  className={blocked ? 'secondary-light' : ''}
                  style={{
                    padding: '3px 9px',
                    fontSize: '12px',
                    fontFamily: 'var(--font-mono)',
                    borderRadius: '999px',
                    opacity: lockedGlobally ? 0.85 : 1,
                    background: blocked ? 'var(--danger-bg, #fef2f2)' : 'var(--success-bg, #ecfdf5)',
                    color: blocked ? 'var(--danger-text, #991b1b)' : 'var(--success-text, #065f46)',
                    border: `1px solid ${blocked ? 'var(--danger-border, #fecaca)' : 'var(--success-border, #a7f3d0)'}`,
                  }}
                  title={lockedGlobally ? t('Locked globally by PHP-FPM Hardening') : (blocked ? t('Click to allow') : t('Click to block'))}
                >
                  {blocked ? '× ' : '✓ '}{fn}{lockedGlobally ? ` (${t('Global')})` : ''}
                </button>
              );
            })}
          </div>
        </div>

        {sec.can_edit && (
          <div className="sp-ui-inline-row" style={{ gap: '8px', paddingTop: '6px' }}>
            <button type="button" disabled={busy} onClick={() => save(false)}>
              <span>{t('Save PHP Security')}</span>
            </button>
            <button type="button" className="secondary-light" disabled={busy} onClick={() => save(true)}>
              <RefreshCw size={13} />
              <span>{t('Reset to Server Defaults')}</span>
            </button>
          </div>
        )}
      </div>
    </SectionCard>
  );
}

export function WpRedisCacheCard({ site, request, setNotice, initialStatus = null }) {
  const [status, setStatus] = useState(initialStatus);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setStatus(initialStatus);
    if (!site?.id || !request || initialStatus !== null) return undefined;
    let cancelled = false;
    request(`/wordpress-manager/${site.id}/redis-object-cache`, { silent: true })
      .then(data => {
        if (!cancelled && data) setStatus(data);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [site?.id, initialStatus]);

  if (!site || site.app_type !== 'wordpress') return null;

  async function handleToggle(enable) {
    if (!request) return;
    setBusy(true);
    try {
      const res = await request(`/wordpress-manager/${site.id}/redis-object-cache`, {
        method: 'POST',
        body: JSON.stringify({ enabled: enable, use_unix_socket: true }),
      });
      if (res) {
        setStatus(prev => ({
          ...(prev || {}),
          enabled: Boolean(res.enabled),
          mode: res.mode || (enable ? 'unix_socket' : 'disabled'),
          socket_path: res.socket_path || prev?.socket_path || '',
          prefix: res.prefix || prev?.prefix || `${site.domain}:`,
          user_socket_active: enable ? true : prev?.user_socket_active,
        }));
        setNotice?.(
          enable
            ? t('WordPress Redis Object Cache enabled via isolated Unix socket.')
            : t('WordPress Redis Object Cache disabled.'),
        );
      }
    } finally {
      setBusy(false);
    }
  }

  function copySocketPath() {
    if (!status?.socket_path || typeof navigator === 'undefined' || !navigator.clipboard) return;
    navigator.clipboard.writeText(status.socket_path)
      .then(() => setNotice?.(t('Copied socket path to clipboard.')))
      .catch(() => {});
  }

  const isEnabled = Boolean(status?.enabled);
  const badgeText = isEnabled
    ? (status?.mode === 'acl' ? t('Active (ACL)') : t('Active (Unix Socket)'))
    : (status?.redis_installed === false ? t('Not installed') : t('Disabled'));

  return (
    <SectionCard
      title={t('WordPress Redis Object Cache')}
      actions={
        <StatusBadge tone={isEnabled ? 'success' : 'neutral'} dot>
          {badgeText}
        </StatusBadge>
      }
    >
      <div className="sp-ui-stack-sm">
        <p className="hint" style={{ margin: 0 }}>
          {t('System Redis (127.0.0.1:6379) requires authentication to isolate tenants. Enable 1-Click Redis Object Cache to run a private per-user Unix socket and automatically configure wp-config.php.')}
        </p>

        {status?.socket_path && (
          <div className="sp-ui-kv-row">
            <span className="sp-ui-muted">{t('Unix Socket Path')}</span>
            <span className="sp-ui-inline-row" style={{ gap: '6px' }}>
              <code>{status.socket_path}</code>
              <button
                type="button"
                className="mini secondary-light icon-only"
                onClick={copySocketPath}
                title={t('Copy socket path')}
              >
                <Copy size={12} />
              </button>
            </span>
          </div>
        )}

        {status?.prefix && (
          <div className="sp-ui-kv-row">
            <span className="sp-ui-muted">{t('Key Prefix')}</span>
            <code>{status.prefix}</code>
          </div>
        )}

        <div className="sp-ui-inline-row" style={{ gap: '8px', flexWrap: 'wrap', paddingTop: '4px' }}>
          {isEnabled ? (
            <button
              type="button"
              className="secondary-light"
              disabled={busy}
              onClick={() => handleToggle(false)}
            >
              <Trash2 size={14} />
              <span>{busy ? t('Disabling...') : t('Disable Redis Object Cache')}</span>
            </button>
          ) : (
            <button
              type="button"
              disabled={busy || status?.redis_installed === false}
              onClick={() => handleToggle(true)}
            >
              <Zap size={14} />
              <span>{busy ? t('Enabling...') : t('Enable Redis Object Cache (1-Click)')}</span>
            </button>
          )}
        </div>

        <small className="sp-ui-muted">
          {t('For LiteSpeed Cache or W3 Total Cache, set Redis Host to the Unix socket path above and Port to 0 (leave password blank).')}
        </small>
      </div>
    </SectionCard>
  );
}
