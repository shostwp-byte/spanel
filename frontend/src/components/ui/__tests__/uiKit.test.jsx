import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';

import {
  ConfirmDialog,
  DataTable,
  FormSection,
  Modal,
  PageHeader,
  SectionCard,
  StatusBadge,
  Tabs,
  isDialogConfirmDisabled,
  normalizeDialogRequest,
  resolveRowKey,
  validateDialogSubmission,
} from '../index.js';

describe('SPanel UI Primitives Kit', () => {
  it('normalizeDialogRequest handles string, options, tones, and requireText elevation', () => {
    const simple = normalizeDialogRequest('confirm', 'Proceed with sync?');
    expect(simple.mode).toBe('confirm');
    expect(simple.message).toBe('Proceed with sync?');
    expect(simple.tone).toBe('default');

    const autoDanger = normalizeDialogRequest('confirm', 'Delete this site?');
    expect(autoDanger.tone).toBe('danger');

    const autoWarning = normalizeDialogRequest('confirm', 'Restore default PHP 8.4 values?');
    expect(autoWarning.tone).toBe('warning');

    const dangerous = normalizeDialogRequest('confirm', {
      message: 'Delete domain forever',
      requireText: 'example.com',
    });
    expect(dangerous.tone).toBe('danger');
    expect(dangerous.requireText).toBe('example.com');

    const alertReq = normalizeDialogRequest('alert', 'Saved!');
    expect(alertReq.tone).toBe('info');

    const badTone = normalizeDialogRequest('prompt', { message: 'Rename', tone: 'purple' });
    expect(badTone.tone).toBe('default');
  });

  it('enforces requireText matching and custom prompt validation', () => {
    const destructive = normalizeDialogRequest('confirm', {
      message: 'Delete account?',
      requireText: 'customer1',
    });
    expect(isDialogConfirmDisabled(destructive, '')).toBe(true);
    expect(isDialogConfirmDisabled(destructive, 'customer')).toBe(true);
    expect(isDialogConfirmDisabled(destructive, ' customer1 ')).toBe(false);
    expect(validateDialogSubmission(destructive, 'wrong')).toContain('customer1');
    expect(validateDialogSubmission(destructive, 'customer1')).toBeNull();

    const promptReq = normalizeDialogRequest('prompt', {
      message: 'Enter port',
      validate: val => (/^\d+$/.test(val) ? null : 'Must be a number'),
    });
    expect(isDialogConfirmDisabled(promptReq, '')).toBe(false);
    expect(validateDialogSubmission(promptReq, 'abc')).toBe('Must be a number');
    expect(validateDialogSubmission(promptReq, '3000')).toBeNull();
  });

  it('ConfirmDialog renders confirm, requireText, prompt, and alert modes', () => {
    const confirmHtml = renderToStaticMarkup(
      <ConfirmDialog
        request={normalizeDialogRequest('confirm', {
          title: 'Delete website',
          message: 'Remove example.com?',
          requireText: 'example.com',
          confirmLabel: 'Delete',
          cancelLabel: 'Keep',
        })}
        onResolve={() => {}}
      />
    );
    expect(confirmHtml).toContain('role="dialog"');
    expect(confirmHtml).toContain('Delete website');
    expect(confirmHtml).toContain('<code>example.com</code>');
    expect(confirmHtml).toContain('sp-ui-btn--danger');
    expect(confirmHtml).toContain('disabled=""');
    expect(confirmHtml).toContain('Keep');

    const alertHtml = renderToStaticMarkup(
      <ConfirmDialog
        request={normalizeDialogRequest('alert', { title: 'Heads up', message: 'Done.' })}
        onResolve={() => {}}
      />
    );
    expect(alertHtml).toContain('Heads up');
    expect(alertHtml).not.toContain('sp-ui-btn--secondary');
  });

  it('Modal renders sizes, accessibility attributes, and nothing when closed', () => {
    expect(renderToStaticMarkup(<Modal open={false} title="Hidden">Body</Modal>)).toBe('');

    const html = renderToStaticMarkup(
      <Modal
        open
        size="lg"
        title="Edit SSL"
        subtitle="Manage certificate"
        onClose={() => {}}
        footer={<button type="button">Save</button>}
      >
        <p>Certificate form</p>
      </Modal>
    );
    expect(html).toContain('sp-ui-modal--lg');
    expect(html).toContain('aria-modal="true"');
    expect(html).toContain('Edit SSL');
    expect(html).toContain('Manage certificate');
    expect(html).toContain('sp-ui-modal-footer');

    const fallbackHtml = renderToStaticMarkup(
      <Modal open size="huge" title="Fallback">Body</Modal>
    );
    expect(fallbackHtml).toContain('sp-ui-modal--md');
  });

  it('Tabs renders accessible tablist with active state, counts, and disabled flag', () => {
    const html = renderToStaticMarkup(
      <Tabs
        ariaLabel="Domain sections"
        active="ssl"
        onChange={() => {}}
        items={[
          { id: 'overview', label: 'Overview' },
          { id: 'ssl', label: 'SSL', count: 2 },
          { id: 'logs', label: 'Logs', disabled: true },
        ]}
      />
    );
    expect(html).toContain('role="tablist"');
    expect(html).toContain('aria-selected="true"');
    expect(html).toContain('sp-ui-tab--active');
    expect(html).toContain('sp-ui-tab-count">2</span>');
    expect(html).toContain('disabled=""');
  });

  it('DataTable renders rows, alignment, numeric classes, custom render, and empty fallback', () => {
    expect(resolveRowKey({ id: 42 }, 0)).toBe(42);
    expect(resolveRowKey({ domain: 'a.vn' }, 0, 'domain')).toBe('a.vn');
    expect(resolveRowKey({ name: 'x' }, 3, (r, i) => `${r.name}-${i}`)).toBe('x-3');

    const emptyHtml = renderToStaticMarkup(
      <DataTable columns={[{ key: 'name', label: 'Name' }]} rows={[]} empty={<p>Nothing here</p>} />
    );
    expect(emptyHtml).toContain('Nothing here');

    const tableHtml = renderToStaticMarkup(
      <DataTable
        rowKey="domain"
        columns={[
          { key: 'domain', label: 'Domain' },
          { key: 'disk', label: 'Disk', align: 'right', numeric: true },
          { key: 'ssl', label: 'SSL', render: row => <StatusBadge tone="success">{row.ssl}</StatusBadge> },
        ]}
        rows={[{ domain: 'shost.vn', disk: '1.2 GB', ssl: 'SSL OK' }]}
        onRowClick={() => {}}
      />
    );
    expect(tableHtml).toContain('shost.vn');
    expect(tableHtml).toContain('sp-ui-cell--right sp-ui-cell--numeric');
    expect(tableHtml).toContain('sp-ui-badge--success');
    expect(tableHtml).toContain('sp-ui-row--clickable');
  });

  it('SectionCard, PageHeader, StatusBadge, and FormSection render cleanly', () => {
    const html = renderToStaticMarkup(
      <div>
        <PageHeader
          breadcrumb="Dashboard / Domains"
          title="Domains"
          subtitle="Manage hosted domains"
          badge={<StatusBadge tone="primary" dot>3 active</StatusBadge>}
          actions={<button type="button">Add New</button>}
        />
        <SectionCard title="Limits" subtitle="PHP tuning" compact footer={<span>Footer</span>}>
          <FormSection title="Core" description="Basic limits" columns={4} first>
            <span>Field</span>
          </FormSection>
        </SectionCard>
      </div>
    );
    expect(html).toContain('sp-ui-page-header');
    expect(html).toContain('sp-ui-badge--primary');
    expect(html).toContain('sp-ui-badge-dot');
    expect(html).toContain('sp-ui-card--compact');
    expect(html).toContain('sp-ui-form-section--first');
    expect(html).toContain('sp-ui-form-grid--4');
  });
});
