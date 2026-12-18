import React from 'react';
import { isChunkLoadError, tryReloadOnceForChunkError } from '../components/shell/ChunkErrorBoundary.jsx';

export const lazyNamed = (loader, exportName) =>
  React.lazy(() =>
    loader()
      .then(mod => ({ default: mod[exportName] || mod.default }))
      .catch(err => {
        if (isChunkLoadError(err) && tryReloadOnceForChunkError()) {
          return new Promise(() => {});
        }
        throw err;
      })
  );

export const Migration = lazyNamed(() => import('../pages/Migration.jsx'), 'Migration');
export const Packages = lazyNamed(() => import('../pages/Packages.jsx'), 'Packages');
export const IpManager = lazyNamed(() => import('../pages/IpManager.jsx'), 'IpManager');
export const WordPressManagerPage = lazyNamed(() => import('../pages/WordPressManager.jsx'), 'WordPressManagerPage');
export const NodejsManagerPage = lazyNamed(() => import('../pages/NodejsManager.jsx'), 'NodejsManagerPage');
export const LaravelManagerPage = lazyNamed(() => import('../pages/LaravelManager.jsx'), 'LaravelManagerPage');
export const ResellerSettingsPage = lazyNamed(() => import('../pages/ResellerSettings.jsx'), 'ResellerSettingsPage');
export const UsersPage = lazyNamed(() => import('../pages/Users.jsx'), 'UsersPage');
export const MoveUsersPage = lazyNamed(() => import('../pages/MoveUsers.jsx'), 'MoveUsersPage');
export const ChangePasswords = lazyNamed(() => import('../pages/ChangePasswords.jsx'), 'ChangePasswords');
export const SettingsPage = lazyNamed(() => import('../pages/Settings.jsx'), 'SettingsPage');
export const FirewallPage = lazyNamed(() => import('../pages/Firewall.jsx'), 'FirewallPage');
export const SecurityPage = lazyNamed(() => import('../pages/Security.jsx'), 'SecurityPage');
export const UpdatesPage = lazyNamed(() => import('../pages/Updates.jsx'), 'UpdatesPage');
export const ServicesPage = lazyNamed(() => import('../pages/Services.jsx'), 'ServicesPage');
export const DatabasesPage = lazyNamed(() => import('../pages/Databases.jsx'), 'DatabasesPage');
export const BackupsPage = lazyNamed(() => import('../pages/Backups.jsx'), 'BackupsPage');
export const CronPage = lazyNamed(() => import('../pages/Cron.jsx'), 'CronPage');
export const PhpConfigPage = lazyNamed(() => import('../pages/PhpConfig.jsx'), 'PhpConfigPage');
export const SslPage = lazyNamed(() => import('../pages/Ssl.jsx'), 'SslPage');
export const FilesPage = lazyNamed(() => import('../pages/Files.jsx'), 'FilesPage');
export const SftpPage = lazyNamed(() => import('../pages/Sftp.jsx'), 'SftpPage');
export const ApplicationsPage = lazyNamed(() => import('../pages/Applications.jsx'), 'ApplicationsPage');
export const DnsPage = lazyNamed(() => import('../pages/Dns.jsx'), 'DnsPage');
export const MailPage = lazyNamed(() => import('../pages/Mail.jsx'), 'MailPage');
export const WebsitesPage = lazyNamed(() => import('../pages/Websites.jsx'), 'WebsitesPage');
export const SiteWorkspacePage = lazyNamed(() => import('../pages/SiteWorkspace.jsx'), 'SiteWorkspacePage');
export const ServerTlsPage = lazyNamed(() => import('../pages/ServerTls.jsx'), 'ServerTlsPage');
export const BruteForceMonitorPage = lazyNamed(() => import('../pages/BruteForceMonitor.jsx'), 'BruteForceMonitorPage');
export const ProcessMonitorPage = lazyNamed(() => import('../pages/ProcessMonitor.jsx'), 'ProcessMonitorPage');
export const NameServersPage = lazyNamed(() => import('../pages/NameServers.jsx'), 'NameServersPage');
export const MessageAllPage = lazyNamed(() => import('../pages/MessageAll.jsx'), 'MessageAllPage');
export const WafPage = lazyNamed(() => import('../pages/Waf.jsx'), 'WafPage');
export const MalwarePage = lazyNamed(() => import('../pages/Malware.jsx'), 'MalwarePage');
export const AddonsPage = lazyNamed(() => import('../pages/Addons.jsx'), 'AddonsPage');
export const MailForwardersPage = lazyNamed(() => import('../pages/MailForwarders.jsx'), 'MailForwardersPage');
export const MailAutorespondersPage = lazyNamed(() => import('../pages/MailAutoresponders.jsx'), 'MailAutorespondersPage');
export const McpPage = lazyNamed(() => import('../pages/Mcp.jsx'), 'McpPage');
export const MessageTemplates = lazyNamed(() => import('../pages/MessageTemplates.jsx'), 'default');
export const CustomHttpdPage = lazyNamed(() => import('../pages/CustomHttpd.jsx'), 'CustomHttpdPage');
export const CustomBuildPage = lazyNamed(() => import('../pages/CustomBuild.jsx'), 'CustomBuildPage');
export const MaintenancePage = lazyNamed(() => import('../pages/Maintenance.jsx'), 'MaintenancePage');
export const ServerStatisticsPage = lazyNamed(() => import('../pages/ServerStatistics.jsx'), 'ServerStatisticsPage');
export const RedirectsPage = lazyNamed(() => import('../pages/Redirects.jsx'), 'RedirectsPage');
export const NginxHandlersPage = lazyNamed(() => import('../pages/NginxHandlers.jsx'), 'NginxHandlersPage');
export const ResourceMonitorPage = lazyNamed(() => import('../pages/ResourceMonitor.jsx'), 'ResourceMonitorPage');
export const MultiServerPage = lazyNamed(() => import('../pages/MultiServer.jsx'), 'MultiServerPage');
export const LicensingPage = lazyNamed(() => import('../pages/Licensing.jsx'), 'LicensingPage');
