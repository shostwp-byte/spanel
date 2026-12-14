import React, { useEffect, useMemo } from 'react';
import {
  ChevronDown,
  ChevronRight,
  ExternalLink,
  Heart,
  LayoutDashboard,
  PanelLeftClose,
  PanelLeftOpen,
  Search,
  Star,
  X,
} from 'lucide-react';
import { t } from '../../i18n.js';
import { getNavGroupIcon, getNavItemMeta } from './navMeta.js';
import { isSidebarEffectivelyCollapsed } from '../../utils/uiGuards.js';

export function SidebarShell({
  navSections,
  navPage,
  effectivePage,
  onSelectNav,
  onGoDashboard,
  panelSettings,
  brandInitials,
  appVersion,
  hostname,
  sidebarCollapsed,
  onToggleCollapse,
  drawerOpen,
  onCloseDrawer,
  expandedGroups = {},
  onToggleGroup,
  onExpandGroup,
  sidebarFilter,
  onFilterChange,
  pinnedKeys,
  showPinnedOnly,
  onToggleShowPinnedOnly,
  onOpenDonate,
  onUnconfiguredTicket,
  unimplementedKeys = [],
}) {
  const filterQuery = (sidebarFilter || '').trim().toLowerCase();
  const effectivelyCollapsed = isSidebarEffectivelyCollapsed({ sidebarCollapsed, drawerOpen });
  const hasCustomLogo = !!(panelSettings?.logo_url);
  const appName = panelSettings?.app_name || 'SPanel';
  const ticketUrl = (panelSettings?.ticket_url || '').trim();
  const ticketHref = ticketUrl ? (/^https?:\/\//i.test(ticketUrl) ? ticketUrl : `https://${ticketUrl}`) : '';

  const filteredSections = (navSections || [])
    .map(section => {
      const items = (section.items || []).filter(([key, label]) => {
        if (showPinnedOnly && !pinnedKeys.includes(key)) return false;
        if (!filterQuery) return true;
        const meta = getNavItemMeta(key);
        const translatedLabel = t(label).toLowerCase();
        const rawLabel = String(label || '').toLowerCase();
        const translatedDesc = t(meta.desc).toLowerCase();
        return (
          translatedLabel.includes(filterQuery) ||
          rawLabel.includes(filterQuery) ||
          translatedDesc.includes(filterQuery)
        );
      });
      return { ...section, items };
    })
    .filter(section => section.items.length > 0);

  const activeSectionKey = useMemo(() => {
    if (effectivePage === 'dashboard') return null;
    const found = (navSections || []).find(sec =>
      (sec.items || []).some(([key]) => key === navPage)
    );
    return found ? found.key : null;
  }, [navSections, navPage, effectivePage]);

  useEffect(() => {
    if (activeSectionKey && onExpandGroup) {
      onExpandGroup(activeSectionKey);
    }
  }, [activeSectionKey, onExpandGroup]);

  return (
    <>
      {drawerOpen && (
        <div
          className="sp2-drawer-backdrop"
          onClick={onCloseDrawer}
          aria-hidden="true"
        />
      )}

      <aside
        className={`sp2-sidebar${effectivelyCollapsed ? ' is-collapsed' : ''}${drawerOpen ? ' is-drawer-open' : ''}`}
        role="navigation"
        aria-label={t('Main navigation')}
      >
        <div className="sp2-sidebar-head">
          <button
            type="button"
            className="sp2-brand-btn"
            onClick={() => {
              onCloseDrawer();
              onGoDashboard();
            }}
            title={t('Overview')}
          >
            <span className={`sp2-brand-badge${hasCustomLogo ? ' has-logo' : ''}`}>
              {hasCustomLogo ? (
                <img src={panelSettings.logo_url} alt={appName} />
              ) : (
                <>
                  <span className="sp2-brand-initials">{brandInitials}</span>
                  <span className="sp2-brand-accent-bar" />
                </>
              )}
            </span>
            <span className="sp2-brand-meta sp2-sidebar-label">
              <span className="sp2-brand-title-row">
                <span className="sp2-brand-name" title={appName}>{appName}</span>
                {appVersion && appName.length <= 9 && <span className="sp2-version-pill">v{appVersion}</span>}
              </span>
              <span className="sp2-brand-sub-row">
                <span className="sp2-brand-sub">{t('Server Panel')}</span>
                {appVersion && appName.length > 9 && <span className="sp2-version-pill">v{appVersion}</span>}
              </span>
            </span>
          </button>

          <button
            type="button"
            className="sp2-icon-btn sp2-desktop-only"
            onClick={onToggleCollapse}
            title={sidebarCollapsed ? t('Expand sidebar') : t('Collapse sidebar')}
            aria-label={sidebarCollapsed ? t('Expand sidebar') : t('Collapse sidebar')}
          >
            {sidebarCollapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          </button>

          <button
            type="button"
            className="sp2-icon-btn sp2-drawer-only"
            onClick={onCloseDrawer}
            title={t('Close menu')}
            aria-label={t('Close menu')}
          >
            <X size={17} />
          </button>
        </div>

        <div className="sp2-sidebar-filter-wrap sp2-sidebar-label">
          <div className="sp2-sidebar-filter-box">
            <Search size={14} className="sp2-sidebar-filter-icon" />
            <input
              type="text"
              className="sp2-sidebar-filter-input"
              value={sidebarFilter}
              onChange={e => onFilterChange(e.target.value)}
              placeholder={t('Filter menu...')}
              aria-label={t('Filter menu...')}
            />
            {sidebarFilter && (
              <button
                type="button"
                className="sp2-filter-clear-btn"
                onClick={() => onFilterChange('')}
                aria-label={t('Clear search')}
                title={t('Clear search')}
              >
                <X size={12} />
              </button>
            )}
          </div>
        </div>

        <nav className="sp2-sidebar-nav sp2-thin-scroll">
          <button
            type="button"
            className={`sp2-nav-item sp2-nav-overview${effectivePage === 'dashboard' ? ' is-active' : ''}`}
            onClick={() => {
              onCloseDrawer();
              onGoDashboard();
            }}
            aria-current={effectivePage === 'dashboard' ? 'page' : undefined}
            title={t('Overview')}
          >
            <LayoutDashboard size={17} style={{ flexShrink: 0 }} />
            <span className="sp2-nav-item-label sp2-sidebar-label">{t('Overview')}</span>
          </button>

          {filteredSections.length === 0 ? (
            <div className="sp2-sidebar-empty sp2-sidebar-label">
              <p>{showPinnedOnly ? t('No shortcuts pinned for this role yet.') : t('No matching tools.')}</p>
              {(filterQuery || showPinnedOnly) && (
                <button
                  type="button"
                  className="sp2-sidebar-reset-btn"
                  onClick={() => {
                    if (filterQuery) onFilterChange('');
                    if (showPinnedOnly) onToggleShowPinnedOnly();
                  }}
                >
                  {t('All')}
                </button>
              )}
            </div>
          ) : (
            filteredSections.map(section => {
              const GroupIcon = getNavGroupIcon(section.key);
              const hasActiveChild =
                effectivePage !== 'dashboard' &&
                section.items.some(([key]) => navPage === key);
              const isExpanded =
                !effectivelyCollapsed &&
                (!!filterQuery || showPinnedOnly || !!expandedGroups[section.key]);

              return (
                <div className="sp2-nav-group" key={section.key}>
                  {section.title && (
                    <button
                      type="button"
                      className={`sp2-nav-group-btn${isExpanded ? ' is-expanded' : ''}${hasActiveChild ? ' has-active' : ''}`}
                      onClick={() => {
                        if (effectivelyCollapsed) {
                          onToggleCollapse();
                          if (onExpandGroup) onExpandGroup(section.key);
                          else onToggleGroup(section.key);
                        } else {
                          onToggleGroup(section.key);
                        }
                      }}
                      aria-expanded={isExpanded}
                      title={t(section.title)}
                    >
                      <GroupIcon size={16} className="sp2-nav-group-icon sp2-collapsed-only" />
                      <span className="sp2-nav-group-label sp2-sidebar-label">{t(section.title)}</span>
                      <span className="sp2-nav-group-chevron sp2-sidebar-label" aria-hidden="true">
                        {isExpanded ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                      </span>
                    </button>
                  )}

                  {isExpanded && (
                    <div className="sp2-nav-group-items">
                      {section.items.map(([key, label, Icon]) => {
                        const isUnimplemented = unimplementedKeys.includes(key);
                        const translated = t(label);

                        if (key === 'create_ticket') {
                          if (ticketHref) {
                            return (
                              <a
                                key={key}
                                href={ticketHref}
                                target="_blank"
                                rel="noopener noreferrer"
                                className="sp2-nav-item sp2-nav-subitem"
                                title={ticketHref}
                                onClick={onCloseDrawer}
                              >
                                <Icon size={15} style={{ flexShrink: 0 }} />
                                <span className="sp2-nav-item-label sp2-sidebar-label">{translated}</span>
                                <ExternalLink size={12} className="sp2-sidebar-label" style={{ opacity: 0.55, flexShrink: 0 }} />
                              </a>
                            );
                          }
                          return (
                            <button
                              key={key}
                              type="button"
                              className="sp2-nav-item sp2-nav-subitem is-disabled"
                              onClick={() => {
                                onCloseDrawer();
                                onUnconfiguredTicket();
                              }}
                              title={t('Support Ticket URL is not configured. Administrators can set it in Settings.')}
                            >
                              <Icon size={15} style={{ flexShrink: 0 }} />
                              <span className="sp2-nav-item-label sp2-sidebar-label">{translated}</span>
                            </button>
                          );
                        }

                        const active = navPage === key && effectivePage !== 'dashboard';
                        return (
                          <button
                            key={key}
                            type="button"
                            className={`sp2-nav-item sp2-nav-subitem${active ? ' is-active' : ''}${isUnimplemented ? ' is-disabled' : ''}`}
                            onClick={() => {
                              onCloseDrawer();
                              onSelectNav(key);
                            }}
                            aria-current={active ? 'page' : undefined}
                            title={isUnimplemented ? t('Coming soon') : translated}
                          >
                            <Icon size={15} style={{ flexShrink: 0 }} />
                            <span className="sp2-nav-item-label sp2-sidebar-label">{translated}</span>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })
          )}
        </nav>

        <div className="sp2-sidebar-footer">
          <div className="sp2-host-indicator sp2-sidebar-label" title={hostname}>
            <span className="sp2-online-dot" />
            <span>{hostname || 'spanel'}</span>
          </div>

          <div className="sp2-sidebar-footer-actions">
            <button
              type="button"
              className={`sp2-footer-pill-btn sp2-pin-filter-btn${showPinnedOnly ? ' is-active' : ''}`}
              onClick={onToggleShowPinnedOnly}
              title={t('Show pinned items only')}
              aria-label={t('Show pinned items only')}
              aria-pressed={showPinnedOnly}
            >
              <Star size={14} fill={showPinnedOnly ? 'currentColor' : 'none'} />
            </button>
            <button
              type="button"
              className="sp2-footer-pill-btn sp2-donate-pill-btn"
              onClick={() => {
                onCloseDrawer();
                onOpenDonate();
              }}
              title={t('Donate to SPanel')}
              aria-label={t('Donate to SPanel')}
            >
              <Heart size={15} />
            </button>
          </div>
        </div>
      </aside>
    </>
  );
}
