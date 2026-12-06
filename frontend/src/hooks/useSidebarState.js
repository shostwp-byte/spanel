import { useCallback, useEffect, useState } from 'react';

export const SIDEBAR_COLLAPSED_KEY = 'spanel-sidebar-collapsed';
export const SIDEBAR_GROUPS_KEY = 'spanel-sidebar-groups';

function readBoolStorage(key, fallback = false) {
  try {
    const raw = localStorage.getItem(key);
    if (raw === 'true') return true;
    if (raw === 'false') return false;
    return fallback;
  } catch {
    return fallback;
  }
}

function readObjectStorage(key) {
  try {
    const raw = localStorage.getItem(key);
    if (!raw) return {};
    const parsed = JSON.parse(raw);
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed) ? parsed : {};
  } catch {
    return {};
  }
}

export function useSidebarState() {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(() => readBoolStorage(SIDEBAR_COLLAPSED_KEY, false));
  const [collapsedGroups, setCollapsedGroups] = useState(() => readObjectStorage(SIDEBAR_GROUPS_KEY));
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [sidebarFilter, setSidebarFilter] = useState('');

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_COLLAPSED_KEY, String(sidebarCollapsed));
    } catch {
      // Ignore storage errors.
    }
  }, [sidebarCollapsed]);

  useEffect(() => {
    try {
      localStorage.setItem(SIDEBAR_GROUPS_KEY, JSON.stringify(collapsedGroups));
    } catch {
      // Ignore storage errors.
    }
  }, [collapsedGroups]);

  useEffect(() => {
    if (!drawerOpen) return undefined;
    const onKeyDown = event => {
      if (event.key === 'Escape') setDrawerOpen(false);
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [drawerOpen]);

  const toggleSidebarCollapsed = useCallback(() => {
    setSidebarCollapsed(prev => !prev);
  }, []);

  const openDrawer = useCallback(() => {
    setDrawerOpen(true);
  }, []);

  const closeDrawer = useCallback(() => {
    setDrawerOpen(false);
  }, []);

  const toggleGroupCollapsed = useCallback(groupKey => {
    if (!groupKey) return;
    setCollapsedGroups(prev => ({
      ...prev,
      [groupKey]: !prev[groupKey],
    }));
  }, []);

  return {
    sidebarCollapsed,
    setSidebarCollapsed,
    toggleSidebarCollapsed,
    drawerOpen,
    setDrawerOpen,
    openDrawer,
    closeDrawer,
    collapsedGroups,
    toggleGroupCollapsed,
    sidebarFilter,
    setSidebarFilter,
  };
}
