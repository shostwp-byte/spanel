import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { PhpSecurityCard, WpRedisCacheCard, WpStagingCard } from '../WpStagingCard.jsx';

describe('PR-20: WordPress Staging & PHP-FPM Security Cards', () => {
  const wpSite = { id: 7, domain: 'blog.example.com', app_type: 'wordpress', php_version: '8.4' };

  it('renders create-staging form when no staging exists', () => {
    const html = renderToStaticMarkup(<WpStagingCard site={wpSite} initialStaging={null} />);
    expect(html).toContain('WordPress Staging');
    expect(html).toContain('Create Staging');
    expect(html).toContain('noindex');
  });

  it('renders Push-to-Live controls when staging is active', () => {
    const html = renderToStaticMarkup(
      <WpStagingCard
        site={wpSite}
        initialStaging={{
          active: true,
          url: 'https://blog.example.com/staging',
          subpath: 'staging',
        }}
      />,
    );
    expect(html).toContain('https://blog.example.com/staging');
    expect(html).toContain('Push to Live');
    expect(html).toContain('Auto-Snapshot before Push');
  });

  it('renders per-site open_basedir toggle and controllable disable_functions pills', () => {
    const html = renderToStaticMarkup(
      <PhpSecurityCard
        site={wpSite}
        initialSecurity={{
          open_basedir_enabled: false,
          disabled_functions: ['exec', 'system'],
          controllable_functions: ['exec', 'system', 'proc_open', 'shell_exec'],
          can_edit: true,
        }}
      />,
    );
    expect(html).toContain('open_basedir Off (+Performance)');
    expect(html).toContain('exec');
    expect(html).toContain('proc_open');
    expect(html).toContain('Save PHP Security');
  });

  it('renders WordPress 1-Click Redis Object Cache card with isolated Unix socket', () => {
    const html = renderToStaticMarkup(
      <WpRedisCacheCard
        site={wpSite}
        initialStatus={{
          enabled: true,
          mode: 'unix_socket',
          socket_path: '/home/alice/.redis/redis.sock',
          prefix: 'blog.example.com:',
          redis_installed: true,
        }}
      />,
    );
    expect(html).toContain('WordPress Redis Object Cache');
    expect(html).toContain('Active (Unix Socket)');
    expect(html).toContain('/home/alice/.redis/redis.sock');
    expect(html).toContain('Disable Redis Object Cache');
  });
});
