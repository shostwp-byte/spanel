import React, { useState, useEffect } from 'react';
import {
  Check, Code2, Copy, Cpu, ExternalLink, Globe, HardDrive, Heart,
  Layers, RefreshCw, Server, Shield, ShieldCheck, Sparkles,
  Terminal as TerminalIcon, Users
} from 'lucide-react';
import { useAppContext } from '../contexts/AppContext.jsx';
import { t } from '../i18n.js';

export const DEFAULT_INSTALL_COMMAND =
  'curl -fsSL "https://raw.githubusercontent.com/shostwp-byte/spanel/refs/heads/main/install.sh?v=$(date +%s)" -o /tmp/spanel-install.sh && sudo env npm_config_legacy_peer_deps=true bash /tmp/spanel-install.sh';

export function buildPinnedInstallCommand(version) {
  const clean = String(version || '').replace(/^v/i, '').trim();
  if (!clean) return DEFAULT_INSTALL_COMMAND;
  return `curl -fsSL "https://raw.githubusercontent.com/shostwp-byte/spanel/refs/tags/v${clean}/install.sh" -o /tmp/spanel-install.sh && sudo env SPANEL_VERSION=v${clean} npm_config_legacy_peer_deps=true bash /tmp/spanel-install.sh`;
}

const CAPABILITY_ICONS = {
  unlimited_accounts: Users,
  smart_php_autopatch: Cpu,
  multi_server_cluster: Globe,
  kernel_isolation: Layers,
  billing_automation: Code2,
  security_suite: Shield,
  disaster_recovery: HardDrive,
  performance_terminal_stack: TerminalIcon,
};

function formatUptime(seconds) {
  const sec = Number(seconds || 0);
  if (!sec || sec <= 0) return t('Running');
  const days = Math.floor(sec / 86400);
  const hours = Math.floor((sec % 86400) / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (days > 0) return t('{days}d {hours}h', { days, hours });
  if (hours > 0) return t('{hours}h {mins}m', { hours, mins });
  return t('{mins}m', { mins });
}

export function LicensingPage({ request, isAdmin, appVersion }) {
  const { loading, setNotice, setError } = useAppContext();
  const [licenseData, setLicenseData] = useState(null);
  const [installMode, setInstallMode] = useState('latest');
  const [copiedKey, setCopiedKey] = useState('');

  useEffect(() => {
    if (isAdmin) {
      loadLicensingStatus();
    }
  }, [isAdmin]);

  async function loadLicensingStatus() {
    const data = await request('/licensing/status', {}, t('Loading version and server node identity...'));
    if (data) setLicenseData(data);
  }

  async function copyTextValue(val, label = t('Copied to clipboard.'), key = '') {
    if (!val) return;
    try {
      await navigator.clipboard.writeText(val);
      setNotice(label);
      if (key) {
        setCopiedKey(key);
        setTimeout(() => setCopiedKey((prev) => (prev === key ? '' : prev)), 2000);
      }
    } catch {
      setError(t('Unable to copy automatically. Please select the text and press Ctrl+C.'));
    }
  }

  if (!isAdmin) {
    return (
      <section className="section">
        <h2>{t('Licensing')}</h2>
        <p className="hint">{t('Administrators only')}</p>
      </section>
    );
  }

  const node = licenseData?.node_identity || {};
  const usage = licenseData?.usage || {};
  const capabilities = licenseData?.unlocked_capabilities || [];
  const currentVersion = String(node.panel_version || appVersion || '').replace(/^v/i, '').trim();
  const githubRepo = licenseData?.github_repo || 'https://github.com/shostwp-byte/spanel';
  const githubReleases = licenseData?.github_releases || 'https://github.com/shostwp-byte/spanel/releases';
  const latestInstallCmd = licenseData?.install_command || DEFAULT_INSTALL_COMMAND;
  const pinnedInstallCmd = licenseData?.install_command_pinned || buildPinnedInstallCommand(currentVersion);
  const activeInstallCmd = installMode === 'pinned' && currentVersion ? pinnedInstallCmd : latestInstallCmd;

  const fallbackHost = typeof window !== 'undefined' ? window.location.hostname : 'localhost';

  return (
    <div className="section licensing-page">
      {/* HERO CERTIFICATE BANNER */}
      <div className="licensing-hero">
        <div className="licensing-hero-top">
          <div>
            <div className="licensing-hero-pill">
              <ShieldCheck size={14} />
              {t('OPEN-SOURCE ENTERPRISE EDITION • 100% FREE FOREVER ON GITHUB')}
            </div>
            <h2 className="licensing-hero-title">
              {licenseData?.edition || 'SPanel Open-Source Enterprise Edition'}
            </h2>
            <p className="licensing-hero-desc">
              {t('SPanel is provided 100% free and open-source on GitHub for administrators, hosting providers, and developers. No license fees, unlimited accounts and domains, and all enterprise features unlocked.')}
            </p>
          </div>

          <div className="licensing-hero-actions">
            <a
              href={githubRepo}
              target="_blank"
              rel="noopener noreferrer"
              className="licensing-hero-btn-primary"
            >
              <ExternalLink size={14} /> {t('GitHub Repository')}
            </a>
            <a
              href={githubReleases}
              target="_blank"
              rel="noopener noreferrer"
              className="secondary-light licensing-hero-btn-secondary"
            >
              <Sparkles size={14} /> {t('Releases')}
            </a>
            <button
              type="button"
              className="secondary-light"
              disabled={!!loading}
              onClick={loadLicensingStatus}
            >
              <RefreshCw size={14} /> {t('Refresh')}
            </button>
          </div>
        </div>

        {/* LICENSE SUMMARY STRIP */}
        <div className="licensing-stats-grid">
          <div className="licensing-stat-card">
            <div className="licensing-stat-label">{t('License Model')}</div>
            <div className="licensing-stat-value is-success">{t('100% Free Forever')}</div>
            <div className="licensing-stat-sub">{t('Open-Source Community & Enterprise')}</div>
          </div>

          <div className="licensing-stat-card">
            <div className="licensing-stat-label">{t('Server Node ID')}</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '5px' }}>
              <code style={{ fontSize: '0.92rem', fontWeight: 800, color: 'var(--text)' }}>
                {node.node_id || 'SPN-OPEN-SOURCE'}
              </code>
              {node.node_id && (
                <button
                  type="button"
                  className="secondary-light"
                  style={{ padding: '2px 7px', height: '24px', fontSize: '0.72rem' }}
                  onClick={() => copyTextValue(node.node_id, t('Copied Node ID.'), 'node')}
                  aria-label={t('Copy Node ID')}
                >
                  {copiedKey === 'node' ? <Check size={11} /> : <Copy size={11} />}
                </button>
              )}
            </div>
            <div className="licensing-stat-sub">
              SPanel {currentVersion ? `v${currentVersion}` : t('Latest')} • {node.architecture || 'x86_64'}
            </div>
          </div>

          <div className="licensing-stat-card">
            <div className="licensing-stat-label">{t('Accounts & Resellers Limit')}</div>
            <div className="licensing-stat-value">{usage.users_count ?? 0} {t('Users')} / {t('Unlimited')}</div>
            <div className="licensing-stat-sub">
              {t('{count} active resellers (Unlimited)', { count: usage.resellers_count ?? 0 })}
            </div>
          </div>

          <div className="licensing-stat-card">
            <div className="licensing-stat-label">{t('Websites & Databases Limit')}</div>
            <div className="licensing-stat-value">{usage.websites_count ?? 0} {t('Domains')} / {t('Unlimited')}</div>
            <div className="licensing-stat-sub">
              {t('{count} MySQL databases (Unlimited)', { count: usage.databases_count ?? 0 })}
            </div>
          </div>
        </div>
      </div>

      {/* SERVER NODE IDENTITY & QUICK INSTALL SHARE */}
      <div className="licensing-split-grid">
        <div className="licensing-panel">
          <div className="licensing-panel-head">
            <h3 className="licensing-panel-title">
              <Server size={18} />
              {t('Server Node Identity')}
            </h3>
          </div>
          <div className="licensing-kv-list">
            {[
              [t('Control Hostname'), node.hostname || fallbackHost],
              [t('Operating System (OS)'), node.os_name || 'Linux Server'],
              [t('System Kernel'), `${node.kernel || 'Linux'} (${node.architecture || 'x86_64'})`],
              [t('Licensed IPv4 Address'), (node.ipv4_addresses || []).join(', ') || fallbackHost],
              [t('Uptime'), formatUptime(node.uptime_seconds)],
              [t('License Status'), t('Open-Source Enterprise (Permanently Active)')],
            ].map(([label, val]) => (
              <div key={label} className="licensing-kv-row">
                <span className="licensing-kv-label">{label}</span>
                <strong className="licensing-kv-value">{val}</strong>
              </div>
            ))}
          </div>
        </div>

        <div className="licensing-panel">
          <div className="licensing-panel-head" style={{ marginBottom: '12px' }}>
            <div>
              <h3 className="licensing-panel-title">
                <TerminalIcon size={18} />
                {t('Quick New Server Deployment & Community Share')}
              </h3>
              <p className="licensing-panel-sub">
                {t('Install SPanel for free on any fresh Ubuntu 24.04 LTS / Debian server to expand your Multi-Server Cluster or share the one-line installer below:')}
              </p>
            </div>
          </div>

          <div className="licensing-install-body">
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              <div className="licensing-cmd-tabs" role="tablist" aria-label={t('Install command mode')}>
                <button
                  type="button"
                  role="tab"
                  aria-selected={installMode === 'latest'}
                  className={`licensing-cmd-tab ${installMode === 'latest' ? 'active' : ''}`}
                  onClick={() => setInstallMode('latest')}
                >
                  {t('Latest release (main)')}
                </button>
                {currentVersion && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={installMode === 'pinned'}
                    className={`licensing-cmd-tab ${installMode === 'pinned' ? 'active' : ''}`}
                    onClick={() => setInstallMode('pinned')}
                  >
                    {t('Current version (v{version})', { version: currentVersion })}
                  </button>
                )}
              </div>

              <div className="licensing-cmd-box" data-testid="licensing-install-command">
                {activeInstallCmd}
              </div>
            </div>

            <div className="licensing-install-footer">
              <span className="licensing-star-hint">
                <Heart size={13} fill="#e11d48" color="#e11d48" /> {t('Star SPanel on GitHub to support the community!')}
              </span>
              <button
                type="button"
                onClick={() => copyTextValue(activeInstallCmd, t('Copied SPanel install command.'), 'install')}
              >
                {copiedKey === 'install' ? <Check size={14} /> : <Copy size={14} />}
                {copiedKey === 'install' ? t('Copied') : t('Copy install command')}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* UNLOCKED ENTERPRISE CAPABILITIES MATRIX */}
      <div className="licensing-panel">
        <div className="licensing-panel-head">
          <div>
            <h3 className="licensing-panel-title">
              <Sparkles size={18} />
              {t('Unlocked Enterprise Capabilities (100% Free Forever)')}
            </h3>
            <p className="licensing-panel-sub">
              {t('All advanced modules below are built-in and unlocked without limits on every SPanel server.')}
            </p>
          </div>
          {capabilities.length > 0 && (
            <span className="licensing-cap-count">
              <Check size={13} /> {capabilities.length}/{capabilities.length} {t('Unlocked')}
            </span>
          )}
        </div>

        <div className="licensing-cap-grid">
          {capabilities.map((cap) => {
            const IconComponent = CAPABILITY_ICONS[cap.key] || Sparkles;
            return (
              <div key={cap.key} className="licensing-cap-card">
                <div className="licensing-cap-top">
                  <span className="licensing-cap-icon" aria-hidden="true">
                    <IconComponent size={17} />
                  </span>
                  <span className="licensing-cap-badge">
                    <Check size={11} /> {cap.status || t('Unlocked 100%')}
                  </span>
                </div>
                <h4 className="licensing-cap-title">{cap.title}</h4>
                <p className="licensing-cap-desc">{cap.desc}</p>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
