import React from 'react';

export function SectionCard({
  title,
  subtitle,
  badge,
  actions,
  footer,
  compact = false,
  className = '',
  bodyClassName = '',
  children,
}) {
  const hasHeader = Boolean(title || subtitle || badge || actions);
  return (
    <section
      className={`sp-ui-card${compact ? ' sp-ui-card--compact' : ''}${className ? ` ${className}` : ''}`}
    >
      {hasHeader && (
        <header className="sp-ui-card-header">
          <div className="sp-ui-card-heading">
            {(title || badge) && (
              <div className="sp-ui-card-title-row">
                {title && <h3 className="sp-ui-card-title">{title}</h3>}
                {badge}
              </div>
            )}
            {subtitle && <p className="sp-ui-card-subtitle">{subtitle}</p>}
          </div>
          {actions && <div className="sp-ui-card-actions">{actions}</div>}
        </header>
      )}
      <div className={`sp-ui-card-body${bodyClassName ? ` ${bodyClassName}` : ''}`}>{children}</div>
      {footer && <footer className="sp-ui-card-footer">{footer}</footer>}
    </section>
  );
}
