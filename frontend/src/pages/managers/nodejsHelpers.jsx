import React from 'react';

export function NodejsBrandIcon({ size = 18 }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" aria-hidden="true" focusable="false" className="lucide">
      <polygon
        points="12,2.4 20.3,7.2 20.3,16.8 12,21.6 3.7,16.8 3.7,7.2"
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        strokeLinejoin="round"
      />
      <text x="12" y="15.8" textAnchor="middle" fontSize="10.5" fontWeight="800" fontFamily="system-ui, sans-serif" fill="currentColor">
        JS
      </text>
    </svg>
  );
}

export const NODE_SUPPORTED_MAJORS = ['22', '20', '18', '24'];

export const START_MODES = [
  { value: 'node', label: 'node (Chạy tệp JS trực tiếp)' },
  { value: 'npm', label: 'npm (Chạy script trong package.json)' },
  { value: 'npx', label: 'npx (Thực thi binary gói)' },
  { value: 'yarn', label: 'yarn (Chạy script bằng Yarn)' },
];

export const MEMORY_PRESETS = [128, 256, 512, 1024, 2048, 4096];

export const NPM_QUICK_ACTIONS = [
  {
    action: 'install',
    title: 'npm install',
    subtitle: 'Cài đặt phụ thuộc',
    desc: 'Đồng bộ và cài đặt các thư viện từ package.json vào node_modules.',
  },
  {
    action: 'build',
    title: 'npm run build',
    subtitle: 'Biên dịch Production',
    desc: 'Chạy kịch bản đóng gói/biên dịch mã nguồn (Next.js, NestJS, Vite, TypeScript).',
  },
  {
    action: 'audit_fix',
    title: 'npm audit fix',
    subtitle: 'Vá lỗ hổng gói',
    desc: 'Quét và tự động nâng cấp các thư viện phụ thuộc có cảnh báo bảo mật.',
  },
  {
    action: 'cache_clean',
    title: 'npm cache clean',
    subtitle: 'Dọn bộ đệm NPM',
    desc: 'Giải phóng bộ nhớ đệm tarballs cũ của trình quản lý gói NPM.',
  },
];
