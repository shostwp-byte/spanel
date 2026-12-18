import { t } from '../i18n.js';
import { formatBytes } from './helpers.js';

export function parentFilePath(path) {
  const parts = String(path || '').split('/').filter(Boolean);
  parts.pop();
  return parts.join('/');
}

export function fileBreadcrumbs(path) {
  const parts = String(path || '').split('/').filter(Boolean);
  let current = '';
  return parts.map(part => {
    current = current ? `${current}/${part}` : part;
    return { label: part, path: current };
  });
}

export function isTextEditable(item) {
  if (!item || item.is_dir) return false;
  const name = (item.name || '').toLowerCase();
  const editableDotfiles = new Set(['.env', '.env.example', '.htaccess', '.user.ini', '.gitignore', '.gitattributes']);
  return editableDotfiles.has(name) || /\.(txt|md|json|css|js|jsx|ts|tsx|html|htm|xml|yml|yaml|ini|conf|log|php|env|htaccess)$/.test(name) || !name.includes('.');
}

export function isArchiveFile(item) {
  if (!item || item.is_dir) return false;
  const name = (item.name || '').toLowerCase();
  return name.endsWith('.zip') || name.endsWith('.tar.gz') || name.endsWith('.tgz');
}

export function editorLanguage(path) {
  const name = String(path || '').toLowerCase();
  if (/\.php\d?$/.test(name) || name.endsWith('.phtml')) return 'PHP';
  if (/\.(js|jsx|ts|tsx)$/.test(name)) return 'JavaScript';
  if (/\.css$/.test(name)) return 'CSS';
  if (/\.html?$/.test(name)) return 'HTML';
  if (/\.json$/.test(name)) return 'JSON';
  if (/\.ya?ml$/.test(name)) return 'YAML';
  if (/\.(conf|ini|env|htaccess)$/.test(name)) return 'Config';
  return 'Text';
}

export function formatFileTime(seconds, withSeconds = false) {
  const d = new Date(Number(seconds) * 1000);
  if (!seconds || Number.isNaN(d.getTime())) return '';
  const two = n => String(n).padStart(2, '0');
  const stamp = `${two(d.getDate())}/${two(d.getMonth() + 1)}/${d.getFullYear()} ${two(d.getHours())}:${two(d.getMinutes())}`;
  return withSeconds ? `${stamp}:${two(d.getSeconds())}` : stamp;
}

export function formatPercent(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return '--';
  return `${Math.round(amount)}%`;
}

export function clampPercent(value) {
  const amount = Number(value);
  if (!Number.isFinite(amount)) return 0;
  return Math.max(0, Math.min(100, amount));
}

export function storageLimitBytes(user) {
  if (!user) return null;
  if (user.storage_limit_bytes === null) return null;
  if (user.storage_limit_bytes !== undefined) {
    const b = Number(user.storage_limit_bytes);
    return b > 0 ? b : null;
  }
  const mb = Number(user.storage_limit_mb || 0);
  return mb > 0 ? mb * 1024 * 1024 : null;
}

export function storageUsageText(user) {
  if (Number(user?.storage_used_bytes) < 0) return t('measuring...');
  const used = Number(user?.storage_used_bytes || 0);
  const limit = storageLimitBytes(user);
  if (limit === null) return formatBytes(used);
  return `${formatBytes(used)} / ${formatBytes(limit)}`;
}
