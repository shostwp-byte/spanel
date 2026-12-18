// Canonical SPA route table, role page allowlists, and deep-link URL parser
// supporting both standard pages (/website, /ssl, /php) and domain-scoped
// workspace URLs (/domains/:domain and /domains/:domain/:tab).

export const WORKSPACE_TABS = ['overview', 'files', 'ssl', 'databases', 'backups', 'security', 'logs'];

export const NAV_PARENT_PAGE = {
  'waf-site': 'waf',
  'malware-scan': 'malware',
  'panel-settings': 'settings',
  my_users: 'users',
  resellers: 'users',
  administrators: 'users',
  suspend: 'users',
  reseller_packages: 'packages',
  mail_spam: 'mail',
  site_workspace: 'websites',
};

export const PAGE_ROUTES = {
  dashboard: '/',
  websites: '/website',
  site_workspace: '/domains',
  subdomains: '/subdomains',
  applications: '/applications',
  ssl: '/ssl',
  databases: '/database',
  sftp: '/sftp',
  cron: '/cron',
  all_crons: '/all-crons',
  server_statistics: '/server-statistics',
  site_stats: '/site-stats',
  redirects: '/redirects',
  nginx_handlers: '/nginx-handlers',
  files: '/filemanager',
  backups: '/backups',
  users: '/users',
  my_users: '/my-users',
  suspend: '/suspend',
  resource_monitor: '/resource-monitor',
  move_users: '/move-users',
  message_templates: '/message-templates',
  change_passwords: '/change-passwords',
  resellers: '/resellers',
  reseller_packages: '/reseller-packages',
  administrators: '/administrators',
  settings: '/settings',
  'panel-settings': '/panel-settings',
  name_servers: '/name-servers',
  message_all: '/message-all',
  security: '/security',
  php: '/php',
  firewall: '/firewall',
  waf: '/waf',
  'waf-site': '/waf-site',
  'malware-scan': '/malware-scan',
  malware: '/malware',
  'access-logs': '/access-logs',
  updates: '/updates',
  services: '/services',
  custom_httpd: '/custom-httpd',
  custombuild: '/custombuild',
  maintenance: '/maintenance',
  server_tls: '/server-tls',
  brute_force: '/brute-force-monitor',
  process_monitor: '/process-monitor',
  addons: '/addons',
  mcp: '/ai-assistants',
  notifications: '/notifications',
  dns: '/dns',
  mail: '/email',
  mail_forwarders: '/mail-forwarders',
  mail_auto: '/mail-autoresponders',
  mail_spam: '/mail-spam',
  docker_manager: '/docker-manager',
  nodejs_manager: '/nodejs-manager',
  laravel_manager: '/laravel-manager',
  wordpress_manager: '/wordpress-manager',
  reseller_settings: '/reseller-settings',
  ipmanager: '/ipmanager',
  packages: '/packages',
  migration: '/migration',
  multi_server: '/multi-server',
  licensing: '/licensing',
};

export const ADMIN_ALLOWED_PAGES = new Set([
  'dashboard',
  'users',
  'my_users',
  'resource_monitor',
  'packages',
  'move_users',
  'message_templates',
  'change_passwords',
  'resellers',
  'reseller_packages',
  'administrators',
  'settings',
  'panel-settings',
  'custom_httpd',
  'dns',
  'ipmanager',
  'name_servers',
  'multi_server',
  'php',
  'server_tls',
  'notifications',
  'custombuild',
  'backups',
  'brute_force',
  'process_monitor',
  'mail',
  'services',
  'migration',
  'message_all',
  'reseller_settings',
  'access-logs',
  'maintenance',
  'all_crons',
  'server_statistics',
  'addons',
  'waf',
  'waf-site',
  'waf-logs',
  'malware',
  'malware-scan',
  'firewall',
  'applications',
  'mcp',
  'updates',
  'licensing',
  'security',
  'site_workspace',
]);

export const RESELLER_ALLOWED_PAGES = new Set([
  'dashboard',
  'users',
  'my_users',
  'suspend',
  'resource_monitor',
  'packages',
  'change_passwords',
  'reseller_settings',
  'backups',
  'migration',
  'ipmanager',
  'server_statistics',
  'access-logs',
  'waf',
  'waf-site',
  'waf-logs',
  'applications',
  'mcp',
  'security',
  'site_workspace',
]);

export const USER_ALLOWED_PAGES = new Set([
  'dashboard',
  'websites',
  'site_workspace',
  'subdomains',
  'dns',
  'ssl',
  'sftp',
  'databases',
  'redirects',
  'mail',
  'mail_forwarders',
  'mail_auto',
  'mail_spam',
  'applications',
  'docker_manager',
  'nodejs_manager',
  'laravel_manager',
  'wordpress_manager',
  'waf',
  'waf-site',
  'waf-logs',
  'cron',
  'backups',
  'security',
  'mcp',
  'nginx_handlers',
  'files',
  'access-logs',
  'site_stats',
]);

export const ROUTE_PAGES = new Map([
  ...Object.entries(PAGE_ROUTES).map(([pageName, path]) => [path, pageName]),
  ['/dashboard', 'dashboard'],
  ['/websites', 'websites'],
  ['/domains', 'websites'],
  ['/databases', 'databases'],
  ['/sftp-accounts', 'sftp'],
  ['/files', 'files'],
  ['/file-manager', 'files'],
  ['/website', 'websites'],
  ['/log-viewer', 'access-logs'],
  ['/api-token', 'panel-settings'],
  ['/api-tokens', 'panel-settings'],
  ['/apache-handlers', 'nginx_handlers'],
]);

export function isPageAllowedForRole(targetPage, role) {
  const normalizedPage = targetPage || 'dashboard';
  if (role === 'admin') return ADMIN_ALLOWED_PAGES.has(normalizedPage);
  if (role === 'reseller') return RESELLER_ALLOWED_PAGES.has(normalizedPage);
  return USER_ALLOWED_PAGES.has(normalizedPage);
}

export function parsePanelLocation(pathname, search = '') {
  const rawPath = String(pathname || '').replace(/^\/+|\/+$/g, '');
  const segments = rawPath ? rawPath.split('/').map(s => {
    try { return decodeURIComponent(s); } catch { return s; }
  }) : [];

  const params = new URLSearchParams(search || '');
  const siteId = params.get('site') || params.get('website_id') || '';

  // Deep-link: /domains/:domain or /domains/:domain/:tab
  if (segments.length >= 2 && segments[0].toLowerCase() === 'domains') {
    const domain = segments[1].trim().toLowerCase();
    const rawTab = (segments[2] || 'overview').trim().toLowerCase();
    const workspaceTab = WORKSPACE_TABS.includes(rawTab) ? rawTab : 'overview';
    if (domain) {
      return {
        page: 'site_workspace',
        workspaceDomain: domain,
        workspaceTab,
        siteId,
      };
    }
  }

  const normalized = `/${rawPath}`.toLowerCase();
  const page = ROUTE_PAGES.get(normalized) || 'dashboard';
  return {
    page,
    workspaceDomain: '',
    workspaceTab: 'overview',
    siteId,
  };
}

export function pageFromPathname(pathname) {
  return parsePanelLocation(pathname).page;
}

export function routeForPage(pageName, options = {}) {
  if (pageName === 'site_workspace' && options.domain) {
    const safeDomain = encodeURIComponent(String(options.domain).trim().toLowerCase());
    const tab = WORKSPACE_TABS.includes(options.tab) ? options.tab : 'overview';
    return tab === 'overview' ? `/domains/${safeDomain}` : `/domains/${safeDomain}/${tab}`;
  }
  return PAGE_ROUTES[pageName] || PAGE_ROUTES.dashboard;
}

export function buildPanelUrl(pageName, options = {}) {
  const basePath = routeForPage(pageName, options);
  if (options.siteId && pageName !== 'site_workspace') {
    const qs = new URLSearchParams();
    qs.set('site', String(options.siteId));
    return `${basePath}?${qs.toString()}`;
  }
  return basePath;
}
