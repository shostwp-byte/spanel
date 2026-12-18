import React from 'react';
import { t } from '../../i18n.js';

export function resolveRowKey(row, index, rowKey) {
  if (typeof rowKey === 'function') return rowKey(row, index);
  if (typeof rowKey === 'string' && row && row[rowKey] !== undefined && row[rowKey] !== null) {
    return row[rowKey];
  }
  if (row && row.id !== undefined && row.id !== null) return row.id;
  return index;
}

export function DataTable({
  columns = [],
  rows = [],
  rowKey,
  empty = null,
  loading = false,
  onRowClick,
  className = '',
}) {
  if (!loading && (!rows || rows.length === 0)) {
    return empty || <p className="hint">{t('No items to display.')}</p>;
  }

  return (
    <div className={`sp-ui-table-wrap${className ? ` ${className}` : ''}`}>
      <table className="sp-ui-table">
        <thead>
          <tr>
            {columns.map(col => {
              const alignClass =
                col.align === 'right'
                  ? 'sp-ui-cell--right'
                  : col.align === 'center'
                    ? 'sp-ui-cell--center'
                    : '';
              return (
                <th
                  key={col.key}
                  className={alignClass || undefined}
                  style={col.width ? { width: col.width } : undefined}
                >
                  {col.label}
                </th>
              );
            })}
          </tr>
        </thead>
        <tbody>
          {rows.map((row, index) => (
            <tr
              key={resolveRowKey(row, index, rowKey)}
              className={onRowClick ? 'sp-ui-row--clickable' : undefined}
              onClick={onRowClick ? () => onRowClick(row, index) : undefined}
            >
              {columns.map(col => {
                const classes = [];
                if (col.align === 'right') classes.push('sp-ui-cell--right');
                if (col.align === 'center') classes.push('sp-ui-cell--center');
                if (col.numeric) classes.push('sp-ui-cell--numeric');
                return (
                  <td key={col.key} className={classes.length ? classes.join(' ') : undefined}>
                    {col.render ? col.render(row, index) : row?.[col.key] ?? '—'}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
