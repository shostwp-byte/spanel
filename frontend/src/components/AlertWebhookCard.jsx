import React, { useEffect, useState } from 'react';
import { Bell, History, Save, Send } from 'lucide-react';
import { t } from '../i18n.js';
import { StatusBadge } from './ui/StatusBadge.jsx';

const DEFAULT_THRESHOLDS = {
  disk_warn_percent: 85,
  disk_crit_percent: 95,
  ssl_expiry_days: 14,
  brute_force_bans_per_hour: 20,
};

/* Watchdog, maintenance, and proactive threshold alerts over webhooks.
 * Works without the Notifications addon. The URL is write-only. */
export function AlertWebhookCard({ request, setNotice, loading, initialConfig = null }) {
  const [cfg, setCfg] = useState(initialConfig);
  const [testState, setTestState] = useState(null); // { ok: boolean, text: string }
  const [showHistory, setShowHistory] = useState(false);
  const [form, setForm] = useState(() => ({
    url: '',
    format: initialConfig?.format || 'slack',
    enabled: Boolean(initialConfig?.enabled),
    endpoints_enabled: initialConfig?.endpoints_enabled ?? true,
    events: initialConfig?.events || [],
    cooldown_minutes: initialConfig?.cooldown_minutes ?? 30,
    thresholds: { ...DEFAULT_THRESHOLDS, ...(initialConfig?.thresholds || {}) },
  }));

  async function load() {
    if (!request) return;
    const res = await request('/services/alert-webhook', { silent: true }, null);
    if (res) {
      setCfg(res);
      setForm({
        url: '',
        format: res.format,
        enabled: res.enabled,
        endpoints_enabled: res.endpoints_enabled,
        events: res.events,
        cooldown_minutes: res.cooldown_minutes,
        thresholds: { ...DEFAULT_THRESHOLDS, ...(res.thresholds || {}) },
      });
    }
  }

  useEffect(() => {
    if (!initialConfig) load();
  }, []);

  if (!cfg) return null;

  async function save(e) {
    e.preventDefault();
    const payload = { ...form };
    if (!payload.url) delete payload.url;
    const res = await request('/services/alert-webhook', { method: 'PUT', body: JSON.stringify(payload) }, t('Saving alert webhook...'));
    if (res) {
      setCfg(res);
      setForm(prev => ({
        ...prev,
        url: '',
        thresholds: { ...DEFAULT_THRESHOLDS, ...(res.thresholds || prev.thresholds) },
      }));
      setNotice(t('Alert webhook saved.'));
    }
  }

  async function clearUrl() {
    const res = await request('/services/alert-webhook', { method: 'PUT', body: JSON.stringify({ clear_url: true }) });
    if (res) {
      setCfg(res);
      setTestState(null);
      setNotice(t('Webhook URL removed.'));
    }
  }

  async function sendTest() {
    setTestState(null);
    const res = await request('/services/alert-webhook/test', { method: 'POST', silent: true }, t('Sending test alert...'));
    if (res && res.ok) {
      setTestState({ ok: true, text: t('Test alert delivered (HTTP {code}).', { code: res.status || 200 }) });
      setNotice(t('Test alert delivered.'));
      await load();
    } else {
      setTestState({ ok: false, text: t('Test alert failed. Verify webhook URL and network access.') });
    }
  }

  const toggleEvent = ev =>
    setForm(prev => ({ ...prev, events: prev.events.includes(ev) ? prev.events.filter(x => x !== ev) : [...prev.events, ev] }));

  const updateThreshold = (key, val) =>
    setForm(prev => ({ ...prev, thresholds: { ...prev.thresholds, [key]: Number(val) } }));

  const history = Array.isArray(cfg.history) ? cfg.history : [];

  return (
    <div className="sp-ui-card sp-ui-mt-md">
      <div className="sp-ui-card-header">
        <div className="sp-ui-inline-row">
          <Bell size={16} />
          <h3 className="sp-ui-card-title">{t('Alert webhooks')}</h3>
          <StatusBadge tone={cfg.url_set ? 'success' : 'neutral'}>
            {cfg.url_set ? cfg.url_host : t('No URL set')}
          </StatusBadge>
        </div>
        <button
          type="button"
          className="sp-ui-link-mini"
          onClick={() => setShowHistory(v => !v)}
        >
          <History size={14} />
          <span>{t('Recent alerts ({n})', { n: history.length })}</span>
        </button>
      </div>

      <div className="sp-ui-card-body">
        <p className="hint sp-ui-mb-sm">
          {t('Watchdog, proactive threshold, maintenance, backup and malware alerts go to this chat webhook (Slack, Mattermost, Discord or generic JSON) and administrator outbound webhooks.')}
        </p>
        <form onSubmit={save} className="sp-ui-stack-sm">
          <label className="sp-ui-inline-row">
            <input type="checkbox" checked={form.enabled} onChange={e => setForm(prev => ({ ...prev, enabled: e.target.checked }))} />
            {t('Send alerts to the chat webhook')}
          </label>
          <input
            type="password"
            autoComplete="off"
            placeholder={cfg.url_set ? t('https://... (leave empty to keep the current URL)') : 'https://hooks.slack.com/services/...'}
            value={form.url}
            onChange={e => setForm(prev => ({ ...prev, url: e.target.value }))}
          />
          <div className="sp-ui-form-grid sp-ui-form-grid--2">
            <label>
              <span className="sp-ui-sublabel">{t('Format')}</span>
              <select value={form.format} onChange={e => setForm(prev => ({ ...prev, format: e.target.value }))}>
                <option value="slack">Slack / Mattermost</option>
                <option value="discord">Discord</option>
                <option value="generic">{t('Generic JSON')}</option>
              </select>
            </label>
            <label>
              <span className="sp-ui-sublabel">{t('Repeat the same alert at most every (minutes)')}</span>
              <input
                type="number"
                min={0}
                max={1440}
                value={form.cooldown_minutes}
                onChange={e => setForm(prev => ({ ...prev, cooldown_minutes: Number(e.target.value) }))}
              />
            </label>
          </div>

          <div className="sp-ui-form-section">
            <div className="sp-ui-form-section-head">
              <h4 className="sp-ui-form-section-title">{t('Proactive Alert Thresholds')}</h4>
            </div>
            <div className="sp-ui-form-grid sp-ui-form-grid--4">
              <label>
                <span className="sp-ui-sublabel">{t('Disk warning (%)')}</span>
                <input
                  type="number"
                  min={50}
                  max={98}
                  value={form.thresholds.disk_warn_percent}
                  onChange={e => updateThreshold('disk_warn_percent', e.target.value)}
                />
              </label>
              <label>
                <span className="sp-ui-sublabel">{t('Disk critical (%)')}</span>
                <input
                  type="number"
                  min={60}
                  max={99}
                  value={form.thresholds.disk_crit_percent}
                  onChange={e => updateThreshold('disk_crit_percent', e.target.value)}
                />
              </label>
              <label>
                <span className="sp-ui-sublabel">{t('SSL expiry notice (days)')}</span>
                <input
                  type="number"
                  min={1}
                  max={60}
                  value={form.thresholds.ssl_expiry_days}
                  onChange={e => updateThreshold('ssl_expiry_days', e.target.value)}
                />
              </label>
              <label>
                <span className="sp-ui-sublabel">{t('Brute-force spike (bans/hr)')}</span>
                <input
                  type="number"
                  min={5}
                  max={1000}
                  value={form.thresholds.brute_force_bans_per_hour}
                  onChange={e => updateThreshold('brute_force_bans_per_hour', e.target.value)}
                />
              </label>
            </div>
          </div>

          <label className="sp-ui-inline-row">
            <input
              type="checkbox"
              checked={form.endpoints_enabled}
              onChange={e => setForm(prev => ({ ...prev, endpoints_enabled: e.target.checked }))}
            />
            {t("Also send to administrators' outbound webhooks (event ops.<name>, signed)")}
          </label>
          <div className="sp-ui-chip-row">
            {cfg.all_events.map(ev => (
              <label key={ev} className="sp-ui-inline-row">
                <input type="checkbox" checked={form.events.includes(ev)} onChange={() => toggleEvent(ev)} />
                <code>{ev}</code>
              </label>
            ))}
          </div>

          {testState && (
            <div className={`sp-ui-banner${testState.ok ? '' : ' sp-ui-banner--warning'}`}>
              <StatusBadge tone={testState.ok ? 'success' : 'danger'}>
                {testState.ok ? t('Success') : t('Failed')}
              </StatusBadge>
              <span>{testState.text}</span>
            </div>
          )}

          <div className="sp-ui-inline-row">
            <button type="submit" className="cb-btn primary" disabled={!!loading}>
              <Save size={14} /> {t('Save')}
            </button>
            <button type="button" className="cb-btn secondary" disabled={!!loading || !cfg.url_set} onClick={sendTest}>
              <Send size={14} /> {t('Send test')}
            </button>
            {cfg.url_set && (
              <button type="button" className="cb-btn secondary" disabled={!!loading} onClick={clearUrl}>
                {t('Remove URL')}
              </button>
            )}
          </div>
        </form>

        {showHistory && (
          <div className="sp-ui-form-section">
            <div className="sp-ui-form-section-head">
              <h4 className="sp-ui-form-section-title">{t('Alert Delivery History')}</h4>
            </div>
            {history.length === 0 ? (
              <p className="hint">{t('No alerts have been dispatched yet.')}</p>
            ) : (
              <div className="sp-ui-stack-sm">
                {history.slice(0, 15).map((item, idx) => (
                  <div key={`${item.timestamp}-${idx}`} className="sp-ui-kv-row">
                    <div className="sp-ui-inline-row">
                      <StatusBadge tone={item.status === 'delivered' ? 'success' : 'neutral'}>
                        {item.event}
                      </StatusBadge>
                      <span>{item.title}</span>
                    </div>
                    <small className="sp-ui-muted">{String(item.timestamp || '').slice(0, 19).replace('T', ' ')}</small>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
