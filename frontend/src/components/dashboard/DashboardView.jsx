import React from 'react';
import {
  Activity,
  Archive,
  Boxes,
  Database,
  Lock,
  Plus,
  UserPlus,
  Users,
} from 'lucide-react';
import { t } from '../../i18n.js';
import { KpiStatsGrid } from './KpiStatsGrid.jsx';
import { TelemetryChart } from './TelemetryChart.jsx';
import { SideHealthPanel } from './SideHealthPanel.jsx';
import { PinnedShortcutsStrip } from './PinnedShortcutsStrip.jsx';
import { FeatureGroupsGrid } from './FeatureGroupsGrid.jsx';

export function DashboardView({
  currentUser,
  username,
  effectiveRole,
  isAdmin,
  isReseller,
  hostname,
  resourceUsage,
  telemetryHistory,
  dashSummary,
  websites,
  databases,
  packages,
  siteApps,
  navSections,
  panelSettings,
  pinnedKeys,
  showPinnedOnly,
  unimplementedKeys,
  storageLimitBytes,
  onSelectNav,
  onTogglePin,
  onClearPinnedFilter,
  onUnconfiguredTicket,
  onRefreshDashboard,
  onQuickAddDomain,
  onQuickAddDatabase,
}) {
  const displayName = currentUser?.username || username || 'admin';
  const roleLabelText = effectiveRole.charAt(0).toUpperCase() + effectiveRole.slice(1);

  let quickActions = [];
  if (isAdmin) {
    quickActions = [
      { key: 'users', icon: UserPlus, label: t('Show All Users'), primary: true, run: () => onSelectNav('users') },
      { key: 'resources', icon: Activity, label: t('Resource Monitor'), run: () => onSelectNav('resource_monitor') },
      { key: 'backups', icon: Archive, label: t('Backup and Restore'), run: () => onSelectNav('backups') },
    ];
  } else if (isReseller) {
    quickActions = [
      { key: 'users', icon: Users, label: t('List / Modify Users'), primary: true, run: () => onSelectNav('users') },
      { key: 'packages', icon: Boxes, label: t('Manage User Packages'), run: () => onSelectNav('packages') },
      { key: 'backups', icon: Archive, label: t('Backup and Restore'), run: () => onSelectNav('backups') },
    ];
  } else {
    quickActions = [
      { key: 'site', icon: Plus, label: t('Add Domain'), primary: true, run: onQuickAddDomain },
      { key: 'db', icon: Database, label: t('New database'), run: onQuickAddDatabase },
      { key: 'ssl', icon: Lock, label: t('Install SSL'), run: () => onSelectNav('ssl') },
    ];
  }

  const welcomeSub = isAdmin
    ? `${hostname || 'SPanel'} · ${t('Server infrastructure & administration')}`
    : isReseller
    ? `${hostname || 'SPanel'} · ${t('Manage client accounts & packages')}`
    : `${currentUser?.package_name ? `${currentUser.package_name} · ` : ''}${t('Manage domains, apps, SSL & databases')}`;

  return (
    <div className="sp2-dashboard">
      <section className="sp2-welcome-row">
        <div style={{ minWidth: 0 }}>
          <div className="sp2-welcome-title-row">
            <h2 className="sp2-welcome-title">
              {t('Welcome back,')} {displayName}
            </h2>
            <span className="sp2-role-pill">{roleLabelText}</span>
          </div>
          <p className="sp2-welcome-sub">{welcomeSub}</p>
        </div>

        <div className="sp2-quick-actions sp2-no-scrollbar">
          {quickActions.map(action => {
            const Icon = action.icon;
            return (
              <button
                type="button"
                key={action.key}
                className={`sp2-quick-btn${action.primary ? ' is-primary' : ''}`}
                onClick={action.run}
              >
                <Icon size={14} />
                <span>{action.label}</span>
              </button>
            );
          })}
        </div>
      </section>

      <KpiStatsGrid
        isAdmin={isAdmin}
        isReseller={isReseller}
        resourceUsage={resourceUsage}
        dashSummary={dashSummary}
        currentUser={currentUser}
        websites={websites}
        databases={databases}
        storageLimitBytes={storageLimitBytes}
      />

      <section className="sp2-telemetry-grid">
        <TelemetryChart
          isAdmin={isAdmin}
          isReseller={isReseller}
          telemetryHistory={telemetryHistory}
          dashSummary={dashSummary}
          currentUser={currentUser}
          websites={websites}
          databases={databases}
          storageLimitBytes={storageLimitBytes}
        />

        <SideHealthPanel
          isAdmin={isAdmin}
          isReseller={isReseller}
          dashSummary={dashSummary}
          packages={packages}
          websites={websites}
          siteApps={siteApps}
          onRefresh={onRefreshDashboard}
          onSelectNav={onSelectNav}
        />
      </section>

      <PinnedShortcutsStrip
        navSections={navSections}
        pinnedKeys={pinnedKeys}
        panelSettings={panelSettings}
        onSelectNav={onSelectNav}
      />

      <FeatureGroupsGrid
        effectiveRole={effectiveRole}
        navSections={navSections}
        pinnedKeys={pinnedKeys}
        showPinnedOnly={showPinnedOnly}
        panelSettings={panelSettings}
        unimplementedKeys={unimplementedKeys}
        onSelectNav={onSelectNav}
        onTogglePin={onTogglePin}
        onUnconfiguredTicket={onUnconfiguredTicket}
        onClearPinnedFilter={onClearPinnedFilter}
      />
    </div>
  );
}
