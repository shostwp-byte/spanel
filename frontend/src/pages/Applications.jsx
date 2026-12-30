import React, { useState, useEffect, useRef } from 'react';
import {
  AlertCircle,
  Boxes,
  Check,
  Copy,
  Download,
  ExternalLink,
  FileText,
  FolderOpen,
  Globe,
  Link2,
  Pencil,
  Play,
  Plus,
  RefreshCw,
  RotateCcw,
  Save,
  Server,
  ShieldCheck,
  Square,
  Terminal as TerminalIcon,
  Trash2,
  Unlink,
  Upload,
  X,
  Zap,
} from 'lucide-react';
import { EmptyState } from '../components/EmptyState.jsx';
import { PermissionsPolicyPanel } from '../components/PermissionsPolicyPanel.jsx';
import { useAppContext } from '../contexts/AppContext.jsx';
import { t } from '../i18n.js';
import { confirmDialog, promptDialog } from '../components/ui/ConfirmDialog.jsx';
import { DOCKER_EXEC_PRESETS, DOCKER_STARTER_TEMPLATES } from '../utils/dockerTemplates.js';

export function ApplicationsPage({
  page,
  request,
  setPage,
  isReseller,
  setFileAppId,
  setFileListPath,
  EMPTY_SITE_APP_DRAFT,
  loadSiteApps,
}) {
  const {
    loading,
    setNotice,
    siteApps,
    currentUser,
    packages,
    websites,
    refreshAll,
    isAdmin,
    SITE_APP_KINDS,
    SITE_APP_KIND_LABELS,
    siteRuntimes,
    loadSiteRuntimes,
    composePlan,
    setComposePlan,
    composeWebPorts,
    validateCompose,
    installDockerEngine,
    pruneDocker,
    installNodeMajor,
    navigateToPage,
  } = useAppContext();

  const userPkg = React.useMemo(
    () =>
      (packages || []).find(
        (p) => p.id === currentUser?.package_id || (currentUser?.package_name && p.name === currentUser.package_name),
      ),
    [packages, currentUser],
  );

  const isWebsiteQuotaReached = React.useMemo(() => {
    if (isAdmin || currentUser?.role === 'admin') return false;
    if (typeof siteApps?.website_quota_reached === 'boolean') {
      return siteApps.website_quota_reached;
    }
    const wLimit = Number(currentUser?.website_limit ?? userPkg?.website_limit ?? -1);
    const sLimit = Number(currentUser?.subdomain_limit ?? userPkg?.subdomain_limit ?? 0);
    if (wLimit >= 0 && sLimit >= 0) {
      const maxTotal = wLimit + sLimit;
      const occupiedSites = (websites || []).filter(
        (w) =>
          w.app_type === 'wordpress' ||
          w.nginx_rewrite_mode === 'laravel' ||
          String(w.document_root || '').replace(/\/+$/, '').endsWith('/public') ||
          w.app_id != null ||
          ['application', 'node', 'python', 'docker', 'compose'].includes(w.app_type),
      ).length;
      const usedApps = siteApps?.used ?? (siteApps?.items || []).length;
      if (maxTotal === 0 || Math.max(occupiedSites, usedApps) >= maxTotal) return true;
    }
    return false;
  }, [isAdmin, currentUser, userPkg, siteApps, websites]);

  const atLimit = React.useMemo(() => {
    if (isAdmin || currentUser?.role === 'admin') return false;
    const usedApps = siteApps?.used ?? (siteApps?.items || []).length;
    if (siteApps?.limit === 0) return true;
    if (siteApps?.limit > 0 && usedApps >= siteApps.limit) return true;
    if (isWebsiteQuotaReached) return true;
    return false;
  }, [isAdmin, currentUser, siteApps, isWebsiteQuotaReached]);

  const isDockerView = page === 'docker_manager';
  const dockerReady = !!siteRuntimes.docker?.installed;

  const [siteAppDraft, setSiteAppDraft] = useState(() => ({
    ...EMPTY_SITE_APP_DRAFT,
    kind: isDockerView ? 'compose' : EMPTY_SITE_APP_DRAFT.kind,
  }));
  const [didInitRuntime, setDidInitRuntime] = useState(false);
  const [siteAppLog, setSiteAppLog] = useState(null);
  const [siteAppEdit, setSiteAppEdit] = useState(null);
  const [siteAppEditPlan, setSiteAppEditPlan] = useState(null);
  const [siteAppPpOpenId, setSiteAppPpOpenId] = useState(null);
  const [siteAppPpSiteIds, setSiteAppPpSiteIds] = useState({});
  const [siteAppPpSaving, setSiteAppPpSaving] = useState(false);

  // Enhanced Docker UX state: domain binding, live service states, container exec
  const [bindSitePick, setBindSitePick] = useState({});
  const [bindingAppId, setBindingAppId] = useState(null);
  const [appServicesMap, setAppServicesMap] = useState({});
  const [servicesLoadingId, setServicesLoadingId] = useState(null);
  const [execOpenAppId, setExecOpenAppId] = useState(null);
  const [execForm, setExecForm] = useState({ service: '', command: '', stdin_rel_path: '' });
  const [execBusy, setExecBusy] = useState(false);
  const [execResult, setExecResult] = useState(null);

  const composeFileInputRef = useRef(null);
  const envFileInputRef = useRef(null);

  useEffect(() => {
    loadSiteApps();
    loadSiteRuntimes();
  }, []);

  // Default Docker menu cleanly to Compose once runtime status loads (fallback to Node if Docker not installed)
  useEffect(() => {
    if (didInitRuntime) return;
    if (siteRuntimes.docker !== undefined) {
      if (isDockerView && !siteRuntimes.docker?.installed && (siteAppDraft.kind === 'compose' || siteAppDraft.kind === 'docker')) {
        setSiteAppDraft((prev) => ({ ...prev, kind: 'node' }));
      }
      setDidInitRuntime(true);
    }
  }, [siteRuntimes.docker, isDockerView, didInitRuntime, siteAppDraft.kind]);

  useEffect(() => {
    if (siteAppEdit && !siteAppEditPlan && siteAppEdit.kind === 'compose') {
      checkSiteAppEdit();
    }
  }, [siteAppEdit, siteAppEditPlan]);

  function selectKind(nextKind) {
    setComposePlan(null);
    setSiteAppDraft((prev) => ({
      ...prev,
      kind: nextKind,
      start_kind: nextKind === 'python' ? 'uvicorn' : nextKind === 'node' ? 'npm' : prev.start_kind,
      start_arg: nextKind === 'python' ? 'main:app' : nextKind === 'node' ? 'start' : prev.start_arg,
    }));
  }

  async function applyStarterTemplate(tpl) {
    const ceiling = Number(siteApps.memory_ceiling_mb || 0);
    const tplMem = Number(tpl.memory_limit_mb || 512);
    const safeMem = !isAdmin && ceiling > 0 ? String(Math.min(tplMem, ceiling)) : String(tplMem);

    const nextDraft = {
      ...EMPTY_SITE_APP_DRAFT,
      name: tpl.name,
      kind: tpl.kind,
      memory_limit_mb: safeMem,
      cpu_limit: tpl.cpu_limit || '1',
      env: tpl.env || '',
      image: tpl.image || '',
      container_port: tpl.container_port || '3000',
      compose_source: tpl.compose_source || '',
      web_service: tpl.web_service || '',
    };
    setSiteAppDraft(nextDraft);
    setComposePlan(null);
    setNotice(t('Loaded starter template: {name}. Review .env values and click Install application.', { name: tpl.label }));
    if (tpl.kind === 'compose' && tpl.compose_source) {
      const plan = await validateCompose(tpl.compose_source, tpl.web_service, tpl.env, tpl.container_port);
      if (plan) setComposePlan(plan);
    }
  }

  function handleImportFile(event, targetField) {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    const reader = new FileReader();
    reader.onload = async () => {
      const text = String(reader.result || '').replace(/\r\n/g, '\n');
      if (targetField === 'compose_source') {
        setSiteAppDraft((prev) => ({ ...prev, kind: 'compose', compose_source: text }));
        setComposePlan(null);
        setNotice(t('Imported {file} into Compose editor.', { file: file.name }));
        const plan = await validateCompose(text, siteAppDraft.web_service, siteAppDraft.env, siteAppDraft.container_port);
        if (plan) {
          setComposePlan(plan);
          if (plan.web_service) {
            setSiteAppDraft((prev) => ({ ...prev, web_service: prev.web_service || plan.web_service }));
          }
        }
      } else {
        setSiteAppDraft((prev) => ({ ...prev, env: text.trim() }));
        setNotice(t('Imported {file} into Environment variables.', { file: file.name }));
      }
    };
    reader.readAsText(file);
  }

  async function checkComposeFile() {
    const data = await validateCompose(
      siteAppDraft.compose_source,
      siteAppDraft.web_service,
      siteAppDraft.env,
      siteAppDraft.container_port,
    );
    if (data) {
      setComposePlan(data);
      if (data.web_service && !siteAppDraft.web_service) {
        setSiteAppDraft((prev) => ({ ...prev, web_service: data.web_service }));
      }
    }
  }

  function openSiteAppEdit(app) {
    if (siteAppEdit?.id === app.id) {
      setSiteAppEdit(null);
      setSiteAppEditPlan(null);
      return;
    }
    setSiteAppEditPlan(null);
    setSiteAppEdit({
      id: app.id,
      kind: app.kind,
      compose_source: app.compose_source || '',
      web_service: app.web_service || '',
      container_port: app.container_port || '',
      env: app.env || '',
    });
  }

  async function checkSiteAppEdit() {
    const data = await validateCompose(
      siteAppEdit.compose_source,
      siteAppEdit.web_service,
      siteAppEdit.env,
      siteAppEdit.container_port,
    );
    if (data) {
      setSiteAppEditPlan(data);
      if (data.web_service && !siteAppEdit.web_service) {
        setSiteAppEdit((prev) => ({ ...prev, web_service: data.web_service }));
      }
    }
  }

  async function saveSiteAppEdit(app) {
    const patch =
      app.kind === 'compose'
        ? {
            compose_source: siteAppEdit.compose_source,
            web_service: siteAppEdit.web_service || null,
            env: siteAppEdit.env,
            container_port: Number(siteAppEdit.container_port) || null,
          }
        : { env: siteAppEdit.env };
    const data = await request(
      `/site-apps/${app.id}`,
      { method: 'PUT', body: JSON.stringify(patch) },
      t('Saving configuration...'),
    );
    if (data) {
      setSiteAppEdit(null);
      setSiteAppEditPlan(null);
      setNotice(`Saved ${data.name}.`);
      await loadSiteApps();
    }
  }

  async function loadAppServices(app) {
    if (app.kind !== 'compose' && app.kind !== 'docker') return;
    setServicesLoadingId(app.id);
    try {
      const data = await request(`/site-apps/${app.id}/services`, { silent: true });
      if (data?.services) {
        setAppServicesMap((prev) => ({ ...prev, [app.id]: data.services }));
      }
    } finally {
      setServicesLoadingId(null);
    }
  }

  async function deploySiteApp(app) {
    const data = await request(`/site-apps/${app.id}/deploy`, { method: 'POST' }, `Deploying ${app.name}...`);
    if (data) {
      setNotice(
        data.running
          ? `${app.name} is running on port ${app.port}.`
          : `${app.name} was deployed but is not running — check the log.`,
      );
      if (data.output) setSiteAppLog({ name: `${app.name} deploy`, log: data.output });
      await loadSiteApps();
      if (app.kind === 'compose' || app.kind === 'docker') {
        await loadAppServices(app);
      }
    }
  }

  async function gitDeploySiteApp(app) {
    const data = await request(`/site-apps/${app.id}/git-deploy`, { method: 'POST' }, `Git Pull & Deploying ${app.name}...`);
    if (data) {
      setNotice(
        data.running
          ? `${app.name} pulled from Git and is running on port ${app.port}.`
          : `${app.name} Git deploy finished — check the log.`,
      );
      const combinedLog = [data.git_output, data.output].filter(Boolean).join('\n\n--- Runtime Deploy Output ---\n');
      if (combinedLog) setSiteAppLog({ name: `${app.name} git-deploy`, log: combinedLog });
      await loadSiteApps();
    }
  }

  async function bindDomainToApp(app) {
    const websiteId = Number(bindSitePick[app.id] || 0);
    if (!websiteId) return;
    setBindingAppId(app.id);
    try {
      const data = await request(
        `/site-apps/${app.id}/bind-domain`,
        { method: 'POST', body: JSON.stringify({ website_id: websiteId }) },
        t('Binding domain to application...'),
      );
      if (data?.bound) {
        setNotice(t('Domain {domain} is now proxying to {app}.', { domain: data.bound, app: app.name }));
        setBindSitePick((prev) => ({ ...prev, [app.id]: '' }));
        await loadSiteApps();
        if (refreshAll) await refreshAll();
      }
    } finally {
      setBindingAppId(null);
    }
  }

  async function unbindDomainFromApp(app, website) {
    if (
      !(await confirmDialog(
        t('Detach {domain} from {app}? The website will switch back to Static mode.', {
          domain: website.domain,
          app: app.name,
        }),
      ))
    ) {
      return;
    }
    setBindingAppId(app.id);
    try {
      const data = await request(
        `/site-apps/${app.id}/bind-domain/${website.id}`,
        { method: 'DELETE' },
        t('Detaching domain...'),
      );
      if (data?.unbound) {
        setNotice(t('Detached {domain} from {app}.', { domain: data.unbound, app: app.name }));
        await loadSiteApps();
        if (refreshAll) await refreshAll();
      }
    } finally {
      setBindingAppId(null);
    }
  }

  async function toggleExecDrawer(app) {
    if (execOpenAppId === app.id) {
      setExecOpenAppId(null);
      setExecResult(null);
      return;
    }
    setExecOpenAppId(app.id);
    setExecResult(null);
    let svcs = appServicesMap[app.id];
    if (!svcs && (app.kind === 'compose' || app.kind === 'docker')) {
      const data = await request(`/site-apps/${app.id}/services`, { silent: true });
      if (data?.services) {
        svcs = data.services;
        setAppServicesMap((prev) => ({ ...prev, [app.id]: data.services }));
      }
    }
    const defaultService = app.kind === 'compose' ? (svcs?.[0]?.name || app.web_service || '') : app.name;
    setExecForm({ service: defaultService, command: '', stdin_rel_path: '' });
  }

  function applyExecPreset(app, preset) {
    const svcs = appServicesMap[app.id] || [];
    const matched = svcs.find((s) => s.name === preset.serviceHint || s.name.includes(preset.serviceHint));
    setExecForm((prev) => ({
      service: app.kind === 'compose' ? (matched?.name || prev.service || preset.serviceHint) : app.name,
      command: preset.command,
      stdin_rel_path: preset.stdinRelPath || '',
    }));
  }

  async function runExecCommand(app) {
    if (!execForm.command.trim()) return;
    setExecBusy(true);
    setExecResult(null);
    try {
      const data = await request(
        `/site-apps/${app.id}/exec`,
        {
          method: 'POST',
          body: JSON.stringify({
            service: app.kind === 'compose' ? execForm.service : null,
            command: execForm.command.trim(),
            stdin_rel_path: execForm.stdin_rel_path.trim() || null,
          }),
        },
        t('Running command in container...'),
      );
      if (data) {
        setExecResult(data);
        setNotice(
          data.ok
            ? t('Command completed inside {service} (exit 0).', { service: data.service })
            : t('Command exited with code {code} in {service}.', { code: data.returncode, service: data.service }),
        );
      }
    } finally {
      setExecBusy(false);
    }
  }

  function copyTextValue(text, msg) {
    navigator.clipboard?.writeText(text);
    setNotice(msg);
  }

  function copyWebhookUrl(app) {
    const path = app.webhook_path || `/api/site-apps/webhook/${app.id}/${app.webhook_token || ''}`;
    copyTextValue(`${window.location.origin}${path}`, t('Copied Git Webhook Auto-Deploy URL to clipboard.'));
  }

  function copyWebhookSecret(app) {
    if (!app.webhook_secret) return;
    copyTextValue(app.webhook_secret, t('Copied Git Webhook HMAC Secret to clipboard.'));
  }

  async function controlSiteApp(app, action) {
    const data = await request(
      `/site-apps/${app.id}/control`,
      { method: 'POST', body: JSON.stringify({ action }) },
      `${action} ${app.name}...`,
    );
    if (data) {
      setNotice(`${app.name} is ${data.running ? 'running' : 'stopped'}.`);
      await loadSiteApps();
      if (app.kind === 'compose' || app.kind === 'docker') {
        await loadAppServices(app);
      }
    }
  }

  async function openSiteAppLog(app) {
    const data = await request(`/site-apps/${app.id}/logs?lines=300`, {}, `Loading ${app.name} log...`);
    if (data) setSiteAppLog({ name: app.name, log: data.log || 'No output yet.' });
  }

  async function createSiteApp() {
    if (atLimit) return;
    const body = {
      name: siteAppDraft.name,
      kind: siteAppDraft.kind,
    };
    if (String(siteAppDraft.port).trim()) body.port = Number(siteAppDraft.port);
    if (String(siteAppDraft.memory_limit_mb).trim()) body.memory_limit_mb = Number(siteAppDraft.memory_limit_mb);
    if (siteAppDraft.env.trim()) body.env = siteAppDraft.env;
    if (siteAppDraft.kind === 'node') {
      body.start_kind = siteAppDraft.start_kind;
      body.start_arg = siteAppDraft.start_arg;
      body.node_major = siteAppDraft.node_major;
    }
    if (siteAppDraft.kind === 'python') {
      body.start_kind = ['uvicorn', 'gunicorn', 'python'].includes(siteAppDraft.start_kind)
        ? siteAppDraft.start_kind
        : 'uvicorn';
      body.start_arg = siteAppDraft.start_arg || 'main:app';
    }
    if (siteAppDraft.kind === 'docker') {
      body.image = siteAppDraft.image.trim();
      body.container_port = Number(siteAppDraft.container_port) || 3000;
      body.cpu_limit = siteAppDraft.cpu_limit;
    }
    if (siteAppDraft.kind === 'compose') {
      body.compose_source = siteAppDraft.compose_source;
      body.cpu_limit = siteAppDraft.cpu_limit;
      if (siteAppDraft.web_service) body.web_service = siteAppDraft.web_service;
      if (siteAppDraft.container_port) body.container_port = Number(siteAppDraft.container_port);
    }
    const data = await request('/site-apps', { method: 'POST', body: JSON.stringify(body) }, t('Creating application...'));
    if (data) {
      setNotice(`Application ${data.name} created. Upload your files to ${data.directory} and press Deploy.`);
      setSiteAppDraft({
        ...EMPTY_SITE_APP_DRAFT,
        kind: isDockerView && dockerReady ? 'compose' : EMPTY_SITE_APP_DRAFT.kind,
      });
      setComposePlan(null);
      await loadSiteApps();
    }
  }

  async function updateSiteApp(app, patch, label = 'Updating application...') {
    const data = await request(`/site-apps/${app.id}`, { method: 'PUT', body: JSON.stringify(patch) }, label);
    if (data) {
      setNotice(`Updated ${data.name}.`);
      await loadSiteApps();
    }
  }

  async function deleteSiteApp(app) {
    if (!(await confirmDialog(`Delete application ${app.name}? Its files stay on disk; only the runtime is removed.`))) return;
    const data = await request(`/site-apps/${app.id}`, { method: 'DELETE' }, t('Deleting application...'));
    if (data) {
      setNotice(`Deleted ${app.name}.`);
      await loadSiteApps();
    }
  }

  async function saveAppPermissionsPolicy(site, app, nextPolicy) {
    if (!site?.id) return;
    setSiteAppPpSaving(true);
    try {
      const data = await request(
        `/websites/${site.id}/permissions-policy`,
        {
          method: 'PATCH',
          body: JSON.stringify({ permissions_policy: String(nextPolicy || '').trim() }),
        },
        t('Updating Permissions-Policy and reloading Nginx...'),
      );
      if (data) {
        setNotice(
          data.permissions_policy
            ? `Đã cập nhật HTTP Permissions-Policy trên Nginx cho ${site.domain}.`
            : `Đã khôi phục Permissions-Policy mặc định (tự động gộp theo ${SITE_APP_KIND_LABELS[app.kind] || app.kind}) cho ${site.domain}.`,
        );
        if (refreshAll) await refreshAll();
      }
    } finally {
      setSiteAppPpSaving(false);
    }
  }

  async function suggestSiteAppPort() {
    const data = await request('/site-apps/suggest-port', { silent: true });
    if (data?.port) setSiteAppDraft((prev) => ({ ...prev, port: String(data.port) }));
  }

  function openAppFileManager(app) {
    if (isAdmin || isReseller) return;
    setFileAppId(String(app.id));
    setFileListPath('');
    if (navigateToPage) navigateToPage('files');
    else if (setPage) setPage('files');
  }

  const [portFrom, portTo] = siteApps.port_range || [21000, 21999];
  const kindHint = (SITE_APP_KINDS.find(([value]) => value === siteAppDraft.kind) || [])[2];
  const installDisabled = !!loading || !siteAppDraft.name.trim() || atLimit;
  const cleanPreviewName = (siteAppDraft.name || 'app').trim().toLowerCase().replace(/[^a-z0-9_-]/g, '') || 'app';
  const previewAppDir = `/home/${currentUser?.username || 'user'}/apps/${cleanPreviewName}`;
  const orderedKinds = isDockerView
    ? [
        ...SITE_APP_KINDS.filter(([v]) => v === 'compose' || v === 'docker'),
        ...SITE_APP_KINDS.filter(([v]) => v !== 'compose' && v !== 'docker'),
      ]
    : SITE_APP_KINDS;

  return (
    <>
      <input
        ref={composeFileInputRef}
        type="file"
        accept=".yml,.yaml,text/yaml,text/plain"
        style={{ display: 'none' }}
        onChange={(e) => handleImportFile(e, 'compose_source')}
      />
      <input
        ref={envFileInputRef}
        type="file"
        accept=".env,.txt,text/plain,*"
        style={{ display: 'none' }}
        onChange={(e) => handleImportFile(e, 'env')}
      />

      <div className="section">
        <div className="section-title">
          <div>
            <h2>{isDockerView ? t('Docker & Compose Applications') : t('Applications')}</h2>
            <p className="hint">
              {t('Each application runs isolated on its own loopback port under systemd. Deploy a Compose stack or container and bind any domain directly below.')}
              {siteApps.limit > 0 && <> {t('Using {used} of {limit} allowed.', { used: siteApps.used, limit: siteApps.limit })}</>}
            </p>
          </div>
          <button
            className="secondary-light"
            disabled={!!loading}
            onClick={() => {
              loadSiteApps();
              loadSiteRuntimes();
            }}
          >
            <RefreshCw size={14} /> {t('Refresh')}
          </button>
        </div>

        <div className="site-runtime-strip">
          <span>
            {t('Docker:')} <strong>{dockerReady ? siteRuntimes.docker.version || 'installed' : 'not installed'}</strong>
          </span>
          <span>
            {t('Node:')}{' '}
            <strong>
              {siteRuntimes.node_majors?.length
                ? siteRuntimes.node_majors.map((major) => `v${major}`).join(', ')
                : 'system version only'}
            </strong>
          </span>
          {isAdmin && !dockerReady && (
            <button className="mini secondary-light" disabled={!!loading} onClick={installDockerEngine}>
              {t('Install Docker')}
            </button>
          )}
          {isAdmin && (
            <button
              className="mini secondary-light"
              disabled={!!loading}
              onClick={async () => {
                const major = await promptDialog('Install which Node major version?', '22');
                if (major) installNodeMajor(major.trim());
              }}
            >
              {t('Add Node version')}
            </button>
          )}
        </div>

        {isAdmin && dockerReady && siteRuntimes.docker?.disk?.length > 0 && (
          <div className="site-runtime-strip">
            <span>{t('Docker disk (whole server, not counted against customer quotas):')}</span>
            {siteRuntimes.docker.disk.map((row) => (
              <span key={row.type}>
                {row.type}: <strong>{row.size}</strong>
                {row.reclaimable && !row.reclaimable.startsWith('0B') ? <> · {row.reclaimable} reclaimable</> : null}
              </span>
            ))}
            <button className="mini secondary-light" disabled={!!loading} onClick={pruneDocker}>
              {t('Prune unused layers')}
            </button>
          </div>
        )}

        {/* Guided 3-Step Workflow Banner */}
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
            <strong>1. {t('Configure stack')}</strong>
            <div className="hint" style={{ margin: '2px 0 0' }}>
              {t('Pick a starter template or import docker-compose.yml & .env from your computer.')}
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
          </div>
          <div>
            <strong>3. {t('Deploy & bind domain')}</strong>
            <div className="hint" style={{ margin: '2px 0 0' }}>
              {t('Click Deploy, bind your domain directly on the card, and run init SQL via Run Command.')}
            </div>
          </div>
        </div>

        {/* Segmented Runtime Picker */}
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', marginBottom: '12px' }} role="tablist" aria-label={t('Runtime')}>
          {orderedKinds.map(([value, label]) => {
            const disabled = (value === 'docker' || value === 'compose') && !dockerReady;
            const active = siteAppDraft.kind === value;
            return (
              <button
                key={value}
                type="button"
                role="tab"
                aria-selected={active}
                disabled={!!loading || disabled}
                className={active ? '' : 'secondary-light'}
                onClick={() => selectKind(value)}
                style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
              >
                {value === 'compose' || value === 'docker' ? <Boxes size={14} /> : <Server size={14} />}
                <span>{t(label)}</span>
              </button>
            );
          })}
        </div>

        {/* 1-Click Starter Templates */}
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
                onClick={() => applyStarterTemplate(tpl)}
                title={tpl.description}
              >
                {tpl.label}
              </button>
            ))}
          </div>
        )}

        <div className="site-app-form">
          <label>
            <span>{t('Name')}</span>
            <input
              value={siteAppDraft.name}
              disabled={!!loading}
              placeholder="my-app"
              onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, name: e.target.value }))}
            />
          </label>
          <label>
            <span>{t('Port')}</span>
            <input
              type="number"
              value={siteAppDraft.port}
              min={portFrom}
              max={portTo}
              disabled={!!loading}
              placeholder={`auto (${portFrom}-${portTo})`}
              onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, port: e.target.value }))}
            />
          </label>
          <label>
            <span>{t('Memory (MB)')}</span>
            <input
              type="number"
              value={siteAppDraft.memory_limit_mb}
              min={64}
              max={isAdmin ? 16384 : siteApps.memory_ceiling_mb || 512}
              disabled={!!loading}
              placeholder={String(siteApps.memory_ceiling_mb || 512)}
              onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, memory_limit_mb: e.target.value }))}
            />
          </label>

          {siteAppDraft.kind === 'node' && (
            <>
              <label>
                <span>{t('Start with')}</span>
                <select
                  value={siteAppDraft.start_kind}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, start_kind: e.target.value }))}
                >
                  <option value="npm">npm run</option>
                  <option value="npx">npx</option>
                  <option value="yarn">yarn</option>
                  <option value="node">node</option>
                </select>
              </label>
              <label>
                <span>{siteAppDraft.start_kind === 'node' ? 'Entry file' : 'Script or package'}</span>
                <input
                  value={siteAppDraft.start_arg}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, start_arg: e.target.value }))}
                  placeholder={siteAppDraft.start_kind === 'node' ? 'server.js' : 'start'}
                />
              </label>
              <label>
                <span>{t('Node version')}</span>
                <select
                  value={siteAppDraft.node_major}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, node_major: e.target.value }))}
                >
                  {(siteRuntimes.node_majors?.length ? siteRuntimes.node_majors : ['22']).map((major) => (
                    <option key={major} value={major}>
                      Node {major}
                    </option>
                  ))}
                </select>
              </label>
            </>
          )}

          {siteAppDraft.kind === 'python' && (
            <>
              <label>
                <span>{t('Python Runner')}</span>
                <select
                  value={['uvicorn', 'gunicorn', 'python'].includes(siteAppDraft.start_kind) ? siteAppDraft.start_kind : 'uvicorn'}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, start_kind: e.target.value }))}
                >
                  <option value="uvicorn">uvicorn (FastAPI / ASGI)</option>
                  <option value="gunicorn">gunicorn (Flask / Django WSGI)</option>
                  <option value="python">python (Custom Script)</option>
                </select>
              </label>
              <label>
                <span>{siteAppDraft.start_kind === 'python' ? t('Entry script') : t('ASGI / WSGI module:app')}</span>
                <input
                  value={siteAppDraft.start_arg}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, start_arg: e.target.value }))}
                  placeholder={siteAppDraft.start_kind === 'python' ? 'app.py' : 'main:app'}
                />
              </label>
            </>
          )}

          {siteAppDraft.kind === 'compose' && (
            <>
              <label className="site-app-env">
                <span style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
                  <span>docker-compose.yml</span>
                  <button
                    type="button"
                    className="mini secondary-light"
                    disabled={!!loading}
                    onClick={() => composeFileInputRef.current?.click()}
                  >
                    <Upload size={12} /> {t('Import docker-compose.yml')}
                  </button>
                </span>
                <textarea
                  className="code-editor"
                  rows={12}
                  value={siteAppDraft.compose_source}
                  disabled={!!loading}
                  onChange={(e) => {
                    setSiteAppDraft((prev) => ({ ...prev, compose_source: e.target.value }));
                    setComposePlan(null);
                  }}
                  placeholder={
                    'services:\n  app:\n    image: node:22-alpine\n    working_dir: /app\n    command: ["node", "dist/index.js"]\n    volumes: ["./app:/app"]\n    ports: ["3000:3000"]\n  postgres:\n    image: pgvector/pgvector:pg16\n    volumes: ["pgdata:/var/lib/postgresql/data"]\nvolumes:\n  pgdata:'
                  }
                />
              </label>
              {composePlan?.services?.length > 0 && (
                <label>
                  <span>{t('Service behind the domain')}</span>
                  <select
                    value={siteAppDraft.web_service}
                    disabled={!!loading}
                    onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, web_service: e.target.value }))}
                  >
                    <option value="">{t('Choose for me')}</option>
                    {composePlan.services.map((service) => (
                      <option key={service.name} value={service.name}>
                        {service.name}
                        {service.container_port ? ` · :${service.container_port}` : ''}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              {composeWebPorts(composePlan, siteAppDraft.web_service).length > 1 && (
                <label>
                  <span>{t('Port behind the domain')}</span>
                  <select
                    value={siteAppDraft.container_port}
                    disabled={!!loading}
                    onChange={(e) => {
                      setSiteAppDraft((prev) => ({ ...prev, container_port: e.target.value }));
                      setComposePlan(null);
                    }}
                  >
                    {composeWebPorts(composePlan, siteAppDraft.web_service).map((port) => (
                      <option key={port} value={port}>
                        {port}
                      </option>
                    ))}
                  </select>
                </label>
              )}
              <label>
                <span>{t('CPU per service')}</span>
                <input
                  value={siteAppDraft.cpu_limit}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, cpu_limit: e.target.value }))}
                  placeholder="1"
                />
              </label>
              <p className="compose-hint">
                {t('Where the file refers to')} <code>{'${VAR}'}</code>, set the value in the <strong>.env</strong> box below. Use{' '}
                <code>{'${spanel_URL}'}</code> / <code>{'${spanel_DOMAIN}'}</code> for public callback URLs. Prebuilt images &amp; relative mounts (
                <code>./backend:/app</code>) are supported; omit <code>build:</code>, <code>env_file:</code>, and <code>networks:</code>.
              </p>
            </>
          )}

          {siteAppDraft.kind === 'docker' && (
            <>
              <label>
                <span>{t('Image')}</span>
                <input
                  value={siteAppDraft.image}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, image: e.target.value }))}
                  placeholder="n8nio/n8n:latest"
                />
              </label>
              <label>
                <span>{t('Port in container')}</span>
                <input
                  type="number"
                  value={siteAppDraft.container_port}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, container_port: e.target.value }))}
                  placeholder="3000"
                />
              </label>
              <label>
                <span>CPU</span>
                <input
                  value={siteAppDraft.cpu_limit}
                  disabled={!!loading}
                  onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, cpu_limit: e.target.value }))}
                  placeholder="1"
                />
              </label>
            </>
          )}

          <label className="site-app-env">
            <span style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
              <span>{siteAppDraft.kind === 'compose' ? '.env (KEY=value, one per line)' : 'Environment (KEY=value, one per line)'}</span>
              <button
                type="button"
                className="mini secondary-light"
                disabled={!!loading}
                onClick={() => envFileInputRef.current?.click()}
              >
                <Upload size={12} /> {t('Import .env')}
              </button>
            </span>
            <textarea
              className="code-editor"
              rows={4}
              value={siteAppDraft.env}
              disabled={!!loading}
              onChange={(e) => setSiteAppDraft((prev) => ({ ...prev, env: e.target.value }))}
              placeholder={'DATABASE_URL=postgresql://...\nREDIS_URL=redis://...'}
            />
          </label>

          <div className="site-app-form-actions">
            {siteAppDraft.kind === 'compose' && (
              <button
                className="secondary-light"
                disabled={!!loading || !siteAppDraft.compose_source.trim()}
                onClick={checkComposeFile}
              >
                {t('Check file')}
              </button>
            )}
            <button className="secondary-light" disabled={!!loading} onClick={suggestSiteAppPort}>
              {t('Pick free port')}
            </button>
            <button
              disabled={installDisabled}
              onClick={createSiteApp}
              style={{
                opacity: installDisabled ? 0.5 : 1,
                cursor: installDisabled ? 'not-allowed' : 'pointer',
              }}
            >
              <Plus size={14} /> {t('Install application')}
            </button>
          </div>

          {composePlan && (
            <div className={`compose-report ${composePlan.ok ? 'ok' : 'bad'}`}>
              {composePlan.ok ? (
                <p>
                  <Check size={14} /> {t('{n} service(s) will run.', { n: composePlan.services.length })}{' '}
                  <strong>{composePlan.web_service}</strong> {t('serves the domain.')}
                </p>
              ) : (
                <p>
                  <AlertCircle size={14} /> {t('{n} thing(s) to fix before importing:', { n: composePlan.issues.length })}
                </p>
              )}
              {composePlan.issues.length > 0 && (
                <ul>
                  {composePlan.issues.map((issue, index) => (
                    <li key={index}>
                      {issue.service && <code>{issue.service}</code>} {issue.message}
                    </li>
                  ))}
                </ul>
              )}
              {composePlan.notes?.length > 0 && (
                <ul className="compose-notes">
                  {composePlan.notes.map((note, index) => (
                    <li key={index}>{note}</li>
                  ))}
                </ul>
              )}
              {composePlan.ok && (
                <ul className="compose-services">
                  {composePlan.services.map((service) => (
                    <li key={service.name}>
                      <code>{service.name}</code> {service.image}
                      {service.web ? ' · serves the domain' : ' · internal only'}
                      {service.container_port ? ` · port ${service.container_port}` : ''}
                    </li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>

        {kindHint && (
          <p className="hint site-apps-note">
            {kindHint}{' '}
            {t('Containers publish on 127.0.0.1 only, run as your own user with no capabilities, and are capped at the memory shown.')}{' '}
            {t('Images come from {list}.', {
              list: (siteRuntimes.allowed_registries || []).join(', ') || t('the allowed registries'),
            })}
          </p>
        )}
      </div>

      <div className="section">
        <div className="section-title">
          <div>
            <h2>{t('Installed')}</h2>
            <p className="hint">{t('{n} application(s)', { n: siteApps.items.length })}</p>
          </div>
        </div>
        {siteApps.items.length === 0 && <EmptyState icon={Server} message={t('No applications yet. Install one above.')} />}
        {siteApps.items.some((app) => app.webhook_path) && (
          <p className="hint site-apps-note">
            <AlertCircle size={13} />{' '}
            {t(
              'Since v1.0.7 the Git webhook URL has changed and every push must be signed. A webhook set up before then is rejected: paste the new URL and the Webhook Secret into GitHub/GitLab again.',
            )}
          </p>
        )}
        <div className="site-app-list">
          {siteApps.items.map((app) => {
            const linkedSites = (websites || []).filter(
              (w) => Number(w.app_id) === Number(app.id) || (app.websites || []).includes(w.domain),
            );
            const bindableSites = (websites || []).filter(
              (w) => Number(w.owner_id) === Number(app.owner_id) && Number(w.app_id) !== Number(app.id),
            );
            const servicesList = appServicesMap[app.id] || null;

            return (
              <div className="site-app-item" key={app.id}>
                <div className="site-app-head">
                  <strong>{app.name}</strong>
                  <span className="badge">{SITE_APP_KIND_LABELS[app.kind] || app.kind}</span>
                  <code>127.0.0.1:{app.port}</code>
                  <span className={`badge ${app.status === 'running' ? 'ok' : app.status === 'error' ? 'bad' : ''}`}>
                    {app.status === 'running' ? 'Running' : app.status === 'error' ? 'Failed' : 'Stopped'}
                  </span>
                  {linkedSites.map((site) => (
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
                        onClick={() => unbindDomainFromApp(app, site)}
                        disabled={bindingAppId === app.id || !!loading}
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
                  ))}
                </div>

                {app.last_error && <p className="site-app-error">{app.last_error}</p>}

                {/* Live Compose Services Strip */}
                {servicesList && servicesList.length > 0 && (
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
                )}

                <dl className="site-app-meta">
                  <div>
                    <dt>{t('Upload code to')}</dt>
                    <dd style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}>
                      <code>{app.directory}</code>
                      <button
                        type="button"
                        className="mini secondary-light"
                        style={{ padding: '2px 6px' }}
                        onClick={() => copyTextValue(app.directory, t('Copied application upload path.'))}
                        title={t('Copy path')}
                      >
                        <Copy size={11} />
                      </button>
                    </dd>
                  </div>
                  {app.kind === 'node' && (
                    <div>
                      <dt>{t('Start')}</dt>
                      <dd>
                        <code>
                          {app.start_kind} {app.start_arg}
                        </code>
                      </dd>
                    </div>
                  )}
                  {app.kind === 'node' && (
                    <div>
                      <dt>Node</dt>
                      <dd>v{app.node_major || '22'}</dd>
                    </div>
                  )}
                  {app.kind === 'python' && (
                    <div>
                      <dt>{t('Python Runner')}</dt>
                      <dd>
                        <code>
                          {app.start_kind} {app.start_arg}
                        </code>{' '}
                        (.venv)
                      </dd>
                    </div>
                  )}
                  {app.kind === 'compose' && (
                    <div>
                      <dt>{t('Serves domain')}</dt>
                      <dd>
                        <code>{app.web_service}</code>
                      </dd>
                    </div>
                  )}
                  {app.kind === 'docker' && (
                    <div>
                      <dt>{t('Image')}</dt>
                      <dd>
                        <code>{app.image}</code>
                      </dd>
                    </div>
                  )}
                  {app.kind === 'docker' && (
                    <div>
                      <dt>{t('In container')}</dt>
                      <dd>
                        port {app.container_port} · {app.cpu_limit} CPU
                      </dd>
                    </div>
                  )}
                  <div>
                    <dt>{t('Unit')}</dt>
                    <dd>
                      <code>{app.unit}</code>
                    </dd>
                  </div>
                  {app.webhook_path && (
                    <div>
                      <dt>{t('Git Webhook')}</dt>
                      <dd>
                        <code>{app.webhook_path}</code>
                      </dd>
                    </div>
                  )}
                  {app.webhook_secret && (
                    <div>
                      <dt>{t('Webhook Secret')}</dt>
                      <dd>
                        <code
                          onClick={() => copyWebhookSecret(app)}
                          style={{ cursor: 'pointer' }}
                          title={t('Click to copy HMAC Secret')}
                        >
                          {app.webhook_secret.slice(0, 16)}…
                        </code>
                      </dd>
                    </div>
                  )}
                </dl>

                {/* Inline 1-Click Domain Binding Row */}
                {bindableSites.length > 0 && (
                  <div
                    style={{
                      display: 'flex',
                      flexWrap: 'wrap',
                      alignItems: 'center',
                      gap: '8px',
                      marginBottom: '10px',
                    }}
                  >
                    <select
                      aria-label={t('Bind domain')}
                      value={bindSitePick[app.id] || ''}
                      disabled={bindingAppId === app.id || !!loading}
                      onChange={(e) => setBindSitePick((prev) => ({ ...prev, [app.id]: e.target.value }))}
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
                      disabled={!bindSitePick[app.id] || bindingAppId === app.id || !!loading}
                      onClick={() => bindDomainToApp(app)}
                    >
                      <Link2 size={12} /> {t('Bind domain')}
                    </button>
                  </div>
                )}

                <div className="site-app-actions">
                  <div className="site-app-fields">
                    <label className="site-app-port">
                      <span>{t('Port')}</span>
                      <input
                        type="number"
                        defaultValue={app.port}
                        min={portFrom}
                        max={portTo}
                        disabled={!!loading}
                        onBlur={(e) => {
                          const next = Number(e.target.value);
                          if (next && next !== app.port) updateSiteApp(app, { port: next }, t('Moving application port...'));
                        }}
                      />
                    </label>
                    <label className="site-app-port">
                      <span>{t('Memory (MB)')}</span>
                      <input
                        type="number"
                        defaultValue={app.memory_limit_mb}
                        min={64}
                        max={isAdmin ? 16384 : siteApps.memory_ceiling_mb || 512}
                        disabled={!!loading}
                        onBlur={(e) => {
                          const next = Number(e.target.value);
                          if (next && next !== app.memory_limit_mb) {
                            updateSiteApp(app, { memory_limit_mb: next }, t('Applying the new memory limit...'));
                          }
                        }}
                      />
                    </label>
                    {app.kind === 'docker' && (
                      <label className="site-app-port">
                        <span>CPU</span>
                        <input
                          defaultValue={app.cpu_limit}
                          disabled={!!loading}
                          onBlur={(e) => {
                            const next = e.target.value.trim();
                            if (next && next !== app.cpu_limit) {
                              updateSiteApp(app, { cpu_limit: next }, t('Applying the new CPU limit...'));
                            }
                          }}
                        />
                      </label>
                    )}
                  </div>
                  <div className="site-app-buttons">
                    <button className="mini secondary-light" disabled={!!loading} onClick={() => openSiteAppEdit(app)}>
                      <Pencil size={13} /> {app.kind === 'compose' ? 'Compose' : 'Environment'}
                    </button>
                    {(app.kind === 'compose' || app.kind === 'docker') && (
                      <>
                        <button
                          type="button"
                          className="mini secondary-light"
                          disabled={!!loading || servicesLoadingId === app.id}
                          onClick={() => loadAppServices(app)}
                          title={t('Check container service states')}
                        >
                          <Boxes size={13} /> {t('Services')}
                        </button>
                        <button
                          type="button"
                          className={`mini ${execOpenAppId === app.id ? '' : 'secondary-light'}`}
                          disabled={!!loading}
                          onClick={() => toggleExecDrawer(app)}
                          title={t('Run a one-shot command inside a container (e.g. psql init.sql or migrations)')}
                        >
                          <TerminalIcon size={13} /> {t('Run Command')}
                        </button>
                      </>
                    )}
                    <button
                      type="button"
                      className={`mini ${siteAppPpOpenId === app.id ? '' : 'secondary-light'}`}
                      disabled={!!loading}
                      onClick={() => setSiteAppPpOpenId((prev) => (prev === app.id ? null : app.id))}
                    >
                      <ShieldCheck size={13} /> Permissions-Policy
                    </button>
                    {!isAdmin && !isReseller && (
                      <button className="mini secondary-light" disabled={!!loading} onClick={() => openAppFileManager(app)}>
                        <FolderOpen size={13} /> {t('Files')}
                      </button>
                    )}
                    <button
                      className="mini secondary-light"
                      disabled={!!loading}
                      onClick={() => copyWebhookUrl(app)}
                      title={t('Copy GitHub/GitLab Push Webhook URL')}
                    >
                      <Copy size={13} /> {t('Webhook')}
                    </button>
                    <button
                      className="mini secondary-light"
                      disabled={!!loading}
                      onClick={() => gitDeploySiteApp(app)}
                      title={t('Pull latest Git commit & redeploy')}
                    >
                      <Download size={13} /> {t('Git Deploy')}
                    </button>
                    <button className="mini" disabled={!!loading} onClick={() => deploySiteApp(app)}>
                      <Play size={13} /> {t('Deploy')}
                    </button>
                    <button className="mini secondary-light" disabled={!!loading} onClick={() => controlSiteApp(app, 'restart')}>
                      <RotateCcw size={13} /> {t('Restart')}
                    </button>
                    <button className="mini secondary-light" disabled={!!loading} onClick={() => controlSiteApp(app, 'stop')}>
                      <Square size={13} /> {t('Stop')}
                    </button>
                    <button className="mini secondary-light" disabled={!!loading} onClick={() => openSiteAppLog(app)}>
                      <FileText size={13} /> {t('Log')}
                    </button>
                    <button className="mini danger" disabled={!!loading} onClick={() => deleteSiteApp(app)}>
                      <Trash2 size={13} /> {t('Delete')}
                    </button>
                  </div>
                </div>

                {/* Container Exec Drawer */}
                {execOpenAppId === app.id && (
                  <div
                    className="site-app-editor"
                    style={{ marginTop: '12px', display: 'grid', gap: '10px' }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: '8px' }}>
                      <strong>
                        <TerminalIcon size={13} /> {t('Run Container Command (One-Shot Exec)')}
                      </strong>
                      <button
                        type="button"
                        className="mini secondary-light"
                        onClick={() => {
                          setExecOpenAppId(null);
                          setExecResult(null);
                        }}
                      >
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
                          onClick={() => applyExecPreset(app, preset)}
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
                      <button
                        type="button"
                        disabled={execBusy || !execForm.command.trim()}
                        onClick={() => runExecCommand(app)}
                      >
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
                )}

                {siteAppPpOpenId === app.id && (() => {
                  const selectedSiteId = siteAppPpSiteIds[app.id] || linkedSites[0]?.id;
                  const targetSite = linkedSites.find((w) => Number(w.id) === Number(selectedSiteId)) || linkedSites[0] || null;
                  return (
                    <div style={{ marginTop: '12px', display: 'grid', gap: '10px' }}>
                      {linkedSites.length === 0 ? (
                        <p className="hint" style={{ margin: 0 }}>
                          {t('No domain is bound to this application yet. Use the Bind domain selector above first.')}
                        </p>
                      ) : (
                        <>
                          {linkedSites.length > 1 && (
                            <label style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '12.5px' }}>
                              <span style={{ fontWeight: 600 }}>{t('Domain:')}</span>
                              <select
                                value={String(targetSite?.id || '')}
                                onChange={(e) =>
                                  setSiteAppPpSiteIds((prev) => ({ ...prev, [app.id]: Number(e.target.value) }))
                                }
                                style={{ width: 'auto', minWidth: '220px', height: '32px', minHeight: '32px' }}
                              >
                                {linkedSites.map((w) => (
                                  <option key={w.id} value={String(w.id)}>
                                    {w.domain}
                                  </option>
                                ))}
                              </select>
                            </label>
                          )}
                          {targetSite && (
                            <PermissionsPolicyPanel
                              value={targetSite.permissions_policy || ''}
                              domain={targetSite.domain}
                              appKindLabel={SITE_APP_KIND_LABELS[app.kind] || 'Docker'}
                              busy={siteAppPpSaving || !!loading}
                              compact
                              onSave={(nextPolicy) => saveAppPermissionsPolicy(targetSite, app, nextPolicy)}
                            />
                          )}
                        </>
                      )}
                    </div>
                  );
                })()}

                {siteAppEdit?.id === app.id && (
                  <div className="site-app-editor">
                    {app.kind === 'compose' ? (
                      <>
                        <label className="site-app-env">
                          <span>docker-compose.yml</span>
                          <textarea
                            className="code-editor"
                            rows={14}
                            value={siteAppEdit.compose_source}
                            disabled={!!loading}
                            onChange={(e) => {
                              setSiteAppEdit((prev) => ({ ...prev, compose_source: e.target.value }));
                              setSiteAppEditPlan(null);
                            }}
                          />
                        </label>
                        <p className="compose-hint">
                          {t('The panel reads this file and generates the one it actually runs.')} <code>{'${VAR}'}</code> comes
                          from the .env box; for a public address use <code>{'${spanel_URL}'}</code> /{' '}
                          <code>{'${spanel_DOMAIN}'}</code>
                          {app.websites?.length > 0 ? ` (currently ${app.websites[0]})` : ' (point a website at this app first)'}.
                        </p>
                        <label className="site-app-env">
                          <span>.env (KEY=value, one per line)</span>
                          <textarea
                            className="code-editor"
                            rows={6}
                            value={siteAppEdit.env}
                            disabled={!!loading}
                            onChange={(e) => {
                              setSiteAppEdit((prev) => ({ ...prev, env: e.target.value }));
                              setSiteAppEditPlan(null);
                            }}
                          />
                        </label>
                        {siteAppEditPlan?.services?.length > 0 && (
                          <label>
                            <span>{t('Service behind the domain')}</span>
                            <select
                              value={siteAppEdit.web_service}
                              disabled={!!loading}
                              onChange={(e) => setSiteAppEdit((prev) => ({ ...prev, web_service: e.target.value }))}
                            >
                              <option value="">{t('Choose for me')}</option>
                              {siteAppEditPlan.services.map((service) => (
                                <option key={service.name} value={service.name}>
                                  {service.name}
                                  {service.container_port ? ` · :${service.container_port}` : ''}
                                </option>
                              ))}
                            </select>
                          </label>
                        )}
                        {composeWebPorts(siteAppEditPlan, siteAppEdit.web_service).length > 1 && (
                          <label>
                            <span>{t('Port behind the domain')}</span>
                            <select
                              value={siteAppEdit.container_port}
                              disabled={!!loading}
                              onChange={(e) => {
                                setSiteAppEdit((prev) => ({ ...prev, container_port: e.target.value }));
                                setSiteAppEditPlan(null);
                              }}
                            >
                              {composeWebPorts(siteAppEditPlan, siteAppEdit.web_service).map((port) => (
                                <option key={port} value={port}>
                                  {port}
                                </option>
                              ))}
                            </select>
                          </label>
                        )}
                      </>
                    ) : (
                      <label className="site-app-env">
                        <span>{t('Environment (KEY=value, one per line)')}</span>
                        <textarea
                          className="code-editor"
                          rows={8}
                          value={siteAppEdit.env}
                          disabled={!!loading}
                          onChange={(e) => setSiteAppEdit((prev) => ({ ...prev, env: e.target.value }))}
                        />
                      </label>
                    )}
                    <div className="site-app-form-actions">
                      {app.kind === 'compose' && (
                        <button
                          className="secondary-light"
                          disabled={!!loading || !siteAppEdit.compose_source.trim()}
                          onClick={checkSiteAppEdit}
                        >
                          {t('Check file')}
                        </button>
                      )}
                      <button disabled={!!loading} onClick={() => saveSiteAppEdit(app)}>
                        <Save size={14} /> {t('Save')}
                      </button>
                      <button
                        className="secondary-light"
                        disabled={!!loading}
                        onClick={() => {
                          setSiteAppEdit(null);
                          setSiteAppEditPlan(null);
                        }}
                      >
                        <X size={14} /> {t('Cancel')}
                      </button>
                    </div>
                    {siteAppEditPlan && (
                      <div className={`compose-report ${siteAppEditPlan.ok ? 'ok' : 'bad'}`}>
                        {siteAppEditPlan.ok ? (
                          <p>
                            <Check size={14} /> {t('{n} service(s) will run.', { n: siteAppEditPlan.services.length })}{' '}
                            <strong>{siteAppEditPlan.web_service}</strong> {t('serves the domain.')}
                          </p>
                        ) : (
                          <p>
                            <AlertCircle size={14} /> {t('{n} thing(s) to fix:', { n: siteAppEditPlan.issues.length })}
                          </p>
                        )}
                        {siteAppEditPlan.issues.length > 0 && (
                          <ul>
                            {siteAppEditPlan.issues.map((issue, index) => (
                              <li key={index}>
                                {issue.service && <code>{issue.service}</code>} {issue.message}
                              </li>
                            ))}
                          </ul>
                        )}
                        {siteAppEditPlan.notes?.length > 0 && (
                          <ul className="compose-notes">
                            {siteAppEditPlan.notes.map((note, index) => (
                              <li key={index}>{note}</li>
                            ))}
                          </ul>
                        )}
                      </div>
                    )}
                  </div>
                )}
              </div>
            );
          })}
        </div>
        {siteAppLog && (
          <div className="site-app-log">
            <div className="site-app-log-head">
              <h4>{siteAppLog.name} log</h4>
              <button className="mini secondary-light" onClick={() => setSiteAppLog(null)}>
                <X size={13} /> {t('Close')}
              </button>
            </div>
            <pre>{siteAppLog.log}</pre>
          </div>
        )}
      </div>
    </>
  );
}
