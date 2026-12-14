/**
 * Pure UI business-logic helpers shared by SPanel components and tested directly
 * by Vitest (Audit Round 23 & 24 — Rule 3 compliance).
 */

/** F1: Match a UserOut record against Users.jsx statusFilter (`all`, `active`, `suspended`). */
export function matchesUserStatusFilter(user, statusFilter) {
  if (!user) return false;
  if (statusFilter === 'suspended') return user.is_active === false;
  if (statusFilter === 'active') return user.is_active !== false;
  return true;
}

/** F2: Determine whether siteApps state is ready before enforcing apps-addon redirects. */
export function isSiteAppsReady({ applicationAddonInstalled, siteApps }) {
  return !applicationAddonInstalled || Boolean(siteApps?.loaded);
}

/** F2: Determine whether a non-admin user on `page` should be redirected to dashboard. */
export function shouldRedirectRestrictedPage({
  addonsLoaded,
  isAdmin,
  page,
  applicationAddonInstalled,
  siteApps,
  dnsAddonInstalled,
  mailAddonInstalled,
  appsFeatureEnabled,
  nodejsManagerEnabled,
  mcpAddonInstalled,
  malwareAddonInstalled,
}) {
  if (!addonsLoaded || isAdmin) return false;
  const isMailPage = ['mail', 'mail_forwarders', 'mail_auto', 'mail_spam'].includes(page);
  const isMalwarePage = page === 'malware' || page === 'malware-scan';
  const isAppsPage = ['applications', 'docker_manager'].includes(page);
  const siteAppsReady = isSiteAppsReady({ applicationAddonInstalled, siteApps });
  return Boolean(
    (page === 'dns' && !dnsAddonInstalled) ||
      (isMailPage && !mailAddonInstalled) ||
      (siteAppsReady && isAppsPage && !appsFeatureEnabled) ||
      (siteAppsReady && page === 'nodejs_manager' && !nodejsManagerEnabled) ||
      (page === 'mcp' && !mcpAddonInstalled) ||
      (isMalwarePage && !malwareAddonInstalled) ||
      page === 'notifications'
  );
}

/** F3: Guard GET/PATCH /users/me/preferences during impersonation or demo sessions. */
export function shouldPersistPreferences({ isAuthenticated, currentUser, patch }) {
  return Boolean(isAuthenticated && currentUser && !currentUser.demo && !currentUser.impersonated && patch);
}

export function shouldFetchPreferences({ isAuthenticated, currentUser, syncedUserId }) {
  const uid = currentUser?.id;
  return Boolean(isAuthenticated && uid && !currentUser?.impersonated && syncedUserId !== uid);
}

/**
 * F3: Reconcile server preferences with any theme/lang toggles made on LoginView
 * prior to authentication so login-screen choices are preserved and persisted.
 */
export function resolveSyncedPreferences({ serverPrefs, currentTheme, currentLang, loginTouched }) {
  const result = {
    applyPinned: Array.isArray(serverPrefs?.pinned) ? serverPrefs.pinned : undefined,
    applySidebarCollapsed:
      typeof serverPrefs?.sidebar_collapsed === 'boolean' ? serverPrefs.sidebar_collapsed : undefined,
    applyTheme: undefined,
    applyLang: undefined,
    patchToServer: {},
  };

  if (loginTouched?.theme) {
    if (serverPrefs?.theme !== currentTheme) result.patchToServer.theme = currentTheme;
  } else if (serverPrefs?.theme === 'dark' || serverPrefs?.theme === 'light') {
    result.applyTheme = serverPrefs.theme;
  }

  if (loginTouched?.lang) {
    if (serverPrefs?.lang !== currentLang) result.patchToServer.lang = currentLang;
  } else if (serverPrefs?.lang === 'vi' || serverPrefs?.lang === 'en') {
    result.applyLang = serverPrefs.lang;
  }

  return result;
}

/** F4: Mobile/tablet slide-over drawer ignores desktop sidebar collapse state. */
export function isSidebarEffectivelyCollapsed({ sidebarCollapsed, drawerOpen }) {
  return Boolean(sidebarCollapsed) && !drawerOpen;
}

/** F6: Build notification toast strings while optionally suppressing error on LoginView. */
export function getNotificationMessages({ errorText, noticeText, suppressError = false }) {
  const errorMessage = suppressError ? '' : String(errorText || '').trim();
  const noticeMessage = String(noticeText || '').trim();
  return {
    errorMessage,
    noticeMessage,
    visible: Boolean(errorMessage || noticeMessage),
  };
}

/** F7: Only activate a card role="button" via Enter/Space when the card itself has focus. */
export function shouldHandleCardKeyDown(event) {
  if (!event || event.target !== event.currentTarget) return false;
  return event.key === 'Enter' || event.key === ' ';
}
