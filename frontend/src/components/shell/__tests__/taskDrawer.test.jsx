import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import { TaskDrawer, jobStatusLabel, jobStatusTone } from '../TaskDrawer.jsx';

describe('PR-09: Live TaskDrawer component', () => {
  it('maps job statuses to semantic tones and labels', () => {
    expect(jobStatusTone('succeeded')).toBe('success');
    expect(jobStatusTone('failed')).toBe('danger');
    expect(jobStatusTone('running')).toBe('primary');
    expect(jobStatusTone('queued')).toBe('warning');
    expect(jobStatusLabel('running')).toBeTruthy();
  });

  it('renders nothing when closed and empty state when open with no jobs', () => {
    expect(renderToStaticMarkup(<TaskDrawer open={false} jobs={[]} />)).toBe('');
    const emptyHtml = renderToStaticMarkup(<TaskDrawer open jobs={[]} onClose={() => {}} />);
    expect(emptyHtml).toContain('sp-ui-drawer');
    expect(emptyHtml).toContain('No active or recent background tasks.');
  });

  it('renders running and completed jobs with progress bars and dismiss controls', () => {
    const html = renderToStaticMarkup(
      <TaskDrawer
        open
        onClose={() => {}}
        onRefresh={() => {}}
        onDismiss={() => {}}
        jobs={[
          {
            id: 'j1',
            title: 'Install PHP 8.4',
            status: 'running',
            progress: 65,
            message: 'Configuring php8.4-fpm...',
            logs: ['apt-get install php8.4-fpm'],
          },
          {
            id: 'j2',
            title: 'Backup shost.vn',
            status: 'succeeded',
            progress: 100,
            message: 'Completed',
            logs: [],
          },
        ]}
      />
    );
    expect(html).toContain('Install PHP 8.4');
    expect(html).toContain('width:65%');
    expect(html).toContain('Backup shost.vn');
    expect(html).toContain('sp-ui-badge--success');
    expect(html).toContain('sp-ui-badge--primary');
  });
});
