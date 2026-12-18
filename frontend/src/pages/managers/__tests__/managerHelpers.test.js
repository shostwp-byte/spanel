import { describe, expect, it } from 'vitest';
import {
  MAINTENANCE_PRESET_OPTIONS,
  buildWebsitesSignature,
} from '../wpHelpers.js';
import {
  ARTISAN_QUICK_ACTIONS,
  comparePhpVersion,
  pickBestPhpForSite,
} from '../laravelHelpers.jsx';
import {
  MEMORY_PRESETS,
  NODE_SUPPORTED_MAJORS,
  NPM_QUICK_ACTIONS,
} from '../nodejsHelpers.jsx';

describe('PR-08: Extracted App Manager helper modules', () => {
  it('wpHelpers builds deterministic sorted website signatures', () => {
    const a = buildWebsitesSignature([
      { id: 2, domain: 'b.vn', app_type: 'wordpress', php_version: '8.4', ssl_enabled: true },
      { id: 1, domain: 'a.vn', app_type: 'php', php_version: '8.3', ssl_enabled: false },
    ]);
    const b = buildWebsitesSignature([
      { id: 1, domain: 'a.vn', app_type: 'php', php_version: '8.3', ssl_enabled: false },
      { id: 2, domain: 'b.vn', app_type: 'wordpress', php_version: '8.4', ssl_enabled: true },
    ]);
    expect(a).toBe(b);
    expect(buildWebsitesSignature([])).toBe('');
    expect(MAINTENANCE_PRESET_OPTIONS.length).toBeGreaterThanOrEqual(3);
  });

  it('laravelHelpers selects compatible PHP versions cleanly', () => {
    expect(comparePhpVersion('8.4', '8.2')).toBeGreaterThan(0);
    expect(comparePhpVersion('8.1', '8.2')).toBeLessThan(0);
    expect(pickBestPhpForSite('8.3', '12.x', 'composer', ['8.4', '8.3', '8.1'])).toBe('8.3');
    expect(pickBestPhpForSite('8.1', '12.x', 'composer', ['8.4', '8.3', '8.1'])).toBe('8.4');
    expect(pickBestPhpForSite('8.1', '12.x', 'git', ['8.4', '8.1'])).toBe('8.1');
    expect(ARTISAN_QUICK_ACTIONS.map(x => x.cmd)).toContain('optimize:clear');
  });

  it('nodejsHelpers exports supported majors, memory presets, and npm actions', () => {
    expect(NODE_SUPPORTED_MAJORS).toContain('22');
    expect(MEMORY_PRESETS).toContain(512);
    expect(NPM_QUICK_ACTIONS.map(x => x.action)).toEqual(['install', 'build', 'audit_fix', 'cache_clean']);
  });
});
