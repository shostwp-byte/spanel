import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import {
  SiteWorkspacePage,
  buildWorkspaceTabItems,
  resolveWorkspaceSite,
} from '../SiteWorkspace.jsx';

describe('PR-05: Site-Centric Workspace', () => {
  const sampleSites = [
    {
      id: 10,
      domain: 'shost.vn',
      app_type: 'wordpress',
      php_version: '8.4',
      ssl_enabled: true,
      document_root: '/home/u1/domains/shost.vn/public_html',
      disk_bytes: 52428800,
    },
    {
      id: 11,
      domain: 'blog.shost.vn',
      app_type: 'php',
      php_version: '8.3',
      ssl_enabled: false,
    },
  ];

  it('resolves only domains owned by the current user (case-insensitive)', () => {
    expect(resolveWorkspaceSite(sampleSites, 'SHOST.VN')?.id).toBe(10);
    expect(resolveWorkspaceSite(sampleSites, 'other-tenant.com')).toBeNull();
    expect(resolveWorkspaceSite([], 'shost.vn')).toBeNull();
  });

  it('exposes all 7 canonical workspace tabs', () => {
    expect(buildWorkspaceTabItems().map(x => x.id)).toEqual([
      'overview',
      'files',
      'ssl',
      'databases',
      'backups',
      'security',
      'logs',
    ]);
  });

  it('renders owned domain workspace overview with status badges, switcher, and quick actions', () => {
    const html = renderToStaticMarkup(
      <SiteWorkspacePage
        websites={sampleSites}
        workspaceDomain="shost.vn"
        workspaceTab="overview"
        onSelectTab={() => {}}
        onSwitchDomain={() => {}}
        onBackToDomains={() => {}}
        navigateToPage={() => {}}
        openWebsiteTerminal={() => {}}
      />
    );
    expect(html).toContain('shost.vn');
    expect(html).toContain('PHP 8.4');
    expect(html).toContain('sp-ui-badge--success');
    expect(html).toContain('sp-ui-ws-switcher');
    expect(html).toContain('WordPress Manager');
    expect(html).toContain('/home/u1/domains/shost.vn/public_html');
  });

  it('renders delegated tab pane when workspaceTab is not overview', () => {
    const html = renderToStaticMarkup(
      <SiteWorkspacePage
        websites={sampleSites}
        workspaceDomain="shost.vn"
        workspaceTab="ssl"
        renderWorkspaceTab={(tab, site) => <div data-testid="pane">{tab}:{site.domain}</div>}
      />
    );
    expect(html).toContain('data-testid="pane">ssl:shost.vn</div>');
  });

  it('blocks unauthorized or missing domain with EmptyState fallback', () => {
    const html = renderToStaticMarkup(
      <SiteWorkspacePage
        websites={sampleSites}
        workspaceDomain="secret.other.com"
        workspaceTab="files"
        onBackToDomains={() => {}}
      />
    );
    expect(html).toContain('Website not found or you do not have access to this domain.');
    expect(html).not.toContain('sp-ui-ws-pane');
  });

  it('shows loading message instead of not-found while websites are still loading (R25 P3 #18)', () => {
    const html = renderToStaticMarkup(
      <SiteWorkspacePage
        websites={[]}
        websitesLoading={true}
        workspaceDomain="shost.vn"
        workspaceTab="overview"
        onBackToDomains={() => {}}
      />
    );
    expect(html).toContain('Loading website details...');
    expect(html).not.toContain('Website not found');
  });

  it('hides WordPress Manager button when role cannot access wordpress_manager (R25 P3 #19)', () => {
    const html = renderToStaticMarkup(
      <SiteWorkspacePage
        websites={sampleSites}
        workspaceDomain="shost.vn"
        workspaceTab="overview"
        canOpenWordPressManager={false}
        navigateToPage={() => {}}
      />
    );
    expect(html).not.toContain('WordPress Manager');
  });

  it('translates Success and all Backups.jsx confirmation strings in vi.js (R25 P3 #22 & Backups i18n)', async () => {
    const { vi: viLocale } = await import('../../locales/vi.js');
    expect(viLocale.Success).toBe('Thành công');
    expect(viLocale['Delete backup archive "{name}"? This cannot be undone.']).toBeTruthy();
    expect(viLocale['Rotate password for PostgreSQL database "{name}"? Existing apps using the old password will fail until updated.']).toBeTruthy();
  });
});
