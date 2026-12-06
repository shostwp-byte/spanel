import React from 'react';
import {
  Cpu,
  Database,
  Globe,
  HardDrive,
  MemoryStick,
  Network,
  ShieldCheck,
  Users,
} from 'lucide-react';
import { t } from '../../i18n.js';
import { formatBytes } from '../../utils/helpers.js';

const COLOR_MAP = {
  indigo: { stroke: '#4f46e5', bar: '#4f46e5', tone: 'sp2-tone-indigo' },
  emerald: { stroke: '#10b981', bar: '#10b981', tone: 'sp2-tone-emerald' },
  sky: { stroke: '#0ea5e9', bar: '#0ea5e9', tone: 'sp2-tone-cyan' },
  amber: { stroke: '#f59e0b', bar: '#f59e0b', tone: 'sp2-tone-amber' },
};

function clampPct(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return 0;
  return Math.max(0, Math.min(100, Math.round(n)));
}

function formatPct(value) {
  const n = Number(value);
  if (!Number.isFinite(n)) return '--';
  return `${Math.round(n)}%`;
}

export function KpiStatsGrid({
  isAdmin,
  isReseller,
  resourceUsage,
  dashSummary,
  currentUser,
  websites = [],
  databases = [],
  storageLimitBytes,
}) {
  const sum = dashSummary || {};
  const cpu = resourceUsage?.cpu || {};
  const memory = resourceUsage?.memory || {};
  const disk = resourceUsage?.disk || {};
  const network = resourceUsage?.network || {};
  const networkTotal = (Number(network.rx_per_sec) || 0) + (Number(network.tx_per_sec) || 0);

  const storageLimit = currentUser ? storageLimitBytes(currentUser) : null;
  const usedBytes = currentUser ? Math.max(0, Number(currentUser.storage_used_bytes) || 0) : 0;
  const storagePct = storageLimit ? clampPct((usedBytes / storageLimit) * 100) : (usedBytes > 0 ? 12 : 2);

  const sites = sum.websites || {
    total: websites.length,
    suspended: websites.filter(s => s.status === 'suspended').length,
    waf_on: websites.filter(s => s.waf_enabled).length,
  };
  const ssl = sum.ssl || {
    total: websites.length,
    secured: websites.filter(s => s.ssl_enabled).length,
  };
  const ownSites = sum.own_websites || sites;
  const ownSsl = sum.own_ssl || ssl;
  const dbTotal = sum.databases?.total ?? databases.length;
  const tenants = sum.tenants || {};

  let stats = [];
  if (isAdmin) {
    const netPct = networkTotal > 0 ? clampPct(Math.min(100, Math.log10(networkTotal + 10) * 16)) : 4;
    stats = [
      {
        id: 'cpu',
        label: 'CPU',
        value: formatPct(cpu.percent),
        sub: cpu.load?.length
          ? t('Load {load}', { load: cpu.load.join(' / ') })
          : t('{count} cores', { count: cpu.cores || '--' }),
        percent: clampPct(cpu.percent),
        color: 'indigo',
        icon: Cpu,
      },
      {
        id: 'ram',
        label: 'RAM',
        value: formatPct(memory.percent),
        sub: memory.total ? `${formatBytes(memory.used)} / ${formatBytes(memory.total)}` : '--',
        percent: clampPct(memory.percent),
        color: 'emerald',
        icon: MemoryStick,
      },
      {
        id: 'disk',
        label: t('Disk'),
        value: formatPct(disk.percent),
        sub: disk.total ? `${formatBytes(disk.used)} / ${formatBytes(disk.total)}` : '--',
        percent: clampPct(disk.percent),
        color: 'sky',
        icon: HardDrive,
      },
      {
        id: 'net',
        label: t('Network'),
        value: `${formatBytes(networkTotal)}/s`,
        sub: t('Down {down}/s · Up {up}/s', {
          down: formatBytes(network.rx_per_sec || 0),
          up: formatBytes(network.tx_per_sec || 0),
        }),
        percent: netPct,
        color: 'amber',
        icon: Network,
      },
    ];
  } else if (isReseller) {
    const managedUsers = Number(tenants.managed_users_total || 0);
    const userLimit = Number(tenants.reseller_user_limit || 0);
    const userPct = userLimit > 0 ? clampPct((managedUsers / userLimit) * 100) : (managedUsers > 0 ? 25 : 0);
    const sslPct = ssl.total > 0 ? clampPct((ssl.secured / ssl.total) * 100) : 100;

    stats = [
      {
        id: 'r_users',
        label: t('Users'),
        value: userLimit > 0 ? `${managedUsers} / ${userLimit}` : String(managedUsers),
        sub: userLimit > 0 ? `${userPct}%` : t('unlimited'),
        percent: userPct,
        color: 'indigo',
        icon: Users,
      },
      {
        id: 'r_storage',
        label: t('Storage'),
        value: formatBytes(usedBytes),
        sub: storageLimit
          ? t('{used} of {limit}', { used: formatBytes(usedBytes), limit: formatBytes(storageLimit) })
          : t('unlimited'),
        percent: storagePct,
        color: 'emerald',
        icon: HardDrive,
      },
      {
        id: 'r_sites',
        label: t('Websites'),
        value: String(sites.total),
        sub: `SSL ${ssl.secured}/${ssl.total}`,
        percent: sslPct,
        color: 'sky',
        icon: Globe,
      },
      {
        id: 'r_dbs',
        label: t('Databases'),
        value: String(dbTotal),
        sub: t('in your account'),
        percent: dbTotal > 0 ? 35 : 0,
        color: 'amber',
        icon: Database,
      },
    ];
  } else {
    const siteLimit = currentUser ? Number(currentUser.website_limit ?? -1) : -1;
    const hasSiteLimit = siteLimit >= 0;
    const sitePct = siteLimit > 0 ? clampPct((ownSites.total / siteLimit) * 100) : (siteLimit === 0 ? 100 : (ownSites.total > 0 ? 20 : 0));
    const sslPct = ownSsl.total > 0 ? clampPct((ownSsl.secured / ownSsl.total) * 100) : 100;

    stats = [
      {
        id: 'u_storage',
        label: t('Storage'),
        value: formatBytes(usedBytes),
        sub: storageLimit
          ? t('{used} of {limit}', { used: formatBytes(usedBytes), limit: formatBytes(storageLimit) })
          : t('unlimited'),
        percent: storagePct,
        color: 'emerald',
        icon: HardDrive,
      },
      {
        id: 'u_sites',
        label: t('Websites'),
        value: hasSiteLimit ? `${ownSites.total} / ${siteLimit}` : String(ownSites.total),
        sub: hasSiteLimit
          ? t('{used} of {limit}', { used: ownSites.total, limit: siteLimit })
          : t('unlimited'),
        percent: sitePct,
        color: 'indigo',
        icon: Globe,
      },
      {
        id: 'u_dbs',
        label: t('Databases'),
        value: String(databases.length),
        sub: t('in your account'),
        percent: databases.length > 0 ? 30 : 0,
        color: 'sky',
        icon: Database,
      },
      {
        id: 'u_ssl',
        label: t('SSL Security'),
        value: ownSsl.total > 0 ? `${ownSsl.secured} / ${ownSsl.total}` : 'Auto',
        sub: "Let's Encrypt",
        percent: sslPct,
        color: 'amber',
        icon: ShieldCheck,
      },
    ];
  }

  const radius = 20;
  const circumference = 2 * Math.PI * radius;

  return (
    <section className="sp2-stats-grid" aria-label={t('Overview')}>
      {stats.map(item => {
        const palette = COLOR_MAP[item.color] || COLOR_MAP.indigo;
        const Icon = item.icon;
        const offset = circumference - (item.percent / 100) * circumference;

        return (
          <article className="sp2-card sp2-stat-card" key={item.id}>
            <div className="sp2-stat-body">
              <div className="sp2-stat-label-row">
                <span className={`sp2-stat-icon ${palette.tone}`}>
                  <Icon size={14} />
                </span>
                <span className="sp2-stat-label">{item.label}</span>
              </div>
              <div className="sp2-stat-value">{item.value}</div>
              <p className="sp2-stat-sub" title={item.sub}>{item.sub}</p>

              <div className="sp2-stat-bar-wrap">
                <div className="sp2-stat-bar-track">
                  <div
                    className="sp2-stat-bar-fill"
                    style={{ width: `${Math.max(4, item.percent)}%`, background: palette.bar }}
                  />
                </div>
              </div>
            </div>

            <div className="sp2-stat-ring" aria-hidden="true">
              <svg width="48" height="48" viewBox="0 0 48 48" style={{ transform: 'rotate(-90deg)' }}>
                <circle
                  cx="24"
                  cy="24"
                  r={radius}
                  fill="none"
                  stroke="var(--sp2-bg-subtle)"
                  strokeWidth="4.5"
                />
                <circle
                  cx="24"
                  cy="24"
                  r={radius}
                  fill="none"
                  stroke={palette.stroke}
                  strokeWidth="4.5"
                  strokeLinecap="round"
                  strokeDasharray={circumference}
                  strokeDashoffset={offset}
                  style={{ transition: 'stroke-dashoffset 0.35s ease' }}
                />
              </svg>
              <span className="sp2-stat-ring-text">{item.percent}%</span>
            </div>
          </article>
        );
      })}
    </section>
  );
}
