import { useCallback, useEffect, useState } from 'react';

export const PINNED_STORAGE_KEY = 'spanel-pinned-tools';

export const DEFAULT_PINNED_KEYS = [
  'resource_monitor',
  'backups',
  'php',
  'applications',
  'docker_manager',
  'ssl',
  'files',
  'websites',
  'databases',
];

function readStoredPinned() {
  try {
    const raw = localStorage.getItem(PINNED_STORAGE_KEY);
    if (!raw) return DEFAULT_PINNED_KEYS;
    const parsed = JSON.parse(raw);
    if (!Array.isArray(parsed)) return DEFAULT_PINNED_KEYS;
    return parsed.filter(item => typeof item === 'string' && item.trim().length > 0);
  } catch {
    return DEFAULT_PINNED_KEYS;
  }
}

export function usePinnedTools() {
  const [pinnedKeys, setPinnedKeys] = useState(readStoredPinned);
  const [showPinnedOnly, setShowPinnedOnly] = useState(false);

  useEffect(() => {
    try {
      localStorage.setItem(PINNED_STORAGE_KEY, JSON.stringify(pinnedKeys));
    } catch {
      // Ignore storage quota or private browsing errors.
    }
  }, [pinnedKeys]);

  const isPinned = useCallback(
    key => pinnedKeys.includes(key),
    [pinnedKeys]
  );

  const togglePin = useCallback(key => {
    if (!key) return false;
    let added = false;
    setPinnedKeys(prev => {
      if (prev.includes(key)) {
        added = false;
        return prev.filter(item => item !== key);
      }
      added = true;
      return [...prev, key];
    });
    return added;
  }, []);

  const clearPinned = useCallback(() => {
    setPinnedKeys([]);
    setShowPinnedOnly(false);
  }, []);

  const toggleShowPinnedOnly = useCallback(() => {
    setShowPinnedOnly(prev => !prev);
  }, []);

  return {
    pinnedKeys,
    setPinnedKeys,
    isPinned,
    togglePin,
    clearPinned,
    showPinnedOnly,
    setShowPinnedOnly,
    toggleShowPinnedOnly,
  };
}
