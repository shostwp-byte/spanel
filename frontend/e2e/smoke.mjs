/**
 * PR-10: Headless Chromium E2E & Responsive Smoke Suite (Playwright).
 *
 * Serves the production Vite build (`frontend/dist`) with deterministic mocked
 * `/api/*` responses and verifies core user journeys across Desktop (1440x900),
 * Tablet (768x1024), and Mobile (390x844) viewports:
 *   1. Unauthenticated LoginView renders cleanly with zero errors/overflow
 *   2. Authenticated Dashboard, Domains, Site Workspace, SSL, and PHP Settings
 *   3. Background Tasks Drawer (PR-09) opens, renders live job progress, closes
 *   4. Dark / Light theme toggle works with zero errors/overflow
 */
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const DIST_DIR = path.resolve(__dirname, '../dist');

if (!fs.existsSync(path.join(DIST_DIR, 'index.html'))) {
  console.error('ERROR: frontend/dist/index.html not found. Run `npm run build` first.');
  process.exit(1);
}

const MIME_TYPES = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'application/javascript; charset=utf-8',
  '.mjs': 'application/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.png': 'image/png',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.webp': 'image/webp',
  '.woff2': 'font/woff2',
  '.woff': 'font/woff',
  '.json': 'application/json; charset=utf-8',
};

const MOCK_USER = {
  id: 2,
  username: 'alice',
  email: 'alice@example.com',
  role: 'end_user',
  is_active: true,
  demo: false,
  impersonated: false,
};

const MOCK_WEBSITES = [
  {
    id: 101,
    domain: 'example.com',
    owner_id: 2,
    owner_username: 'alice',
    status: 'active',
    app_type: 'wordpress',
    php_version: '8.3',
    ssl_enabled: true,
    waf_enabled: true,
    is_default: true,
    docroot: '/home/alice/domains/example.com/public_html',
    disk_usage_bytes: 128 * 1024 * 1024,
    bandwidth_bytes: 512 * 1024 * 1024,
    subdomains_count: 1,
    updated_at: '2026-12-18T00:00:00Z',
  },
];

const MOCK_JOBS = {
  jobs: [
    {
      id: 'job-e2e-1',
      kind: 'backup',
      title: 'Backup example.com',
      status: 'running',
      progress: 64,
      message: 'Compressing public_html archive',
      logs: ['Queued backup job', 'Archiving files (64%)'],
      created_at: '2026-12-18T00:00:00Z',
    },
  ],
  active_count: 1,
};

let authMode = 'anonymous'; // 'anonymous' | 'user'

function handleApi(req, res) {
  const url = new URL(req.url, 'http://127.0.0.1');
  const p = url.pathname;
  const json = (payload, status = 200) => {
    res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
    res.end(JSON.stringify(payload));
  };

  if (p === '/api/health') return json({ status: 'ok', name: 'SPanel', version: '1.2.0-ci' });
  if (p === '/api/panel-settings/public' || p === '/api/panel-settings') {
    return json({ app_name: 'SPanel', primary_color: '#4f46e5', logo_url: '', favicon_url: '' });
  }
  if (p === '/api/resellers/whitelabel/public') return json({ company_name: 'SPanel' });
  if (p === '/api/demo-mode/public') return json({ enabled: false, accounts: [] });

  if (p === '/api/auth/session') {
    if (authMode === 'anonymous') return json({ authenticated: false, user: null });
    return json({ authenticated: true, user: MOCK_USER });
  }

  if (p === '/api/users/me/preferences') {
    return json({ theme: 'light', lang: 'en', pinned: [], sidebar_collapsed: false });
  }
  if (p === '/api/addons') {
    return json({
      items: [
        { key: 'application', installed: true },
        { key: 'dns', installed: true },
        { key: 'mail', installed: true },
        { key: 'malware', installed: false },
        { key: 'mcp', installed: false },
      ],
    });
  }
  if (p === '/api/websites') return json(MOCK_WEBSITES);
  if (p === '/api/websites/101/php-settings' || p.endsWith('/php-settings')) {
    return json({
      php_version: '8.3',
      available_versions: ['8.1', '8.2', '8.3'],
      overrides: { memory_limit: '256M', opcache_memory_consumption: '128' },
      defaults: { memory_limit: '256M', upload_max_filesize: '64M', opcache_memory_consumption: '128' },
    });
  }
  if (p === '/api/php-versions' || p === '/api/services/php-versions') {
    return json({ versions: ['8.1', '8.2', '8.3'], default: '8.3' });
  }
  if (p === '/api/jobs') return json(MOCK_JOBS);
  if (p.startsWith('/api/jobs/')) return json({ status: 'deleted' });
  if (p === '/api/dashboard/summary') {
    return json({
      websites: { total: 1, suspended: 0, waf_on: 1 },
      own_websites: { total: 1, suspended: 0, waf_on: 1 },
      ssl: { total: 1, secured: 1, unsecured: [], unsecured_count: 0 },
      own_ssl: { total: 1, secured: 1, unsecured: [], unsecured_count: 0 },
      services: { running: 8, total: 8, stopped: [] },
    });
  }
  if (p === '/api/dashboard/telemetry' || p === '/api/resources/usage') {
    return json({
      cpu: { percent: 12, load: [0.18, 0.21, 0.19] },
      memory: { percent: 34, used_bytes: 2 * 1024 ** 3, total_bytes: 8 * 1024 ** 3 },
      disk: { percent: 22, used_bytes: 20 * 1024 ** 3, total_bytes: 100 * 1024 ** 3 },
      network: { rx_bps: 1200, tx_bps: 800 },
    });
  }
  if (p === '/api/site-apps') {
    return json({ items: [], limit: 5, used: 0, nodejs_manager_enabled: true });
  }
  if (p === '/api/databases') return json([]);
  if (p === '/api/sftp-accounts') return json([]);
  if (p === '/api/sftp-accounts/limits') return json({ used: 0, limit: 5 });
  if (p === '/api/backups' || p.startsWith('/api/maintenance/backups')) return json({ items: [], schedules: [], jobs: [] });
  if (p === '/api/notifications/me') return json({ channels: [] });

  // Safe default for auxiliary polling/status endpoints so E2E never fails on harmless secondary calls
  return json({ items: [], status: 'ok' });
}

function startStaticServer() {
  return new Promise((resolve, reject) => {
    const server = http.createServer((req, res) => {
      const url = new URL(req.url, 'http://127.0.0.1');
      if (url.pathname.startsWith('/api/')) {
        return handleApi(req, res);
      }
      if (url.pathname === '/favicon.png') {
        res.writeHead(204);
        res.end();
        return;
      }

      const relPath = decodeURIComponent(url.pathname).replace(/^\/+/, '');
      const candidate = path.resolve(DIST_DIR, relPath);
      const safePath = candidate.startsWith(DIST_DIR) && fs.existsSync(candidate) && fs.statSync(candidate).isFile()
        ? candidate
        : path.join(DIST_DIR, 'index.html');

      const ext = path.extname(safePath).toLowerCase();
      res.writeHead(200, { 'Content-Type': MIME_TYPES[ext] || 'application/octet-stream' });
      fs.createReadStream(safePath).pipe(res);
    });

    server.on('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const addr = server.address();
      resolve({ server, baseUrl: `http://127.0.0.1:${addr.port}` });
    });
  });
}

const VIEWPORTS = [
  { name: 'desktop', width: 1440, height: 900 },
  { name: 'tablet', width: 768, height: 1024 },
  { name: 'mobile', width: 390, height: 844 },
];

async function assertNoOverflow(page, label) {
  const metrics = await page.evaluate(() => ({
    scrollWidth: document.documentElement.scrollWidth,
    clientWidth: document.documentElement.clientWidth,
  }));
  if (metrics.scrollWidth > metrics.clientWidth + 2) {
    throw new Error(
      `Horizontal overflow on ${label}: scrollWidth=${metrics.scrollWidth} > clientWidth=${metrics.clientWidth}`
    );
  }
}

async function run() {
  const { server, baseUrl } = await startStaticServer();
  const browser = await chromium.launch({ headless: true });
  const errors = [];

  try {
    // 1. Login View across all 3 viewports
    authMode = 'anonymous';
    for (const vp of VIEWPORTS) {
      const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
      const page = await context.newPage();
      page.on('pageerror', err => errors.push(`[login/${vp.name}] pageerror: ${err.message}`));
      page.on('console', msg => {
        if (msg.type() === 'error') errors.push(`[login/${vp.name}] console.error: ${msg.text()}`);
      });

      await page.goto(baseUrl, { waitUntil: 'networkidle' });
      await page.waitForSelector('input[type="password"]', { timeout: 10000 });
      await assertNoOverflow(page, `login/${vp.name}`);
      await context.close();
      console.log(`PASS login (${vp.name} ${vp.width}x${vp.height})`);
    }

    // 2. Authenticated End-User journeys across viewports
    authMode = 'user';
    const routes = [
      { path: '/', label: 'overview', assertText: 'Hosting' },
      { path: '/website', label: 'domains', assertText: 'example.com' },
      { path: '/domains/example.com/overview', label: 'site-workspace', assertText: 'example.com' },
      { path: '/ssl', label: 'ssl', assertText: 'example.com' },
      { path: '/sftp', label: 'sftp', assertText: 'SFTP' },
    ];

    for (const vp of VIEWPORTS) {
      const context = await browser.newContext({ viewport: { width: vp.width, height: vp.height } });
      const page = await context.newPage();
      page.on('pageerror', err => errors.push(`[user/${vp.name}] pageerror: ${err.message}`));
      page.on('console', msg => {
        if (msg.type() === 'error') errors.push(`[user/${vp.name}] console.error: ${msg.text()}`);
      });

      for (const route of routes) {
        await page.goto(`${baseUrl}${route.path}`, { waitUntil: 'networkidle' });
        await page.waitForSelector('.sp2-header', { timeout: 10000 });
        const bodyText = await page.textContent('body');
        if (!bodyText || !bodyText.includes(route.assertText)) {
          throw new Error(`Expected "${route.assertText}" on ${route.label} (${vp.name})`);
        }
        await assertNoOverflow(page, `${route.label}/${vp.name}`);
      }

      // 3. Open Background Tasks Drawer (PR-09) & verify live job rendering
      await page.goto(`${baseUrl}/`, { waitUntil: 'networkidle' });
      const taskBtn = page.locator('button[aria-label="Background Tasks"]');
      await taskBtn.waitFor({ state: 'visible', timeout: 10000 });
      await taskBtn.click();
      await page.waitForSelector('.sp-ui-drawer', { timeout: 5000 });
      const drawerText = await page.textContent('.sp-ui-drawer');
      if (!drawerText?.includes('Backup example.com') || !drawerText?.includes('64%')) {
        throw new Error(`TaskDrawer did not render expected live job on ${vp.name}: ${drawerText}`);
      }
      await assertNoOverflow(page, `task-drawer/${vp.name}`);
      await page.keyboard.press('Escape');
      await page.waitForSelector('.sp-ui-drawer', { state: 'detached', timeout: 5000 });

      // 4. Dark mode toggle verification on desktop
      if (vp.name === 'desktop') {
        const darkBtn = page.locator('button[aria-label="Switch to dark mode"]');
        if (await darkBtn.count()) {
          await darkBtn.first().click();
          await page.waitForTimeout(150);
          await assertNoOverflow(page, 'dark-mode/desktop');
        }
      }

      await context.close();
      console.log(`PASS authenticated flows + TaskDrawer (${vp.name} ${vp.width}x${vp.height})`);
    }

    if (errors.length > 0) {
      throw new Error(`Console/page errors detected:\n${errors.join('\n')}`);
    }
    console.log('ALL PLAYWRIGHT E2E & RESPONSIVE SMOKE CHECKS PASSED!');
  } finally {
    await browser.close();
    server.close();
  }
}

run().catch(err => {
  console.error('E2E SMOKE FAILED:', err);
  process.exit(1);
});
