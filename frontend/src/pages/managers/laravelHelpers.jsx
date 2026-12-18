import React from 'react';

export function LaravelBrandIcon({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false" className="lucide">
      <rect x="3" y="3" width="18" height="18" rx="4" fill="none" stroke="currentColor" strokeWidth="2" />
      <text x="12" y="16" textAnchor="middle" fontSize="11" fontWeight="700" fontFamily="Georgia, serif" fill="currentColor">L</text>
    </svg>
  );
}

export const LARAVEL_SUPPORTED_PHP = ['8.5', '8.4', '8.3', '8.2', '8.1'];
export const LARAVEL_MIN_PHP_MAP = {
  '12.x': '8.2',
  '11.x': '8.2',
  '10.x': '8.1',
};
export const LARAVEL_VERSIONS = ['12.x', '11.x', '10.x'];

export function comparePhpVersion(a, b) {
  const pa = String(a || '0.0').split('.').map(Number);
  const pb = String(b || '0.0').split('.').map(Number);
  if ((pa[0] || 0) !== (pb[0] || 0)) return (pa[0] || 0) - (pb[0] || 0);
  return (pa[1] || 0) - (pb[1] || 0);
}

export function pickBestPhpForSite(sitePhp, lvVersion, installSource, installedList) {
  const minPhp = installSource === 'git' ? '8.1' : (LARAVEL_MIN_PHP_MAP[lvVersion] || '8.1');
  const eligible = (installedList || []).filter(v => comparePhpVersion(v, minPhp) >= 0);
  const cleanSite = String(sitePhp || '').trim();
  if (cleanSite && eligible.includes(cleanSite)) {
    return cleanSite;
  }
  return eligible[0] || '';
}

export const CACHE_DRIVERS = ['file', 'redis', 'database', 'memcached', 'array'];
export const QUEUE_CONNECTIONS = ['database', 'redis', 'sync'];
export const SESSION_DRIVERS = ['file', 'cookie', 'database', 'redis'];

export const ARTISAN_QUICK_ACTIONS = [
  {
    cmd: 'migrate',
    title: 'artisan migrate',
    subtitle: 'Cập nhật bảng DB',
    desc: 'Chạy các bản cập nhật cấu trúc bảng Database mới nhất (--force).',
  },
  {
    cmd: 'optimize:clear',
    title: 'optimize:clear',
    subtitle: 'Xóa toàn bộ Cache',
    desc: 'Xóa sạch bộ đệm Config, Route, View, Event và Application Cache.',
  },
  {
    cmd: 'storage:link',
    title: 'storage:link',
    subtitle: 'Gắn symlink storage',
    desc: 'Tạo liên kết public/storage trỏ tới storage/app/public.',
  },
  {
    cmd: 'config:cache',
    title: 'config:cache',
    subtitle: 'Tối ưu cấu hình',
    desc: 'Biên dịch toàn bộ file cấu hình vào một tệp bộ đệm tăng tốc độ tải.',
  },
];

export const ARTISAN_EXTENDED_COMMANDS = [
  { cmd: 'migrate', label: 'artisan migrate --force', group: 'Database' },
  { cmd: 'migrate:status', label: 'artisan migrate:status', group: 'Database' },
  { cmd: 'db:seed', label: 'artisan db:seed --force', group: 'Database' },
  { cmd: 'optimize', label: 'artisan optimize', group: 'Cache & Tối ưu' },
  { cmd: 'optimize:clear', label: 'artisan optimize:clear', group: 'Cache & Tối ưu' },
  { cmd: 'config:cache', label: 'artisan config:cache', group: 'Cache & Tối ưu' },
  { cmd: 'route:cache', label: 'artisan route:cache', group: 'Cache & Tối ưu' },
  { cmd: 'view:cache', label: 'artisan view:cache', group: 'Cache & Tối ưu' },
  { cmd: 'cache:clear', label: 'artisan cache:clear', group: 'Cache & Tối ưu' },
  { cmd: 'storage:link', label: 'artisan storage:link', group: 'Hệ thống' },
  { cmd: 'queue:restart', label: 'artisan queue:restart', group: 'Queue & Cron' },
  { cmd: 'schedule:run', label: 'artisan schedule:run', group: 'Queue & Cron' },
];
