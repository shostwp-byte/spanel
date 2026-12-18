import React from 'react';

export const BADGE_TONES = ['neutral', 'primary', 'success', 'danger', 'warning', 'info'];

export function StatusBadge({
  tone = 'neutral',
  dot = false,
  icon = null,
  className = '',
  title,
  children,
}) {
  const safeTone = BADGE_TONES.includes(tone) ? tone : 'neutral';
  return (
    <span
      className={`sp-ui-badge sp-ui-badge--${safeTone}${className ? ` ${className}` : ''}`}
      title={title}
    >
      {dot && <span className="sp-ui-badge-dot" aria-hidden="true" />}
      {icon}
      <span>{children}</span>
    </span>
  );
}
