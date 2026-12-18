import { describe, expect, it } from 'vitest';
import { resolveTelemetryUnits } from '../dashboard/TelemetryChart.jsx';

describe('TelemetryChart unit separation (PR-23)', () => {
  it('returns explicit server percentage and network units for server scope', () => {
    const units = resolveTelemetryUnits({ scope: 'server' });
    expect(units.ram).toBe('%');
    expect(units.net_rx).toBe('B/s');
  });

  it('returns explicit MB and disk I/O units for user scope', () => {
    const units = resolveTelemetryUnits({ scope: 'user:42' });
    expect(units.ram_mb).toBe('MB');
    expect(units.io_read).toBe('B/s');
    expect(units.ram).toBeUndefined();
  });

  it('prefers backend-supplied units dictionary when present', () => {
    const custom = { cpu: '%', ram_mb: 'MB', io_read: 'B/s', io_write: 'B/s' };
    expect(resolveTelemetryUnits({ scope: 'user:9', units: custom })).toEqual(custom);
  });
});
