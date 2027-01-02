// Lightweight registry for tenant-scoped module caches (Node.js, WordPress, etc.)
// so App.jsx can flush every cache on logout, impersonation, or user switch
// without importing lazy-loaded page chunks synchronously.

const _resetters = new Set();

export function registerTenantCacheReset(fn) {
  if (typeof fn === 'function') {
    _resetters.add(fn);
  }
  return () => _resetters.delete(fn);
}

export function clearAllTenantCaches() {
  for (const fn of _resetters) {
    try {
      fn();
    } catch {
      // Ignore individual cache reset errors
    }
  }
}
