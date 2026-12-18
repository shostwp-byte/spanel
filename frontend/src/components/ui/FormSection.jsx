import React from 'react';

export function FormSection({
  title,
  description,
  columns = 2,
  first = false,
  className = '',
  children,
}) {
  const safeCols = [1, 2, 3, 4].includes(columns) ? columns : 2;
  return (
    <div
      className={`sp-ui-form-section${first ? ' sp-ui-form-section--first' : ''}${className ? ` ${className}` : ''}`}
    >
      {(title || description) && (
        <div className="sp-ui-form-section-head">
          {title && <h4 className="sp-ui-form-section-title">{title}</h4>}
          {description && <p className="sp-ui-form-section-desc">{description}</p>}
        </div>
      )}
      <div className={`sp-ui-form-grid sp-ui-form-grid--${safeCols}`}>{children}</div>
    </div>
  );
}
