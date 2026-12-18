import React from 'react';
import { AlertCircle, Check, X } from 'lucide-react';
import { t } from '../../i18n.js';

export function WordPressIcon({ size = 14 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false" className="lucide">
      <circle cx="12" cy="12" r="9" fill="none" stroke="currentColor" strokeWidth="2" />
      <text x="12" y="16" textAnchor="middle" fontSize="11" fontWeight="700" fontFamily="Georgia, serif" fill="currentColor">W</text>
    </svg>
  );
}

export function LaravelIcon({ size = 14 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false" className="lucide">
      <rect x="3.5" y="3.5" width="17" height="17" rx="4.5" fill="none" stroke="currentColor" strokeWidth="2" />
      <text x="12" y="16" textAnchor="middle" fontSize="11" fontWeight="800" fontFamily="Georgia, serif" fill="currentColor">L</text>
    </svg>
  );
}

export function NodejsIcon({ size = 14 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false" className="lucide">
      <polygon points="12,2.5 20.2,7.25 20.2,16.75 12,21.5 3.8,16.75 3.8,7.25" fill="none" stroke="currentColor" strokeWidth="2" strokeLinejoin="round" />
      <text x="12" y="16" textAnchor="middle" fontSize="10.5" fontWeight="800" fontFamily="Georgia, serif" fill="currentColor">N</text>
    </svg>
  );
}

export function NotificationToast({ type, message, onClose }) {
  if (!message) return null;
  const isError = type === 'error';
  const Icon = isError ? AlertCircle : Check;
  return (
    <div className={`app-toast ${isError ? 'app-toast-error' : 'app-toast-success'}`} role={isError ? 'alert' : 'status'} aria-live={isError ? 'assertive' : 'polite'}>
      <Icon className="app-toast-icon" size={18} />
      <div className="app-toast-content">
        <strong>{isError ? t('Action failed') : t('Completed')}</strong>
        <span>{message}</span>
      </div>
      <button className="app-toast-close" onClick={onClose} aria-label={t('Dismiss notification')} title={t('Dismiss notification')}>
        <X size={16} />
      </button>
    </div>
  );
}
