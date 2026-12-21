import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('../../contexts/AppContext.jsx', () => ({
  useAppContext: () => ({
    loading: '',
    setError: () => {},
    setNotice: () => {},
    selectedWebsiteId: '99',
    setSelectedWebsiteId: () => {},
    websites: [
      { id: 99, domain: 'other.example.com', ssl_enabled: false },
      { id: 42, domain: 'target.example.com', ssl_enabled: true, ssl_mode: 'letsencrypt' },
    ],
    cfZone: { has_token: false },
    wildcardToken: '',
    setWildcardToken: () => {},
    sharedSource: '',
    setSharedSource: () => {},
    navigateToPage: () => {},
  }),
}));

import { SslPage } from '../../pages/Ssl.jsx';
import { LicensingPage } from '../../pages/Licensing.jsx';
import fs from 'node:fs';
import path from 'node:path';

describe('Round 26 PR-D frontend fixes (X15, Y22, Y23, Y25)', () => {
  it('Y22: SslPage disables actions when lockedDomain does not resolve to any website', () => {
    const html = renderToStaticMarkup(
      <SslPage
        request={async () => null}
        loadCfZone={() => {}}
        refreshAll={() => {}}
        enableSsl={() => {}}
        lockedDomain="missing.example.com"
      />,
    );
    expect(html).toContain('data-testid="ssl-locked-domain">missing.example.com<');
    // Primary Install / Renew SSL button must be disabled (never falls back to site 99)
    expect(html).toMatch(/class="ssl-primary-cta"[^>]*disabled/);
  });

  it('Y22: SslPage resolves lockedSite.id when lockedDomain matches a website', () => {
    const html = renderToStaticMarkup(
      <SslPage
        request={async () => null}
        loadCfZone={() => {}}
        refreshAll={() => {}}
        enableSsl={() => {}}
        lockedDomain="target.example.com"
      />,
    );
    expect(html).toContain('data-testid="ssl-locked-domain">target.example.com<');
    expect(html).not.toMatch(/class="ssl-primary-cta"[^>]*disabled/);
  });

  it('Y23: Modal LIFO stack effect depends only on [open, titleId] and uses refs for callbacks', () => {
    const src = fs.readFileSync(
      path.resolve(import.meta.dirname, '..', '..', 'components', 'ui', 'Modal.jsx'),
      'utf8',
    );
    expect(src).toContain('onCloseRef.current');
    expect(src).toContain('busyRef.current');
    expect(src).toContain('}, [open, titleId]);');
  });

  it('X15: SiteWorkspace guards onSelectWebsiteId with lastSyncedSiteIdRef and App uses useCallback', () => {
    const wsSrc = fs.readFileSync(
      path.resolve(import.meta.dirname, '..', '..', 'pages', 'SiteWorkspace.jsx'),
      'utf8',
    );
    const appSrc = fs.readFileSync(
      path.resolve(import.meta.dirname, '..', '..', 'App.jsx'),
      'utf8',
    );
    expect(wsSrc).toContain('lastSyncedSiteIdRef');
    expect(appSrc).toContain('handleWorkspaceSelectWebsiteId = useCallback');
  });

  it('Y25: LicensingPage renders cleanly in English without hardcoded Vietnamese', () => {
    const html = renderToStaticMarkup(
      <LicensingPage request={async () => null} isAdmin={true} appVersion="1.5.1" />,
    );
    expect(html).toContain('Server Node Identity');
    expect(html).toContain('Copy install command');
    expect(html).not.toContain('Đang hoạt động');
    expect(html).not.toContain('Sao chép lệnh cài đặt');
  });
});
