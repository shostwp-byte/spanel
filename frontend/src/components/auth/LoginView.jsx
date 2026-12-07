import React, { useEffect, useRef, useState } from 'react';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowLeft,
  ArrowRight,
  Eye,
  EyeOff,
  Fingerprint,
  KeyRound,
  Lock,
  LogIn,
  Moon,
  ShieldCheck,
  Sun,
  User,
  X,
} from 'lucide-react';
import { t } from '../../i18n.js';
import { PasswordResultBox } from '../PasswordField.jsx';

export function LoginView({
  bootstrapping = false,
  panelSettings = {},
  brandInitials = 'SP',
  appVersion = '',
  hostname = '',
  panelPort = 2222,
  theme = 'light',
  onToggleTheme,
  language = 'vi',
  onChangeLanguage,
  username = '',
  onUsernameChange,
  password = '',
  onPasswordChange,
  otpCode = '',
  onOtpCodeChange,
  rememberMe = false,
  onRememberMeChange,
  loading = '',
  errorMessage = '',
  onClearError,
  passkeyPrompt = null,
  needsTwoFactor = false,
  onUsePasskey,
  onSwitchToOtp,
  onCancelTwoFactor,
  onSubmitLogin,
  justChangedLoginCreds = null,
  onDismissChangedCreds,
  demoAccess = { enabled: false, accounts: [] },
  onDemoSignIn,
  notificationsNode = null,
}) {
  const [showPassword, setShowPassword] = useState(false);
  const [capsLockOn, setCapsLockOn] = useState(false);
  const [otpSlots, setOtpSlots] = useState(['', '', '', '', '', '']);
  const otpRefs = useRef([]);

  const appName = panelSettings?.app_name || 'SPanel';
  const hasCustomLogo = !!(panelSettings?.logo_url);
  const loginBgUrl = (panelSettings?.login_background_url || '').trim();
  const displayHost = hostname || (typeof window !== 'undefined' ? window.location.hostname : '') || 'spanel';
  const isHttps = typeof window !== 'undefined' && window.location.protocol === 'https:';
  const isDark = theme === 'dark';
  const nextLang = language === 'vi' ? 'en' : 'vi';
  const langLabel = nextLang === 'vi' ? 'Chuyển sang Tiếng Việt' : 'Switch to English';
  const themeLabel = isDark ? t('Switch to light mode') : t('Switch to dark mode');
  const currentYear = new Date().getFullYear();

  const otpComplete = otpSlots.every(d => d.length === 1);

  useEffect(() => {
    if (!needsTwoFactor || !otpCode) {
      setOtpSlots(['', '', '', '', '', '']);
    }
  }, [needsTwoFactor, otpCode]);

  useEffect(() => {
    if (needsTwoFactor) {
      const timer = window.setTimeout(() => {
        otpRefs.current[0]?.focus();
      }, 40);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [needsTwoFactor]);

  const handlePasswordKeyEvent = event => {
    if (typeof event.getModifierState === 'function') {
      setCapsLockOn(event.getModifierState('CapsLock'));
    }
  };

  const handleOtpDigitChange = (index, rawVal) => {
    const cleaned = String(rawVal || '').replace(/\D/g, '');
    const digit = cleaned ? cleaned.slice(-1) : '';
    const nextSlots = [...otpSlots];
    nextSlots[index] = digit;
    setOtpSlots(nextSlots);
    onOtpCodeChange(nextSlots.join(''));
    if (digit && index < 5) {
      otpRefs.current[index + 1]?.focus();
    }
  };

  const handleOtpKeyDown = (index, event) => {
    if (event.key === 'Backspace' && !otpSlots[index] && index > 0) {
      otpRefs.current[index - 1]?.focus();
    } else if (event.key === 'ArrowLeft' && index > 0) {
      otpRefs.current[index - 1]?.focus();
    } else if (event.key === 'ArrowRight' && index < 5) {
      otpRefs.current[index + 1]?.focus();
    }
  };

  const handleOtpPaste = event => {
    const text = (event.clipboardData?.getData('text') || '').replace(/\D/g, '').slice(0, 6);
    if (!text) return;
    event.preventDefault();
    const nextSlots = Array.from({ length: 6 }, (_, i) => text[i] || '');
    setOtpSlots(nextSlots);
    onOtpCodeChange(nextSlots.join(''));
    otpRefs.current[Math.min(5, text.length)]?.focus();
  };

  const handleFormSubmit = event => {
    event.preventDefault();
    if (loading) return;
    if (!needsTwoFactor && (!username || !password)) return;
    if (needsTwoFactor && !otpComplete) return;
    onSubmitLogin();
  };

  const brandPanelStyle = loginBgUrl
    ? {
        backgroundImage: `linear-gradient(155deg, rgba(15, 23, 42, 0.86) 0%, rgba(15, 23, 42, 0.78) 55%, rgba(30, 27, 75, 0.88) 100%), url(${loginBgUrl})`,
        backgroundSize: 'cover',
        backgroundPosition: 'center',
      }
    : undefined;

  const renderBrandMark = (large = false) => (
    <span className={`sp2-login-brand-badge${large ? ' is-lg' : ''}${hasCustomLogo ? ' has-logo' : ''}`}>
      {hasCustomLogo ? (
        <img src={panelSettings.logo_url} alt={appName} />
      ) : (
        <>
          <span className="sp2-login-brand-initials">{brandInitials}</span>
          <span className="sp2-login-brand-accent" />
        </>
      )}
    </span>
  );

  return (
    <div className="sp2-login-shell">
      {/* Compact Brand Header for Tablet & Mobile (< 1024px) */}
      <header className="sp2-login-compact-bar">
        <div className="sp2-login-compact-brand">
          {renderBrandMark(false)}
          <div className="sp2-login-compact-meta">
            <div className="sp2-login-compact-title-row">
              <span className="sp2-login-compact-name">{appName}</span>
              {appVersion && <span className="sp2-login-version-pill">v{appVersion}</span>}
            </div>
            <p className="sp2-login-compact-host">{displayHost}</p>
          </div>
        </div>

        <div className="sp2-login-util-actions">
          <button
            type="button"
            className="sp2-login-util-btn sp2-login-lang-btn"
            onClick={() => onChangeLanguage(nextLang)}
            title={langLabel}
            aria-label={langLabel}
          >
            {language === 'vi' ? 'VI' : 'EN'}
          </button>
          <button
            type="button"
            className="sp2-login-util-btn"
            onClick={onToggleTheme}
            title={themeLabel}
            aria-label={themeLabel}
            aria-pressed={isDark}
          >
            {isDark ? <Sun size={16} /> : <Moon size={16} />}
          </button>
        </div>
      </header>

      {/* Main Responsive Split Layout */}
      <div className="sp2-login-layout">
        {/* LEFT: Desktop Brand & Server Trust Panel */}
        <aside className="sp2-login-brand-panel" style={brandPanelStyle}>
          <div className="sp2-login-grid-dots" aria-hidden="true" />

          <div className="sp2-login-brand-top">
            <div className="sp2-login-brand-identity">
              {renderBrandMark(true)}
              <div style={{ minWidth: 0 }}>
                <div className="sp2-login-brand-name-row">
                  <span className="sp2-login-brand-title">{appName}</span>
                  {appVersion && <span className="sp2-login-brand-ver">v{appVersion}</span>}
                </div>
                <p className="sp2-login-brand-tagline">{t('Cloud Server Control Panel')}</p>
              </div>
            </div>

            <div className="sp2-login-node-pill">
              <span className="sp2-login-pulse-dot" />
              <span>{t('Node Online')}</span>
            </div>
          </div>

          <div className="sp2-login-hero">
            <div className="sp2-login-tls-pill">
              <Lock size={13} className="sp2-login-tls-icon" />
              <span>
                {displayHost}:{panelPort} • {isHttps ? 'TLS / HTTPS' : 'HTTP'}
              </span>
            </div>

            <h1 className="sp2-login-hero-title">
              {t('Modern server management, fast and secure by default.')}
            </h1>
            <p className="sp2-login-hero-desc">
              {t('Unified control over Admin, Reseller, and User hosting accounts with Docker, Node.js, WordPress Toolkit, and real-time WAF protection.')}
            </p>

            <div className="sp2-login-pillars">
              <div className="sp2-login-pillar">
                <div className="sp2-login-pillar-top">
                  <span className="sp2-login-pillar-icon is-indigo">
                    <ShieldCheck size={16} />
                  </span>
                  <span className="sp2-login-pillar-tag is-emerald">WAF + 2FA</span>
                </div>
                <p className="sp2-login-pillar-title">{t('Multi-layer Security')}</p>
                <p className="sp2-login-pillar-desc">
                  {t('Brute Force Monitor, Firewall & 2FA protection.')}
                </p>
              </div>

              <div className="sp2-login-pillar">
                <div className="sp2-login-pillar-top">
                  <span className="sp2-login-pillar-icon is-sky">
                    <Activity size={16} />
                  </span>
                  <span className="sp2-login-pillar-tag is-sky">Live</span>
                </div>
                <p className="sp2-login-pillar-title">{t('Real-time Telemetry')}</p>
                <p className="sp2-login-pillar-desc">
                  {t('Instant visibility into CPU, RAM, disk, and network load.')}
                </p>
              </div>
            </div>
          </div>

          <div className="sp2-login-brand-foot">
            <span className="sp2-login-mono">{displayHost}:{panelPort}</span>
            <span>© {currentYear} {appName}</span>
          </div>
        </aside>

        {/* RIGHT: Auth Form Panel */}
        <main className="sp2-login-auth-panel sp2-thin-scroll">
          {/* Desktop Top Utility Bar */}
          <div className="sp2-login-desktop-util">
            <div className="sp2-login-conn-status">
              <span className={`sp2-login-conn-dot${isHttps ? '' : ' is-warn'}`} />
              <span>{isHttps ? t('SSL Encrypted Connection') : t('Local Network Connection')}</span>
            </div>

            <div className="sp2-login-util-actions">
              <button
                type="button"
                className="sp2-login-util-btn sp2-login-lang-btn"
                onClick={() => onChangeLanguage(nextLang)}
                title={langLabel}
                aria-label={langLabel}
              >
                {language === 'vi' ? 'VI' : 'EN'}
              </button>
              <button
                type="button"
                className="sp2-login-util-btn"
                onClick={onToggleTheme}
                title={themeLabel}
                aria-label={themeLabel}
                aria-pressed={isDark}
              >
                {isDark ? <Sun size={16} /> : <Moon size={16} />}
              </button>
            </div>
          </div>

          {/* Center Auth Card */}
          <div className="sp2-login-card-wrap">
            <section className="sp2-login-card">
              {bootstrapping ? (
                <div className="sp2-login-boot">
                  {renderBrandMark(true)}
                  <h2 className="sp2-login-heading">{appName}</h2>
                  <p className="sp2-login-sub">{t('Loading…')}</p>
                </div>
              ) : needsTwoFactor ? (
                <div className="sp2-login-view">
                  <button
                    type="button"
                    className="sp2-login-back-btn"
                    onClick={onCancelTwoFactor}
                  >
                    <ArrowLeft size={14} />
                    <span>{t('Back to sign in')}</span>
                  </button>

                  <div className="sp2-login-head-group">
                    <div className="sp2-login-2fa-badge">
                      <ShieldCheck size={24} />
                    </div>
                    <h2 className="sp2-login-heading">{t('Two-Factor Authentication')}</h2>
                    <p className="sp2-login-sub">
                      {t('Enter the 6-digit code from your Authenticator app for')}{' '}
                      <strong>{username}</strong>.
                    </p>
                  </div>

                  {errorMessage && (
                    <div className="sp2-login-alert" role="alert">
                      <AlertCircle size={16} className="sp2-login-alert-icon" />
                      <span className="sp2-login-alert-text">{errorMessage}</span>
                      {onClearError && (
                        <button
                          type="button"
                          className="sp2-login-alert-close"
                          onClick={onClearError}
                          aria-label={t('Close')}
                        >
                          <X size={13} />
                        </button>
                      )}
                    </div>
                  )}

                  <form className="sp2-login-form" onSubmit={handleFormSubmit}>
                    <div className="sp2-login-otp-grid" onPaste={handleOtpPaste}>
                      {otpSlots.map((digit, idx) => (
                        <input
                          key={idx}
                          ref={el => { otpRefs.current[idx] = el; }}
                          type="text"
                          inputMode="numeric"
                          autoComplete={idx === 0 ? 'one-time-code' : 'off'}
                          maxLength={1}
                          value={digit}
                          onFocus={e => e.target.select()}
                          onChange={e => handleOtpDigitChange(idx, e.target.value)}
                          onKeyDown={e => handleOtpKeyDown(idx, e)}
                          className="sp2-login-otp-box"
                          aria-label={`${t('Authentication code')} ${idx + 1}`}
                        />
                      ))}
                    </div>

                    <label className="sp2-login-check-row">
                      <input
                        type="checkbox"
                        checked={rememberMe}
                        onChange={e => onRememberMeChange(e.target.checked)}
                      />
                      <span>{t('Keep me signed in for 30 days')}</span>
                    </label>

                    <button
                      type="submit"
                      className="sp2-login-submit-btn"
                      disabled={!!loading || !otpComplete}
                    >
                      <span>{loading ? t('Logging in...') : t('Verify & Sign In')}</span>
                      <ArrowRight size={16} />
                    </button>
                  </form>
                </div>
              ) : (
                <div className="sp2-login-view">
                  <div className="sp2-login-head-group">
                    <div className="sp2-login-host-pill">
                      <span className="sp2-login-host-dot" />
                      <span>{displayHost}</span>
                    </div>
                    <h2 className="sp2-login-heading">{t('Sign in to {name}', { name: appName })}</h2>
                    <p className="sp2-login-sub">
                      {t('Enter your Admin, Reseller, or User account credentials.')}
                    </p>
                  </div>

                  {justChangedLoginCreds && (
                    <PasswordResultBox
                      title={t('New password ready to sign in')}
                      items={[
                        { label: t('Username'), value: justChangedLoginCreds.username, noticeMessage: t('Copied username.') },
                        { label: t('New password'), value: justChangedLoginCreds.password },
                      ]}
                      onDismiss={onDismissChangedCreds}
                    />
                  )}

                  {errorMessage && (
                    <div className="sp2-login-alert" role="alert">
                      <AlertCircle size={16} className="sp2-login-alert-icon" />
                      <span className="sp2-login-alert-text">{errorMessage}</span>
                      {onClearError && (
                        <button
                          type="button"
                          className="sp2-login-alert-close"
                          onClick={onClearError}
                          aria-label={t('Close')}
                        >
                          <X size={13} />
                        </button>
                      )}
                    </div>
                  )}

                  <form className="sp2-login-form" onSubmit={handleFormSubmit}>
                    <div className="sp2-login-field">
                      <label htmlFor="sp2-login-username" className="sp2-login-label">
                        {t('Username')}
                      </label>
                      <div className="sp2-login-input-wrap">
                        <User size={16} className="sp2-login-input-icon" />
                        <input
                          id="sp2-login-username"
                          type="text"
                          className="sp2-login-input"
                          value={username}
                          onChange={e => onUsernameChange(e.target.value)}
                          placeholder={t('Enter your username...')}
                          autoComplete="username"
                        />
                      </div>
                    </div>

                    <div className="sp2-login-field">
                      <label htmlFor="sp2-login-password" className="sp2-login-label">
                        {t('Password')}
                      </label>
                      <div className="sp2-login-input-wrap">
                        <KeyRound size={16} className="sp2-login-input-icon" />
                        <input
                          id="sp2-login-password"
                          type={showPassword ? 'text' : 'password'}
                          className="sp2-login-input has-toggle"
                          value={password}
                          onChange={e => onPasswordChange(e.target.value)}
                          onKeyUp={handlePasswordKeyEvent}
                          onKeyDown={handlePasswordKeyEvent}
                          placeholder={t('Enter your password...')}
                          autoComplete="current-password"
                        />
                        <button
                          type="button"
                          className="sp2-login-eye-btn"
                          onClick={() => setShowPassword(prev => !prev)}
                          title={showPassword ? t('Hide password') : t('Show password')}
                          aria-label={showPassword ? t('Hide password') : t('Show password')}
                        >
                          {showPassword ? <EyeOff size={16} /> : <Eye size={16} />}
                        </button>
                      </div>
                      {capsLockOn && (
                        <p className="sp2-login-capslock">
                          <AlertTriangle size={13} />
                          <span>{t('Caps Lock is on')}</span>
                        </p>
                      )}
                    </div>

                    <label className="sp2-login-check-row">
                      <input
                        type="checkbox"
                        checked={rememberMe}
                        onChange={e => onRememberMeChange(e.target.checked)}
                      />
                      <span>{t('Keep me signed in for 30 days')}</span>
                    </label>

                    <button
                      type="submit"
                      className="sp2-login-submit-btn"
                      disabled={!!loading || !username || !password}
                    >
                      <span>{loading ? t('Logging in...') : t('Login')}</span>
                      <ArrowRight size={16} />
                    </button>
                  </form>

                  {passkeyPrompt && (
                    <div className="sp2-login-passkey-box">
                      <div className="sp2-login-passkey-head">
                        <Fingerprint size={18} />
                        <span>{t('Touch your passkey to sign in.')}</span>
                      </div>
                      <div className="sp2-login-passkey-actions">
                        <button
                          type="button"
                          className="sp2-login-secondary-btn"
                          disabled={!!loading}
                          onClick={() => onUsePasskey(passkeyPrompt.options)}
                        >
                          <Fingerprint size={15} />
                          <span>{t('Try the passkey again')}</span>
                        </button>
                        {passkeyPrompt.canUseOtp && (
                          <button
                            type="button"
                            className="sp2-login-secondary-btn is-muted"
                            disabled={!!loading}
                            onClick={onSwitchToOtp}
                          >
                            <KeyRound size={14} />
                            <span>{t('Use a code instead')}</span>
                          </button>
                        )}
                      </div>
                    </div>
                  )}

                  {demoAccess?.enabled && (demoAccess.accounts || []).length > 0 && (
                    <div className="sp2-login-demo-box">
                      <div className="sp2-login-divider">
                        <span>{t('Demo')}</span>
                      </div>
                      <p className="sp2-login-demo-hint">
                        {t('Look around without changing anything.')}
                      </p>
                      <div className="sp2-login-demo-list">
                        {demoAccess.accounts.map(account => (
                          <div className="sp2-login-demo-row" key={account.slot}>
                            <div className="sp2-login-demo-info">
                              <strong>
                                {t(account.slot === 'admin' ? 'Admin' : account.slot === 'reseller' ? 'Reseller' : 'End User')}
                              </strong>
                              <code>{account.username} / {account.password}</code>
                            </div>
                            <button
                              type="button"
                              className="sp2-login-demo-btn"
                              disabled={!!loading}
                              onClick={() => onDemoSignIn(account)}
                            >
                              <LogIn size={13} />
                              <span>{t('Sign in')}</span>
                            </button>
                          </div>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </section>
          </div>

          {/* Bottom Footer */}
          <footer className="sp2-login-footer">
            <span className="sp2-login-mono">
              {appName}{appVersion ? ` v${appVersion}` : ''}
            </span>
            <div className="sp2-login-footer-right">
              <span>{isHttps ? 'HTTPS' : 'HTTP'}</span>
              <span>•</span>
              <span>Port {panelPort}</span>
            </div>
          </footer>
        </main>
      </div>

      {notificationsNode}
    </div>
  );
}
