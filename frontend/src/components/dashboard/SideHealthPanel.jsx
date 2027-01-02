import React from 'react';
import { RefreshCw } from 'lucide-react';
import { t } from '../../i18n.js';

export function SideHealthPanel({
  isAdmin,
  isReseller,
  dashSummary,
  packages = [],
  websites = [],
  siteApps,
  onRefresh,
  onSelectNav,
}) {
  const sum = dashSummary || {};

  let title = t('Active Sites & Apps');
  let rows = [];

  if (isAdmin) {
    title = t('System Services');
    const svc = sum.services || {};
    const stoppedList = Array.isArray(svc.stopped) ? svc.stopped : [];
    const total = Number(svc.total || 0);
    const running = Number(svc.running || 0);

    rows = [
      {
        id: 'services-summary',
        name: t('System Services'),
        meta: total > 0 ? `${running}/${total} ${t('Running')}` : t('Healthy'),
        ok: stoppedList.length === 0,
        target: 'services',
      },
      {
        id: 'firewall',
        name: t('ConfigServer Security & Firewall'),
        meta: sum.firewall?.enabled === false ? t('Off') : t('Active'),
        ok: sum.firewall?.enabled !== false,
        target: 'firewall',
      },
      {
        id: 'waf',
        name: t('Web Application Firewall'),
        meta: sum.waf?.engine === 'off' ? t('Off') : t('Active'),
        ok: sum.waf?.engine !== 'off',
        target: 'waf',
      },
      {
        id: 'backups',
        name: t('Backup and Restore'),
        meta: sum.backups?.schedules ? `${sum.backups.schedules} ${t('Active')}` : t('Ready'),
        ok: !(sum.backups?.failed > 0),
        target: 'backups',
      },
    ];

    if (stoppedList.length > 0) {
      rows.unshift({
        id: 'stopped-units',
        name: stoppedList.slice(0, 2).join(', '),
        meta: t('Stopped'),
        ok: false,
        target: 'services',
      });
    }
  } else if (isReseller) {
    title = t('Reseller Quotas');
    if (packages.length > 0) {
      rows = packages.slice(0, 5).map(pkg => ({
        id: `pkg-${pkg.id}`,
        name: pkg.name,
        meta: `${pkg.website_limit} sites · ${pkg.storage_limit_mb} MB`,
        ok: true,
        target: 'packages',
      }));
    } else {
      rows = [
        {
          id: 'pkg-empty',
          name: t('Manage User Packages'),
          meta: t('Open'),
          ok: true,
          target: 'packages',
        },
        {
          id: 'users-link',
          name: t('List Users'),
          meta: String(sum.tenants?.managed_users_total || 0),
          ok: true,
          target: 'users',
        },
      ];
    }
  } else {
    title = t('Active Sites & Apps');
    const siteRows = websites.slice(0, 3).map(site => ({
      id: `site-${site.id}`,
      name: site.domain,
      meta: site.ssl_enabled ? `SSL · PHP ${site.php_version || '8.4'}` : `HTTP · PHP ${site.php_version || '8.4'}`,
      ok: site.status !== 'suspended',
      target: 'websites',
    }));
    const appRows = (siteApps?.items || []).slice(0, 2).map(app => ({
      id: `app-${app.id}`,
      name: app.name,
      meta: `${app.kind} · :${app.port}`,
      ok: true,
      target: 'docker_manager',
    }));
    rows = [...siteRows, ...appRows];
    if (rows.length === 0) {
      rows = [
        { id: 'wp-ready', name: t('WordPress Manager'), meta: t('Open'), ok: true, target: 'wordpress_manager' },
        { id: 'laravel-ready', name: 'Laravel', meta: t('Open'), ok: true, target: 'laravel_manager' },
        { id: 'node-ready', name: 'Node.js / Docker', meta: t('Open'), ok: true, target: 'docker_manager' },
      ];
    }
  }

  return (
    <div className="sp2-card sp2-side-panel-card">
      <div className="sp2-card-head">
        <h3 className="sp2-card-title">{title}</h3>
        <button type="button" className="sp2-link-btn sp2-refresh-btn" onClick={onRefresh}>
          <RefreshCw size={12} />
          <span>{t('Refresh')}</span>
        </button>
      </div>

      <div className="sp2-side-panel-list">
        {rows.map(row => (
          <button
            type="button"
            key={row.id}
            className="sp2-side-item-row"
            onClick={() => onSelectNav(row.target)}
          >
            <span className="sp2-side-item-left">
              <span className={`sp2-status-dot${row.ok ? ' is-ok' : ' is-bad'}`} />
              <span className="sp2-side-item-name">{row.name}</span>
            </span>
            <span className="sp2-side-item-meta">{row.meta}</span>
          </button>
        ))}
      </div>
    </div>
  );
}
