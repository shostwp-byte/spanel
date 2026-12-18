import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { TELEMETRY_RANGES, TelemetryChart, formatHistoryTick } from '../TelemetryChart.jsx';

describe('TelemetryChart historical range selector (PR-11)', () => {
  it('renders Live, 1h, 24h, 7d, and 30d range pills for admin telemetry', () => {
    const html = renderToStaticMarkup(
      <TelemetryChart
        isAdmin
        isReseller={false}
        telemetryHistory={[{ cpu: 18, ram: 42 }, { cpu: 24, ram: 44 }]}
        websites={[]}
        databases={[]}
        storageLimitBytes={() => null}
      />
    );

    expect(TELEMETRY_RANGES.map(r => r.key)).toEqual(['live', '1h', '24h', '7d', '30d']);
    for (const r of TELEMETRY_RANGES) {
      expect(html).toContain(`>${r.label}</button>`);
    }
    expect(html).toContain('Real-time CPU &amp; RAM Telemetry');
  });

  it('formats historical timestamps compactly for short and multi-day ranges', () => {
    const sampleTs = 1760000000;
    expect(formatHistoryTick(sampleTs, '1h')).toMatch(/^\d{2}:\d{2}$/);
    expect(formatHistoryTick(sampleTs, '24h')).toMatch(/^\d{2}:\d{2}$/);
    expect(formatHistoryTick(sampleTs, '7d')).toMatch(/^\d{2}\/\d{2}$/);
    expect(formatHistoryTick(sampleTs, '30d')).toMatch(/^\d{2}\/\d{2}$/);
    expect(formatHistoryTick(0, '7d')).toBe('');
  });
});
