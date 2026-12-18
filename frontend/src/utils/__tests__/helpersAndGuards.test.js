import { describe, expect, it } from 'vitest';
import {
  BACKUP_SCHEDULE_PRESETS,
  CRON_SCHEDULE_PRESETS,
  formatBytes,
  isPresetSchedule,
  roleLabel,
  utcScheduleToVn,
  vnScheduleToUtc,
} from '../helpers.js';
import {
  getNotificationMessages,
  isSidebarEffectivelyCollapsed,
  matchesUserStatusFilter,
  resolveSyncedPreferences,
  shouldRedirectRestrictedPage,
} from '../uiGuards.js';

describe('helpers.js utilities', () => {
  it('formats byte values cleanly across units and rejects invalid numbers', () => {
    expect(formatBytes(-1)).toBe('--');
    expect(formatBytes(NaN)).toBe('--');
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(10 * 1024 * 1024)).toBe('10 MB');
    expect(formatBytes(2.5 * 1024 * 1024 * 1024)).toBe('2.5 GB');
  });

  it('maps panel roles to display labels and converts VN/UTC schedule roundtrips', () => {
    expect(roleLabel('admin')).toBe('Admin');
    expect(roleLabel('reseller')).toBe('Reseller');
    expect(roleLabel('end_user')).toBe('End user');

    expect(isPresetSchedule(CRON_SCHEDULE_PRESETS, '*/5 * * * *')).toBe(true);
    expect(isPresetSchedule(BACKUP_SCHEDULE_PRESETS, '0 2 * * *')).toBe(true);
    expect(isPresetSchedule('13 4 * * *')).toBe(false);

    const vn = utcScheduleToVn(6, 20);
    expect(vn).toEqual({ weekday: 0, hour: 3 });
    expect(vnScheduleToUtc(vn.weekday, vn.hour)).toEqual({ weekday: 6, hour: 20 });
  });
});

describe('uiGuards.js business rules', () => {
  it('filters users by active/suspended status and guards restricted addon routes', () => {
    const active = { id: 1, is_active: true };
    const suspended = { id: 2, is_active: false };
    expect(matchesUserStatusFilter(active, 'active')).toBe(true);
    expect(matchesUserStatusFilter(suspended, 'active')).toBe(false);
    expect(matchesUserStatusFilter(suspended, 'suspended')).toBe(true);
    expect(matchesUserStatusFilter(null, 'all')).toBe(false);

    expect(
      shouldRedirectRestrictedPage({
        addonsLoaded: true,
        isAdmin: false,
        page: 'dns',
        dnsAddonInstalled: false,
      })
    ).toBe(true);
    expect(
      shouldRedirectRestrictedPage({
        addonsLoaded: true,
        isAdmin: true,
        page: 'dns',
        dnsAddonInstalled: false,
      })
    ).toBe(false);
  });

  it('reconciles login-screen preference overrides and drawer collapse state', () => {
    const synced = resolveSyncedPreferences({
      serverPrefs: { theme: 'light', lang: 'en', pinned: ['domains'], sidebar_collapsed: true },
      currentTheme: 'dark',
      currentLang: 'vi',
      loginTouched: { theme: true, lang: false },
    });
    expect(synced.patchToServer).toEqual({ theme: 'dark' });
    expect(synced.applyTheme).toBeUndefined();
    expect(synced.applyLang).toBe('en');
    expect(synced.applyPinned).toEqual(['domains']);
    expect(synced.applySidebarCollapsed).toBe(true);

    expect(isSidebarEffectivelyCollapsed({ sidebarCollapsed: true, drawerOpen: false })).toBe(true);
    expect(isSidebarEffectivelyCollapsed({ sidebarCollapsed: true, drawerOpen: true })).toBe(false);

    expect(getNotificationMessages({ errorText: 'Boom', noticeText: 'Saved', suppressError: true })).toEqual({
      errorMessage: '',
      noticeMessage: 'Saved',
      visible: true,
    });
  });
});
