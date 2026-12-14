import { describe, expect, it } from 'vitest';
import {
  CORE_PERMISSIONS_FEATURES,
  DEFAULT_PERMISSIONS_POLICY_STRING,
  PERMISSIONS_UI_ITEMS,
  PRIMARY_PERMISSIONS_KEYS,
  buildPermissionsPolicy,
  countAllowedPermissions,
  isDefaultPermissionsPolicy,
  parsePermissionsPolicy,
} from '../permissionsPolicy.js';

describe('Permissions-Policy utilities (WordPress, Laravel, Node.js, Docker)', () => {
  it('defaults all 9 core features to blocked ()', () => {
    const parsed = parsePermissionsPolicy('');
    for (const feat of CORE_PERMISSIONS_FEATURES) {
      expect(parsed[feat]).toBe('()');
    }
    expect(isDefaultPermissionsPolicy('')).toBe(true);
    expect(isDefaultPermissionsPolicy(DEFAULT_PERMISSIONS_POLICY_STRING)).toBe(true);
    expect(countAllowedPermissions('')).toBe(0);
  });

  it('parses partial policy strings and merges missing core features as ()', () => {
    const parsed = parsePermissionsPolicy('camera=(self), microphone=(self), geolocation=(self)');
    expect(parsed.camera).toBe('(self)');
    expect(parsed.microphone).toBe('(self)');
    expect(parsed.geolocation).toBe('(self)');
    expect(parsed.payment).toBe('()');
    expect(parsed.usb).toBe('()');
    expect(isDefaultPermissionsPolicy('camera=(self)')).toBe(false);
    expect(countAllowedPermissions('camera=(self), microphone=(self), geolocation=(self)')).toBe(3);
  });

  it('builds deterministic header strings including extra directives sorted alphabetically', () => {
    const built = buildPermissionsPolicy({
      camera: '(self)',
      microphone: '(self)',
      fullscreen: '*',
      'display-capture': '(self)',
      autoplay: '()',
    });
    expect(built).toBe(
      'camera=(self), microphone=(self), geolocation=(), payment=(), usb=(), bluetooth=(), ' +
        'magnetometer=(), gyroscope=(), accelerometer=(), display-capture=(self), fullscreen=*'
    );
    expect(countAllowedPermissions(built)).toBe(4);
  });

  it('exposes primary controls for camera, microphone, geolocation, payment, display-capture, fullscreen', () => {
    const itemKeys = PERMISSIONS_UI_ITEMS.map(item => item.key);
    for (const key of PRIMARY_PERMISSIONS_KEYS) {
      expect(itemKeys).toContain(key);
    }
    expect(itemKeys).toContain('usb');
    expect(itemKeys).toContain('bluetooth');
    expect(itemKeys).toContain('autoplay');
  });
});
