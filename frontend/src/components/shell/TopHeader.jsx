import React, { useEffect, useMemo, useRef, useState } from 'react';
import {
  Activity,
  ArrowRightLeft,
  Bell,
  CheckCircle,
  ChevronDown,
  Heart,
  KeyRound,
  LockKeyhole,
  LogOut,
  Menu,
  Moon,
  Search,
  Sun,
} from 'lucide-react';
import { t } from '../../i18n.js';
import { roleLabel } from '../../utils/helpers.js';

export function TopHeader({
  page,
  pageTitle,
  pageSubtitle,
  effectiveRole,
  canSwitchToAdmin,
  canSwitchToReseller,
  onSwitchRole,
  onOpenDrawer,
  onOpenCmdPalette,
  activeJobsCount = 0,
  onOpenTasks,
  systemNotifications = [],
  onSelectNotificationTarget,
  theme,
  onToggleTheme,
  language,
  onChangeLanguage,
  currentUser,
  username,
  accountLabel,
  isAdmin,
  isReseller,
  onOpenSecurity,
  onOpenChangePasswords,
  onExitImpersonation,
  onOpenDonate,
  onLogout,
}) {
  const [notifOpen, setNotifOpen] = useState(false);
  const [profileOpen, setProfileOpen] = useState(false);
  const [readKeys, setReadKeys] = useState(() => new Set());
  const notifRef = useRef(null);
  const profileRef = useRef(null);

  useEffect(() => {
    setNotifOpen(false);
    setProfileOpen(false);
  }, [page, effectiveRole]);

  useEffect(() => {
    if (!notifOpen && !profileOpen) return undefined;
    const onPointer = event => {
      if (notifOpen && notifRef.current && !notifRef.current.contains(event.target)) {
        setNotifOpen(false);
      }
      if (profileOpen && profileRef.current && !profileRef.current.contains(event.target)) {
        setProfileOpen(false);
      }
    };
    const onKey = event => {
      if (event.key === 'Escape') {
        setNotifOpen(false);
        setProfileOpen(false);
      }
    };
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [notifOpen, profileOpen]);

  const notifKey = item => `${item.category || ''}|${item.text || ''}`;

  const unreadCount = useMemo(
    () => systemNotifications.filter(item => !readKeys.has(notifKey(item))).length,
    [systemNotifications, readKeys]
  );

  const markAllRead = () => {
    setReadKeys(new Set(systemNotifications.map(notifKey)));
  };

  const nextLang = language === 'vi' ? 'en' : 'vi';
  const langLabel = nextLang === 'vi' ? 'Chuyển sang Tiếng Việt' : 'Switch to English';
  const isDark = theme === 'dark';
  const themeLabel = isDark ? t('Switch to light mode') : t('Switch to dark mode');
  const displayUser = currentUser?.username || username || 'user';
  const avatarLetter = displayUser.slice(0, 1).toUpperCase();
  const showRoleSwitcher = canSwitchToAdmin || canSwitchToReseller;

  const renderRoleButtons = extraClass => (
    <>
      {canSwitchToAdmin && (
        <button
          type="button"
          className={`sp2-role-btn${extraClass ? ` ${extraClass}` : ''}${effectiveRole === 'admin' ? ' is-active' : ''}`}
          onClick={() => onSwitchRole('admin')}
        >
          Admin
        </button>
      )}
      {canSwitchToReseller && (
        <button
          type="button"
          className={`sp2-role-btn${extraClass ? ` ${extraClass}` : ''}${effectiveRole === 'reseller' ? ' is-active' : ''}`}
          onClick={() => onSwitchRole('reseller')}
        >
          Reseller
        </button>
      )}
      <button
        type="button"
        className={`sp2-role-btn${extraClass ? ` ${extraClass}` : ''}${effectiveRole === 'user' ? ' is-active' : ''}`}
        onClick={() => onSwitchRole('user')}
      >
        User
      </button>
    </>
  );

  return (
    <>
      <header className="sp2-header">
        <div className="sp2-header-left">
          <button
            type="button"
            className="sp2-icon-btn sp2-drawer-only"
            onClick={onOpenDrawer}
            aria-label={t('Toggle navigation')}
            title={t('Toggle navigation')}
          >
            <Menu size={20} />
          </button>

          <div style={{ minWidth: 0 }}>
            <div className="sp2-header-title-row">
              <h1 className="sp2-header-title">{pageTitle}</h1>
              <span className="sp2-online-badge">{t('Online')}</span>
            </div>
            {pageSubtitle && <p className="sp2-header-subtitle">{pageSubtitle}</p>}
          </div>
        </div>

        {showRoleSwitcher && (
          <div
            className="sp2-role-switcher sp2-role-switcher-desktop"
            role="group"
            aria-label="Access Level Preview"
            title={t('UI View Level Preview (use Login As in Users list to manage a specific customer account)')}
          >
            {renderRoleButtons('')}
          </div>
        )}

        <div className="sp2-header-right">
          <button
            type="button"
            className="sp2-quick-jump-btn"
            onClick={onOpenCmdPalette}
            title={`${t('Quick Search & Command Palette')} (Ctrl+K)`}
            aria-label={t('Quick Search & Command Palette')}
          >
            <Search size={15} />
            <span className="sp2-quick-jump-label">{t('Quick Jump...')}</span>
            <kbd className="sp2-kbd sp2-quick-jump-kbd">Ctrl+K</kbd>
          </button>

          {onOpenTasks && (
            <button
              type="button"
              className="sp2-icon-btn"
              onClick={() => {
                setProfileOpen(false);
                setNotifOpen(false);
                onOpenTasks();
              }}
              title={t('Background Tasks')}
              aria-label={t('Background Tasks')}
            >
              <Activity size={16} />
              {activeJobsCount > 0 && <span className="sp2-notif-badge">{activeJobsCount}</span>}
            </button>
          )}

          <div className="sp2-popover-anchor" ref={notifRef}>
            <button
              type="button"
              className="sp2-icon-btn"
              onClick={() => {
                setProfileOpen(false);
                setNotifOpen(open => !open);
              }}
              title={t('Notifications')}
              aria-label={t('Notifications')}
              aria-expanded={notifOpen}
            >
              <Bell size={16} />
              {unreadCount > 0 && <span className="sp2-notif-badge">{unreadCount}</span>}
            </button>

            {notifOpen && (
              <div className="sp2-popover sp2-notif-popover" role="dialog" aria-label={t('System Notifications')}>
                <div className="sp2-popover-head">
                  <div className="sp2-popover-head-row">
                    <strong>{t('System Notifications')}</strong>
                    <span className={`sp2-role-level-chip is-${isAdmin ? 'admin' : isReseller ? 'reseller' : 'user'}`}>
                      {isAdmin ? t('Admin Level') : isReseller ? t('Reseller Level') : t('User Level')}
                    </span>
                  </div>
                  <div className="sp2-popover-sub-row">
                    <small>
                      {isAdmin
                        ? t('Server infrastructure, security & tenant alerts ({n})', { n: systemNotifications.length })
                        : isReseller
                        ? t('Customer accounts, quotas & reseller alerts ({n})', { n: systemNotifications.length })
                        : t('Your websites, SSL, quota & account alerts ({n})', { n: systemNotifications.length })}
                    </small>
                    {unreadCount > 0 && (
                      <button type="button" className="sp2-link-btn" onClick={markAllRead}>
                        {t('Mark all read')}
                      </button>
                    )}
                  </div>
                </div>

                {systemNotifications.length === 0 ? (
                  <div className="sp2-notif-empty">
                    <CheckCircle size={22} />
                    <span>
                      {isAdmin
                        ? t('All server systems & services are healthy.')
                        : isReseller
                        ? t('All managed customer accounts are healthy.')
                        : t('No new notifications for your account.')}
                    </span>
                  </div>
                ) : (
                  <div className="sp2-notif-list sp2-thin-scroll">
                    {systemNotifications.map(item => {
                      const Icon = item.icon;
                      const isUnread = !readKeys.has(notifKey(item));
                      const tone = item.tone === 'bad' ? 'bad' : item.tone === 'warn' ? 'warn' : 'info';
                      return (
                        <div className={`sp2-notif-item is-${tone}${isUnread ? ' is-unread' : ''}`} key={notifKey(item)}>
                          <span className="sp2-notif-item-icon">
                            <Icon size={15} />
                          </span>
                          <div className="sp2-notif-item-body">
                            {item.category && <span className="sp2-notif-cat">{item.category}</span>}
                            <p>{item.text}</p>
                          </div>
                          <button
                            type="button"
                            className="sp2-notif-action-btn"
                            onClick={() => {
                              setNotifOpen(false);
                              onSelectNotificationTarget(item.target);
                            }}
                          >
                            {item.action}
                          </button>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
            )}
          </div>

          <button
            type="button"
            className="sp2-lang-btn sp2-lang-desktop"
            onClick={() => onChangeLanguage(nextLang)}
            title={langLabel}
            aria-label={langLabel}
          >
            {language === 'vi' ? 'VI' : 'EN'}
          </button>

          <button
            type="button"
            className="sp2-icon-btn"
            onClick={onToggleTheme}
            title={themeLabel}
            aria-label={themeLabel}
            aria-pressed={isDark}
          >
            {isDark ? <Sun size={16} /> : <Moon size={16} />}
          </button>

          <div className="sp2-popover-anchor" ref={profileRef}>
            <button
              type="button"
              className="sp2-profile-trigger"
              onClick={() => {
                setNotifOpen(false);
                setProfileOpen(open => !open);
              }}
              aria-haspopup="menu"
              aria-expanded={profileOpen}
              title={t('Logged in as')}
            >
              <span className="sp2-profile-avatar" aria-hidden="true">{avatarLetter}</span>
              <span className="sp2-profile-name">{displayUser}</span>
              <ChevronDown size={14} className="sp2-profile-chevron" />
            </button>

            {profileOpen && (
              <div className="sp2-popover sp2-profile-popover" role="menu">
                <div className="sp2-profile-head">
                  <strong>{accountLabel}</strong>
                  <small>{currentUser?.email || t(roleLabel(currentUser?.role))}</small>
                </div>

                <div className="sp2-profile-lang-row">
                  <span>{t('Language')}</span>
                  <button
                    type="button"
                    className="sp2-lang-mini-btn"
                    onClick={() => onChangeLanguage(nextLang)}
                    title={langLabel}
                  >
                    {language === 'vi' ? 'VI' : 'EN'}
                  </button>
                </div>

                {currentUser?.impersonated && currentUser?.impersonated_by && (
                  <button
                    type="button"
                    role="menuitem"
                    className="sp2-profile-item"
                    onClick={() => {
                      setProfileOpen(false);
                      onExitImpersonation();
                    }}
                  >
                    <ArrowRightLeft size={14} />
                    <span>{t('Return to')} {currentUser.impersonated_by}</span>
                  </button>
                )}

                {(isAdmin || isReseller) && (
                  <button
                    type="button"
                    role="menuitem"
                    className="sp2-profile-item"
                    onClick={() => {
                      setProfileOpen(false);
                      onOpenChangePasswords();
                    }}
                  >
                    <KeyRound size={14} />
                    <span>{t('Change Passwords')}</span>
                  </button>
                )}

                <button
                  type="button"
                  role="menuitem"
                  className="sp2-profile-item"
                  onClick={() => {
                    setProfileOpen(false);
                    onOpenSecurity();
                  }}
                >
                  <LockKeyhole size={14} />
                  <span>{t('Account security')}</span>
                </button>

                <button
                  type="button"
                  role="menuitem"
                  className="sp2-profile-item"
                  onClick={() => {
                    setProfileOpen(false);
                    onOpenDonate();
                  }}
                >
                  <Heart size={14} style={{ color: 'var(--sp2-status-danger)' }} />
                  <span>{t('Donate to SPanel')}</span>
                </button>

                <button
                  type="button"
                  role="menuitem"
                  className="sp2-profile-item is-danger"
                  onClick={() => {
                    setProfileOpen(false);
                    onLogout();
                  }}
                >
                  <LogOut size={14} />
                  <span>{t('Logout')}</span>
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      {showRoleSwitcher && (
        <div className="sp2-role-strip-mobile" role="group" aria-label="Access Level Preview Mobile">
          <span className="sp2-role-strip-label">{t('Role:')}</span>
          <div className="sp2-role-switcher sp2-role-switcher-fill">
            {renderRoleButtons('sp2-role-btn-fill')}
          </div>
        </div>
      )}
    </>
  );
}
