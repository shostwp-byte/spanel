import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { AlertTriangle, HelpCircle, Info, ShieldAlert } from 'lucide-react';
import { t } from '../../i18n.js';
import { Modal } from './Modal.jsx';

const ConfirmContext = createContext(null);

let imperativeBridge = null;

const DESTRUCTIVE_RE = /\b(delete|remove|uninstall|revoke|destroy|drop|sigkill|wipe|permanently|purge|clear)\b|xóa|xoá|gỡ bỏ|gỡ cài|thu hồi|vĩnh viễn/i;
const WARNING_RE = /\b(restore|suspend|disable|reset|replace|discard|unsaved|stop|restart)\b|khôi phục|tạm khóa|tắt|thay thế/i;

export function inferDialogTone(mode, message, requireText) {
  if (mode === 'alert') return 'info';
  if (requireText) return 'danger';
  if (mode === 'confirm') {
    const text = String(message || '');
    if (DESTRUCTIVE_RE.test(text)) return 'danger';
    if (WARNING_RE.test(text)) return 'warning';
  }
  return 'default';
}

export function normalizeDialogRequest(mode, input, extra = {}) {
  const base = typeof input === 'string' ? { message: input, ...extra } : { ...(input || {}), ...extra };
  const tone = ['danger', 'warning', 'info', 'default'].includes(base.tone)
    ? base.tone
    : inferDialogTone(mode, base.message, base.requireText);

  return {
    mode,
    tone,
    title:
      base.title ||
      (mode === 'alert'
        ? t('Notice')
        : mode === 'prompt'
          ? t('Input required')
          : tone === 'danger'
            ? t('Confirm destructive action')
            : t('Please confirm')),
    message: String(base.message ?? ''),
    confirmLabel: base.confirmLabel || (mode === 'alert' ? t('OK') : t('Confirm')),
    cancelLabel: base.cancelLabel || t('Cancel'),
    requireText: base.requireText ? String(base.requireText) : '',
    requireTextLabel: base.requireTextLabel || '',
    defaultValue: base.defaultValue != null ? String(base.defaultValue) : '',
    placeholder: base.placeholder || '',
    inputType: base.inputType || 'text',
    validate: typeof base.validate === 'function' ? base.validate : null,
  };
}

export function isDialogConfirmDisabled(request, inputValue) {
  if (!request) return true;
  if (request.mode === 'confirm' && request.requireText) {
    return String(inputValue || '').trim() !== request.requireText.trim();
  }
  return false;
}

export function validateDialogSubmission(request, inputValue) {
  if (!request) return null;
  if (request.mode === 'confirm' && request.requireText) {
    if (String(inputValue || '').trim() !== request.requireText.trim()) {
      return t('Please type "{text}" to confirm.', { text: request.requireText });
    }
  }
  if (request.mode === 'prompt' && request.validate) {
    const err = request.validate(inputValue);
    if (err) return String(err);
  }
  return null;
}

function DialogToneIcon({ tone }) {
  if (tone === 'danger') {
    return (
      <span className="sp-ui-confirm-icon sp-ui-confirm-icon--danger" aria-hidden="true">
        <ShieldAlert size={19} />
      </span>
    );
  }
  if (tone === 'warning') {
    return (
      <span className="sp-ui-confirm-icon sp-ui-confirm-icon--warning" aria-hidden="true">
        <AlertTriangle size={19} />
      </span>
    );
  }
  if (tone === 'info') {
    return (
      <span className="sp-ui-confirm-icon sp-ui-confirm-icon--info" aria-hidden="true">
        <Info size={19} />
      </span>
    );
  }
  return (
    <span className="sp-ui-confirm-icon" aria-hidden="true">
      <HelpCircle size={19} />
    </span>
  );
}

export function ConfirmDialog({ request, onResolve }) {
  const [inputValue, setInputValue] = useState('');
  const [errorText, setErrorText] = useState('');
  const inputRef = useRef(null);

  useEffect(() => {
    if (!request) return;
    setInputValue(request.mode === 'prompt' ? request.defaultValue : '');
    setErrorText('');
  }, [request]);

  useEffect(() => {
    if (!request) return;
    if ((request.mode === 'prompt' || request.requireText) && inputRef.current) {
      inputRef.current.focus();
      if (request.mode === 'prompt' && typeof inputRef.current.select === 'function') {
        inputRef.current.select();
      }
    }
  }, [request]);

  if (!request) return null;

  const isAlert = request.mode === 'alert';
  const isPrompt = request.mode === 'prompt';
  const needsInput = isPrompt || Boolean(request.requireText);
  const confirmDisabled = isDialogConfirmDisabled(request, inputValue);

  const handleCancel = () => {
    if (isAlert) onResolve(undefined);
    else if (isPrompt) onResolve(null);
    else onResolve(false);
  };

  const handleSubmit = event => {
    if (event) event.preventDefault();
    const validationError = validateDialogSubmission(request, inputValue);
    if (validationError) {
      setErrorText(validationError);
      return;
    }
    if (isAlert) onResolve(undefined);
    else if (isPrompt) onResolve(inputValue);
    else onResolve(true);
  };

  const confirmBtnClass =
    request.tone === 'danger'
      ? 'sp-ui-btn sp-ui-btn--danger'
      : request.tone === 'warning'
        ? 'sp-ui-btn sp-ui-btn--warning'
        : 'sp-ui-btn sp-ui-btn--primary';

  return (
    <Modal
      open={Boolean(request)}
      onClose={handleCancel}
      title={request.title}
      size="sm"
      footer={
        <>
          {!isAlert && (
            <button type="button" className="sp-ui-btn sp-ui-btn--secondary" onClick={handleCancel}>
              {request.cancelLabel}
            </button>
          )}
          <button
            type="button"
            className={confirmBtnClass}
            disabled={confirmDisabled}
            onClick={handleSubmit}
          >
            {request.confirmLabel}
          </button>
        </>
      }
    >
      <form onSubmit={handleSubmit} className="sp-ui-confirm-layout">
        <DialogToneIcon tone={request.tone} />
        <div className="sp-ui-confirm-content">
          {request.message && <p className="sp-ui-confirm-message">{request.message}</p>}
          {needsInput && (
            <div className="sp-ui-confirm-field">
              {request.requireText ? (
                <label htmlFor="sp-ui-confirm-input">
                  {request.requireTextLabel || t('Type the following to confirm:')}{' '}
                  <code>{request.requireText}</code>
                </label>
              ) : null}
              <input
                id="sp-ui-confirm-input"
                ref={inputRef}
                type={request.inputType}
                value={inputValue}
                placeholder={request.placeholder || request.requireText || ''}
                onChange={e => {
                  setInputValue(e.target.value);
                  if (errorText) setErrorText('');
                }}
              />
              {errorText && <p className="sp-ui-confirm-error">{errorText}</p>}
            </div>
          )}
        </div>
      </form>
    </Modal>
  );
}

export function ConfirmProvider({ children }) {
  const [queue, setQueue] = useState([]);

  const enqueue = useCallback((mode, input, extra) => {
    const request = normalizeDialogRequest(mode, input, extra);
    return new Promise(resolve => {
      setQueue(prev => [...prev, { request, resolve }]);
    });
  }, []);

  const confirm = useCallback((input, extra) => enqueue('confirm', input, extra), [enqueue]);
  const prompt = useCallback(
    (input, defaultValue) =>
      enqueue('prompt', input, typeof defaultValue === 'string' ? { defaultValue } : defaultValue || {}),
    [enqueue]
  );
  const alert = useCallback((input, extra) => enqueue('alert', input, extra), [enqueue]);

  useEffect(() => {
    imperativeBridge = { confirm, prompt, alert };
    return () => {
      if (imperativeBridge?.confirm === confirm) imperativeBridge = null;
    };
  }, [confirm, prompt, alert]);

  const current = queue[0] || null;
  const handleResolve = useCallback(result => {
    setQueue(prev => {
      const [head, ...rest] = prev;
      if (head) head.resolve(result);
      return rest;
    });
  }, []);

  return (
    <ConfirmContext.Provider value={{ confirm, prompt, alert }}>
      {children}
      <ConfirmDialog request={current?.request || null} onResolve={handleResolve} />
    </ConfirmContext.Provider>
  );
}

export function useConfirm() {
  const ctx = useContext(ConfirmContext);
  if (!ctx) {
    throw new Error('useConfirm() must be used inside <ConfirmProvider>');
  }
  return ctx;
}

export function confirmDialog(input, extra) {
  if (!imperativeBridge) {
    return Promise.resolve(false);
  }
  return imperativeBridge.confirm(input, extra);
}

export function promptDialog(input, defaultValue) {
  if (!imperativeBridge) {
    return Promise.resolve(null);
  }
  return imperativeBridge.prompt(input, defaultValue);
}

export function alertDialog(input, extra) {
  if (!imperativeBridge) {
    return Promise.resolve(undefined);
  }
  return imperativeBridge.alert(input, extra);
}
