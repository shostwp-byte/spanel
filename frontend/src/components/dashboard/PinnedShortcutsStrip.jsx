import React, { useMemo } from 'react';
import { Star } from 'lucide-react';
import { t } from '../../i18n.js';
import { getNavItemMeta } from '../shell/navMeta.js';

export function PinnedShortcutsStrip({
  navSections = [],
  pinnedKeys = [],
  panelSettings,
  onSelectNav,
}) {
  const ticketUrl = (panelSettings?.ticket_url || '').trim();

  const visiblePinned = useMemo(() => {
    const items = [];
    const seen = new Set();
    navSections.forEach(section => {
      (section.items || []).forEach(([key, label, Icon]) => {
        if (seen.has(key)) return;
        if (!pinnedKeys.includes(key)) return;
        if (key === 'create_ticket' && !ticketUrl) return;
        seen.add(key);
        items.push({ key, label, Icon, meta: getNavItemMeta(key) });
      });
    });
    return items;
  }, [navSections, pinnedKeys, ticketUrl]);

  return (
    <section id="pinned-section" className="sp2-card sp2-pinned-card" aria-label={t('Pinned Shortcuts')}>
      <div className="sp2-pinned-head">
        <div className="sp2-pinned-title-row">
          <Star size={15} className="sp2-pinned-star" fill="currentColor" />
          <h3 className="sp2-card-title">{t('Pinned Shortcuts')}</h3>
          <span className="sp2-count-chip">{visiblePinned.length}</span>
        </div>
        <span className="sp2-pinned-hint">{t('Click star icon to pin or unpin')}</span>
      </div>

      <div className="sp2-pinned-list sp2-no-scrollbar">
        {visiblePinned.length === 0 ? (
          <span className="sp2-pinned-empty">{t('No shortcuts pinned for this role yet.')}</span>
        ) : (
          visiblePinned.map(({ key, label, Icon, meta }) => (
            <button
              type="button"
              key={key}
              className={`sp2-pinned-chip sp2-tone-${meta.tone}`}
              onClick={() => onSelectNav(key)}
            >
              <Icon size={14} style={{ flexShrink: 0 }} />
              <span>{t(label)}</span>
            </button>
          ))
        )}
      </div>
    </section>
  );
}
