import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { TopHeader } from '../TopHeader.jsx';
import { NAV_GROUP_ICONS, ROLE_HEADER_META, getNavItemMeta } from '../navMeta.js';

describe('TopHeader & navMeta shell contracts', () => {
  it('renders Tasks badge, Quick Jump, Role Switcher, and Notifications cleanly', () => {
    const html = renderToStaticMarkup(
      <TopHeader
        page="dashboard"
        pageTitle="Overview"
        pageSubtitle="Server infrastructure & administration"
        effectiveRole="admin"
        canSwitchToAdmin
        canSwitchToReseller
        onSwitchRole={() => {}}
        onOpenDrawer={() => {}}
        onOpenCmdPalette={() => {}}
        activeJobsCount={3}
        onOpenTasks={() => {}}
        systemNotifications={[{ category: 'System', text: 'All good', tone: 'info' }]}
        onSelectNotificationTarget={() => {}}
        theme="light"
        onToggleTheme={() => {}}
        language="en"
        onChangeLanguage={() => {}}
        currentUser={{ username: 'admin', role: 'admin' }}
        username="admin"
        accountLabel="Admin"
        isAdmin
        isReseller={false}
        onOpenSecurity={() => {}}
        onOpenChangePasswords={() => {}}
        onExitImpersonation={() => {}}
        onOpenDonate={() => {}}
        onLogout={() => {}}
      />
    );

    expect(html).toContain('Overview');
    expect(html).toContain('Quick Jump...');
    expect(html).toContain('aria-label="Background Tasks"');
    expect(html).toContain('>3</span>');
    expect(html).toContain('aria-label="Notifications"');
    expect(html).toContain('Admin');
    expect(html).toContain('Reseller');
    expect(html).toContain('User');
  });

  it('provides role header metadata and fallback nav item metadata', () => {
    expect(ROLE_HEADER_META.admin.title).toBe('Overview');
    expect(ROLE_HEADER_META.user.title).toBe('Hosting');
    expect(NAV_GROUP_ICONS.account_manager).toBeDefined();

    const domainsMeta = getNavItemMeta('websites');
    expect(domainsMeta).toBeTruthy();
    expect(typeof domainsMeta.tone).toBe('string');

    const fallback = getNavItemMeta('unknown_custom_route_xyz');
    expect(fallback).toBeTruthy();
    expect(typeof fallback.tone).toBe('string');
  });
});
