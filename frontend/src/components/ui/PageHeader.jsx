import React from 'react';

export function PageHeader({
  title,
  subtitle,
  badge,
  breadcrumb,
  actions,
  className = '',
}) {
  return (
    <div className={`sp-ui-page-header${className ? ` ${className}` : ''}`}>
      <div className="sp-ui-page-header-main">
        {breadcrumb && <div className="sp-ui-page-breadcrumb">{breadcrumb}</div>}
        <div className="sp-ui-page-title-row">
          <h2 className="sp-ui-page-title">{title}</h2>
          {badge}
        </div>
        {subtitle && <p className="sp-ui-page-subtitle">{subtitle}</p>}
      </div>
      {actions && <div className="sp-ui-page-actions">{actions}</div>}
    </div>
  );
}
