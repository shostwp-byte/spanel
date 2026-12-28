import { describe, expect, it, vi } from 'vitest';
import fs from 'node:fs';
import path from 'node:path';
import { waitForBackgroundJob } from '../jobPolling.js';

describe('Round 27 Z6 — waitForBackgroundJob matches backend job_queue.py statuses', () => {
  it('resolves immediately when backend returns status="succeeded"', async () => {
    const req = vi
      .fn()
      .mockResolvedValueOnce({ id: 'j1', status: 'running', progress: 40 })
      .mockResolvedValueOnce({ id: 'j1', status: 'succeeded', progress: 100, message: 'PHP 8.3 installed' });

    const res = await waitForBackgroundJob(req, 'j1', { intervalMs: 0, maxAttempts: 10 });
    expect(res.ok).toBe(true);
    expect(res.timedOut).toBe(false);
    expect(res.job.status).toBe('succeeded');
    expect(req).toHaveBeenCalledTimes(2);
  });

  it('throws when backend returns status="failed" or status="cancelled"', async () => {
    const reqFail = vi.fn().mockResolvedValueOnce({ id: 'j2', status: 'failed', error: 'apt failed' });
    await expect(
      waitForBackgroundJob(reqFail, 'j2', { intervalMs: 0, maxAttempts: 5 }),
    ).rejects.toThrow('apt failed');

    const reqCancel = vi.fn().mockResolvedValueOnce({ id: 'j3', status: 'cancelled', message: 'Cancelled by admin' });
    await expect(
      waitForBackgroundJob(reqCancel, 'j3', { intervalMs: 0, maxAttempts: 5 }),
    ).rejects.toThrow('Cancelled by admin');
  });

  it('returns timedOut=true and ok=false (never falsely ok=true) when maxAttempts is exhausted', async () => {
    const reqSlow = vi.fn().mockResolvedValue({ id: 'j4', status: 'running', progress: 50 });
    const res = await waitForBackgroundJob(reqSlow, 'j4', { intervalMs: 0, maxAttempts: 3 });
    expect(res.ok).toBe(false);
    expect(res.timedOut).toBe(true);
    expect(reqSlow).toHaveBeenCalledTimes(3);
  });

  it('Z6 / P3-10 / P3-11 wiring checks in CustomBuild, PhpConfig, SiteWorkspace, and Migration', () => {
    const srcRoot = path.resolve(import.meta.dirname, '..', '..');
    const customBuild = fs.readFileSync(path.join(srcRoot, 'pages', 'CustomBuild.jsx'), 'utf8');
    const phpConfig = fs.readFileSync(path.join(srcRoot, 'pages', 'PhpConfig.jsx'), 'utf8');
    const siteWs = fs.readFileSync(path.join(srcRoot, 'pages', 'SiteWorkspace.jsx'), 'utf8');
    const migration = fs.readFileSync(path.join(srcRoot, 'pages', 'Migration.jsx'), 'utf8');

    expect(customBuild).toContain("from '../utils/jobPolling.js'");
    expect(phpConfig).toContain("from '../utils/jobPolling.js'");
    expect(siteWs).toContain("['wordpress', 'php', 'laravel'].includes(appType)");
    expect(migration).toContain('useExistingRemoteBackupDir ? (migrateForm.ftp_path');
  });
});
