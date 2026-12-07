import React, { useEffect, useState } from 'react';
import { ExternalLink, Star } from 'lucide-react';
import { t } from '../../i18n.js';
import { getNavGroupIcon, getNavItemMeta } from '../shell/navMeta.js';

export function FeatureGroupsGrid({
  effectiveRole,
  navSections = [],
  pinnedKeys = [],
  showPinnedOnly = false,
  panelSettings,
  unimplementedKeys = [],
  onSelectNav,
  onTogglePin,
  onUnconfiguredTicket,
  onClearPinnedFilter,
}) {
  const [activeGroup, setActiveGroup] = useState('all');

  useEffect(() => {
    setActiveGroup('all');
  }, [effectiveRole]);

  const ticketUrl = (panelSettings?.ticket_url || '').trim();
  const ticketHref = ticketUrl ? (/^https?:\/\//i.test(ticketUrl) ? ticketUrl : `https://${ticketUrl}`) : '';

  const pills = [
    { key: 'all', label: t('All') },
    ...navSections.map(sec => ({ key: sec.key, label: t(sec.title) })),
  ];

  const groupsToRender = activeGroup === 'all'
    ? navSections
    : navSections.filter(sec => sec.key === activeGroup);

  const visibleGroups = groupsToRender
    .map(sec => {
      const items = (sec.items || []).filter(([key]) => !showPinnedOnly || pinnedKeys.includes(key));
      return { ...sec, items };
    })
    .filter(sec => sec.items.length > 0);

  return (
    <section className="sp2-features-section" aria-label={t('All Features')}>
      <div className="sp2-features-head">
        <div className="sp2-features-title-row">
          <h3 className="sp2-section-heading">{t('All Features')}</h3>
          {showPinnedOnly && (
            <button type="button" className="sp2-link-btn" onClick={onClearPinnedFilter}>
              {t('All')}
            </button>
          )}
        </div>
        <div className="sp2-pills-row sp2-no-scrollbar" role="tablist" aria-label={t('All Features')}>
          {pills.map(pill => (
            <button
              type="button"
              key={pill.key}
              role="tab"
              aria-selected={activeGroup === pill.key}
              className={`sp2-pill${activeGroup === pill.key ? ' is-active' : ''}`}
              onClick={() => setActiveGroup(pill.key)}
            >
              {pill.label}
            </button>
          ))}
        </div>
      </div>

      {visibleGroups.length === 0 ? (
        <div className="sp2-card sp2-empty-group-card">
          <p>{t('No shortcuts pinned for this role yet.')}</p>
          {showPinnedOnly && (
            <button type="button" className="sp2-sidebar-reset-btn" onClick={onClearPinnedFilter}>
              {t('All')}
            </button>
          )}
        </div>
      ) : (
        <div className="sp2-groups-stack">
          {visibleGroups.map(section => {
            const GroupIcon = getNavGroupIcon(section.key);
            return (
              <div className="sp2-card sp2-group-card" key={section.key}>
                <div className="sp2-group-head">
                  <div className="sp2-group-head-left">
                    <span className="sp2-group-icon-box">
                      <GroupIcon size={15} />
                    </span>
                    <h4 className="sp2-group-title">{t(section.title)}</h4>
                  </div>
                  <span className="sp2-group-count">{t('{n} item(s)', { n: section.items.length })}</span>
                </div>

                <div className="sp2-feature-grid">
                  {section.items.map(([key, label, Icon]) => {
                    const meta = getNavItemMeta(key);
                    const translatedLabel = t(label);
                    const translatedDesc = meta.desc ? t(meta.desc) : '';
                    const pinned = pinnedKeys.includes(key);
                    const isUnimplemented = unimplementedKeys.includes(key);

                    if (key === 'create_ticket') {
                      if (ticketHref) {
                        return (
                          <a
                            key={key}
                            href={ticketHref}
                            target="_blank"
                            rel="noopener noreferrer"
                            className="sp2-feature-card"
                            style={{ textDecoration: 'none' }}
                            title={ticketHref}
                          >
                            <div className="sp2-feature-card-top">
                              <span className={`sp2-feature-icon-box sp2-tone-${meta.tone}`}>
                                <Icon size={18} />
                              </span>
                              <ExternalLink size={13} style={{ color: 'var(--sp2-text-muted)' }} />
                            </div>
                            <div className="sp2-feature-card-text">
                              <div className="sp2-feature-title">{translatedLabel}</div>
                              {translatedDesc && <p className="sp2-feature-desc">{translatedDesc}</p>}
                            </div>
                          </a>
                        );
                      }

                      return (
                        <button
                          type="button"
                          key={key}
                          className="sp2-feature-card is-disabled"
                          onClick={onUnconfiguredTicket}
                          title={t('Support Ticket URL is not configured. Administrators can set it in Settings.')}
                        >
                          <div className="sp2-feature-card-top">
                            <span className={`sp2-feature-icon-box sp2-tone-${meta.tone}`}>
                              <Icon size={18} />
                            </span>
                          </div>
                          <div className="sp2-feature-card-text">
                            <div className="sp2-feature-title">{translatedLabel}</div>
                            {translatedDesc && <p className="sp2-feature-desc">{translatedDesc}</p>}
                          </div>
                        </button>
                      );
                    }

                    return (
                      <div
                        key={key}
                        role="button"
                        tabIndex={0}
                        className={`sp2-feature-card${isUnimplemented ? ' is-disabled' : ''}`}
                        onClick={() => onSelectNav(key)}
                        onKeyDown={e => {
                          if (e.target !== e.currentTarget) return;
                          if (e.key === 'Enter' || e.key === ' ') {
                            e.preventDefault();
                            onSelectNav(key);
                          }
                        }}
                        title={isUnimplemented ? t('Coming soon') : translatedLabel}
                      >
                        <div className="sp2-feature-card-top">
                          <span className={`sp2-feature-icon-box sp2-tone-${meta.tone}`}>
                            <Icon size={18} />
                          </span>
                          {!isUnimplemented && (
                            <button
                              type="button"
                              className={`sp2-card-pin-btn${pinned ? ' is-pinned' : ''}`}
                              onClick={e => {
                                e.stopPropagation();
                                onTogglePin(key, translatedLabel);
                              }}
                              title={pinned ? t('Unpin shortcut') : t('Pin shortcut')}
                              aria-label={pinned ? t('Unpin shortcut') : t('Pin shortcut')}
                              aria-pressed={pinned}
                            >
                              <Star size={14} fill={pinned ? 'currentColor' : 'none'} />
                            </button>
                          )}
                        </div>
                        <div className="sp2-feature-card-text">
                          <div className="sp2-feature-title">{translatedLabel}</div>
                          {translatedDesc && <p className="sp2-feature-desc">{translatedDesc}</p>}
                        </div>
                      </div>
                    );
                  })}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
