import React, { useState, useEffect } from 'react';
import { RefreshCw, CheckCircle2, ShieldAlert } from 'lucide-react';
import { t } from '../i18n.js';

export function ServerTlsPage({ request, isAdmin }) {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);

  async function loadData() {
    setLoading(true);
    const res = await request('/server-tls');
    if (res) setData(res);
    setLoading(false);
  }

  useEffect(() => {
    if (isAdmin) loadData();
  }, [isAdmin]);

  if (!isAdmin) return null;

  return (
    <div className="section custom-da-page" style={{ animation: 'fade-in 0.3s ease-out' }}>
      <div className="section-title" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px', flexWrap: 'wrap', gap: '10px' }}>
        <h2 style={{ margin: 0, fontSize: '24px', fontWeight: '500', color: 'var(--text)' }}>
          {t('Server TLS Certificate')}
        </h2>
        <button type="button" className="secondary" onClick={loadData} disabled={loading}>
          <RefreshCw size={14} /> {t('Refresh')}
        </button>
      </div>

      <div className="card" style={{ padding: 0, overflow: 'hidden', border: '1px solid var(--border)', width: '100%', alignItems: 'stretch', marginBottom: '24px', background: 'var(--surface)' }}>
        <div style={{ background: 'var(--surface-alt)', padding: '15px 20px', borderBottom: '1px solid var(--border)', display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
          <div style={{ display: 'flex', flexDirection: 'column' }}>
            <span style={{ color: 'var(--text)', fontSize: '16px', fontWeight: '600' }}>{t('Status')}</span>
            <span style={{ color: 'var(--text-muted)', fontSize: '13px', marginTop: '4px' }}>{t('Status report for the server TLS certificate and key. It will report missing files, key and certificate mismatches, and certificate validity problems.')}</span>
          </div>
        </div>
        <div style={{ width: '100%', overflowX: 'auto' }}>
          <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', fontSize: '14px' }}>
            <tbody>
              <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface)' }}>
                <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)', width: '30%' }}>{t('Key File')}</td>
                <td style={{ padding: '14px 20px' }}>
                  {data?.key_valid ? <span className="badge ok"><CheckCircle2 size={12} /> {t('Valid')}</span> : <span className="badge danger"><ShieldAlert size={12} /> {t('Missing')}</span>}
                </td>
              </tr>
              <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface-alt)' }}>
                <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Certificate File')}</td>
                <td style={{ padding: '14px 20px' }}>
                  {data?.cert_valid ? <span className="badge ok"><CheckCircle2 size={12} /> {t('Valid')}</span> : <span className="badge danger"><ShieldAlert size={12} /> {t('Missing')}</span>}
                </td>
              </tr>
              <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface)' }}>
                <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Panel Over HTTPS')}</td>
                <td style={{ padding: '14px 20px' }}>
                  {data?.panel_https ? <span className="badge ok"><CheckCircle2 size={12} /> {t('Enabled')}</span> : <span className="badge">{t('Disabled')}</span>}
                </td>
              </tr>
              <tr style={{ background: 'var(--surface-alt)' }}>
                <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Automatic Certificates')}</td>
                <td style={{ padding: '14px 20px', display: 'flex', alignItems: 'center', gap: '10px', flexWrap: 'wrap' }}>
                  {data?.auto_cert ? <span className="badge ok"><CheckCircle2 size={12} /> {t('Enabled')}</span> : <span className="badge">{t('Disabled')}</span>}
                  {data?.auto_cert && <span className="hint">{t('Managed automatically via Certbot timer')}</span>}
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>

      {data?.main_cert && Object.keys(data.main_cert).length > 0 && (
        <div className="card mt-4" style={{ padding: 0, overflow: 'hidden', border: '1px solid var(--border)', width: '100%', alignItems: 'stretch', background: 'var(--surface)' }}>
          <div style={{ background: 'var(--surface-alt)', padding: '15px 20px', borderBottom: '1px solid var(--border)', display: 'flex', flexDirection: 'column' }}>
            <span style={{ color: 'var(--text)', fontSize: '16px', fontWeight: '600' }}>{t('Main TLS certificate')}</span>
            <span style={{ color: 'var(--text-muted)', fontSize: '13px', marginTop: '4px' }}>{t('Detailed information about the main server TLS certificate. It makes it easy to check the certificate expiration time and domains for which this certificate can be used.')}</span>
          </div>
          <div style={{ width: '100%', overflowX: 'auto' }}>
            <table style={{ width: '100%', borderCollapse: 'collapse', textAlign: 'left', fontSize: '14px' }}>
              <tbody>
                <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface)' }}>
                  <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)', width: '30%' }}>{t('Subject')}</td>
                  <td style={{ padding: '14px 20px', color: 'var(--text)' }}>{data.main_cert.subject || '-'}</td>
                </tr>
                <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface-alt)' }}>
                  <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Issuer')}</td>
                  <td style={{ padding: '14px 20px', color: 'var(--text)' }}>{data.main_cert.issuer || '-'}</td>
                </tr>
                <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface)' }}>
                  <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Issued on')}</td>
                  <td style={{ padding: '14px 20px', color: 'var(--text)' }}>{data.main_cert.issued_on || '-'}</td>
                </tr>
                <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface-alt)' }}>
                  <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Expires in')}</td>
                  <td style={{ padding: '14px 20px', color: 'var(--text)' }}>{data.main_cert.expires_in || '-'}</td>
                </tr>
                <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface)' }}>
                  <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Domain names')}</td>
                  <td style={{ padding: '14px 20px', color: 'var(--text)', wordBreak: 'break-all' }}>{data.main_cert.domains || '-'}</td>
                </tr>
                <tr style={{ borderBottom: '1px solid var(--border)', background: 'var(--surface-alt)' }}>
                  <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Key type')}</td>
                  <td style={{ padding: '14px 20px', color: 'var(--text)' }}>{data.main_cert.key_type || '-'}</td>
                </tr>
                <tr style={{ background: 'var(--surface)' }}>
                  <td style={{ padding: '14px 20px', fontWeight: '500', color: 'var(--text-secondary)' }}>{t('Serial number')}</td>
                  <td style={{ padding: '14px 20px', fontFamily: 'monospace', fontSize: '14px', color: 'var(--primary-ink, var(--primary))', fontWeight: '600', wordBreak: 'break-all' }}>{data.main_cert.serial_number || '-'}</td>
                </tr>
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}
