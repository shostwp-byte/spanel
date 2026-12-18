import React from 'react';

export function Tabs({ items = [], active, onChange, ariaLabel, className = '' }) {
  return (
    <div
      className={`sp-ui-tabs${className ? ` ${className}` : ''}`}
      role="tablist"
      aria-label={ariaLabel}
    >
      {items.map(item => {
        const isActive = item.id === active;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={isActive}
            disabled={Boolean(item.disabled)}
            className={`sp-ui-tab${isActive ? ' sp-ui-tab--active' : ''}`}
            onClick={() => !item.disabled && onChange?.(item.id)}
          >
            {item.icon}
            <span>{item.label}</span>
            {item.count !== undefined && item.count !== null && (
              <span className="sp-ui-tab-count">{item.count}</span>
            )}
          </button>
        );
      })}
    </div>
  );
}
