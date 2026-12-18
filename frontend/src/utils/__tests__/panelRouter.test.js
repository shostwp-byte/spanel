import { describe, expect, it } from 'vitest';
import {
  buildPanelUrl,
  isPageAllowedForRole,
  pageFromPathname,
  parsePanelLocation,
  routeForPage,
} from '../panelRouter.js';
import {
  formatApiError,
  octalToPermissionBits,
  permissionBitsToOctal,
  permissionSymbols,
  sortPhpVersions,
  utcScheduleToVn,
  vnScheduleToUtc,
} from '../appFormatters.js';

describe('PR-04: panelRouter & appFormatters', () => {
  it('parses standard routes, aliases, query siteId, and deep domain workspace URLs', () => {
    expect(pageFromPathname('/')).toBe('dashboard');
    expect(pageFromPathname('/ssl')).toBe('ssl');
    expect(pageFromPathname('/file-manager')).toBe('files');
    expect(pageFromPathname('/api-tokens')).toBe('panel-settings');
    expect(pageFromPathname('/unknown-path')).toBe('dashboard');

    const withSite = parsePanelLocation('/ssl', '?site=42');
    expect(withSite).toEqual({
      page: 'ssl',
      workspaceDomain: '',
      workspaceTab: 'overview',
      siteId: '42',
    });

    const wsRoot = parsePanelLocation('/domains/Example.COM');
    expect(wsRoot).toEqual({
      page: 'site_workspace',
      workspaceDomain: 'example.com',
      workspaceTab: 'overview',
      siteId: '',
    });

    const wsTab = parsePanelLocation('/domains/shost.vn/ssl');
    expect(wsTab).toEqual({
      page: 'site_workspace',
      workspaceDomain: 'shost.vn',
      workspaceTab: 'ssl',
      siteId: '',
    });

    const wsBadTab = parsePanelLocation('/domains/shost.vn/unknown');
    expect(wsBadTab.workspaceTab).toBe('overview');
  });

  it('builds canonical URLs for standard pages, query siteId, and domain workspace tabs', () => {
    expect(routeForPage('php')).toBe('/php');
    expect(routeForPage('site_workspace', { domain: 'Shost.VN' })).toBe('/domains/shost.vn');
    expect(routeForPage('site_workspace', { domain: 'shost.vn', tab: 'backups' })).toBe('/domains/shost.vn/backups');
    expect(buildPanelUrl('ssl', { siteId: 17 })).toBe('/ssl?site=17');
    expect(buildPanelUrl('site_workspace', { domain: 'shost.vn', tab: 'files', siteId: 17 })).toBe('/domains/shost.vn/files');
  });

  it('enforces role page allowlists including site_workspace', () => {
    expect(isPageAllowedForRole('site_workspace', 'user')).toBe(true);
    expect(isPageAllowedForRole('site_workspace', 'admin')).toBe(true);
    expect(isPageAllowedForRole('php', 'user')).toBe(false);
    expect(isPageAllowedForRole('php', 'admin')).toBe(true);
  });

  it('keeps extracted formatter helpers accurate', () => {
    expect(sortPhpVersions(['8.4', '7.4', '8.2'])).toEqual(['7.4', '8.2', '8.4']);
    expect(permissionSymbols('755')).toBe('rwxr-xr-x');
    expect(permissionBitsToOctal(octalToPermissionBits('0644'))).toBe('644');
    expect(vnScheduleToUtc(0, 3)).toEqual({ weekday: 6, hour: 20 });
    expect(utcScheduleToVn(6, 20)).toEqual({ weekday: 0, hour: 3 });
    expect(formatApiError('Value error, Bad input')).toBe('Bad input');
  });
});
