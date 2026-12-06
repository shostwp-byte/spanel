import React from 'react';
import { Eye, ShieldCheck } from 'lucide-react';
import { t } from '../../i18n.js';
import { roleLabel } from '../../utils/helpers.js';

export function ShellBanners({
  currentUser,
  actualRole,
  effectiveRole,
  onExitImpersonation,
  onReturnActualRole,
}) {
  if (currentUser?.impersonated && currentUser?.impersonated_by) {
    return (
      <div className="sp2-banner sp2-banner-impersonate" role="status">
        <div className="sp2-banner-text">
          <Eye size={14} style={{ flexShrink: 0 }} />
          <span>
            {t('You are currently logged in as')}{' '}
            <strong>{currentUser.username}</strong> ({t(roleLabel(actualRole))}).
          </span>
        </div>
        <button type="button" className="sp2-banner-return" onClick={onExitImpersonation}>
          <ShieldCheck size={13} />
          <span>{t('Return to')} {currentUser.impersonated_by}</span>
        </button>
      </div>
    );
  }

  if (effectiveRole !== actualRole) {
    return (
      <div className="sp2-banner sp2-banner-preview" role="status">
        <div className="sp2-banner-text">
          <Eye size={14} style={{ flexShrink: 0 }} />
          <span>
            {t('UI Preview Mode: You are currently viewing the panel interface as')}{' '}
            <strong>{effectiveRole.toUpperCase()}</strong>
          </span>
        </div>
        <button type="button" className="sp2-banner-return" onClick={onReturnActualRole}>
          <ShieldCheck size={13} />
          <span>{actualRole === 'admin' ? t('Return to Admin') : `${t('Return to')} ${actualRole.toUpperCase()}`}</span>
        </button>
      </div>
    );
  }

  return null;
}
