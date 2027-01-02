import React, { useState, useEffect, useRef } from 'react';
import {
  Copy,
  Globe,
  Home,
  KeyRound,
  Lock,
  RefreshCw,
  Search,
  ShieldCheck,
  Upload,
} from 'lucide-react';
import { useAppContext } from '../contexts/AppContext.jsx';
import { t, useLanguage } from '../i18n.js';

export function SslPage({ request, loadCfZone, refreshAll, enableSsl, lockedDomain = '' }) {
  const {
    loading, setError, setNotice, selectedWebsiteId, setSelectedWebsiteId, websites,
    cfZone, wildcardToken, setWildcardToken, sharedSource, setSharedSource,
    navigateToPage,
  } = useAppContext();
  const [language] = useLanguage();
  const normalizedLocked = String(lockedDomain || '').trim().toLowerCase();
  const lockedSite = normalizedLocked
    ? websites.find(site => String(site.domain || '').trim().toLowerCase() === normalizedLocked) || null
    : null;
  // Y22: In locked-domain mode, strictly target lockedSite.id (or '' when unresolved) so actions
  // never accidentally target a different website via stale selectedWebsiteId.
  const targetWebsiteId = normalizedLocked
    ? (lockedSite ? String(lockedSite.id) : '')
    : String(selectedWebsiteId || '');
  const currentSite = normalizedLocked
    ? lockedSite
    : (websites.find(site => String(site.id) === String(selectedWebsiteId)) || websites[0] || null);

  const [sslMode, setSslMode] = useState('letsencrypt');
  const [searchQuery, setSearchQuery] = useState('');
  const [manualSslForm, setManualSslForm] = useState({ certificate: '', private_key: '', ca_bundle: '' });
  const [manualSslFiles, setManualSslFiles] = useState({ certificate: null, private_key: null, ca_bundle: null });
  const [sslSources, setSslSources] = useState([]);

  const manualSslCertRef = useRef(null);
  const manualSslKeyRef = useRef(null);
  const manualSslCaRef = useRef(null);

  useEffect(() => {
    if (targetWebsiteId) {
      loadSslSources(targetWebsiteId);
    } else {
      setSslSources([]);
    }
  }, [targetWebsiteId]);

  async function installManualSsl() {
    if (!targetWebsiteId) return;
    const hasCert = manualSslFiles.certificate || manualSslForm.certificate.trim();
    const hasKey = manualSslFiles.private_key || manualSslForm.private_key.trim();
    if (!hasCert || !hasKey) {
      setError(t('Certificate and private key are required.'));
      return;
    }
    const form = new FormData();
    if (manualSslFiles.certificate) form.append('certificate', manualSslFiles.certificate);
    else form.append('certificate_text', manualSslForm.certificate);
    if (manualSslFiles.private_key) form.append('private_key', manualSslFiles.private_key);
    else form.append('private_key_text', manualSslForm.private_key);
    if (manualSslFiles.ca_bundle) form.append('ca_bundle', manualSslFiles.ca_bundle);
    else if (manualSslForm.ca_bundle.trim()) form.append('ca_bundle_text', manualSslForm.ca_bundle);
    const data = await request(`/websites/${targetWebsiteId}/ssl/manual`, { method: 'POST', body: form }, t('Installing manual SSL...'));
    if (data) {
      setManualSslForm({ certificate: '', private_key: '', ca_bundle: '' });
      setManualSslFiles({ certificate: null, private_key: null, ca_bundle: null });
      refreshAll();
    }
  }

  async function loadSslSources(id) {
    const data = await request(`/websites/${id}/ssl/sources`, { silent: true });
    setSslSources(Array.isArray(data) ? data : []);
  }

  async function installWildcardSsl() {
    if (!targetWebsiteId) return;
    const body = {};
    if (wildcardToken.trim()) body.cloudflare_api_token = wildcardToken.trim();
    else if (!cfZone.has_token) { setError(t('Paste a Cloudflare API token (Zone.DNS Edit).')); return; }
    const data = await request(
      `/websites/${targetWebsiteId}/ssl/wildcard`,
      { method: 'POST', body: JSON.stringify(body) },
      t('Issuing wildcard certificate via Cloudflare...')
    );
    if (data) {
      setWildcardToken('');
      setNotice(`Wildcard SSL active — *.${data.ssl_source_domain} covers this site.`);
      refreshAll();
    }
  }

  async function installSharedSsl() {
    if (!targetWebsiteId || !sharedSource) return;
    const data = await request(
      `/websites/${targetWebsiteId}/ssl/shared`,
      { method: 'POST', body: JSON.stringify({ source_domain: sharedSource }) },
      `Using ${sharedSource}'s certificate...`
    );
    if (data) {
      setNotice(`Now serving ${sharedSource}'s certificate.`);
      refreshAll();
    }
  }

  function renderSsl() {
    const sslLabels = {
      manual: 'Manual SSL',
      cloudflare: 'Wildcard (Cloudflare)',
      shared: `Using ${currentSite?.ssl_source_domain || ''}`,
    };
    const sslLabel = currentSite?.ssl_enabled
      ? (sslLabels[currentSite?.ssl_mode] || 'SSL Enabled')
      : 'SSL Disabled';
    const locale = language === 'vi' ? 'vi-VN' : 'en-GB';
    const sslUpdated = currentSite?.ssl_updated_at
      ? new Date(currentSite.ssl_updated_at).toLocaleString(locale)
      : '';

    const normalizedSearch = searchQuery.trim().toLowerCase();
    const sslSites = [...websites]
      .sort((a, b) => (a.ssl_enabled === b.ssl_enabled
        ? String(a.domain).localeCompare(String(b.domain))
        : a.ssl_enabled ? 1 : -1))
      .filter(site => !normalizedSearch || String(site.domain || '').toLowerCase().includes(normalizedSearch));

    const securedCount = websites.filter(site => site.ssl_enabled).length;
    const siteSslLabel = site => !site.ssl_enabled
      ? t('No SSL')
      : site.ssl_mode === 'manual'
        ? t('Manual SSL')
        : site.ssl_mode === 'shared'
          ? t('Shared cert')
          : site.ssl_mode === 'cloudflare'
            ? t('Wildcard')
            : 'SSL OK';
    const siteModeText = site => !site.ssl_enabled
      ? '—'
      : site.ssl_mode === 'manual'
        ? t('Manual')
        : site.ssl_mode === 'shared'
          ? (site.ssl_source_domain || t('Shared cert'))
          : site.ssl_mode === 'cloudflare'
            ? t('Wildcard (Cloudflare)')
            : "Let's Encrypt";

    const isWorkspaceEmbedded = Boolean(lockedSite || normalizedLocked);

    return (
      <div className="da-domains-manager ssl-manager-page" id="ssl-manage">
        {!isWorkspaceEmbedded && (
        <div className="da-top-bar ssl-top-bar">
          <div className="ssl-breadcrumb">
            <button
              type="button"
              className="secondary-light ssl-breadcrumb-home"
              onClick={() => navigateToPage && navigateToPage('dashboard')}
            >
              <Home size={14} />
              <span>{t('Dashboard')}</span>
            </button>
            <span>›</span>
            <strong>{t('SSL Certificates')}</strong>
          </div>

          <div className="ssl-domain-picker">
            <span className="ssl-domain-picker-label">{t('Domain')}:</span>
            <div className="ssl-domain-pill">
              <Globe size={14} className="ssl-domain-pill-icon" />
              {websites.length === 0 ? (
                <span className="ssl-domain-pill-empty">{t('No domains yet.')}</span>
              ) : (
                <select
                  value={String(selectedWebsiteId || currentSite?.id || '')}
                  onChange={e => setSelectedWebsiteId(e.target.value)}
                  aria-label={t('Domain')}
                >
                  {websites.map(site => (
                    <option key={site.id} value={String(site.id)}>
                      {site.domain}
                    </option>
                  ))}
                </select>
              )}
            </div>
          </div>
        </div>
        )}

        {/* Canvas Header Row: Title on Left + Primary Action Button on Right (matching Domains) */}
        <div className="da-page-header ssl-page-header">
          {isWorkspaceEmbedded ? (
            <strong data-testid="ssl-locked-domain">{lockedSite?.domain || lockedDomain}</strong>
          ) : (
            <h2>{t('SSL Certificates')}</h2>
          )}
          <div className="ssl-header-actions">
            <button
              type="button"
              className="ssl-primary-cta"
              disabled={!targetWebsiteId || !!loading}
              onClick={() => enableSsl(targetWebsiteId)}
            >
              <Lock size={15} />
              <span>{t('Install / Renew SSL')}</span>
            </button>
          </div>
        </div>

        {/* Single Unified Card: Summary Toolbar + Mode Tabs + Active Panel + Flat Websites Table */}
        <div className="section ssl-unified-card">
          {/* Toolbar Row */}
          <div className="ssl-card-toolbar">
            <div className="ssl-card-metrics">
              {currentSite && (
                <div className="ssl-metric-item">
                  <Lock size={15} className="ssl-metric-icon" />
                  <strong>{currentSite.domain}</strong>
                  <span className={currentSite.ssl_enabled ? 'badge ok' : 'badge warn'}>{t(sslLabel)}</span>
                  {currentSite.ssl_mode === 'manual' && currentSite.ssl_has_ca && (
                    <span className="badge ok">{t('CA Bundle')}</span>
                  )}
                </div>
              )}
              <div className="ssl-metric-item">
                <ShieldCheck size={15} className="ssl-metric-icon is-primary" />
                <span className="ssl-metric-muted">
                  {t('{secured} of {total} secured', { secured: securedCount, total: websites.length })}
                </span>
              </div>
            </div>

            <div className="ssl-toolbar-controls">
              <div className="ssl-search-wrap">
                <Search size={14} className="ssl-search-icon" />
                <input
                  type="text"
                  value={searchQuery}
                  onChange={e => setSearchQuery(e.target.value)}
                  placeholder={t('Search domain, alias, or path')}
                  aria-label={t('Search domain, alias, or path')}
                />
              </div>
              <button
                type="button"
                className="secondary-light ssl-refresh-btn"
                disabled={!!loading}
                onClick={() => refreshAll && refreshAll()}
                title={t('Refresh')}
                aria-label={t('Refresh')}
              >
                <RefreshCw size={14} />
              </button>
            </div>
          </div>

          {/* Flat Underline Mode Tabs */}
          <div className="segmented ssl-mode-tabs">
            <button
              type="button"
              className={sslMode === 'letsencrypt' ? 'active' : ''}
              onClick={() => setSslMode('letsencrypt')}
            >
              <Lock size={14} /> Let's Encrypt
            </button>
            <button
              type="button"
              className={sslMode === 'manual' ? 'active' : ''}
              onClick={() => setSslMode('manual')}
            >
              <KeyRound size={14} /> {t('Manual')}
            </button>
            <button
              type="button"
              className={sslMode === 'wildcard' ? 'active' : ''}
              onClick={() => setSslMode('wildcard')}
            >
              <Globe size={14} /> {t('Wildcard (Cloudflare)')}
            </button>
            <button
              type="button"
              className={sslMode === 'shared' ? 'active' : ''}
              onClick={() => setSslMode('shared')}
            >
              <Copy size={14} /> {t('Use existing')}
            </button>
          </div>

          {/* Active Mode Configuration Area */}
          <div className="ssl-mode-panel">
            {sslMode === 'letsencrypt' && (
              <div className="ssl-le-bar">
                <div className="ssl-le-copy">
                  <p className="hint">{t('The domain must point to the correct VPS IP before issuing SSL.')}</p>
                  {sslUpdated && <span className="ssl-le-updated">{t('Updated')} {sslUpdated}</span>}
                </div>
                <button
                  type="button"
                  className="ssl-install"
                  disabled={!targetWebsiteId || !!loading}
                  onClick={() => enableSsl(targetWebsiteId)}
                >
                  <Lock size={15} /> {t('Install / Renew SSL')}
                </button>
              </div>
            )}

            {sslMode === 'wildcard' && (
              <div className="ssl-sub-form">
                <p className="hint">
                  {t('Issues')}{' '}
                  <code>{cfZone.zone ? `${cfZone.zone} + *.${cfZone.zone}` : 'zone + *.zone'}</code> over
                  Cloudflare DNS. Needs an API token with <strong>{t('Zone → DNS → Edit')}</strong> for the zone.
                </p>
                {cfZone.has_token ? (
                  <p className="hint">✓ Token saved for <strong>{cfZone.zone}</strong>. Leave the field blank to reuse it.</p>
                ) : null}
                <div className="ssl-inline-form-row">
                  <input
                    type="password"
                    autoComplete="off"
                    placeholder={t('Cloudflare API token')}
                    value={wildcardToken}
                    onChange={e => setWildcardToken(e.target.value)}
                  />
                  <button
                    type="button"
                    disabled={!targetWebsiteId || !!loading}
                    onClick={installWildcardSsl}
                  >
                    <Globe size={15} /> {t('Issue wildcard certificate')}
                  </button>
                </div>
              </div>
            )}

            {sslMode === 'shared' && (
              <div className="ssl-sub-form">
                <p className="hint">
                  {t('Point this site at another spanel website\'s certificate (e.g. a wildcard). No new certificate is issued.')}
                </p>
                {sslSources.length === 0 ? (
                  <p className="hint">
                    {t('No other website has a certificate that covers')} <strong>{currentSite?.domain}</strong>.
                  </p>
                ) : (
                  <div className="ssl-inline-form-row">
                    <select value={sharedSource} onChange={e => setSharedSource(e.target.value)}>
                      <option value="">{t('Select a source website…')}</option>
                      {sslSources.map(s => (
                        <option key={s.domain} value={s.domain}>
                          {s.domain}{s.wildcard ? ' (wildcard)' : ''}{s.not_after ? ` — expires ${s.not_after}` : ''}
                        </option>
                      ))}
                    </select>
                    <button
                      type="button"
                      disabled={!targetWebsiteId || !sharedSource || !!loading}
                      onClick={installSharedSsl}
                    >
                      <Copy size={15} /> {t('Use this certificate')}
                    </button>
                  </div>
                )}
              </div>
            )}

            {sslMode === 'manual' && (
              <div className="manual-ssl-grid">
                <label>
                  {t('Certificate (.crt/.pem)')}
                  <input
                    ref={manualSslCertRef}
                    type="file"
                    accept=".crt,.pem"
                    onChange={e => setManualSslFiles(prev => ({ ...prev, certificate: e.target.files?.[0] || null }))}
                  />
                </label>
                <label>
                  {t('Private key (.key/.pem)')}
                  <input
                    ref={manualSslKeyRef}
                    type="file"
                    accept=".key,.pem"
                    onChange={e => setManualSslFiles(prev => ({ ...prev, private_key: e.target.files?.[0] || null }))}
                  />
                </label>
                <label>
                  {t('CA bundle (.ca/.crt/.pem)')}
                  <input
                    ref={manualSslCaRef}
                    type="file"
                    accept=".ca,.crt,.pem"
                    onChange={e => setManualSslFiles(prev => ({ ...prev, ca_bundle: e.target.files?.[0] || null }))}
                  />
                </label>
                <textarea
                  rows={7}
                  disabled={!!manualSslFiles.certificate}
                  value={manualSslForm.certificate}
                  onChange={e => setManualSslForm(prev => ({ ...prev, certificate: e.target.value }))}
                  placeholder="-----BEGIN CERTIFICATE-----"
                />
                <textarea
                  rows={7}
                  disabled={!!manualSslFiles.private_key}
                  value={manualSslForm.private_key}
                  onChange={e => setManualSslForm(prev => ({ ...prev, private_key: e.target.value }))}
                  placeholder="-----BEGIN PRIVATE KEY-----"
                />
                <textarea
                  rows={7}
                  disabled={!!manualSslFiles.ca_bundle}
                  value={manualSslForm.ca_bundle}
                  onChange={e => setManualSslForm(prev => ({ ...prev, ca_bundle: e.target.value }))}
                  placeholder={t('Optional CA bundle')}
                />
                <button
                  type="button"
                  className="manual-ssl-submit"
                  disabled={!targetWebsiteId || !!loading}
                  onClick={installManualSsl}
                >
                  <Upload size={15} /> {t('Install Manual SSL')}
                </button>
              </div>
            )}
          </div>

          {/* Flat DirectAdmin-Style Domains SSL Table (hidden when locked to single domain inside SiteWorkspace) */}
          {!isWorkspaceEmbedded && websites.length > 0 && (
            <div className="ssl-table-wrap">
              <table className="da-domains-table ssl-domains-table">
                <thead>
                  <tr>
                    <th>{t('Domain')}</th>
                    <th>{t('Status')}</th>
                    <th>{t('Type')}</th>
                    <th>{t('Updated')}</th>
                    <th className="ssl-col-actions">{t('Actions')}</th>
                  </tr>
                </thead>
                <tbody>
                  {sslSites.length === 0 ? (
                    <tr>
                      <td colSpan={5} className="ssl-empty-cell">
                        {t('No domains match this search.')}
                      </td>
                    </tr>
                  ) : (
                    sslSites.map(site => {
                      const isSelected = String(site.id) === String(targetWebsiteId || currentSite?.id || '');
                      return (
                        <tr
                          key={site.id}
                          className={isSelected ? 'is-selected' : ''}
                          onClick={() => setSelectedWebsiteId(String(site.id))}
                        >
                          <td className="ssl-cell-domain">
                            <span className="ssl-domain-name">{site.domain}</span>
                          </td>
                          <td>
                            <span className={`badge ${site.ssl_enabled ? 'ok' : 'warn'}`}>
                              {siteSslLabel(site)}
                            </span>
                          </td>
                          <td className="ssl-cell-muted">{siteModeText(site)}</td>
                          <td className="ssl-cell-muted">
                            {site.ssl_updated_at
                              ? new Date(site.ssl_updated_at).toLocaleDateString(locale)
                              : '—'}
                          </td>
                          <td className="ssl-col-actions" onClick={e => e.stopPropagation()}>
                            <button
                              type="button"
                              className="mini secondary-light"
                              onClick={() => {
                                setSelectedWebsiteId(String(site.id));
                                document.getElementById('ssl-manage')?.scrollIntoView({ behavior: 'smooth', block: 'start' });
                              }}
                            >
                              {site.ssl_enabled ? t('Manage') : t('Set up SSL')}
                            </button>
                          </td>
                        </tr>
                      );
                    })
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    );
  }

  return renderSsl();
}
