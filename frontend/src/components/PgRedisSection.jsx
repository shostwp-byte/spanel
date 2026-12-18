import React, { useEffect, useState } from 'react';
import { Copy, Database, KeyRound, Plus, RefreshCw, ShieldCheck, Trash2 } from 'lucide-react';
import { t } from '../i18n.js';
import { confirmDialog } from './ui/ConfirmDialog.jsx';
import { SectionCard } from './ui/SectionCard.jsx';
import { StatusBadge } from './ui/StatusBadge.jsx';

export function PgRedisSection({ request, setNotice, copyText, initialState = null }) {
  const [state, setState] = useState(initialState);
  const [pgName, setPgName] = useState('');
  const [busy, setBusy] = useState(false);
  const [lastSecret, setLastSecret] = useState(null);

  async function load() {
    if (!request) return;
    const data = await request('/pg-redis/status', { silent: true });
    if (data) setState(data);
  }

  useEffect(() => {
    if (!initialState) load();
  }, []);

  if (!state) return null;

  async function handleCreatePg(e) {
    e.preventDefault();
    const clean = String(pgName || '').trim();
    if (!clean) return;
    setBusy(true);
    try {
      const res = await request('/pg-redis/postgres/databases', {
        method: 'POST',
        body: JSON.stringify({ name: clean }),
      });
      if (res) {
        setPgName('');
        setLastSecret({
          label: `PostgreSQL: ${res.db_name}`,
          uri: res.connection_uri,
          password: res.password,
        });
        setNotice?.(t('PostgreSQL database "{name}" created.', { name: res.db_name }));
        await load();
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleRotatePg(dbName) {
    const ok = await confirmDialog(
      t('Rotate password for PostgreSQL database "{name}"? Existing apps using the old password will fail until updated.', { name: dbName }),
      { tone: 'danger', title: t('Rotate PostgreSQL Password') }
    );
    if (!ok) return;
    setBusy(true);
    try {
      const res = await request(`/pg-redis/postgres/databases/${encodeURIComponent(dbName)}/password`, {
        method: 'POST',
        body: JSON.stringify({}),
      });
      if (res) {
        setLastSecret({
          label: `PostgreSQL: ${res.db_name}`,
          uri: res.connection_uri,
          password: res.password,
        });
        setNotice?.(t('PostgreSQL password rotated.'));
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleDeletePg(dbName) {
    const ok = await confirmDialog(
      t('Delete PostgreSQL database "{name}"? All data will be permanently lost.', { name: dbName }),
      { tone: 'danger', title: t('Delete PostgreSQL Database') }
    );
    if (!ok) return;
    setBusy(true);
    try {
      const res = await request(`/pg-redis/postgres/databases/${encodeURIComponent(dbName)}`, { method: 'DELETE' });
      if (res) {
        setNotice?.(t('PostgreSQL database "{name}" deleted.', { name: dbName }));
        await load();
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleProvisionRedis() {
    setBusy(true);
    try {
      const res = await request('/pg-redis/redis/acl', { method: 'POST', body: JSON.stringify({}) });
      if (res) {
        setLastSecret({
          label: `Redis ACL (${res.key_prefix})`,
          uri: res.connection_uri,
          password: res.password,
        });
        setNotice?.(t('Per-user Redis ACL credentials generated.'));
        await load();
      }
    } finally {
      setBusy(false);
    }
  }

  async function handleRevokeRedis() {
    const ok = await confirmDialog(t('Revoke your isolated Redis ACL credentials?'), { tone: 'danger' });
    if (!ok) return;
    setBusy(true);
    try {
      const res = await request('/pg-redis/redis/acl', { method: 'DELETE' });
      if (res) {
        setLastSecret(null);
        setNotice?.(t('Redis ACL credentials revoked.'));
        await load();
      }
    } finally {
      setBusy(false);
    }
  }

  const pgDbs = Array.isArray(state.postgres_databases) ? state.postgres_databases : [];
  const redisAcl = state.redis_acl || null;

  return (
    <div className="sp-ui-stack sp-ui-mt-md">
      {lastSecret && (
        <div className="sp-ui-banner">
          <div className="sp-ui-stack-sm" style={{ flex: 1 }}>
            <strong>{lastSecret.label}</strong>
            <code>{lastSecret.uri}</code>
            <small className="sp-ui-muted">{t('Save this connection URI now — passwords are only shown once.')}</small>
          </div>
          {copyText && (
            <button
              type="button"
              className="secondary-light"
              onClick={() => copyText(lastSecret.uri, 'pg_redis_uri')}
            >
              <Copy size={14} /> {t('Copy URI')}
            </button>
          )}
        </div>
      )}

      <div className="sp-ui-ws-grid">
        <SectionCard
          title={t('PostgreSQL Databases')}
          badge={
            <StatusBadge tone={state.postgres_installed ? 'success' : 'neutral'}>
              {state.postgres_installed ? t('Available') : t('Not installed')}
            </StatusBadge>
          }
        >
          <div className="sp-ui-stack-sm">
            <form className="sp-ui-inline-row" onSubmit={handleCreatePg}>
              <input
                type="text"
                value={pgName}
                onChange={e => setPgName(e.target.value)}
                placeholder={t('Database suffix (e.g. app_prod)')}
                disabled={busy || !state.postgres_installed}
              />
              <button type="submit" className="primary" disabled={busy || !state.postgres_installed || !pgName.trim()}>
                <Plus size={14} /> {t('Create')}
              </button>
            </form>

            {pgDbs.length === 0 ? (
              <p className="hint">{t('No PostgreSQL databases yet.')}</p>
            ) : (
              <div className="sp-ui-stack-sm">
                {pgDbs.map(item => (
                  <div key={item.db_name} className="sp-ui-kv-row">
                    <span className="sp-ui-inline-row">
                      <Database size={14} />
                      <strong>{item.db_name}</strong>
                      <small className="sp-ui-muted">({item.db_user})</small>
                    </span>
                    <span className="sp-ui-inline-row">
                      <button
                        type="button"
                        className="mini secondary-light icon-only"
                        disabled={busy}
                        onClick={() => handleRotatePg(item.db_name)}
                        title={t('Rotate password')}
                      >
                        <KeyRound size={13} />
                      </button>
                      <button
                        type="button"
                        className="mini danger icon-only"
                        disabled={busy}
                        onClick={() => handleDeletePg(item.db_name)}
                        title={t('Delete')}
                      >
                        <Trash2 size={13} />
                      </button>
                    </span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </SectionCard>

        <SectionCard
          title={t('Per-User Redis ACL')}
          badge={
            <StatusBadge tone={redisAcl ? 'success' : state.redis_installed ? 'info' : 'neutral'}>
              {redisAcl ? t('Isolated ACL Active') : state.redis_installed ? t('Ready') : t('Not installed')}
            </StatusBadge>
          }
        >
          <div className="sp-ui-stack-sm">
            <p className="hint">
              {t('Each tenant gets a dedicated Redis 6+ ACL user locked to its own key prefix (user:<username>:*) with dangerous/admin commands disabled.')}
            </p>
            {redisAcl && (
              <div className="sp-ui-stack-sm">
                <div className="sp-ui-kv-row">
                  <span className="sp-ui-muted">{t('Redis Username')}</span>
                  <code>{redisAcl.redis_username}</code>
                </div>
                <div className="sp-ui-kv-row">
                  <span className="sp-ui-muted">{t('Key Prefix Isolation')}</span>
                  <code>{redisAcl.key_prefix}</code>
                </div>
                <div className="sp-ui-kv-row">
                  <span className="sp-ui-muted">{t('Endpoint')}</span>
                  <code>{redisAcl.host}:{redisAcl.port}</code>
                </div>
              </div>
            )}
            <div className="sp-ui-inline-row">
              <button
                type="button"
                className="primary"
                disabled={busy || !state.redis_installed}
                onClick={handleProvisionRedis}
              >
                {redisAcl ? <RefreshCw size={14} /> : <ShieldCheck size={14} />}
                <span>{redisAcl ? t('Rotate Redis ACL Password') : t('Enable Per-User Redis ACL')}</span>
              </button>
              {redisAcl && (
                <button type="button" className="danger" disabled={busy} onClick={handleRevokeRedis}>
                  <Trash2 size={14} /> {t('Revoke')}
                </button>
              )}
            </div>
          </div>
        </SectionCard>
      </div>
    </div>
  );
}
