import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import { EMPTY_SITE_APP_DRAFT } from '../../utils/appConstants.js';
import { DOCKER_EXEC_PRESETS, DOCKER_STARTER_TEMPLATES } from '../../utils/dockerTemplates.js';

const hoistedState = vi.hoisted(() => ({
  items: [
    {
      id: 11,
      owner_id: 2,
      name: 'w2w-ai',
      kind: 'compose',
      port: 21055,
      memory_limit_mb: 1024,
      status: 'running',
      directory: '/home/v3shost/apps/w2w-ai',
      unit: 'spanel-app-v3shost-w2w-ai',
      web_service: 'web',
      websites: ['aiplatform.digipower.cloud'],
    },
  ],
}));

vi.mock('../../contexts/AppContext.jsx', () => ({
  useAppContext: () => ({
    loading: '',
    setNotice: vi.fn(),
    siteApps: {
      items: hoistedState.items,
      limit: 10,
      used: hoistedState.items.length,
      memory_ceiling_mb: 2048,
      port_range: [21000, 21999],
    },
    currentUser: { id: 2, username: 'v3shost', role: 'end_user' },
    packages: [],
    websites: [
      { id: 7, owner_id: 2, domain: 'aiplatform.digipower.cloud', app_type: 'static', app_id: null, ssl_enabled: true },
    ],
    refreshAll: vi.fn(),
    isAdmin: false,
    SITE_APP_KINDS: [
      ['node', 'Node.js', 'Node hint'],
      ['python', 'Python (ASGI / WSGI)', 'Python hint'],
      ['docker', 'Container', 'Container hint'],
      ['compose', 'Docker Compose', 'Compose hint'],
    ],
    SITE_APP_KIND_LABELS: { node: 'Node.js', python: 'Python', docker: 'Container', compose: 'Compose' },
    siteRuntimes: { docker: { installed: true, version: 'Docker 29.10.2' }, node_majors: ['22'], allowed_registries: ['docker.io'] },
    loadSiteRuntimes: vi.fn(),
    composePlan: null,
    setComposePlan: vi.fn(),
    composeWebPorts: () => [],
    validateCompose: vi.fn(),
    installDockerEngine: vi.fn(),
    pruneDocker: vi.fn(),
    installNodeMajor: vi.fn(),
    navigateToPage: vi.fn(),
  }),
}));

import { ApplicationsPage } from '../Applications.jsx';

describe('Docker & Compose Applications UX', () => {
  it('renders clean tabbed DockerAppCard when applications already exist (no 14-button clutter)', () => {
    const html = renderToStaticMarkup(
      <ApplicationsPage
        page="docker_manager"
        request={vi.fn()}
        setPage={vi.fn()}
        isReseller={false}
        setFileAppId={vi.fn()}
        setFileListPath={vi.fn()}
        EMPTY_SITE_APP_DRAFT={EMPTY_SITE_APP_DRAFT}
        loadSiteApps={vi.fn()}
      />,
    );

    expect(html).toContain('New Application');
    expect(html).toContain('aiplatform.digipower.cloud');
    expect(html).toContain('sp-ui-docker-card');
    expect(html).toContain('Upload .zip &amp; Deps');
    expect(html).toContain('Services &amp; Exec');
    expect(html).toContain('Compose &amp; .env');
    expect(html).toContain('Domains &amp; Security');
    expect(html).toContain('Settings &amp; Webhook');
    expect(html).toContain('Open Files');
    // Legacy noisy v1.0.7 banner removed from top of Installed list
    expect(html).not.toContain('Since v1.0.7');
  });

  it('auto-opens Compose Create Wizard with templates, file import & bind-domain when 0 apps exist', () => {
    const prevItems = hoistedState.items;
    hoistedState.items = [];
    try {
      const html = renderToStaticMarkup(
        <ApplicationsPage
          page="docker_manager"
          request={vi.fn()}
          setPage={vi.fn()}
          isReseller={false}
          setFileAppId={vi.fn()}
          setFileListPath={vi.fn()}
          EMPTY_SITE_APP_DRAFT={EMPTY_SITE_APP_DRAFT}
          loadSiteApps={vi.fn()}
        />,
      );

      expect(html).toContain('Docker Compose');
      expect(html).toContain('aria-selected="true"');
      expect(html).toContain('/home/v3shost/apps/app');
      expect(html).toContain('Full-Stack AI');
      expect(html).toContain('Import docker-compose.yml');
      expect(html).toContain('Import .env');
      expect(html).toContain('Bind to domain (optional)');
    } finally {
      hoistedState.items = prevItems;
    }
  });

  it('ships valid SPanel-compatible Compose starter templates & exec presets', () => {
    expect(DOCKER_STARTER_TEMPLATES.length).toBeGreaterThanOrEqual(4);
    const fullStack = DOCKER_STARTER_TEMPLATES.find((tpl) => tpl.id === 'fullstack_ai');
    expect(fullStack).toBeTruthy();
    expect(fullStack.compose_source).toContain('pgvector/pgvector:pg16');
    expect(fullStack.compose_source).toContain('nginxinc/nginx-unprivileged:1.27-alpine');
    expect(fullStack.compose_source).toContain('--env-file=.env');
    expect(fullStack.compose_source).not.toContain('build:');
    expect(fullStack.compose_source).not.toContain('env_file:');
    expect(DOCKER_EXEC_PRESETS.some((p) => p.id === 'pg_init_sql')).toBe(true);
  });

  it('separates active WordPress/PHP sites from static sites in bind selector (R28 A3)', async () => {
    const { DockerBindDomainBar } = await import('../../components/DockerToolsPanels.jsx');
    const html = renderToStaticMarkup(
      <DockerBindDomainBar
        bindableSites={[
          { id: 1, domain: 'static.example.com', app_type: 'static' },
          { id: 2, domain: 'shop.example.com', app_type: 'wordpress' },
        ]}
        selectedSiteId=""
        onChangeSite={vi.fn()}
        onBind={vi.fn()}
        binding={false}
        loading=""
      />,
    );
    expect(html).toContain('Ready to bind (static / application)');
    expect(html).toContain('Active PHP / WordPress sites (will switch to proxy)');
    expect(html).toContain('shop.example.com (wordpress');
  });
});
