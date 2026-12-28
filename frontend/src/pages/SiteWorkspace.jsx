import React, { useEffect, useRef, useState } from 'react';
import {
  Archive,
  ArrowLeft,
  Database,
  ExternalLink,
  FolderOpen,
  Globe,
  LayoutGrid,
  RefreshCw,
  ScrollText,
  Shield,
  ShieldCheck,
  Terminal as TerminalIcon,
  Zap,
} from 'lucide-react';
import { t } from '../i18n.js';
import { formatBytes } from '../utils/helpers.js';
import { WORKSPACE_TABS } from '../utils/panelRouter.js';
import {
  EmptyState,
  PageHeader,
  SectionCard,
  StatusBadge,
  Tabs,
} from '../components/ui/index.js';
import { PhpSecurityCard, WpRedisCacheCard, WpStagingCard } from '../components/WpStagingCard.jsx';

export function resolveWorkspaceSite(websites = [], domain = '') {
  const target = String(domain || '').trim().toLowerCase();
  if (!target || !Array.isArray(websites)) return null;
  return websites.find(site => String(site?.domain || '').trim().toLowerCase() === target) || null;
}

export function buildWorkspaceTabItems() {
  return [
    { id: 'overview', label: t('Overview'), icon: <LayoutGrid size={14} /> },
    { id: 'files', label: t('Files'), icon: <FolderOpen size={14} /> },
    { id: 'ssl', label: t('SSL'), icon: <ShieldCheck size={14} /> },
    { id: 'databases', label: t('Databases'), icon: <Database size={14} /> },
    { id: 'backups', label: t('Backups'), icon: <Archive size={14} /> },
    { id: 'security', label: t('Security'), icon: <Shield size={14} /> },
    { id: 'logs', label: t('Logs'), icon: <ScrollText size={14} /> },
  ];
}

export function SiteWorkspacePage({
  websites = [],
  websitesLoading = false,
  workspaceDomain = '',
  workspaceTab = 'overview',
  onSelectTab,
  onSwitchDomain,
  onBackToDomains,
  onSelectWebsiteId,
  canOpenWordPressManager = true,
  websiteUrl,
  openWebsiteTerminal,
  navigateToPage,
  renderWorkspaceTab,
  request,
  setNotice,
}) {
  const site = resolveWorkspaceSite(websites, workspaceDomain);
  const activeTab = WORKSPACE_TABS.includes(workspaceTab) ? workspaceTab : 'overview';
  const [perf, setPerf] = useState(null);
  const [perfError, setPerfError] = useState('');
  const [perfBusy, setPerfBusy] = useState(false);
  const lastSyncedSiteIdRef = useRef('');

  // X15: Only sync selected website when site.id genuinely changes, never on parent re-renders
  // (which previously reset fileListPath back to '' while navigating folders in the Files tab).
  useEffect(() => {
    const nextId = site?.id ? String(site.id) : '';
    if (nextId && nextId !== lastSyncedSiteIdRef.current && onSelectWebsiteId) {
      lastSyncedSiteIdRef.current = nextId;
      onSelectWebsiteId(nextId);
    }
  }, [site?.id, onSelectWebsiteId]);

  useEffect(() => {
    setPerf(null);
    setPerfError('');
    if (!site?.id || !request || activeTab !== 'overview') return undefined;
    let cancelled = false;
    request(`/websites/${site.id}/performance`, { silent: true })
      .then(data => {
        if (!cancelled) {
          if (data) {
            setPerf(data);
            setPerfError('');
          } else {
            setPerfError(t('Unable to load performance settings for this domain.'));
          }
        }
      })
      .catch(err => {
        if (!cancelled) {
          setPerfError(err?.message || t('Unable to load performance settings for this domain.'));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [site?.id, activeTab]);

  async function savePerf(patch) {
    if (!site?.id || !request || !perf) return;
    setPerfBusy(true);
    try {
      const next = await request(`/websites/${site.id}/performance`, {
        method: 'PUT',
        body: JSON.stringify({
          brotli_enabled: patch.brotli_enabled ?? perf.brotli_enabled,
          fastcgi_cache_enabled: patch.fastcgi_cache_enabled ?? perf.fastcgi_cache_enabled,
          cache_preset: patch.cache_preset ?? perf.cache_preset ?? 'wordpress',
        }),
      });
      if (next) {
        setPerf(next);
        setPerfError('');
        setNotice?.(t('Performance stack updated.'));
      }
    } finally {
      setPerfBusy(false);
    }
  }

  async function purgeCache() {
    if (!site?.id || !request) return;
    setPerfBusy(true);
    try {
      const res = await request(`/websites/${site.id}/performance/purge-cache`, { method: 'POST' });
      if (res) {
        setNotice?.(t('FastCGI page cache purged ({n} file(s)).', { n: res.files_removed ?? 0 }));
      }
    } finally {
      setPerfBusy(false);
    }
  }

  if (!site) {
    return (
      <div className="section">
        <PageHeader
          title={workspaceDomain || t('Domains')}
          actions={
            <button type="button" className="secondary-light" onClick={onBackToDomains}>
              <ArrowLeft size={14} />
              <span>{t('Back to Domains')}</span>
            </button>
          }
        />
        <SectionCard>
          <EmptyState
            icon={Globe}
            message={
              websitesLoading
                ? t('Loading website details...')
                : t('Website not found or you do not have access to this domain.')
            }
          />
        </SectionCard>
      </div>
    );
  }

  const sslEnabled = Boolean(site.ssl_enabled);
  const appType = site.app_type || 'wordpress';
  const docroot = site.document_root || `/domains/${site.domain}/public_html`;
  const siteHref = websiteUrl ? websiteUrl(site) : `${sslEnabled ? 'https' : 'http'}://${site.domain}`;

  const quickActions = [
    { id: 'files', icon: <FolderOpen size={16} />, label: t('Open File Manager'), onClick: () => onSelectTab?.('files') },
    { id: 'ssl', icon: <ShieldCheck size={16} />, label: t('Manage SSL Certificate'), onClick: () => onSelectTab?.('ssl') },
    { id: 'databases', icon: <Database size={16} />, label: t('Manage Databases'), onClick: () => onSelectTab?.('databases') },
    { id: 'backups', icon: <Archive size={16} />, label: t('Manage Backups'), onClick: () => onSelectTab?.('backups') },
    { id: 'security', icon: <Shield size={16} />, label: t('WAF & Security'), onClick: () => onSelectTab?.('security') },
    { id: 'logs', icon: <ScrollText size={16} />, label: t('Access Logs'), onClick: () => onSelectTab?.('logs') },
  ];

  return (
    <div className="section sp-ui-ws">
      <PageHeader
        breadcrumb={
          <button type="button" className="sp-ui-ws-back" onClick={onBackToDomains}>
            <ArrowLeft size={13} />
            <span>{t('Domains')}</span>
            <span>/</span>
            <span>{site.domain}</span>
          </button>
        }
        title={site.domain}
        badge={
          <span className="sp-ui-inline-row">
            <StatusBadge tone={sslEnabled ? 'success' : 'warning'} dot>
              {sslEnabled ? t('SSL Enabled') : t('HTTP Only')}
            </StatusBadge>
            {site.php_version && (
              <StatusBadge tone="primary">PHP {site.php_version}</StatusBadge>
            )}
            <StatusBadge tone="neutral">{appType}</StatusBadge>
          </span>
        }
        actions={
          <div className="sp-ui-inline-row">
            {websites.length > 1 && (
              <select
                className="sp-ui-ws-switcher"
                aria-label={t('Switch domain')}
                value={site.domain}
                onChange={e => onSwitchDomain?.(e.target.value, activeTab)}
              >
                {websites.map(item => (
                  <option key={item.id} value={item.domain}>
                    {item.domain}
                  </option>
                ))}
              </select>
            )}
            {openWebsiteTerminal && (
              <button
                type="button"
                className="secondary-light"
                onClick={() => openWebsiteTerminal(site)}
              >
                <TerminalIcon size={14} />
                <span>Terminal</span>
              </button>
            )}
            <a
              className="sp-ui-btn sp-ui-btn--secondary"
              href={siteHref}
              target="_blank"
              rel="noopener noreferrer"
            >
              <ExternalLink size={14} />
              <span>{t('Open Website')}</span>
            </a>
          </div>
        }
      />

      <Tabs
        ariaLabel={site.domain}
        items={buildWorkspaceTabItems()}
        active={activeTab}
        onChange={tabId => onSelectTab?.(tabId)}
        className="sp-ui-mb-md"
      />

      {activeTab === 'overview' ? (
        <div className="sp-ui-ws-grid">
          <SectionCard title={t('Domain Details')}>
            <div className="sp-ui-stack-sm">
              <div className="sp-ui-kv-row">
                <span className="sp-ui-muted">{t('Domain')}</span>
                <strong>{site.domain}</strong>
              </div>
              <div className="sp-ui-kv-row">
                <span className="sp-ui-muted">{t('Document Root')}</span>
                <code>{docroot}</code>
              </div>
              <div className="sp-ui-kv-row">
                <span className="sp-ui-muted">{t('Application Mode')}</span>
                <strong>{appType}</strong>
              </div>
              {site.php_version && (
                <div className="sp-ui-kv-row">
                  <span className="sp-ui-muted">{t('PHP Version')}</span>
                  <strong>PHP {site.php_version}</strong>
                </div>
              )}
              <div className="sp-ui-kv-row">
                <span className="sp-ui-muted">SSL</span>
                <StatusBadge tone={sslEnabled ? 'success' : 'warning'}>
                  {sslEnabled ? t('SSL Enabled') : t('HTTP Only')}
                </StatusBadge>
              </div>
              {typeof site.disk_bytes === 'number' && (
                <div className="sp-ui-kv-row">
                  <span className="sp-ui-muted">{t('Disk Usage')}</span>
                  <strong>{formatBytes(site.disk_bytes)}</strong>
                </div>
              )}
            </div>
          </SectionCard>

          <SectionCard title={t('Quick Actions')}>
            <div className="sp-ui-ws-actions">
              {quickActions.map(action => (
                <button
                  key={action.id}
                  type="button"
                  className="sp-ui-ws-action-btn"
                  onClick={action.onClick}
                >
                  {action.icon}
                  <span>{action.label}</span>
                </button>
              ))}
              {appType === 'wordpress' && canOpenWordPressManager && navigateToPage && (
                <button
                  type="button"
                  className="sp-ui-ws-action-btn"
                  onClick={() => navigateToPage('wordpress_manager', { siteId: site.id })}
                >
                  <Globe size={16} />
                  <span>WordPress Manager</span>
                </button>
              )}
            </div>
          </SectionCard>

          <SectionCard
            title={t('Nginx Performance & Page Cache')}
            actions={
              <button
                type="button"
                className="secondary-light"
                disabled={perfBusy || !request}
                onClick={purgeCache}
              >
                <RefreshCw size={14} className={perfBusy ? 'spin' : undefined} />
                <span>{t('Purge Cache')}</span>
              </button>
            }
          >
            <div className="sp-ui-stack-sm">
              {perfError && (
                <div className="hint" style={{ color: 'var(--danger-text, #991b1b)' }}>
                  {perfError}
                </div>
              )}
              <div className="sp-ui-kv-row">
                <span className="sp-ui-inline-row">
                  <Zap size={14} />
                  <strong>HTTP/3 (QUIC)</strong>
                </span>
                <StatusBadge tone={perf?.http3_enabled ? 'success' : 'neutral'}>
                  {perf?.http3_enabled ? t('Active') : sslEnabled ? t('Auto (if supported)') : t('Requires SSL')}
                </StatusBadge>
              </div>
              <div className="sp-ui-kv-row">
                <label className="sp-ui-inline-row">
                  <input
                    type="checkbox"
                    disabled={perfBusy || !perf || !perf.brotli_supported}
                    checked={Boolean(perf?.brotli_enabled)}
                    onChange={e => savePerf({ brotli_enabled: e.target.checked })}
                  />
                  <span>{t('Brotli Compression')}</span>
                </label>
                <StatusBadge tone={perf?.brotli_enabled ? 'success' : 'neutral'}>
                  {perf?.brotli_supported ? (perf?.brotli_enabled ? t('Enabled') : t('Off')) : t('Module unavailable')}
                </StatusBadge>
              </div>
              <div className="sp-ui-kv-row">
                <label className="sp-ui-inline-row">
                  <input
                    type="checkbox"
                    disabled={perfBusy || !request || !perf}
                    checked={Boolean(perf?.fastcgi_cache_enabled)}
                    onChange={e => savePerf({ fastcgi_cache_enabled: e.target.checked })}
                  />
                  <span>{t('1-Click FastCGI Page Cache')}</span>
                </label>
                <select
                  aria-label={t('Cache Bypass Preset')}
                  disabled={perfBusy || !request || !perf}
                  value={perf?.cache_preset || (appType === 'php' ? 'laravel' : 'wordpress')}
                  onChange={e => savePerf({ cache_preset: e.target.value, fastcgi_cache_enabled: true })}
                >
                  <option value="wordpress">WordPress / WooCommerce</option>
                  <option value="laravel">Laravel (Session / CSRF)</option>
                </select>
              </div>
            </div>
          </SectionCard>

          {appType === 'wordpress' && canOpenWordPressManager && (
            <WpRedisCacheCard site={site} request={request} setNotice={setNotice} />
          )}

          {appType === 'wordpress' && canOpenWordPressManager && (
            <WpStagingCard site={site} request={request} setNotice={setNotice} />
          )}

          {['wordpress', 'php', 'laravel'].includes(appType) && (
            <PhpSecurityCard site={site} request={request} setNotice={setNotice} />
          )}
        </div>
      ) : (
        <div className="sp-ui-ws-pane">{renderWorkspaceTab ? renderWorkspaceTab(activeTab, site) : null}</div>
      )}
    </div>
  );
}
