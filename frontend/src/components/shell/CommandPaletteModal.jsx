import React, { useEffect, useRef } from 'react';
import { Globe, Search } from 'lucide-react';
import { t } from '../../i18n.js';

export function CommandPaletteModal({
  open,
  query,
  onQueryChange,
  activeIndex,
  onActiveIndexChange,
  items = [],
  onClose,
}) {
  const inputRef = useRef(null);

  useEffect(() => {
    if (!open) return undefined;
    const timer = window.setTimeout(() => {
      inputRef.current?.focus();
    }, 20);
    return () => window.clearTimeout(timer);
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="sp2-cmd-backdrop"
      onClick={onClose}
      role="presentation"
    >
      <div
        className="sp2-cmd-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('Quick Search & Command Palette')}
        onClick={e => e.stopPropagation()}
      >
        <div className="sp2-cmd-head">
          <Search size={18} className="sp2-cmd-search-icon" />
          <input
            ref={inputRef}
            type="text"
            className="sp2-cmd-input"
            value={query}
            onChange={e => {
              onQueryChange(e.target.value);
              onActiveIndexChange(0);
            }}
            onKeyDown={e => {
              if (e.key === 'ArrowDown') {
                e.preventDefault();
                onActiveIndexChange(Math.min(Math.max(items.length - 1, 0), activeIndex + 1));
              } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                onActiveIndexChange(Math.max(0, activeIndex - 1));
              } else if (e.key === 'Enter' && items[activeIndex]) {
                e.preventDefault();
                const chosen = items[activeIndex];
                onClose();
                chosen.run();
              } else if (e.key === 'Escape') {
                e.preventDefault();
                onClose();
              }
            }}
            placeholder={t('Type a domain, user, database, app, or panel tool...')}
          />
          <button
            type="button"
            className="sp2-cmd-esc-btn"
            onClick={onClose}
          >
            ESC
          </button>
        </div>

        <div className="sp2-cmd-results sp2-thin-scroll">
          {items.length === 0 ? (
            <div className="sp2-cmd-empty">
              {t('No matching domains, accounts, databases, or tools found.')}
            </div>
          ) : (
            items.map((item, idx) => {
              const ItemIcon = item.icon || Globe;
              const active = idx === activeIndex;
              return (
                <button
                  type="button"
                  key={item.id}
                  className={`sp2-cmd-item${active ? ' is-active' : ''}`}
                  onMouseEnter={() => onActiveIndexChange(idx)}
                  onClick={() => {
                    onClose();
                    item.run();
                  }}
                >
                  <span className="sp2-cmd-item-left">
                    <span className={`sp2-cmd-item-icon${active ? ' is-active' : ''}`}>
                      <ItemIcon size={15} />
                    </span>
                    <span className="sp2-cmd-item-text">
                      <span className="sp2-cmd-item-title">{item.title}</span>
                      {item.subtitle && (
                        <span className="sp2-cmd-item-sub">{item.subtitle}</span>
                      )}
                    </span>
                  </span>
                  <span className="sp2-cmd-item-cat">{item.category}</span>
                </button>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
