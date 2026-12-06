import React, { useMemo, useState } from 'react';
import { t } from '../../i18n.js';

function buildSmoothPath(points) {
  if (points.length === 0) return '';
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  let d = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let i = 0; i < points.length - 1; i++) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];
    const tension = 0.2;
    const cp1x = p1.x + (p2.x - p0.x) * tension;
    const cp1y = p1.y + (p2.y - p0.y) * tension;
    const cp2x = p2.x - (p3.x - p1.x) * tension;
    const cp2y = p2.y - (p3.y - p1.y) * tension;
    d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`;
  }
  return d;
}

export function TelemetryChart({
  isAdmin,
  isReseller,
  telemetryHistory = [],
  dashSummary,
  currentUser,
  websites = [],
  databases = [],
  storageLimitBytes,
}) {
  const [hoverIdx, setHoverIdx] = useState(null);

  const normalizedSeries = useMemo(() => {
    const raw = telemetryHistory.length > 0
      ? telemetryHistory
      : [{ cpu: 0, ram: 0 }];
    const targetLen = 12;
    if (raw.length >= targetLen) return raw.slice(-targetLen);
    const padCount = targetLen - raw.length;
    const first = raw[0];
    return [...Array.from({ length: padCount }, () => first), ...raw];
  }, [telemetryHistory]);

  if (!isAdmin) {
    const sum = dashSummary || {};
    const sites = isReseller ? (sum.websites || { total: websites.length, waf_on: 0, suspended: 0 }) : (sum.own_websites || { total: websites.length, waf_on: 0, suspended: 0 });
    const ssl = isReseller ? (sum.ssl || { total: sites.total, secured: 0 }) : (sum.own_ssl || { total: sites.total, secured: 0 });
    const usedBytes = currentUser ? Math.max(0, Number(currentUser.storage_used_bytes) || 0) : 0;
    const limitBytes = currentUser ? storageLimitBytes(currentUser) : null;
    const storagePct = limitBytes ? Math.min(100, Math.round((usedBytes / limitBytes) * 100)) : 8;
    const sslPct = ssl.total > 0 ? Math.round((ssl.secured / ssl.total) * 100) : 100;
    const wafPct = sites.total > 0 ? Math.round(((sites.waf_on || 0) / sites.total) * 100) : 0;
    const dbCount = isReseller ? (sum.databases?.total ?? databases.length) : databases.length;

    const rows = [
      {
        key: 'ssl',
        label: t('SSL Security'),
        value: ssl.total > 0 ? `${ssl.secured} / ${ssl.total} (${sslPct}%)` : 'Auto',
        pct: sslPct,
        color: '#10b981',
      },
      {
        key: 'waf',
        label: t('Web Application Firewall'),
        value: sites.total > 0 ? `${sites.waf_on || 0} / ${sites.total} (${wafPct}%)` : '0',
        pct: Math.max(4, wafPct),
        color: '#6366f1',
      },
      {
        key: 'storage',
        label: t('Storage'),
        value: limitBytes ? `${storagePct}%` : t('unlimited'),
        pct: Math.max(4, storagePct),
        color: '#0ea5e9',
      },
      {
        key: 'dbs',
        label: t('Databases'),
        value: String(dbCount),
        pct: dbCount > 0 ? Math.min(100, dbCount * 12) : 4,
        color: '#f59e0b',
      },
    ];

    return (
      <div className="sp2-card sp2-telemetry-chart-card">
        <div className="sp2-card-head">
          <div style={{ minWidth: 0 }}>
            <h3 className="sp2-card-title">{isReseller ? t('Reseller Quotas') : t('Site Summary / Statistics')}</h3>
            <p className="sp2-card-sub">{t('Your control panel overview and quick actions.')}</p>
          </div>
          <span className="sp2-online-badge">{t('Healthy')}</span>
        </div>
        <div className="sp2-account-meters">
          {rows.map(row => (
            <div className="sp2-account-meter-row" key={row.key}>
              <div className="sp2-account-meter-meta">
                <span>{row.label}</span>
                <strong>{row.value}</strong>
              </div>
              <div className="sp2-stat-bar-track">
                <div className="sp2-stat-bar-fill" style={{ width: `${row.pct}%`, background: row.color }} />
              </div>
            </div>
          ))}
        </div>
      </div>
    );
  }

  const W = 560;
  const H = 190;
  const padL = 36;
  const padR = 12;
  const padT = 12;
  const padB = 26;
  const plotW = W - padL - padR;
  const plotH = H - padT - padB;

  const peak = Math.max(
    ...normalizedSeries.map(s => Math.max(Number(s.cpu) || 0, Number(s.ram) || 0)),
    10
  );
  const yMax = Math.min(100, Math.max(40, Math.ceil((peak + 8) / 10) * 10));
  const yTicks = [0, 0.25, 0.5, 0.75, 1].map(ratio => Math.round(yMax * ratio));

  const xFor = i => padL + (i / Math.max(1, normalizedSeries.length - 1)) * plotW;
  const yFor = val => {
    const clamped = Math.max(0, Math.min(yMax, Number(val) || 0));
    return padT + plotH - (clamped / yMax) * plotH;
  };

  const cpuPts = normalizedSeries.map((s, i) => ({ x: xFor(i), y: yFor(s.cpu) }));
  const ramPts = normalizedSeries.map((s, i) => ({ x: xFor(i), y: yFor(s.ram) }));
  const cpuLine = buildSmoothPath(cpuPts);
  const ramLine = buildSmoothPath(ramPts);
  const baseY = (padT + plotH).toFixed(1);
  const cpuArea = `${cpuLine} L ${cpuPts[cpuPts.length - 1].x.toFixed(1)} ${baseY} L ${cpuPts[0].x.toFixed(1)} ${baseY} Z`;
  const ramArea = `${ramLine} L ${ramPts[ramPts.length - 1].x.toFixed(1)} ${baseY} L ${ramPts[0].x.toFixed(1)} ${baseY} Z`;

  const activeIdx = hoverIdx !== null ? hoverIdx : normalizedSeries.length - 1;
  const activeSample = normalizedSeries[activeIdx] || { cpu: 0, ram: 0 };

  return (
    <div className="sp2-card sp2-telemetry-chart-card">
      <div className="sp2-card-head">
        <div style={{ minWidth: 0 }}>
          <h3 className="sp2-card-title">{t('Real-time CPU & RAM Telemetry')}</h3>
          <p className="sp2-card-sub">{t('Auto-refreshes every 5 seconds')}</p>
        </div>
        <div className="sp2-chart-legend">
          <span className="sp2-legend-item">
            <span className="sp2-legend-dot" style={{ background: '#6366f1' }} />
            CPU <strong>{Math.round(activeSample.cpu || 0)}%</strong>
          </span>
          <span className="sp2-legend-item">
            <span className="sp2-legend-dot" style={{ background: '#10b981' }} />
            RAM <strong>{Math.round(activeSample.ram || 0)}%</strong>
          </span>
        </div>
      </div>

      <div className="sp2-telemetry-canvas">
        <svg
          viewBox={`0 0 ${W} ${H}`}
          preserveAspectRatio="none"
          className="sp2-telemetry-svg"
          role="img"
          aria-label={t('Real-time CPU & RAM Telemetry')}
          onMouseLeave={() => setHoverIdx(null)}
        >
          <defs>
            <linearGradient id="sp2CpuGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#6366f1" stopOpacity="0.22" />
              <stop offset="100%" stopColor="#6366f1" stopOpacity="0.01" />
            </linearGradient>
            <linearGradient id="sp2RamGrad" x1="0" y1="0" x2="0" y2="1">
              <stop offset="0%" stopColor="#10b981" stopOpacity="0.16" />
              <stop offset="100%" stopColor="#10b981" stopOpacity="0.01" />
            </linearGradient>
          </defs>

          {yTicks.map(tick => {
            const y = yFor(tick);
            return (
              <g key={tick}>
                <line
                  x1={padL}
                  y1={y}
                  x2={W - padR}
                  y2={y}
                  stroke="var(--sp2-border-default)"
                  strokeDasharray="3 3"
                  strokeWidth="1"
                />
                <text
                  x={padL - 6}
                  y={y + 3}
                  textAnchor="end"
                  fontSize="10"
                  fill="var(--sp2-text-secondary)"
                  fontFamily="var(--font-mono)"
                >
                  {tick}%
                </text>
              </g>
            );
          })}

          {[0, 3, 6, 9, 11].map(idx => {
            const secondsAgo = (11 - idx) * 5;
            return (
              <text
                key={idx}
                x={xFor(idx)}
                y={H - 6}
                textAnchor={idx === 0 ? 'start' : idx === 11 ? 'end' : 'middle'}
                fontSize="10"
                fill="var(--sp2-text-secondary)"
                fontFamily="var(--font-mono)"
              >
                {secondsAgo === 0 ? '0s' : `-${secondsAgo}s`}
              </text>
            );
          })}

          <path d={ramArea} fill="url(#sp2RamGrad)" />
          <path d={cpuArea} fill="url(#sp2CpuGrad)" />
          <path d={ramLine} fill="none" stroke="#10b981" strokeWidth="2.2" strokeLinecap="round" />
          <path d={cpuLine} fill="none" stroke="#6366f1" strokeWidth="2.2" strokeLinecap="round" />

          {hoverIdx !== null && (
            <g>
              <line
                x1={xFor(hoverIdx)}
                y1={padT}
                x2={xFor(hoverIdx)}
                y2={padT + plotH}
                stroke="var(--sp2-text-muted)"
                strokeDasharray="2 2"
                strokeWidth="1"
              />
              <circle cx={ramPts[hoverIdx].x} cy={ramPts[hoverIdx].y} r="3.5" fill="#10b981" stroke="var(--sp2-bg-surface)" strokeWidth="1.5" />
              <circle cx={cpuPts[hoverIdx].x} cy={cpuPts[hoverIdx].y} r="3.5" fill="#6366f1" stroke="var(--sp2-bg-surface)" strokeWidth="1.5" />
            </g>
          )}

          {normalizedSeries.map((_, idx) => {
            const sliceW = plotW / normalizedSeries.length;
            const rx = Math.max(padL, xFor(idx) - sliceW / 2);
            return (
              <rect
                key={idx}
                x={rx}
                y={padT}
                width={sliceW}
                height={plotH}
                fill="transparent"
                onMouseEnter={() => setHoverIdx(idx)}
              />
            );
          })}
        </svg>
      </div>
    </div>
  );
}
