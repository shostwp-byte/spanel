import React, { useEffect, useState } from 'react';
import { Activity, CheckCircle2, ChevronDown, ChevronUp, Clock, RefreshCw, Trash2, X, XCircle } from 'lucide-react';
import { t } from '../../i18n.js';
import { StatusBadge } from '../ui/StatusBadge.jsx';

export function jobStatusTone(status) {
  if (status === 'succeeded') return 'success';
  if (status === 'failed') return 'danger';
  if (status === 'running') return 'primary';
  if (status === 'queued') return 'warning';
  if (status === 'cancelled') return 'neutral';
  return 'neutral';
}

export function jobStatusLabel(status) {
  if (status === 'succeeded') return t('Completed');
  if (status === 'failed') return t('Failed');
  if (status === 'running') return t('Running');
  if (status === 'queued') return t('Queued');
  if (status === 'cancelled') return t('Cancelled');
  return String(status || '');
}

export function TaskDrawer({
  open,
  onClose,
  jobs = [],
  loading = false,
  onRefresh,
  onDismiss,
}) {
  const [expandedId, setExpandedId] = useState(null);

  useEffect(() => {
    if (!open) return undefined;
    const onKey = event => {
      if (event.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div
      className="sp-ui-drawer-overlay"
      role="presentation"
      onMouseDown={e => {
        if (e.target === e.currentTarget) onClose?.();
      }}
    >
      <aside className="sp-ui-drawer" role="dialog" aria-modal="true" aria-label={t('Background Tasks')}>
        <header className="sp-ui-drawer-head">
          <div className="sp-ui-inline-row">
            <Activity size={17} />
            <h3>{t('Background Tasks')}</h3>
          </div>
          <div className="sp-ui-inline-row">
            {onRefresh && (
              <button
                type="button"
                className="sp-ui-modal-close"
                onClick={onRefresh}
                disabled={loading}
                aria-label={t('Refresh')}
                title={t('Refresh')}
              >
                <RefreshCw size={15} className={loading ? 'spin' : undefined} />
              </button>
            )}
            <button
              type="button"
              className="sp-ui-modal-close"
              onClick={onClose}
              aria-label={t('Close')}
            >
              <X size={16} />
            </button>
          </div>
        </header>

        <div className="sp-ui-drawer-body">
          {jobs.length === 0 ? (
            <div className="sp-ui-drawer-empty">
              <Clock size={22} />
              <p>{t('No active or recent background tasks.')}</p>
            </div>
          ) : (
            <div className="sp-ui-stack-sm">
              {jobs.map(job => {
                const isActive = job.status === 'running' || job.status === 'queued';
                const hasLogs = Array.isArray(job.logs) && job.logs.length > 0;
                const isExpanded = expandedId === job.id;
                const pct = Math.max(0, Math.min(100, Number(job.progress || 0)));
                return (
                  <div key={job.id} className="sp-ui-task-item">
                    <div className="sp-ui-kv-row">
                      <strong className="sp-ui-task-title">{job.title}</strong>
                      <StatusBadge tone={jobStatusTone(job.status)} dot={isActive}>
                        {jobStatusLabel(job.status)}
                      </StatusBadge>
                    </div>
                    {job.message && <p className="sp-ui-task-msg">{job.message}</p>}
                    <div className="sp-ui-task-bar" aria-label={`${pct}%`}>
                      <div
                        className={`sp-ui-task-bar-fill sp-ui-task-bar-fill--${jobStatusTone(job.status)}`}
                        style={{ width: `${pct}%` }}
                      />
                    </div>
                    <div className="sp-ui-kv-row sp-ui-task-meta">
                      <span>
                        {job.status === 'succeeded' && <CheckCircle2 size={12} />}
                        {job.status === 'failed' && <XCircle size={12} />}
                        {' '}{pct}%
                      </span>
                      <div className="sp-ui-inline-row">
                        {hasLogs && (
                          <button
                            type="button"
                            className="sp-ui-link-mini"
                            onClick={() => setExpandedId(isExpanded ? null : job.id)}
                          >
                            {isExpanded ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
                            <span>{t('Logs')} ({job.logs.length})</span>
                          </button>
                        )}
                        {!isActive && onDismiss && (
                          <button
                            type="button"
                            className="sp-ui-link-mini sp-ui-danger-text"
                            onClick={() => onDismiss(job.id)}
                            aria-label={t('Dismiss task')}
                            title={t('Dismiss task')}
                          >
                            <Trash2 size={13} />
                          </button>
                        )}
                      </div>
                    </div>
                    {isExpanded && hasLogs && (
                      <pre className="sp-ui-task-logs">{job.logs.join('\n')}</pre>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </aside>
    </div>
  );
}
