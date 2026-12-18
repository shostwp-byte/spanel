export const DEFAULT_MAINTENANCE_TITLE = 'Website đang được bảo trì & nâng cấp';
export const DEFAULT_MAINTENANCE_MESSAGE =
  'Website đang được bảo trì và nâng cấp định kỳ. Vui lòng quay lại sau ít phút!';

export const MAINTENANCE_PRESET_OPTIONS = [
  {
    id: 'emerald_ocean',
    label: 'Ngọc lục bảo SHOST',
    gradient: 'radial-gradient(circle at 18% 20%, #059669 0%, #0f172a 55%, #020617 100%)',
    accent: '#10b981',
  },
  {
    id: 'midnight_nebula',
    label: 'Tinh vân Midnight',
    gradient: 'radial-gradient(circle at 80% 18%, #4f46e5 0%, #1e1b4b 52%, #090d16 100%)',
    accent: '#818cf8',
  },
  {
    id: 'warm_sunrise',
    label: 'Bình minh Ấm',
    gradient: 'radial-gradient(circle at 22% 18%, #ea580c 0%, #431407 55%, #0c0a09 100%)',
    accent: '#fb923c',
  },
];

export const WP_TOOLKIT_CACHE_SOFT_TTL_MS = 180 * 1000;

export function buildWebsitesSignature(websites) {
  if (!Array.isArray(websites) || websites.length === 0) return '';
  return websites
    .map(w => `${w.id}:${w.domain || ''}:${w.app_type || ''}:${w.php_version || ''}:${w.ssl_enabled ? 1 : 0}`)
    .sort()
    .join('|');
}
