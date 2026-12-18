import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';

vi.mock('../../contexts/AppContext.jsx', () => ({
  useAppContext: () => ({
    loading: '',
    setNotice: () => {},
    setError: () => {},
  }),
}));

import {
  DEFAULT_INSTALL_COMMAND,
  LicensingPage,
  buildPinnedInstallCommand,
} from '../Licensing.jsx';

describe('LicensingPage', () => {
  it('uses canonical main-branch install command and never references legacy 1.0.7', () => {
    expect(DEFAULT_INSTALL_COMMAND).toContain('refs/heads/main/install.sh');
    expect(DEFAULT_INSTALL_COMMAND).not.toContain('1.0.7');
  });

  it('builds version-pinned install command matching running node tag', () => {
    const cmd = buildPinnedInstallCommand('1.4.1');
    expect(cmd).toContain('refs/tags/v1.4.1/install.sh');
    expect(cmd).toContain('SPANEL_VERSION=v1.4.1');
    expect(buildPinnedInstallCommand('v1.4.2')).toContain('refs/tags/v1.4.2/install.sh');
    expect(buildPinnedInstallCommand('')).toBe(DEFAULT_INSTALL_COMMAND);
  });

  it('renders responsive licensing layout with install tabs and canonical command', () => {
    const html = renderToStaticMarkup(
      <LicensingPage request={async () => null} isAdmin={true} appVersion="1.4.1" />,
    );
    expect(html).toContain('licensing-cap-grid');
    expect(html).toContain('licensing-cmd-box');
    expect(html).toContain('refs/heads/main/install.sh');
    expect(html).toContain('v1.4.1');
    expect(html).not.toContain('1.0.7');
  });
});
