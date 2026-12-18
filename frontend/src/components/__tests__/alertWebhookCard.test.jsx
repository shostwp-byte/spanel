import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { AlertWebhookCard } from '../AlertWebhookCard.jsx';

describe('AlertWebhookCard proactive thresholds & history (PR-12)', () => {
  it('renders proactive threshold inputs, all new events, and history trigger', () => {
    const html = renderToStaticMarkup(
      <AlertWebhookCard
        request={null}
        setNotice={() => {}}
        loading=""
        initialConfig={{
          enabled: true,
          url_set: true,
          url_host: 'hooks.slack.com',
          format: 'slack',
          endpoints_enabled: true,
          events: ['disk_usage_high', 'ssl_expiring_soon', 'malware_detected'],
          all_events: [
            'service_down',
            'disk_usage_high',
            'ssl_expiring_soon',
            'malware_detected',
            'brute_force_spike',
            'backup_failed',
          ],
          cooldown_minutes: 30,
          thresholds: {
            disk_warn_percent: 85,
            disk_crit_percent: 95,
            ssl_expiry_days: 14,
            brute_force_bans_per_hour: 20,
          },
          history: [
            { timestamp: '2026-12-18T00:00:00Z', event: 'disk_usage_high', title: 'Disk 89%', status: 'delivered', delivered: 1 },
          ],
        }}
      />
    );

    expect(html).toContain('Proactive Alert Thresholds');
    expect(html).toContain('disk_usage_high');
    expect(html).toContain('ssl_expiring_soon');
    expect(html).toContain('brute_force_spike');
    expect(html).toContain('hooks.slack.com');
    expect(html).toContain('Recent alerts (1)');
  });
});
