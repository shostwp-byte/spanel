import React, { useEffect, useId, useRef } from 'react';
import { X } from 'lucide-react';
import { t } from '../../i18n.js';

let activeModalLocks = 0;
let previousBodyOverflow = '';
const openModalStack = [];

function lockBodyScroll() {
  if (typeof document === 'undefined') return;
  if (activeModalLocks === 0) {
    previousBodyOverflow = document.body.style.overflow || '';
    document.body.style.overflow = 'hidden';
  }
  activeModalLocks += 1;
}

function unlockBodyScroll() {
  if (typeof document === 'undefined') return;
  activeModalLocks = Math.max(0, activeModalLocks - 1);
  if (activeModalLocks === 0) {
    document.body.style.overflow = previousBodyOverflow;
  }
}

export const MODAL_SIZES = ['sm', 'md', 'lg', 'xl'];

export function Modal({
  open,
  onClose,
  title,
  subtitle,
  size = 'md',
  footer,
  closeOnBackdrop = true,
  closeOnEsc = true,
  busy = false,
  className = '',
  children,
}) {
  const titleId = useId();
  const dialogRef = useRef(null);
  const safeSize = MODAL_SIZES.includes(size) ? size : 'md';

  useEffect(() => {
    if (!open) return undefined;
    lockBodyScroll();
    return () => unlockBodyScroll();
  }, [open]);

  useEffect(() => {
    if (!open) return undefined;
    openModalStack.push(titleId);
    const handleKeyDown = event => {
      if (event.key !== 'Escape' || !closeOnEsc || busy || !onClose) return;
      if (openModalStack[openModalStack.length - 1] !== titleId) return;
      event.stopImmediatePropagation();
      event.stopPropagation();
      onClose();
    };
    window.addEventListener('keydown', handleKeyDown);
    return () => {
      window.removeEventListener('keydown', handleKeyDown);
      const idx = openModalStack.lastIndexOf(titleId);
      if (idx !== -1) openModalStack.splice(idx, 1);
    };
  }, [open, closeOnEsc, busy, onClose, titleId]);

  useEffect(() => {
    if (open && dialogRef.current && typeof dialogRef.current.focus === 'function') {
      const hasFocusedChild = dialogRef.current.contains(document.activeElement);
      if (!hasFocusedChild) {
        dialogRef.current.focus({ preventScroll: true });
      }
    }
  }, [open]);

  if (!open) return null;

  return (
    <div
      className="sp-ui-overlay"
      role="presentation"
      onMouseDown={event => {
        if (event.target === event.currentTarget && closeOnBackdrop && !busy && onClose) {
          onClose();
        }
      }}
    >
      <div
        ref={dialogRef}
        className={`sp-ui-modal sp-ui-modal--${safeSize}${className ? ` ${className}` : ''}`}
        role="dialog"
        aria-modal="true"
        aria-labelledby={title ? titleId : undefined}
        tabIndex={-1}
      >
        {(title || subtitle || onClose) && (
          <div className="sp-ui-modal-header">
            <div className="sp-ui-modal-title-wrap">
              {title && (
                <h3 id={titleId} className="sp-ui-modal-title">
                  {title}
                </h3>
              )}
              {subtitle && <p className="sp-ui-modal-subtitle">{subtitle}</p>}
            </div>
            {onClose && (
              <button
                type="button"
                className="sp-ui-modal-close"
                aria-label={t('Close')}
                disabled={busy}
                onClick={onClose}
              >
                <X size={16} />
              </button>
            )}
          </div>
        )}
        <div className="sp-ui-modal-body">{children}</div>
        {footer && <div className="sp-ui-modal-footer">{footer}</div>}
      </div>
    </div>
  );
}
