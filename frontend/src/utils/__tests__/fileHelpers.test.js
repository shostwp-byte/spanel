import { describe, expect, it } from 'vitest';
import {
  clampPercent,
  editorLanguage,
  fileBreadcrumbs,
  formatPercent,
  isArchiveFile,
  isTextEditable,
  parentFilePath,
  storageLimitBytes,
} from '../fileHelpers.js';
import { composeWebPorts, emptyDnsRecord } from '../appConstants.js';

describe('PR-24 extracted frontend utilities (fileHelpers & appConstants)', () => {
  it('computes file paths, breadcrumbs, and editor language cleanly', () => {
    expect(parentFilePath('public_html/wp-content/themes')).toBe('public_html/wp-content');
    expect(fileBreadcrumbs('a/b/c')).toEqual([
      { label: 'a', path: 'a' },
      { label: 'b', path: 'a/b' },
      { label: 'c', path: 'a/b/c' },
    ]);
    expect(editorLanguage('index.php')).toBe('PHP');
    expect(editorLanguage('nginx.conf')).toBe('Config');
    expect(editorLanguage('docker-compose.yml')).toBe('YAML');
    expect(isTextEditable({ name: '.env', is_dir: false })).toBe(true);
    expect(isTextEditable({ name: 'folder', is_dir: true })).toBe(false);
    expect(isArchiveFile({ name: 'site.tar.gz', is_dir: false })).toBe(true);
  });

  it('formats percentages, storage limits, and compose ports safely', () => {
    expect(formatPercent(42.6)).toBe('43%');
    expect(formatPercent('bad')).toBe('--');
    expect(clampPercent(150)).toBe(100);
    expect(clampPercent(-5)).toBe(0);
    expect(storageLimitBytes({ storage_limit_mb: 10 })).toBe(10 * 1024 * 1024);
    expect(storageLimitBytes({ storage_limit_bytes: null })).toBeNull();
    expect(composeWebPorts({ web_service: 'web', services: [{ name: 'web', container_ports: [3000] }] })).toEqual([3000]);
    expect(emptyDnsRecord().type).toBe('A');
  });
});
