import React, { useState, useEffect } from 'react';
import {
  Check, Code2, Copy, Cpu, ExternalLink, Globe, HardDrive, Heart,
  Layers, RefreshCw, Server, Shield, ShieldCheck, Sparkles,
  Terminal as TerminalIcon, Users
} from 'lucide-react';
import { useAppContext } from '../contexts/AppContext.jsx';
import { t } from '../i18n.js';

export const DEFAULT_INSTALL_COMMAND =
  'curl -fsSL "https://raw.githubusercontent.com/shostwp-byte/spanel/refs/heads/main/install.sh?v=$(date +%s)" -o /tmp/spanel-install.sh && sudo env npm_config_legacy_peer_deps=true bash /tmp/spanel-install.sh';

export function buildPinnedInstallCommand(version) {
  const clean = String(version || '').replace(/^v/i, '').trim();
  if (!clean) return DEFAULT_INSTALL_COMMAND;
  return `curl -fsSL "https://raw.githubusercontent.com/shostwp-byte/spanel/refs/tags/v${clean}/install.sh" -o /tmp/spanel-install.sh && sudo env SPANEL_VERSION=v${clean} npm_config_legacy_peer_deps=true bash /tmp/spanel-install.sh`;
}

const CAPABILITY_ICONS = {
  unlimited_accounts: Users,
  smart_php_autopatch: Cpu,
  multi_server_cluster: Globe,
  kernel_isolation: Layers,
  billing_automation: Code2,
  security_suite: Shield,
  disaster_recovery: HardDrive,
  performance_terminal_stack: TerminalIcon,
};

function formatUptime(seconds) {
  const sec = Number(seconds || 0);
  if (!sec || sec <= 0) return 'Đang hoạt động';
  const days = Math.floor(sec / 86400);
  const hours = Math.floor((sec % 86400) / 3600);
  const mins = Math.floor((sec % 3600) / 60);
  if (days > 0) return `${days} ngày ${hours} giờ`;
  if (hours > 0) return `${hours} giờ ${mins} phút`;
  return `${mins} phút`;
}

export function LicensingPage({ request, isAdmin, appVersion }) {
  const { loading, setNotice, setError } = useAppContext();
  const [licenseData, setLicenseData] = useState(null);
  const [installMode, setInstallMode] = useState('latest');
  const [copiedKey, setCopiedKey] = useState('');

  useEffect(() => {
    if (isAdmin) {
      loadLicensingStatus();
    }
  }, [isAdmin]);

  async function loadLicensingStatus() {
    const data = await request('/licensing/status', {}, 'Đang tải thông tin Phiên bản & Định danh Máy chủ...');
    if (data) setLicenseData(data);
  }

  async function copyTextValue(val, label = 'Đã sao chép vào bộ nhớ tạm.', key = '') {
    if (!val) return;
    try {
      await navigator.clipboard.writeText(val);
      setNotice(label);
      if (key) {
        setCopiedKey(key);
        setTimeout(() => setCopiedKey((prev) => (prev === key ? '' : prev)), 2000);
      }
    } catch {
      setError('Không thể tự động sao chép, vui lòng bôi đen và nhấn Ctrl+C.');
    }
  }

  if (!isAdmin) {
    return (
      <section className="section">
        <h2>{t('Licensing')}</h2>
        <p className="hint">{t('Administrators only')}</p>
      </section>
    );
  }

  const node = licenseData?.node_identity || {};
  const usage = licenseData?.usage || {};
  const capabilities = licenseData?.unlocked_capabilities || [];
  const currentVersion = String(node.panel_version || appVersion || '').replace(/^v/i, '').trim();
  const githubRepo = licenseData?.github_repo || 'https://github.com/shostwp-byte/spanel';
  const githubReleases = licenseData?.github_releases || 'https://github.com/shostwp-byte/spanel/releases';
  const latestInstallCmd = licenseData?.install_command || DEFAULT_INSTALL_COMMAND;
  const pinnedInstallCmd = licenseData?.install_command_pinned || buildPinnedInstallCommand(currentVersion);
  const activeInstallCmd = installMode === 'pinned' && currentVersion ? pinnedInstallCmd : latestInstallCmd;

  const fallbackHost = typeof window !== 'undefined' ? window.location.hostname : 'localhost';

  return (
    <div className="section licensing-page">
      {/* HERO CERTIFICATE BANNER */}
      <div className="licensing-hero">
        <div className="licensing-hero-top">
          <div>
            <div className="licensing-hero-pill">
              <ShieldCheck size={14} />
              OPEN-SOURCE ENTERPRISE EDITION • 100% FREE FOREVER ON GITHUB (0đ)
            </div>
            <h2 className="licensing-hero-title">
              {licenseData?.edition || 'SPanel Open-Source Enterprise Edition'}
            </h2>
            <p className="licensing-hero-desc">
              SPanel được cung cấp <strong>hoàn toàn miễn phí 100% trên GitHub</strong> cho toàn thể cộng đồng Quản trị viên, Nhà cung cấp Hosting và Lập trình viên. Không thu bất kỳ chi phí bản quyền nào, không giới hạn số lượng tài khoản hay tên miền, mở khóa 100% các tính năng vận hành chuẩn Enterprise.
            </p>
          </div>

          <div className="licensing-hero-actions">
            <a
              href={githubRepo}
              target="_blank"
              rel="noopener noreferrer"
              className="licensing-hero-btn-primary"
            >
              <ExternalLink size={14} /> GitHub Repository
            </a>
            <a
              href={githubReleases}
              target="_blank"
              rel="noopener noreferrer"
              className="secondary-light licensing-hero-btn-secondary"
            >
              <Sparkles size={14} /> Bản phát hành (Releases)
            </a>
            <button
              type="button"
              className="secondary-light"
              disabled={!!loading}
              onClick={loadLicensingStatus}
            >
              <RefreshCw size={14} /> Làm mới
            </button>
          </div>
        </div>

        {/* LICENSE SUMMARY STRIP */}
        <div className="licensing-stats-grid">
          <div className="licensing-stat-card">
            <div className="licensing-stat-label">Mô hình Bản quyền</div>
            <div className="licensing-stat-value is-success">Miễn phí 100% (0đ / Trọn đời)</div>
            <div className="licensing-stat-sub">Open-Source Community & Enterprise</div>
          </div>

          <div className="licensing-stat-card">
            <div className="licensing-stat-label">Mã Định Danh Máy Chủ (Node ID)</div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginTop: '5px' }}>
              <code style={{ fontSize: '0.92rem', fontWeight: 800, color: 'var(--text)' }}>
                {node.node_id || 'SPN-OPEN-SOURCE'}
              </code>
              {node.node_id && (
                <button
                  type="button"
                  className="secondary-light"
                  style={{ padding: '2px 7px', height: '24px', fontSize: '0.72rem' }}
                  onClick={() => copyTextValue(node.node_id, 'Đã sao chép Mã định danh Node ID.', 'node')}
                  aria-label="Sao chép Node ID"
                >
                  {copiedKey === 'node' ? <Check size={11} /> : <Copy size={11} />}
                </button>
              )}
            </div>
            <div className="licensing-stat-sub">
              SPanel {currentVersion ? `v${currentVersion}` : 'Latest'} • {node.architecture || 'x86_64'}
            </div>
          </div>

          <div className="licensing-stat-card">
            <div className="licensing-stat-label">Giới hạn Tài khoản & Đại lý</div>
            <div className="licensing-stat-value">{usage.users_count ?? 0} Users / Unlimited</div>
            <div className="licensing-stat-sub">
              {usage.resellers_count ?? 0} Resellers đang hoạt động (Không giới hạn)
            </div>
          </div>

          <div className="licensing-stat-card">
            <div className="licensing-stat-label">Giới hạn Website & Database</div>
            <div className="licensing-stat-value">{usage.websites_count ?? 0} Domains / Unlimited</div>
            <div className="licensing-stat-sub">
              {usage.databases_count ?? 0} MySQL Databases (Không giới hạn)
            </div>
          </div>
        </div>
      </div>

      {/* SERVER NODE IDENTITY & QUICK INSTALL SHARE */}
      <div className="licensing-split-grid">
        <div className="licensing-panel">
          <div className="licensing-panel-head">
            <h3 className="licensing-panel-title">
              <Server size={18} />
              Thông tin Định danh Máy chủ (Server Node Identity)
            </h3>
          </div>
          <div className="licensing-kv-list">
            {[
              ['Hostname Quản trị', node.hostname || fallbackHost],
              ['Hệ điều hành (OS)', node.os_name || 'Linux Server'],
              ['Nhân hệ thống (Kernel)', `${node.kernel || 'Linux'} (${node.architecture || 'x86_64'})`],
              ['Địa chỉ IPv4 được cấp phép', (node.ipv4_addresses || []).join(', ') || fallbackHost],
              ['Thời gian hoạt động (Uptime)', formatUptime(node.uptime_seconds)],
              ['Trạng thái Bản quyền', 'Open-Source Enterprise (Kích hoạt vĩnh viễn)'],
            ].map(([label, val]) => (
              <div key={label} className="licensing-kv-row">
                <span className="licensing-kv-label">{label}</span>
                <strong className="licensing-kv-value">{val}</strong>
              </div>
            ))}
          </div>
        </div>

        <div className="licensing-panel">
          <div className="licensing-panel-head" style={{ marginBottom: '12px' }}>
            <div>
              <h3 className="licensing-panel-title">
                <TerminalIcon size={18} />
                Triển khai Nhanh Máy chủ Mới & Chia sẻ Cộng đồng
              </h3>
              <p className="licensing-panel-sub">
                Cài đặt SPanel miễn phí lên máy chủ <strong>Ubuntu 24.04 LTS / Debian</strong> mới để mở rộng cụm <strong>Multi-Server Cluster</strong> hoặc chia sẻ lệnh cài đặt 1 dòng bên dưới:
              </p>
            </div>
          </div>

          <div className="licensing-install-body">
            <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
              <div className="licensing-cmd-tabs" role="tablist" aria-label="Chế độ lệnh cài đặt">
                <button
                  type="button"
                  role="tab"
                  aria-selected={installMode === 'latest'}
                  className={`licensing-cmd-tab ${installMode === 'latest' ? 'active' : ''}`}
                  onClick={() => setInstallMode('latest')}
                >
                  Bản mới nhất (main)
                </button>
                {currentVersion && (
                  <button
                    type="button"
                    role="tab"
                    aria-selected={installMode === 'pinned'}
                    className={`licensing-cmd-tab ${installMode === 'pinned' ? 'active' : ''}`}
                    onClick={() => setInstallMode('pinned')}
                  >
                    Đúng bản hiện tại (v{currentVersion})
                  </button>
                )}
              </div>

              <div className="licensing-cmd-box" data-testid="licensing-install-command">
                {activeInstallCmd}
              </div>
            </div>

            <div className="licensing-install-footer">
              <span className="licensing-star-hint">
                <Heart size={13} fill="#e11d48" color="#e11d48" /> Hãy tặng 1 Star trên GitHub để lan tỏa SPanel!
              </span>
              <button
                type="button"
                onClick={() => copyTextValue(activeInstallCmd, 'Đã sao chép lệnh cài đặt SPanel.', 'install')}
              >
                {copiedKey === 'install' ? <Check size={14} /> : <Copy size={14} />}
                {copiedKey === 'install' ? 'Đã sao chép' : 'Sao chép lệnh cài đặt'}
              </button>
            </div>
          </div>
        </div>
      </div>

      {/* UNLOCKED ENTERPRISE CAPABILITIES MATRIX */}
      <div className="licensing-panel">
        <div className="licensing-panel-head">
          <div>
            <h3 className="licensing-panel-title">
              <Sparkles size={18} />
              Danh mục Tính năng Enterprise Đã Mở Khóa (100% Free Forever)
            </h3>
            <p className="licensing-panel-sub">
              Toàn bộ các phân hệ cao cấp dưới đây đều được tích hợp sẵn và mở khóa không giới hạn trên mọi máy chủ SPanel.
            </p>
          </div>
          {capabilities.length > 0 && (
            <span className="licensing-cap-count">
              <Check size={13} /> {capabilities.length}/{capabilities.length} Unlocked
            </span>
          )}
        </div>

        <div className="licensing-cap-grid">
          {capabilities.map((cap) => {
            const IconComponent = CAPABILITY_ICONS[cap.key] || Sparkles;
            return (
              <div key={cap.key} className="licensing-cap-card">
                <div className="licensing-cap-top">
                  <span className="licensing-cap-icon" aria-hidden="true">
                    <IconComponent size={17} />
                  </span>
                  <span className="licensing-cap-badge">
                    <Check size={11} /> {cap.status || 'Unlocked 100%'}
                  </span>
                </div>
                <h4 className="licensing-cap-title">{cap.title}</h4>
                <p className="licensing-cap-desc">{cap.desc}</p>
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
