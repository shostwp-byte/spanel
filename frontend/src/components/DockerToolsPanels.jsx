import React from 'react';
import {
  Boxes,
  Copy,
  ExternalLink,
  Globe,
  Link2,
  Play,
  Server,
  Terminal as TerminalIcon,
  Unlink,
  X,
  Zap,
} from 'lucide-react';
import { t } from '../i18n.js';
import { DOCKER_EXEC_PRESETS, DOCKER_STARTER_TEMPLATES } from '../utils/dockerTemplates.js';

export function DockerGuidedStrip({
  previewAppDir,
  copyTextValue,
  orderedKinds,
  selectedKind,
  dockerReady,
  loading,
  onSelectKind,
  onApplyTemplate,
}) {
  return (
    <>
      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))',
          gap: '10px',
          marginBottom: '16px',
          padding: '12px 14px',
          borderRadius: '10px',
          background: 'var(--surface-alt, rgba(148,163,184,0.08))',
          border: '1px solid var(--border)',
          fontSize: '12.5px',
        }}
      >
        <div>
          <strong>1. {t('Install & auto-scaffold')}</strong>
          <div className="hint" style={{ margin: '2px 0 0' }}>
            {t('Pick a starter template or import docker-compose.yml & .env, then click Install — SPanel creates the folder & default nginx.conf automatically.')}
          </div>
        </div>
        <div>
          <strong>2. {t('Upload app files')}</strong>
          <div className="hint" style={{ margin: '2px 0 0', display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
            <code>{previewAppDir}</code>
            <button
              type="button"
              className="mini secondary-light"
              style={{ padding: '2px 6px' }}
              onClick={() => copyTextValue(previewAppDir, t('Copied application upload path.'))}
              title={t('Copy path')}
            >
              <Copy size={11} />
            </button>
          </div>
          <div className="hint" style={{ margin: '2px 0 0', fontSize: '11.5px' }}>
            {t('Click Files on the installed app card to open this exact folder (do not upload inside your domain folder).')}
          </div>
        </div>
        <div>
          <strong>3. {t('Deploy & bind domain')}</strong>
          <div className="hint" style={{ margin: '2px 0 0' }}>
            {t('Click Deploy, bind your domain directly on the card, and run init SQL via Run Command.')}
          </div>
        </div>
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '12px' }} role="tablist" aria-label={t('Runtime')}>
        {orderedKinds.map(([value, label]) => {
          const disabled = (value === 'docker' || value === 'compose') && !dockerReady;
          const active = selectedKind === value;
          return (
            <button
              key={value}
              type="button"
              role="tab"
              aria-selected={active}
              disabled={!!loading || disabled}
              className={active ? '' : 'secondary-light'}
              onClick={() => onSelectKind(value)}
              style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
            >
              {value === 'compose' || value === 'docker' ? <Boxes size={14} /> : <Server size={14} />}
              <span>{t(label)}</span>
            </button>
          );
        })}
      </div>

      {dockerReady && (
        <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px', marginBottom: '14px' }}>
          <span className="hint" style={{ margin: 0, display: 'inline-flex', alignItems: 'center', gap: '4px', fontWeight: 600 }}>
            <Zap size={13} /> {t('Quick Templates:')}
          </span>
          {DOCKER_STARTER_TEMPLATES.map((tpl) => (
            <button
              key={tpl.id}
              type="button"
              className="mini secondary-light"
              disabled={!!loading}
              onClick={() => onApplyTemplate(tpl)}
              title={tpl.description}
            >
              {tpl.label}
            </button>
          ))}
        </div>
      )}
    </>
  );
}

export function DockerBoundDomainsBadges({ linkedSites, binding, loading, onUnbind }) {
  return linkedSites.map((site) => (
    <span
      key={site.id}
      className="badge"
      style={{ display: 'inline-flex', alignItems: 'center', gap: '5px' }}
    >
      <Globe size={11} />
      <a
        href={`${site.ssl_enabled ? 'https' : 'http'}://${site.domain}`}
        target="_blank"
        rel="noreferrer"
        style={{ color: 'inherit', textDecoration: 'none' }}
      >
        {site.domain} <ExternalLink size={10} />
      </a>
      <button
        type="button"
        onClick={() => onUnbind(site)}
        disabled={binding || !!loading}
        title={t('Detach domain')}
        style={{
          background: 'transparent',
          border: 0,
          padding: 0,
          minHeight: 'auto',
          cursor: 'pointer',
          color: 'inherit',
          display: 'inline-flex',
        }}
      >
        <Unlink size={11} />
      </button>
    </span>
  ));
}

export function DockerServicesStrip({ servicesList }) {
  if (!servicesList || servicesList.length === 0) return null;
  return (
    <div
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        gap: '6px',
        margin: '8px 0',
        padding: '8px 10px',
        borderRadius: '8px',
        background: 'var(--surface-alt, rgba(148,163,184,0.08))',
        border: '1px solid var(--border)',
      }}
    >
      {servicesList.map((svc) => (
        <span
          key={svc.name}
          className={`badge ${svc.state === 'running' && !svc.oom ? 'ok' : svc.state === 'stopped' ? '' : 'bad'}`}
          title={`${svc.image}${svc.restarts ? ` · restarts: ${svc.restarts}` : ''}`}
        >
          {svc.name}: {svc.state}
          {svc.restarts > 0 ? ` (↻${svc.restarts})` : ''}
          {svc.oom ? ' OOM' : ''}
        </span>
      ))}
    </div>
  );
}

export function DockerBindDomainBar({ bindableSites, selectedSiteId, onChangeSite, onBind, binding, loading }) {
  if (!bindableSites || bindableSites.length === 0) return null;
  return (
    <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px', marginBottom: '10px' }}>
      <select
        aria-label={t('Bind domain')}
        value={selectedSiteId}
        disabled={binding || !!loading}
        onChange={(e) => onChangeSite(e.target.value)}
        style={{ width: 'auto', minWidth: '220px', height: '32px', minHeight: '32px' }}
      >
        <option value="">{t('Bind domain to this app...')}</option>
        {bindableSites.map((site) => (
          <option key={site.id} value={String(site.id)}>
            {site.domain} ({site.app_type})
          </option>
        ))}
      </select>
      <button
        type="button"
        className="mini secondary-light"
        disabled={!selectedSiteId || binding || !!loading}
        onClick={onBind}
      >
        <Link2 size={12} /> {t('Bind domain')}
      </button>
    </div>
  );
}

export function DockerExecDrawer({
  app,
  servicesList,
  execForm,
  setExecForm,
  execBusy,
  execResult,
  onApplyPreset,
  onRun,
  onClose,
}) {
  return (
    <div className="site-app-editor" style={{ marginTop: '12px', display: 'grid', gap: '10px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
        <strong>
          <TerminalIcon size={13} /> {t('Run Container Command (One-Shot Exec)')}
        </strong>
        <button type="button" className="mini secondary-light" onClick={onClose}>
          <X size={12} /> {t('Close')}
        </button>
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
        {DOCKER_EXEC_PRESETS.map((preset) => (
          <button
            key={preset.id}
            type="button"
            className="mini secondary-light"
            disabled={execBusy}
            onClick={() => onApplyPreset(preset)}
          >
            {t(preset.label)}
          </button>
        ))}
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '8px' }}>
        {app.kind === 'compose' && (
          <label>
            <span>{t('Target service')}</span>
            {servicesList?.length > 0 ? (
              <select
                value={execForm.service}
                disabled={execBusy}
                onChange={(e) => setExecForm((prev) => ({ ...prev, service: e.target.value }))}
              >
                {servicesList.map((svc) => (
                  <option key={svc.name} value={svc.name}>
                    {svc.name} ({svc.state})
                  </option>
                ))}
              </select>
            ) : (
              <input
                value={execForm.service}
                disabled={execBusy}
                placeholder="postgres"
                onChange={(e) => setExecForm((prev) => ({ ...prev, service: e.target.value }))}
              />
            )}
          </label>
        )}
        <label>
          <span>{t('Optional stdin file (relative to app dir)')}</span>
          <input
            value={execForm.stdin_rel_path}
            disabled={execBusy}
            placeholder="infra/postgres/init.sql"
            onChange={(e) => setExecForm((prev) => ({ ...prev, stdin_rel_path: e.target.value }))}
          />
        </label>
      </div>
      <label>
        <span>{t('Command inside container')}</span>
        <input
          value={execForm.command}
          disabled={execBusy}
          placeholder='psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'
          onChange={(e) => setExecForm((prev) => ({ ...prev, command: e.target.value }))}
        />
      </label>
      <div className="site-app-form-actions">
        <button type="button" disabled={execBusy || !execForm.command.trim()} onClick={onRun}>
          <Play size={13} /> {execBusy ? t('Running...') : t('Execute')}
        </button>
      </div>
      {execResult && (
        <div className="site-app-log" style={{ marginTop: 0 }}>
          <div className="site-app-log-head">
            <h4>
              {execResult.service} · exit {execResult.returncode}
            </h4>
          </div>
          <pre>{execResult.output || t('(No output)')}</pre>
        </div>
      )}
    </div>
  );
}
