import React from 'react';
import { LayoutDashboard, LayoutGrid, Search, Star } from 'lucide-react';
import { t } from '../../i18n.js';

export function MobileBottomNav({
  effectivePage,
  drawerOpen,
  showPinnedOnly,
  onGoOverview,
  onOpenSearch,
  onTogglePinned,
  onOpenMenu,
}) {
  const overviewActive = effectivePage === 'dashboard' && !showPinnedOnly && !drawerOpen;
  const pinnedActive = showPinnedOnly && !drawerOpen;
  const menuActive = drawerOpen;

  return (
    <nav className="sp2-bottom-nav" aria-label={t('Main navigation')}>
      <button
        type="button"
        className={`sp2-bottom-nav-btn${overviewActive ? ' is-active' : ''}`}
        onClick={onGoOverview}
      >
        <LayoutDashboard size={18} />
        <span>{t('Overview')}</span>
      </button>

      <button
        type="button"
        className="sp2-bottom-nav-btn"
        onClick={onOpenSearch}
      >
        <Search size={18} />
        <span>{t('Search')}</span>
      </button>

      <button
        type="button"
        className={`sp2-bottom-nav-btn${pinnedActive ? ' is-active' : ''}`}
        onClick={onTogglePinned}
        aria-pressed={showPinnedOnly}
      >
        <Star size={18} fill={pinnedActive ? 'currentColor' : 'none'} />
        <span>{t('Pinned')}</span>
      </button>

      <button
        type="button"
        className={`sp2-bottom-nav-btn${menuActive ? ' is-active' : ''}`}
        onClick={onOpenMenu}
        aria-expanded={drawerOpen}
      >
        <LayoutGrid size={18} />
        <span>{t('Menu')}</span>
      </button>
    </nav>
  );
}
