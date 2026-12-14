import React, { useEffect, useState } from 'react';
import { ChevronDown, ChevronRight, RotateCcw, ShieldCheck } from 'lucide-react';
import {
  DEFAULT_PERMISSIONS_POLICY_STRING,
  PERMISSIONS_UI_ITEMS,
  PRIMARY_PERMISSIONS_KEYS,
  buildPermissionsPolicy,
  countAllowedPermissions,
  parsePermissionsPolicy,
} from '../utils/permissionsPolicy.js';

const EXTRA_KEYS = PERMISSIONS_UI_ITEMS.filter(item => !PRIMARY_PERMISSIONS_KEYS.includes(item.key)).map(
  item => item.key
);

export function PermissionsPolicyPanel({
  value = '',
  domain = '',
  appKindLabel = 'App',
  busy = false,
  onSave,
  compact = false,
}) {
  const [draft, setDraft] = useState(value || '');
  const [showExtra, setShowExtra] = useState(() => {
    const parsed = parsePermissionsPolicy(value || '');
    return EXTRA_KEYS.some(k => parsed[k] && parsed[k] !== '()');
  });

  useEffect(() => {
    const next = value || '';
    setDraft(next);
    const parsed = parsePermissionsPolicy(next);
    if (EXTRA_KEYS.some(k => parsed[k] && parsed[k] !== '()')) {
      setShowExtra(true);
    }
  }, [value]);

  const parsedMap = parsePermissionsPolicy(draft);
  const hasExplicit = Boolean(String(value || '').trim());
  const allowedCount = countAllowedPermissions(draft);
  const previewHeader = String(draft || '').trim()
    ? buildPermissionsPolicy(parsedMap)
    : DEFAULT_PERMISSIONS_POLICY_STRING;

  const primaryItems = PERMISSIONS_UI_ITEMS.filter(item => PRIMARY_PERMISSIONS_KEYS.includes(item.key));
  const extraItems = PERMISSIONS_UI_ITEMS.filter(item => !PRIMARY_PERMISSIONS_KEYS.includes(item.key));

  const renderSelectItem = item => {
    const curVal = parsedMap[item.key] || '()';
    const opts = ['()', '(self)', '*'];
    if (!opts.includes(curVal)) opts.push(curVal);
    return (
      <label key={item.key} style={{ display: 'grid', gap: '4px', fontSize: '12px' }}>
        <span style={{ fontWeight: 600, color: 'var(--text)' }}>{item.label}</span>
        <select
          value={curVal}
          disabled={busy}
          onChange={e => {
            const nextMap = { ...parsedMap, [item.key]: e.target.value };
            setDraft(buildPermissionsPolicy(nextMap));
          }}
          style={{ height: '34px', minHeight: '34px', fontSize: '12px' }}
        >
          {opts.map(opt => (
            <option key={opt} value={opt}>
              {opt === '()'
                ? 'Chặn hoàn toàn ()'
                : opt === '(self)'
                  ? 'Cho phép cùng nguồn (self)'
                  : opt === '*'
                    ? 'Cho phép mọi nguồn (*)'
                    : opt}
            </option>
          ))}
        </select>
        <span className="hint" style={{ fontSize: '11px', margin: 0 }}>
          {item.hint}
        </span>
      </label>
    );
  };

  return (
    <div
      className="pp-panel"
      style={{
        padding: compact ? '12px 14px' : '14px 16px',
        borderRadius: '12px',
        background: 'var(--surface-alt)',
        border: '1px solid var(--border)',
        display: 'grid',
        gap: '12px',
      }}
    >
      <div
        style={{
          display: 'flex',
          flexWrap: 'wrap',
          alignItems: 'center',
          justifyContent: 'space-between',
          gap: '10px',
        }}
      >
        <div style={{ minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: '13.5px', color: 'var(--text)' }}>
            Quyền trình duyệt (HTTP Permissions-Policy)
            {domain ? (
              <code style={{ marginLeft: '8px', fontSize: '11.5px', fontWeight: 600 }}>{domain}</code>
            ) : null}
          </div>
          <div className="hint" style={{ fontSize: '12px', marginTop: '2px', marginBottom: 0 }}>
            {hasExplicit
              ? `Đang áp dụng cấu hình cố định từ SPanel trên Nginx cho ${appKindLabel} (chỉ xuất 1 header duy nhất, bảo toàn các chính sách bảo mật còn lại).`
              : `Mặc định thông minh: Nginx tự động gộp Permissions-Policy do ${appKindLabel} trả về (ví dụ camera=(self), microphone=(self)) với mặc định (), không gửi 2 header xung đột.`}
          </div>
        </div>
        <span className={`badge ${hasExplicit ? 'info' : 'ok'}`} style={{ fontSize: '11px', flexShrink: 0 }}>
          {hasExplicit
            ? allowedCount > 0
              ? `Ghi đè thủ công · ${allowedCount} quyền mở`
              : 'Ghi đè thủ công (Chặn tất cả)'
            : 'Tự động gộp từ App'}
        </span>
      </div>

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(auto-fit, minmax(185px, 1fr))',
          gap: '10px',
        }}
      >
        {primaryItems.map(renderSelectItem)}
      </div>

      <div>
        <button
          type="button"
          className="secondary-light mini"
          onClick={() => setShowExtra(prev => !prev)}
          style={{
            height: '28px',
            minHeight: '28px',
            padding: '0 10px',
            fontSize: '11.5px',
          }}
        >
          {showExtra ? <ChevronDown size={13} /> : <ChevronRight size={13} />}
          <span>Thêm quyền phần cứng &amp; Media (Autoplay / USB / Bluetooth)</span>
        </button>

        {showExtra && (
          <div
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(185px, 1fr))',
              gap: '10px',
              marginTop: '10px',
            }}
          >
            {extraItems.map(renderSelectItem)}
          </div>
        )}
      </div>

      <div
        style={{
          padding: '8px 10px',
          borderRadius: '8px',
          background: 'var(--surface)',
          border: '1px solid var(--border)',
          fontFamily: 'var(--font-mono, monospace)',
          fontSize: '11.5px',
          color: 'var(--text-secondary)',
          overflowWrap: 'anywhere',
        }}
      >
        <strong style={{ color: 'var(--text)' }}>Permissions-Policy:</strong> {previewHeader}
      </div>

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: '8px', alignItems: 'center' }}>
        <button
          type="button"
          className="mini"
          disabled={busy}
          onClick={() => onSave && onSave(buildPermissionsPolicy(parsedMap))}
        >
          <ShieldCheck size={13} />
          <span>{busy ? 'Đang áp dụng...' : 'Lưu quyền trình duyệt'}</span>
        </button>
        <button
          type="button"
          className="secondary-light mini"
          disabled={busy || (!hasExplicit && !String(draft || '').trim())}
          onClick={() => {
            setDraft('');
            if (onSave) onSave('');
          }}
        >
          <RotateCcw size={13} />
          <span>Mặc định (Tự động theo App)</span>
        </button>
      </div>
    </div>
  );
}
