import {
  Activity,
  Boxes,
  FolderOpen,
  Globe,
  Mail,
  MessageSquare,
  Server,
  Settings,
  Shield,
  Sparkles,
  Users,
  Wrench,
} from 'lucide-react';

export const TONE_KEYS = [
  'blue',
  'indigo',
  'emerald',
  'violet',
  'purple',
  'cyan',
  'amber',
  'orange',
  'rose',
  'pink',
  'slate',
];

export const NAV_GROUP_ICONS = {
  account_manager: Users,
  server_manager: Server,
  security_center: Shield,
  monitoring: Activity,
  admin_tools: Wrench,
  reseller_tools: Wrench,
  email_manager: Mail,
  application: Boxes,
  advanced_features: Settings,
  system_info: FolderOpen,
  extra_features: Sparkles,
  support: MessageSquare,
};

export const ROLE_HEADER_META = {
  admin: {
    title: 'Overview',
    subtitle: 'Server infrastructure & administration',
    sideTitle: 'System Services',
  },
  reseller: {
    title: 'Reseller',
    subtitle: 'Manage client accounts & packages',
    sideTitle: 'Reseller Quotas',
  },
  user: {
    title: 'Hosting',
    subtitle: 'Manage domains, apps, SSL & databases',
    sideTitle: 'Active Sites & Apps',
  },
};

/* Metadata enriching App.jsx's existing role/addon-gated navSections.
 * Descriptions are written in English and passed through t() at render time. */
export const NAV_ITEM_META = {
  // Account Manager (Admin & Reseller)
  users: {
    desc: 'List and manage all user accounts on this server',
    tone: 'blue',
  },
  my_users: {
    desc: 'Accounts managed directly under your administrator login',
    tone: 'indigo',
  },
  resource_monitor: {
    desc: 'Track CPU, RAM, and I/O consumption per account',
    tone: 'emerald',
  },
  packages: {
    desc: 'Configure reusable hosting resource packages for users',
    tone: 'violet',
  },
  move_users: {
    desc: 'Reassign user account ownership between resellers',
    tone: 'cyan',
  },
  message_templates: {
    desc: 'Customize automated customer email templates',
    tone: 'amber',
  },
  change_passwords: {
    desc: 'Quickly reset passwords for users or resellers',
    tone: 'rose',
  },
  resellers: {
    desc: 'Manage reseller accounts and delegated limits',
    tone: 'blue',
  },
  reseller_packages: {
    desc: 'Configure resource packages allocated to resellers',
    tone: 'purple',
  },
  administrators: {
    desc: 'Manage high-privilege panel administrator accounts',
    tone: 'slate',
  },
  suspend: {
    desc: 'Suspend or reactivate overdue customer accounts',
    tone: 'amber',
  },

  // Server Manager (Admin)
  settings: {
    desc: 'Configure core SPanel hostname, ports, and defaults',
    tone: 'indigo',
  },
  custom_httpd: {
    desc: 'Customize Nginx virtual host directives and server rules',
    tone: 'blue',
  },
  dns: {
    desc: 'Manage DNS zones and records across domains',
    tone: 'emerald',
  },
  ipmanager: {
    desc: 'Allocate and configure shared or dedicated IPv4/IPv6 addresses',
    tone: 'cyan',
  },
  name_servers: {
    desc: 'Configure default NS1/NS2 nameserver hostnames',
    tone: 'amber',
  },
  multi_server: {
    desc: 'Synchronize DNS zones and multi-server cluster peers',
    tone: 'violet',
  },
  php: {
    desc: 'Manage installed PHP versions, limits, and extensions',
    tone: 'purple',
  },
  server_tls: {
    desc: 'Manage TLS/SSL certificates for panel hostname & services',
    tone: 'emerald',
  },
  notifications: {
    desc: 'Configure Email/Telegram alert channels and thresholds',
    tone: 'indigo',
  },
  custombuild: {
    desc: 'Build, switch, and update server software stack components',
    tone: 'orange',
  },

  // Admin Tools & Reseller Tools
  backups: {
    desc: 'Schedule, create, and restore full or account backups',
    tone: 'emerald',
  },
  brute_force: {
    desc: 'Detect and block repeated authentication brute-force attempts',
    tone: 'rose',
  },
  process_monitor: {
    desc: 'Inspect live running server processes and resource load',
    tone: 'blue',
  },
  mail: {
    desc: 'Manage mail accounts, relays, queues, and anti-spam rules',
    tone: 'amber',
  },
  mail_forwarders: {
    desc: 'Forward incoming mailbox messages to external addresses',
    tone: 'cyan',
  },
  mail_auto: {
    desc: 'Configure automated vacation and out-of-office replies',
    tone: 'violet',
  },
  mail_spam: {
    desc: 'Adjust spam filtering thresholds and domain mail rules',
    tone: 'rose',
  },
  services: {
    desc: 'Check status and restart core web, database, and mail services',
    tone: 'indigo',
  },
  migration: {
    desc: 'Import accounts, websites, and databases from external panels',
    tone: 'cyan',
  },
  message_all: {
    desc: 'Broadcast system announcements to all panel accounts',
    tone: 'violet',
  },
  reseller_settings: {
    desc: 'Customize brand logo, accent color, and panel skin',
    tone: 'pink',
  },
  maintenance: {
    desc: 'Run system cleanup tasks and maintenance windows',
    tone: 'slate',
  },

  // System Info & Files
  'access-logs': {
    desc: 'Inspect web server access logs, PHP errors, and WAF events',
    tone: 'slate',
  },
  all_crons: {
    desc: 'Audit and control scheduled cron tasks across all users',
    tone: 'blue',
  },
  server_statistics: {
    desc: 'Review bandwidth, storage usage, and server uptime reports',
    tone: 'emerald',
  },
  files: {
    desc: 'Browse, upload, extract, and edit website files online',
    tone: 'amber',
  },
  site_stats: {
    desc: 'View traffic, bandwidth, and resource summary for your sites',
    tone: 'emerald',
  },

  // Extra Features
  addons: {
    desc: 'Install or remove optional SPanel server extensions',
    tone: 'violet',
  },
  waf: {
    desc: 'Protect websites against SQLi, XSS, and malicious bots',
    tone: 'orange',
  },
  malware: {
    desc: 'Scan websites and server files for malware threats',
    tone: 'emerald',
  },
  firewall: {
    desc: 'Manage server firewall ports, IP allowlists, and blocks',
    tone: 'rose',
  },
  applications: {
    desc: 'Deploy and manage Node.js, Python, and Docker applications',
    tone: 'blue',
  },
  mcp: {
    desc: 'Connect AI assistants securely through SPanel MCP tokens',
    tone: 'indigo',
  },

  // User Hosting & Applications
  websites: {
    desc: 'Add, configure, and manage primary and addon domains',
    tone: 'blue',
  },
  subdomains: {
    desc: 'Create and route subdomains for your hosted sites',
    tone: 'indigo',
  },
  ssl: {
    desc: 'Issue and renew free Let’s Encrypt SSL certificates',
    tone: 'emerald',
  },
  sftp: {
    desc: 'Create isolated SFTP/FTP accounts for file transfers',
    tone: 'amber',
  },
  databases: {
    desc: 'Create MySQL/MariaDB databases, users, and open phpMyAdmin',
    tone: 'cyan',
  },
  redirects: {
    desc: 'Configure HTTP 301/302 URL redirections for domains',
    tone: 'violet',
  },
  docker_manager: {
    desc: 'Manage Docker containers and Compose deployments',
    tone: 'blue',
  },
  nodejs_manager: {
    desc: 'Deploy and control Node.js runtimes and worker processes',
    tone: 'emerald',
  },
  laravel_manager: {
    desc: 'Manage Laravel Artisan commands, queues, and environment',
    tone: 'rose',
  },
  wordpress_manager: {
    desc: 'Install, harden, clone, and back up WordPress sites',
    tone: 'indigo',
  },
  cron: {
    desc: 'Schedule recurring background scripts and commands',
    tone: 'blue',
  },
  security: {
    desc: 'Protect your login with 2FA authenticator apps and passkeys',
    tone: 'violet',
  },
  nginx_handlers: {
    desc: 'Customize Nginx URL rewrite profiles, MIME types, and PHP handlers',
    tone: 'slate',
  },

  // Support
  create_ticket: {
    desc: 'Open your hosting provider’s external support portal',
    tone: 'slate',
  },
  updates: {
    desc: 'Check for and apply the latest SPanel releases safely',
    tone: 'indigo',
  },
  licensing: {
    desc: 'Review SPanel license status and server entitlements',
    tone: 'amber',
  },
};

export function getNavItemMeta(key) {
  return NAV_ITEM_META[key] || { desc: '', tone: 'indigo' };
}

export function getNavGroupIcon(sectionKey) {
  return NAV_GROUP_ICONS[sectionKey] || Globe;
}
