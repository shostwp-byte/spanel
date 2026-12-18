import React from 'react';
import { RefreshCw } from 'lucide-react';
import { t } from '../../i18n.js';

export const CHUNK_RELOAD_KEY = 'spanel_chunk_reload_ts';

export function isChunkLoadError(err) {
  const msg = String(err?.message || err || '');
  return (
    err?.name === 'ChunkLoadError' ||
    /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|Unable to preload CSS/i.test(msg)
  );
}

export function tryReloadOnceForChunkError() {
  try {
    const last = Number(sessionStorage.getItem(CHUNK_RELOAD_KEY) || '0');
    const now = Date.now();
    if (!last || now - last > 15000) {
      sessionStorage.setItem(CHUNK_RELOAD_KEY, String(now));
      window.location.reload();
      return true;
    }
  } catch {
    // ignore storage errors
  }
  return false;
}

if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
  window.addEventListener('vite:preloadError', event => {
    if (tryReloadOnceForChunkError()) {
      event?.preventDefault?.();
    }
  });
}

export class ChunkErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { error: null, isChunkError: false };
  }

  static getDerivedStateFromError(error) {
    return { error, isChunkError: isChunkLoadError(error) };
  }

  componentDidCatch(error) {
    if (isChunkLoadError(error)) {
      tryReloadOnceForChunkError();
    }
  }

  componentDidUpdate(prevProps) {
    if (this.state.error && prevProps.resetKey !== this.props.resetKey) {
      this.setState({ error: null, isChunkError: false });
    }
  }

  render() {
    if (this.state.error) {
      if (this.state.isChunkError) {
        return (
          <div className="section" style={{ padding: '24px', textAlign: 'center' }}>
            <h3>{t('Page update available')}</h3>
            <p className="hint" style={{ marginBottom: '12px' }}>
              {t('A newer panel build was deployed. Please reload the page to continue.')}
            </p>
            <button
              type="button"
              onClick={() => {
                try { sessionStorage.removeItem(CHUNK_RELOAD_KEY); } catch {}
                window.location.reload();
              }}
            >
              <RefreshCw size={14} />
              {t('Reload page')}
            </button>
          </div>
        );
      }
      return (
        <div className="section" style={{ padding: '24px', textAlign: 'center' }}>
          <h3>{t('Something went wrong on this page')}</h3>
          <p className="hint" style={{ marginBottom: '12px' }}>
            {String(this.state.error?.message || this.state.error || t('An unexpected rendering error occurred.'))}
          </p>
          <button
            type="button"
            onClick={() => this.setState({ error: null, isChunkError: false })}
          >
            <RefreshCw size={14} />
            {t('Try again')}
          </button>
        </div>
      );
    }
    return this.props.children;
  }
}
