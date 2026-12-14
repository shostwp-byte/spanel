import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

import {
  getNotificationMessages,
  isSidebarEffectivelyCollapsed,
  isSiteAppsReady,
  matchesUserStatusFilter,
  resolveSyncedPreferences,
  shouldFetchPreferences,
  shouldHandleCardKeyDown,
  shouldPersistPreferences,
  shouldRedirectRestrictedPage,
} from '../uiGuards.js';
import {
  EMPTY_OTP_SLOTS,
  applyOtpInput,
  applyOtpPaste,
  isOtpComplete,
} from '../otpSlots.js';
import { keptInEnglish, vi } from '../../locales/vi.js';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(__dirname, '..', '..');

describe('Round 23 & 24 UI logic regressions (real module execution)', () => {
  it('F1: matchesUserStatusFilter uses UserOut.is_active boolean', () => {
    const users = [
      { id: 1, username: 'active_user', is_active: true },
      { id: 2, username: 'suspended_user', is_active: false },
      { id: 3, username: 'default_active' },
    ];

    const suspended = users.filter(u => matchesUserStatusFilter(u, 'suspended'));
    const active = users.filter(u => matchesUserStatusFilter(u, 'active'));
    const all = users.filter(u => matchesUserStatusFilter(u, 'all'));

    expect(suspended.map(u => u.username)).toEqual(['suspended_user']);
    expect(active.map(u => u.username)).toEqual(['active_user', 'default_active']);
    expect(all).toHaveLength(3);
  });

  it('F2: shouldRedirectRestrictedPage waits for siteApps.loaded before redirecting end users', () => {
    const base = {
      addonsLoaded: true,
      isAdmin: false,
      applicationAddonInstalled: true,
      dnsAddonInstalled: true,
      mailAddonInstalled: true,
      appsFeatureEnabled: false,
      nodejsManagerEnabled: false,
      mcpAddonInstalled: true,
      malwareAddonInstalled: true,
    };

    // Before loadSiteApps completes, End User reloading /nodejs-manager or /applications MUST NOT redirect
    expect(isSiteAppsReady({ applicationAddonInstalled: true, siteApps: { loaded: false } })).toBe(false);
    expect(shouldRedirectRestrictedPage({ ...base, page: 'nodejs_manager', siteApps: { loaded: false } })).toBe(false);
    expect(shouldRedirectRestrictedPage({ ...base, page: 'applications', siteApps: { loaded: false } })).toBe(false);
    expect(shouldRedirectRestrictedPage({ ...base, page: 'docker_manager', siteApps: { loaded: false } })).toBe(false);

    // Once loaded and feature is genuinely disabled -> redirects
    expect(isSiteAppsReady({ applicationAddonInstalled: true, siteApps: { loaded: true } })).toBe(true);
    expect(shouldRedirectRestrictedPage({ ...base, page: 'nodejs_manager', siteApps: { loaded: true } })).toBe(true);
    expect(shouldRedirectRestrictedPage({ ...base, page: 'applications', siteApps: { loaded: true } })).toBe(true);

    // Once loaded and feature IS enabled -> stays on page
    expect(
      shouldRedirectRestrictedPage({
        ...base,
        page: 'nodejs_manager',
        nodejsManagerEnabled: true,
        siteApps: { loaded: true },
      })
    ).toBe(false);

    // Admins are never redirected
    expect(
      shouldRedirectRestrictedPage({ ...base, isAdmin: true, page: 'nodejs_manager', siteApps: { loaded: true } })
    ).toBe(false);
  });

  it('F3: skips preferences GET/PATCH during impersonation and preserves LoginView choices', () => {
    const impersonatedUser = { id: 5, username: 'customer', impersonated: true, demo: false };
    const normalUser = { id: 1, username: 'admin', impersonated: false, demo: false };
    const demoUser = { id: 2, username: 'demo', impersonated: false, demo: true };

    expect(shouldPersistPreferences({ isAuthenticated: true, currentUser: impersonatedUser, patch: { theme: 'dark' } })).toBe(false);
    expect(shouldFetchPreferences({ isAuthenticated: true, currentUser: impersonatedUser, syncedUserId: 1 })).toBe(false);
    expect(shouldPersistPreferences({ isAuthenticated: true, currentUser: demoUser, patch: { theme: 'dark' } })).toBe(false);
    expect(shouldPersistPreferences({ isAuthenticated: true, currentUser: normalUser, patch: { theme: 'dark' } })).toBe(true);
    expect(shouldFetchPreferences({ isAuthenticated: true, currentUser: normalUser, syncedUserId: null })).toBe(true);
    expect(shouldFetchPreferences({ isAuthenticated: true, currentUser: normalUser, syncedUserId: 1 })).toBe(false);

    // User switched to EN + dark on LoginView, server still had vi + light -> preserve & PATCH new values
    const reconciled = resolveSyncedPreferences({
      serverPrefs: { pinned: ['websites'], sidebar_collapsed: true, theme: 'light', lang: 'vi' },
      currentTheme: 'dark',
      currentLang: 'en',
      loginTouched: { theme: true, lang: true },
    });
    expect(reconciled.applyPinned).toEqual(['websites']);
    expect(reconciled.applySidebarCollapsed).toBe(true);
    expect(reconciled.applyTheme).toBeUndefined();
    expect(reconciled.applyLang).toBeUndefined();
    expect(reconciled.patchToServer).toEqual({ theme: 'dark', lang: 'en' });

    // User did NOT touch LoginView toggles -> apply server prefs, no PATCH
    const untouched = resolveSyncedPreferences({
      serverPrefs: { theme: 'dark', lang: 'vi' },
      currentTheme: 'light',
      currentLang: 'en',
      loginTouched: { theme: false, lang: false },
    });
    expect(untouched.applyTheme).toBe('dark');
    expect(untouched.applyLang).toBe('vi');
    expect(untouched.patchToServer).toEqual({});
  });

  it('F4: mobile drawer ignores desktop sidebarCollapsed state', () => {
    expect(isSidebarEffectivelyCollapsed({ sidebarCollapsed: true, drawerOpen: false })).toBe(true);
    expect(isSidebarEffectivelyCollapsed({ sidebarCollapsed: true, drawerOpen: true })).toBe(false);
    expect(isSidebarEffectivelyCollapsed({ sidebarCollapsed: false, drawerOpen: false })).toBe(false);
    expect(isSidebarEffectivelyCollapsed({ sidebarCollapsed: false, drawerOpen: true })).toBe(false);
  });

  it('F5 & N5: OTP slots preserve positions on edits AND support 6-digit autofill/paste', () => {
    // 1. Typing into slot 2 when slots 0-1 are empty keeps digit at slot 2
    const step1 = applyOtpInput(EMPTY_OTP_SLOTS, 2, '7');
    expect(step1.slots).toEqual(['', '', '7', '', '', '']);
    expect(isOtpComplete(step1.slots)).toBe(false);

    // 2. Replacing middle slot (selected) in a full 6-digit code
    const full = ['1', '2', '3', '4', '5', '6'];
    const editedSelected = applyOtpInput(full, 2, '9');
    expect(editedSelected.code).toBe('129456');
    expect(isOtpComplete(editedSelected.slots)).toBe(true);

    // 3. Typing next to existing digit without selection (e.g. '39' or '93' in slot 2 holding '3')
    const editedAfter = applyOtpInput(full, 2, '39');
    expect(editedAfter.code).toBe('129456');
    const editedBefore = applyOtpInput(full, 2, '93');
    expect(editedBefore.code).toBe('129456');

    // 4. N5: iOS keyboard / password manager 6-digit autofill into slot 0
    const autofilled = applyOtpInput(EMPTY_OTP_SLOTS, 0, '654321');
    expect(autofilled.slots).toEqual(['6', '5', '4', '3', '2', '1']);
    expect(autofilled.code).toBe('654321');
    expect(autofilled.nextFocus).toBe(5);
    expect(isOtpComplete(autofilled.slots)).toBe(true);

    // 5. Partial multi-digit autofill/paste starting at slot 3
    const partial = applyOtpInput(['1', '2', '3', '', '', ''], 3, '456');
    expect(partial.code).toBe('123456');

    // 6. Clipboard paste strips spaces/dashes
    const pasted = applyOtpPaste(' 987-654 ');
    expect(pasted.code).toBe('987654');
    expect(isOtpComplete(pasted.slots)).toBe(true);
  });

  it('F6: getNotificationMessages suppresses duplicate error toast on LoginView while keeping notices', () => {
    const loginViewNotif = getNotificationMessages({
      errorText: 'Invalid credentials',
      noticeText: '',
      suppressError: true,
    });
    expect(loginViewNotif.errorMessage).toBe('');
    expect(loginViewNotif.visible).toBe(false);

    const loginViewWithNotice = getNotificationMessages({
      errorText: 'Invalid credentials',
      noticeText: 'Enter the code from your authenticator app.',
      suppressError: true,
    });
    expect(loginViewWithNotice.errorMessage).toBe('');
    expect(loginViewWithNotice.noticeMessage).toBe('Enter the code from your authenticator app.');
    expect(loginViewWithNotice.visible).toBe(true);

    const normalNotif = getNotificationMessages({
      errorText: 'Server error',
      noticeText: '',
      suppressError: false,
    });
    expect(normalNotif.errorMessage).toBe('Server error');
    expect(normalNotif.visible).toBe(true);
  });

  it('F7: shouldHandleCardKeyDown ignores Enter/Space originating from nested pin button', () => {
    const cardEl = { tagName: 'DIV' };
    const pinBtn = { tagName: 'BUTTON' };

    expect(shouldHandleCardKeyDown({ key: 'Enter', target: cardEl, currentTarget: cardEl })).toBe(true);
    expect(shouldHandleCardKeyDown({ key: ' ', target: cardEl, currentTarget: cardEl })).toBe(true);
    expect(shouldHandleCardKeyDown({ key: 'Escape', target: cardEl, currentTarget: cardEl })).toBe(false);
    expect(shouldHandleCardKeyDown({ key: 'Enter', target: pinBtn, currentTarget: cardEl })).toBe(false);
    expect(shouldHandleCardKeyDown({ key: ' ', target: pinBtn, currentTarget: cardEl })).toBe(false);
  });

  it('N1 & N2: vi.js preserves all 11 restored keys and covers 100% of Redesign/Login/SFTP/SSL t() calls', () => {
    const n1RestoredKeys = [
      'Add Domain',
      'Domain settings',
      'Search domain, alias, or path',
      'No domains match this search.',
      'Configure PHP version, domain pointers (aliases/redirects), and custom Nginx directives.',
      'Adding domain...',
      'Added domain {domain}. Root folder: /domains/{domain}/public_html',
      'File path',
      'Path:',
      'Root',
      'Shortcut',
    ];
    for (const key of n1RestoredKeys) {
      expect(vi[key], `Missing N1 Vietnamese translation for "${key}"`).toBeTruthy();
      expect(vi[key]).not.toBe(key);
    }

    const covered = new Set([...Object.keys(vi), ...keptInEnglish]);
    expect(Object.keys(vi).length).toBeGreaterThanOrEqual(2925);

    const strictFiles = [
      'components/auth/LoginView.jsx',
      'components/shell/SidebarShell.jsx',
      'components/shell/TopHeader.jsx',
      'components/shell/CommandPaletteModal.jsx',
      'components/dashboard/DashboardView.jsx',
      'components/dashboard/FeatureGroupsGrid.jsx',
      'components/dashboard/TelemetryChart.jsx',
      'pages/Sftp.jsx',
      'pages/Ssl.jsx',
    ];

    const callRegex = /\bt\(\s*(?:'((?:[^'\\]|\\.)+)'|"((?:[^"\\]|\\.)+)")/g;
    const missing = [];
    for (const rel of strictFiles) {
      const content = fs.readFileSync(path.join(SRC_DIR, rel), 'utf8');
      for (const m of content.matchAll(callRegex)) {
        const raw = m[1] ?? m[2];
        const key = raw.replace(/\\'/g, "'").replace(/\\"/g, '"').replace(/\\n/g, '\n');
        if (!covered.has(key)) {
          missing.push(`${rel}: ${key}`);
        }
      }
    }
    expect(missing).toEqual([]);
  });
});
