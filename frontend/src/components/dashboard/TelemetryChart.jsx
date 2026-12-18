import React, { useEffect, useMemo, useRef, useState } from 'react';
import { t } from '../../i18n.js';

const VISIBLE_POINTS = 20;
const POLL_SECONDS = 3;
export const TELEMETRY_RANGES = [
  { key: 'live', label: 'Live' },
  { key: '1h', label: '1h' },
  { key: '24h', label: '24h' },
  { key: '7d', label: '7d' },
  { key: '30d', label: '30d' },
];

export function formatHistoryTick(tsSeconds, rangeKey) {
  if (!tsSeconds) return '';
  const d = new Date(Number(tsSeconds) * 1000);
  const hh = String(d.getHours()).padStart(2, '0');
  const mm = String(d.getMinutes()).padStart(2, '0');
  if (rangeKey === '1h' || rangeKey === '24h') return `${hh}:${mm}`;
  const mo = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${day}/${mo}`;
}

export function resolveTelemetryUnits(payload) {
  const scope = String(payload?.scope || 'server');
  const units = payload?.units && typeof payload.units === 'object' ? payload.units : null;
  if (units) return units;
  if (scope.startsWith('user:')) {
    return { cpu: '%', ram_mb: 'MB', io_read: 'B/s', io_write: 'B/s' };
  }
  return { cpu: '%', ram: '%', disk: '%', net_rx: 'B/s', net_tx: 'B/s', load1: 'load' };
}

/* Monotone Cubic Hermite Spline (Fritsch-Carlson).
 * Guarantees C1 smoothness with ZERO overshoot/undershoot between samples. */
function buildMonotonePath(points) {
  const n = points.length;
  if (n === 0) return '';
  if (n === 1) return `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  if (n === 2) {
    return `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)} L ${points[1].x.toFixed(1)} ${points[1].y.toFixed(1)}`;
  }

  const dx = new Array(n - 1);
  const dy = new Array(n - 1);
  const m = new Array(n - 1);
  for (let i = 0; i < n - 1; i++) {
    dx[i] = points[i + 1].x - points[i].x;
    dy[i] = points[i + 1].y - points[i].y;
    m[i] = dx[i] !== 0 ? dy[i] / dx[i] : 0;
  }

  const tangents = new Array(n);
  tangents[0] = m[0];
  tangents[n - 1] = m[n - 2];
  for (let i = 1; i < n - 1; i++) {
    if (m[i - 1] * m[i] <= 0) {
      tangents[i] = 0;
    } else {
      const w1 = 2 * dx[i] + dx[i - 1];
      const w2 = dx[i] + 2 * dx[i - 1];
      tangents[i] = (w1 + w2) / (w1 / m[i - 1] + w2 / m[i]);
    }
  }

  let d = `M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`;
  for (let i = 0; i < n - 1; i++) {
    const h = dx[i] / 3;
    const cp1x = points[i].x + h;
    const cp1y = points[i].y + tangents[i] * h;
    const cp2x = points[i + 1].x - h;
    const cp2y = points[i + 1].y - tangents[i + 1] * h;
    d += ` C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${points[i + 1].x.toFixed(1)} ${points[i + 1].y.toFixed(1)}`;
  }
  return d;
}

function chooseNiceCeiling(peak, prevCeiling) {
  const bands = [40, 60, 80, 100];
  const needed = Math.min(100, peak + 8);
  const target = bands.find(b => b >= needed) || 100;
  // Hysteresis: step up immediately, step down only when peak stays comfortably below.
  if (prevCeiling && target < prevCeiling) {
    const lowerBand = bands[Math.max(0, bands.indexOf(prevCeiling) - 1)];
    if (peak > lowerBand - 12) return prevCeiling;
  }
  return target;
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
  const [rangeKey, setRangeKey] = useState('live');
  const [histPoints, setHistPoints] = useState([]);
  const [histLoading, setHistLoading] = useState(false);
  const canvasRef = useRef(null);
  const [size, setSize] = useState({ width: 560, height: 196 });

  useEffect(() => {
    if (!isAdmin || rangeKey === 'live') {
      setHistLoading(false);
      return undefined;
    }
    let cancelled = false;
    setHistLoading(true);
    const apiBase = (typeof import.meta !== 'undefined' && import.meta.env?.VITE_API_URL) || '/api';
    fetch(`${apiBase}/resources/telemetry/history?range=${encodeURIComponent(rangeKey)}`, { credentials: 'include' })
      .then(res => (res.ok ? res.json() : null))
      .then(data => {
        if (!cancelled && data && Array.isArray(data.points)) {
          setHistPoints(data.points);
        }
      })
      .catch(() => {})
      .finally(() => {
        if (!cancelled) setHistLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [isAdmin, rangeKey]);

  useEffect(() => {
    const node = canvasRef.current;
    if (!node) return undefined;
    const updateSize = () => {
      const rect = node.getBoundingClientRect();
      const w = Math.max(240, Math.round(rect.width));
      const h = Math.max(150, Math.round(rect.height));
      setSize(prev => (prev.width === w && prev.height === h ? prev : { width: w, height: h }));
    };
    updateSize();
    if (typeof ResizeObserver !== 'undefined') {
      const observer = new ResizeObserver(updateSize);
      observer.observe(node);
      return () => observer.disconnect();
    }
    window.addEventListener('resize', updateSize);
    return () => window.removeEventListener('resize', updateSize);
  }, [isAdmin]);

  const targetSeries = useMemo(() => {
    const source = rangeKey === 'live' ? telemetryHistory : histPoints;
    const raw = source.length > 0
      ? source
      : [{ cpu: 0, ram: 0 }];
    if (rangeKey !== 'live') {
      if (raw.length === 1) return [raw[0], raw[0]];
      return raw;
    }
    if (raw.length >= VISIBLE_POINTS) return raw.slice(-VISIBLE_POINTS);
    const padCount = VISIBLE_POINTS - raw.length;
    const baseline = raw[0];
    return [...Array.from({ length: padCount }, () => ({ cpu: baseline.cpu, ram: baseline.ram })), ...raw];
  }, [telemetryHistory, histPoints, rangeKey]);

  const [renderedSeries, setRenderedSeries] = useState(targetSeries);
  const [renderedYMax, setRenderedYMax] = useState(40);
  const currentSeriesRef = useRef(targetSeries);
  const currentYMaxRef = useRef(40);
  const ceilingRef = useRef(40);

  useEffect(() => {
    if (!isAdmin) return undefined;
    const fromSeries = currentSeriesRef.current.length === targetSeries.length
      ? currentSeriesRef.current
      : targetSeries;
    const peak = Math.max(
      ...targetSeries.map(s => Math.max(Number(s.cpu) || 0, Number(s.ram) || 0)),
      5
    );
    const nextCeiling = chooseNiceCeiling(peak, ceilingRef.current);
    ceilingRef.current = nextCeiling;

    const fromYMax = currentYMaxRef.current;
    const duration = 620;
    const start = performance.now();
    let rafId = 0;

    const tick = now => {
      const elapsed = now - start;
      const progress = Math.min(1, elapsed / duration);
      // Cubic ease-out for fluid 60fps transitions without abrupt jumps
      const eased = 1 - Math.pow(1 - progress, 3);

      const frame = targetSeries.map((pt, i) => {
        const prevPt = fromSeries[i] || pt;
        return {
          cpu: prevPt.cpu + (pt.cpu - prevPt.cpu) * eased,
          ram: prevPt.ram + (pt.ram - prevPt.ram) * eased,
        };
      });
      const frameYMax = fromYMax + (nextCeiling - fromYMax) * eased;

      currentSeriesRef.current = frame;
      currentYMaxRef.current = frameYMax;
      setRenderedSeries(frame);
      setRenderedYMax(frameYMax);

      if (progress < 1) {
        rafId = window.requestAnimationFrame(tick);
      }
    };

    rafId = window.requestAnimationFrame(tick);
    return () => {
      if (rafId) window.cancelAnimationFrame(rafId);
    };
  }, [isAdmin, targetSeries]);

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

  const W = size.width;
  const H = size.height;
  const padL = 40;
  const padR = 14;
  const padT = 14;
  const padB = 26;
  const plotW = Math.max(100, W - padL - padR);
  const plotH = Math.max(80, H - padT - padB);

  const yMax = Math.max(40, renderedYMax);
  const labelMax = ceilingRef.current;
  const yTicks = [0, 0.25, 0.5, 0.75, 1].map(ratio => Math.round(labelMax * ratio));

  const xFor = i => padL + (i / Math.max(1, renderedSeries.length - 1)) * plotW;
  const yFor = val => {
    const clamped = Math.max(0, Math.min(yMax, Number(val) || 0));
    return padT + plotH - (clamped / yMax) * plotH;
  };

  const cpuPts = renderedSeries.map((s, i) => ({ x: xFor(i), y: yFor(s.cpu) }));
  const ramPts = renderedSeries.map((s, i) => ({ x: xFor(i), y: yFor(s.ram) }));
  const cpuLine = buildMonotonePath(cpuPts);
  const ramLine = buildMonotonePath(ramPts);
  const baseY = (padT + plotH).toFixed(1);
  const cpuArea = `${cpuLine} L ${cpuPts[cpuPts.length - 1].x.toFixed(1)} ${baseY} L ${cpuPts[0].x.toFixed(1)} ${baseY} Z`;
  const ramArea = `${ramLine} L ${ramPts[ramPts.length - 1].x.toFixed(1)} ${baseY} L ${ramPts[0].x.toFixed(1)} ${baseY} Z`;

  const lastIdx = renderedSeries.length - 1;
  const activeIdx = hoverIdx !== null ? Math.min(hoverIdx, lastIdx) : lastIdx;
  const activeSample = targetSeries[activeIdx] || { cpu: 0, ram: 0 };
  const xTickIndices = lastIdx >= 4
    ? [0, Math.round(lastIdx * 0.25), Math.round(lastIdx * 0.5), Math.round(lastIdx * 0.75), lastIdx]
    : [0, lastIdx];

  return (
    <div className="sp2-card sp2-telemetry-chart-card">
      <div className="sp2-card-head">
        <div style={{ minWidth: 0 }}>
          <h3 className="sp2-card-title">{t('Real-time CPU & RAM Telemetry')}</h3>
          <p className="sp2-card-sub">
            {rangeKey === 'live'
              ? t('Auto-refreshes every 3 seconds')
              : histLoading
              ? t('Loading history...')
              : t('Historical rollup ({range})', { range: rangeKey })}
          </p>
        </div>
        <div className="sp-ui-inline-row">
          <div className="sp-ui-range-pills" role="group" aria-label={t('Telemetry Range')}>
            {TELEMETRY_RANGES.map(item => (
              <button
                key={item.key}
                type="button"
                className={`sp-ui-range-pill${rangeKey === item.key ? ' is-active' : ''}`}
                onClick={() => {
                  setHoverIdx(null);
                  setRangeKey(item.key);
                }}
              >
                {item.label}
              </button>
            ))}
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
      </div>

      <div className="sp2-telemetry-canvas" ref={canvasRef}>
        <svg
          width={W}
          height={H}
          viewBox={`0 0 ${W} ${H}`}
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
                  strokeDasharray="3 4"
                  strokeWidth="1"
                />
                <text
                  x={padL - 8}
                  y={y + 3.5}
                  textAnchor="end"
                  fontSize="10.5"
                  fill="var(--sp2-text-secondary)"
                  fontFamily="var(--font-mono)"
                >
                  {tick}%
                </text>
              </g>
            );
          })}

          {xTickIndices.map((idx, tickPos) => {
            const secondsAgo = (lastIdx - idx) * POLL_SECONDS;
            const pt = targetSeries[idx];
            const label = rangeKey === 'live'
              ? (secondsAgo === 0 ? '0s' : `-${secondsAgo}s`)
              : (pt?.ts ? formatHistoryTick(pt.ts, rangeKey) : (idx === lastIdx ? t('Now') : ''));
            return (
              <text
                key={`${idx}-${tickPos}`}
                x={xFor(idx)}
                y={H - 6}
                textAnchor={idx === 0 ? 'start' : idx === lastIdx ? 'end' : 'middle'}
                fontSize="10.5"
                fill="var(--sp2-text-secondary)"
                fontFamily="var(--font-mono)"
              >
                {label}
              </text>
            );
          })}

          <path d={ramArea} fill="url(#sp2RamGrad)" />
          <path d={cpuArea} fill="url(#sp2CpuGrad)" />
          <path d={ramLine} fill="none" stroke="#10b981" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
          <path d={cpuLine} fill="none" stroke="#6366f1" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />

          {/* Live endpoint indicators on the latest (0s) point */}
          <circle cx={ramPts[lastIdx].x} cy={ramPts[lastIdx].y} r="5.5" fill="#10b981" fillOpacity="0.2" />
          <circle cx={ramPts[lastIdx].x} cy={ramPts[lastIdx].y} r="3" fill="#10b981" stroke="var(--sp2-bg-surface)" strokeWidth="1.5" />
          <circle cx={cpuPts[lastIdx].x} cy={cpuPts[lastIdx].y} r="5.5" fill="#6366f1" fillOpacity="0.2" />
          <circle cx={cpuPts[lastIdx].x} cy={cpuPts[lastIdx].y} r="3" fill="#6366f1" stroke="var(--sp2-bg-surface)" strokeWidth="1.5" />

          {hoverIdx !== null && (
            <g>
              <line
                x1={xFor(hoverIdx)}
                y1={padT}
                x2={xFor(hoverIdx)}
                y2={padT + plotH}
                stroke="var(--sp2-text-muted)"
                strokeDasharray="2 3"
                strokeWidth="1"
              />
              <circle cx={ramPts[hoverIdx].x} cy={ramPts[hoverIdx].y} r="4" fill="#10b981" stroke="var(--sp2-bg-surface)" strokeWidth="1.75" />
              <circle cx={cpuPts[hoverIdx].x} cy={cpuPts[hoverIdx].y} r="4" fill="#6366f1" stroke="var(--sp2-bg-surface)" strokeWidth="1.75" />
            </g>
          )}

          {renderedSeries.map((_, idx) => {
            const sliceW = plotW / renderedSeries.length;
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
