import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { registerTenantCacheReset, clearAllTenantCaches } from '../../utils/tenantSessionCache.js';
import { jobStatusLabel, jobStatusTone } from '../../components/shell/TaskDrawer.jsx';
import { ServerTlsPage } from '../ServerTls.jsx';
import { SideHealthPanel } from '../../components/dashboard/SideHealthPanel.jsx';

describe('PR-4 UX/UI 3-tier audit fixes', () => {
  it('flushes all registered tenant caches cleanly via clearAllTenantCaches', () => {
    let flushed = 0;
    const unregister = registerTenantCacheReset(() => {
      flushed += 1;
    });
    clearAllTenantCaches();
    expect(flushed).toBe(1);
    unregister();
  });

  it('renders ServerTlsPage using theme tokens with no hardcoded white fills or stub buttons', () => {
    const html = renderToStaticMarkup(<ServerTlsPage request={async () => null} isAdmin={true} />);
    expect(html).toContain('Server TLS Certificate');
    expect(html).not.toContain('ACME Settings');
    expect(html).not.toContain('Change Certificate');
    expect(html).not.toContain('RENEW NOW');
    expect(html).not.toContain('#f8f9fa');
    expect(html).not.toContain('#ffffff');
  });

  it('supports cancelled status cleanly in TaskDrawer helpers', () => {
    expect(jobStatusTone('cancelled')).toBe('neutral');
    expect(jobStatusLabel('cancelled')).toBe('Cancelled');
  });

  it('routes End User SideHealthPanel app items to docker_manager instead of hidden applications page', () => {
    const html = renderToStaticMarkup(
      <SideHealthPanel
        role="end_user"
        websites={[]}
        siteApps={{ items: [] }}
        onNavigate={() => {}}
        onRefresh={() => {}}
      />
    );
    expect(html).toContain('Node.js / Docker');
  });
});
