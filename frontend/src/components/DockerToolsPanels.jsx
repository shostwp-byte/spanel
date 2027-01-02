import React from 'react';
import {
  AlertCircle,
  Boxes,
  CheckCircle,
  Copy,
  Database,
  Download,
  ExternalLink,
  FileText,
  FolderOpen,
  Globe,
  Link2,
  PackageOpen,
  Pencil,
  Play,
  RotateCcw,
  Server,
  Settings,
  ShieldCheck,
  Square,
  Terminal as TerminalIcon,
  Trash2,
  Unlink,
  Upload,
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
          height: 'auto',
          minHeight: 0,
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
  const readySites = bindableSites.filter((s) => s.app_type === 'static' || s.app_type === 'application');
  const activeSites = bindableSites.filter((s) => s.app_type !== 'static' && s.app_type !== 'application');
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
        {readySites.length > 0 && (
          <optgroup label={t('Ready to bind (static / application)')}>
            {readySites.map((site) => (
              <option key={site.id} value={String(site.id)}>
                {site.domain} ({site.app_type})
              </option>
            ))}
          </optgroup>
        )}
        {activeSites.length > 0 && (
          <optgroup label={t('Active PHP / WordPress sites (will switch to proxy)')}>
            {activeSites.map((site) => (
              <option key={site.id} value={String(site.id)}>
                {site.domain} ({site.app_type} — {t('active site')})
              </option>
            ))}
          </optgroup>
        )}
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

function formatByteSize(bytes) {
  const n = Number(bytes || 0);
  if (n < 1024) return `${n} B`;
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${(n / (1024 * 1024)).toFixed(1)} MB`;
}

export function DockerUploadZipPanel({
  app,
  busy,
  stripTopDir,
  setStripTopDir,
  selectedFile,
  onPickFile,
  onUpload,
  result,
  onQuickInstallDeps,
  onQuickRunInitSql,
  onQuickDeploy,
  onClose,
}) {
  const hints = result?.hints || {};
  return (
    <div className="site-app-editor" style={{ marginTop: '12px', display: 'grid', gap: '10px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
        <strong style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
          <Upload size={13} /> {t('Upload & Extract .zip Source Package')}
        </strong>
        <button type="button" className="mini secondary-light" onClick={onClose}>
          <X size={12} /> {t('Close')}
        </button>
      </div>
      <div className="hint" style={{ margin: 0 }}>
        {t('Files are extracted safely into')} <code>{app.directory}</code>{' '}
        {t('(max 200 MB compressed / 1 GB extracted; symlinks & path traversal blocked).')}
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '10px' }}>
        <input
          type="file"
          accept=".zip,application/zip"
          disabled={busy}
          onChange={(e) => onPickFile(e.target.files?.[0] || null)}
          style={{ maxWidth: '340px' }}
        />
        <label style={{ display: 'inline-flex', alignItems: 'center', gap: '6px', margin: 0, fontSize: '12.5px', cursor: 'pointer' }}>
          <input
            type="checkbox"
            checked={!!stripTopDir}
            disabled={busy}
            onChange={(e) => setStripTopDir(e.target.checked)}
            style={{ width: 'auto', minHeight: 'auto', margin: 0 }}
          />
          <span>{t('Auto-strip single wrapper folder')}</span>
        </label>
        <button
          type="button"
          className="mini"
          disabled={busy || !selectedFile}
          onClick={onUpload}
        >
          <Upload size={12} /> {busy ? t('Uploading & extracting...') : t('Upload & Extract')}
        </button>
      </div>

      {result && (
        <div
          style={{
            padding: '10px 12px',
            borderRadius: '8px',
            border: '1px solid var(--border)',
            background: 'var(--surface-alt, rgba(16,185,129,0.06))',
            display: 'grid',
            gap: '8px',
            fontSize: '12.5px',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px', flexWrap: 'wrap' }}>
            <CheckCircle size={14} style={{ color: 'var(--ok, #10b981)' }} />
            <strong>
              {t('Extracted {count} file(s) ({size})', {
                count: result.files_extracted ?? 0,
                size: formatByteSize(result.bytes_extracted),
              })}
            </strong>
            {result.stripped_prefix && (
              <span className="badge">
                {t('Stripped wrapper folder: {folder}', { folder: result.stripped_prefix })}
              </span>
            )}
          </div>
          {hints.env_has_placeholders && (
            <div style={{ display: 'flex', alignItems: 'center', gap: '6px', color: 'var(--warn, #d97706)' }}>
              <AlertCircle size={13} />
              <span>
                {t('Placeholder values detected in {file}. Review secrets before deploying.', {
                  file: hints.env_file_path || '.env',
                })}
              </span>
            </div>
          )}
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', alignItems: 'center' }}>
            {hints.needs_deps_subdir && (
              <button
                type="button"
                className="mini"
                disabled={busy}
                onClick={() => onQuickInstallDeps(hints.needs_deps_subdir)}
              >
                <PackageOpen size={12} />{' '}
                {t('Install Backend Deps (npm ci) in {subdir}', { subdir: hints.needs_deps_subdir })}
              </button>
            )}
            {hints.has_init_sql && (
              <button
                type="button"
                className="mini secondary-light"
                disabled={busy}
                onClick={() => onQuickRunInitSql(hints.init_sql_path)}
              >
                <Database size={12} /> {t('Import SQL ({path})', { path: hints.init_sql_path })}
              </button>
            )}
            <button
              type="button"
              className="mini secondary-light"
              disabled={busy}
              onClick={onQuickDeploy}
            >
              <Play size={12} /> {t('Deploy')}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

export function DockerInstallDepsPanel({
  app,
  subdir,
  setSubdir,
  busy,
  result,
  onInstall,
  onClose,
}) {
  return (
    <div className="site-app-editor" style={{ marginTop: '12px', display: 'grid', gap: '10px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
        <strong style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
          <PackageOpen size={13} /> {t('Install Backend Dependencies (npm ci --omit=dev)')}
        </strong>
        <button type="button" className="mini secondary-light" onClick={onClose}>
          <X size={12} /> {t('Close')}
        </button>
      </div>
      <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', gap: '8px' }}>
        {['backend', '.', 'server', 'api'].map((preset) => (
          <button
            key={preset}
            type="button"
            className={`mini ${subdir === preset ? '' : 'secondary-light'}`}
            disabled={busy}
            onClick={() => setSubdir(preset)}
          >
            <code>{preset === '.' ? './ (root)' : `${preset}/`}</code>
          </button>
        ))}
        <input
          value={subdir}
          disabled={busy}
          placeholder="backend"
          aria-label={t('Subdirectory containing package.json')}
          onChange={(e) => setSubdir(e.target.value)}
          style={{ width: '160px', height: '32px', minHeight: '32px' }}
        />
        <button
          type="button"
          className="mini"
          disabled={busy}
          onClick={() => onInstall(subdir || 'backend')}
        >
          <PackageOpen size={12} /> {busy ? t('Installing deps...') : t('Install Deps (npm ci)')}
        </button>
      </div>
      {result && (
        <div className="site-app-log" style={{ marginTop: 0 }}>
          <div className="site-app-log-head">
            <h4>
              {app.name} · {result.subdir || 'backend'}
            </h4>
          </div>
          <pre>{result.output || t('(No output)')}</pre>
        </div>
      )}
    </div>
  );
}

export function DockerAppCard({
  app,
  kindLabel,
  linkedSites,
  bindableSites,
  servicesList,
  servicesLoading,
  activeTab,
  onSelectTab,
  loading,
  isAdmin,
  isReseller,
  portFrom,
  portTo,
  memoryCeilingMb,
  binding,
  onUnbindDomain,
  onCopyText,
  onOpenFiles,
  onOpenEdit,
  onDeploy,
  onRestart,
  onStop,
  onOpenLog,
  onDelete,
  onGitDeploy,
  onCopyWebhookUrl,
  onCopyWebhookSecret,
  onUpdateApp,
  onRefreshServices,
  codeDrawer,
  servicesDrawer,
  domainsDrawer,
  children,
}) {
  const isContainerKind = app.kind === 'compose' || app.kind === 'docker';
  const statusText = app.status === 'running' ? t('Running') : app.status === 'error' ? t('Failed') : t('Stopped');
  const statusClass = app.status === 'running' ? 'ok' : app.status === 'error' ? 'bad' : '';

  const runtimeSummary =
    app.kind === 'compose'
      ? `${t('Service')}: ${app.web_service || 'web'}`
      : app.kind === 'docker'
        ? `${app.image} (:${app.container_port})`
        : app.kind === 'node'
          ? `Node v${app.node_major || '22'} · ${app.start_kind} ${app.start_arg}`
          : `${app.start_kind} ${app.start_arg}`;

  return (
    <div className="sp-ui-docker-card">
      <div className="sp-ui-docker-card-head">
        <div className="sp-ui-docker-identity">
          <span className="sp-ui-docker-title">{app.name}</span>
          <span className="badge">{kindLabel}</span>
          <span className={`badge ${statusClass}`}>{statusText}</span>
          <DockerBoundDomainsBadges
            linkedSites={linkedSites}
            binding={binding}
            loading={loading}
            onUnbind={onUnbindDomain}
          />
          {linkedSites.length === 0 && bindableSites.length > 0 && (
            <button
              type="button"
              className="mini secondary-light"
              disabled={!!loading}
              onClick={() => onSelectTab(activeTab === 'domains' ? null : 'domains')}
            >
              <Link2 size={12} /> {t('Bind domain')}
            </button>
          )}
        </div>
        <div className="sp-ui-docker-controls">
          <button type="button" className="mini" disabled={!!loading} onClick={onDeploy}>
            <Play size={13} /> {t('Deploy')}
          </button>
          <button type="button" className="mini secondary-light" disabled={!!loading} onClick={onRestart}>
            <RotateCcw size={13} /> {t('Restart')}
          </button>
          <button type="button" className="mini secondary-light" disabled={!!loading} onClick={onStop}>
            <Square size={13} /> {t('Stop')}
          </button>
          <button type="button" className="mini secondary-light" disabled={!!loading} onClick={onOpenLog}>
            <FileText size={13} /> {t('Log')}
          </button>
          <button
            type="button"
            className="mini danger"
            disabled={!!loading}
            onClick={onDelete}
            title={t('Delete')}
            aria-label={t('Delete')}
          >
            <Trash2 size={13} />
          </button>
        </div>
      </div>

      <div className="sp-ui-docker-meta-bar">
        <div className="sp-ui-docker-meta-group">
          <FolderOpen size={13} />
          <code>{app.directory}</code>
          <button
            type="button"
            className="mini secondary-light"
            style={{ height: '24px', minHeight: '24px', padding: '0 6px' }}
            onClick={() => onCopyText(app.directory, t('Copied application upload path.'))}
            title={t('Copy path')}
          >
            <Copy size={11} />
          </button>
          {!isAdmin && !isReseller && (
            <button
              type="button"
              className="mini secondary-light"
              style={{ height: '24px', minHeight: '24px', padding: '0 8px' }}
              disabled={!!loading}
              onClick={onOpenFiles}
            >
              <FolderOpen size={11} /> {t('Open Files')}
            </button>
          )}
        </div>
        <div className="sp-ui-docker-meta-group">
          <code>127.0.0.1:{app.port}</code>
          <span>·</span>
          <span>{runtimeSummary}</span>
          <span>·</span>
          <span>{app.memory_limit_mb} MB</span>
        </div>
      </div>

      {app.last_error && (
        <div style={{ padding: '10px 16px 0' }}>
          <p className="site-app-error" style={{ margin: 0 }}>{app.last_error}</p>
        </div>
      )}

      {servicesList && servicesList.length > 0 && (
        <div style={{ padding: '6px 16px 0' }}>
          <DockerServicesStrip servicesList={servicesList} />
        </div>
      )}

      <div className="sp-ui-docker-tabs" role="tablist" aria-label={t('Application tools')}>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'code'}
          className={`sp-ui-docker-tab ${activeTab === 'code' ? 'is-active' : ''}`}
          disabled={!!loading}
          onClick={() => onSelectTab(activeTab === 'code' ? null : 'code')}
        >
          <Upload size={13} /> {isContainerKind ? t('Upload .zip & Deps') : t('Upload .zip & Git')}
        </button>
        {isContainerKind && (
          <button
            type="button"
            role="tab"
            aria-selected={activeTab === 'services'}
            className={`sp-ui-docker-tab ${activeTab === 'services' ? 'is-active' : ''}`}
            disabled={!!loading}
            onClick={() => onSelectTab(activeTab === 'services' ? null : 'services')}
          >
            <Boxes size={13} /> {t('Services & Exec')}
          </button>
        )}
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'config'}
          className={`sp-ui-docker-tab ${activeTab === 'config' ? 'is-active' : ''}`}
          disabled={!!loading}
          onClick={() => {
            if (activeTab === 'config') {
              onSelectTab(null);
            } else {
              onSelectTab('config');
              onOpenEdit();
            }
          }}
        >
          <Pencil size={13} /> {app.kind === 'compose' ? t('Compose & .env') : t('Environment')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'domains'}
          className={`sp-ui-docker-tab ${activeTab === 'domains' ? 'is-active' : ''}`}
          disabled={!!loading}
          onClick={() => onSelectTab(activeTab === 'domains' ? null : 'domains')}
        >
          <ShieldCheck size={13} /> {t('Domains & Security')}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={activeTab === 'settings'}
          className={`sp-ui-docker-tab ${activeTab === 'settings' ? 'is-active' : ''}`}
          disabled={!!loading}
          onClick={() => onSelectTab(activeTab === 'settings' ? null : 'settings')}
        >
          <Settings size={13} /> {t('Settings & Webhook')}
        </button>
      </div>

      {activeTab === 'code' && (
        <div className="sp-ui-docker-drawer">
          {codeDrawer}
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '8px', paddingTop: '4px' }}>
            <span className="hint" style={{ margin: 0 }}>
              {t('Need to pull updates from Git?')}
            </span>
            <button type="button" className="mini secondary-light" disabled={!!loading} onClick={onGitDeploy}>
              <Download size={12} /> {t('Git Deploy')}
            </button>
          </div>
        </div>
      )}

      {activeTab === 'services' && isContainerKind && (
        <div className="sp-ui-docker-drawer">
          <div style={{ display: 'flex', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between', gap: '8px' }}>
            <strong style={{ fontSize: '13px', display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
              <Boxes size={13} /> {t('Container Services Status')}
            </strong>
            <button
              type="button"
              className="mini secondary-light"
              disabled={!!loading || servicesLoading}
              onClick={onRefreshServices}
            >
              <RotateCcw size={12} /> {servicesLoading ? t('Checking...') : t('Refresh Services')}
            </button>
          </div>
          {!servicesList?.length && (
            <p className="hint" style={{ margin: 0 }}>
              {t('Click Refresh Services to inspect live container states.')}
            </p>
          )}
          {servicesDrawer}
        </div>
      )}

      {activeTab === 'domains' && (
        <div className="sp-ui-docker-drawer">
          {domainsDrawer}
        </div>
      )}

      {activeTab === 'settings' && (
        <div className="sp-ui-docker-drawer">
          <div className="sp-ui-docker-settings-grid">
            <label>
              <span>{t('Port')}</span>
              <input
                type="number"
                defaultValue={app.port}
                min={portFrom}
                max={portTo}
                disabled={!!loading}
                onBlur={(e) => {
                  const next = Number(e.target.value);
                  if (next && next !== app.port) onUpdateApp({ port: next }, t('Moving application port...'));
                }}
              />
            </label>
            <label>
              <span>{t('Memory (MB)')}</span>
              <input
                type="number"
                defaultValue={app.memory_limit_mb}
                min={64}
                max={isAdmin ? 16384 : (memoryCeilingMb || 512)}
                disabled={!!loading}
                onBlur={(e) => {
                  const next = Number(e.target.value);
                  if (next && next !== app.memory_limit_mb) {
                    onUpdateApp({ memory_limit_mb: next }, t('Applying the new memory limit...'));
                  }
                }}
              />
            </label>
            {app.kind === 'docker' && (
              <label>
                <span>CPU</span>
                <input
                  defaultValue={app.cpu_limit}
                  disabled={!!loading}
                  onBlur={(e) => {
                    const next = e.target.value.trim();
                    if (next && next !== app.cpu_limit) {
                      onUpdateApp({ cpu_limit: next }, t('Applying the new CPU limit...'));
                    }
                  }}
                />
              </label>
            )}
            <label>
              <span>{t('Systemd Unit')}</span>
              <input value={app.unit || ''} readOnly />
            </label>
          </div>
          {app.webhook_path && (
            <div className="sp-ui-docker-webhook-box">
              <div className="sp-ui-docker-webhook-row">
                <div>
                  <strong>{t('Git Push Webhook (HMAC Signed)')}</strong>
                  <div><code>{app.webhook_path}</code></div>
                </div>
                <button type="button" className="mini secondary-light" onClick={onCopyWebhookUrl}>
                  <Copy size={12} /> {t('Copy Webhook URL')}
                </button>
              </div>
              {app.webhook_secret && (
                <div className="sp-ui-docker-webhook-row">
                  <div>
                    <span className="hint" style={{ margin: 0 }}>{t('Webhook Secret')}: </span>
                    <code>{app.webhook_secret.slice(0, 16)}…</code>
                  </div>
                  <button type="button" className="mini secondary-light" onClick={onCopyWebhookSecret}>
                    <Copy size={12} /> {t('Copy Secret')}
                  </button>
                </div>
              )}
            </div>
          )}
        </div>
      )}

      {children && (
        <div className="sp-ui-docker-drawer">
          {children}
        </div>
      )}
    </div>
  );
}
