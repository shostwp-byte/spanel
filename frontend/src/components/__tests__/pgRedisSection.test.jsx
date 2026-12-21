import React from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { PgRedisSection } from '../PgRedisSection.jsx';

describe('PgRedisSection PostgreSQL & Redis ACL UI (PR-14)', () => {
  it('renders PostgreSQL databases and isolated Per-User Redis ACL prefix', () => {
    const html = renderToStaticMarkup(
      <PgRedisSection
        request={null}
        setNotice={() => {}}
        copyText={() => {}}
        initialState={{
          postgres_installed: true,
          redis_installed: true,
          postgres_databases: [
            { db_name: 'alice_laravel', db_user: 'alice_laravel', host: '127.0.0.1', port: 5432 },
          ],
          redis_acl: {
            redis_username: 'alice',
            key_prefix: 'user:alice:*',
            host: '127.0.0.1',
            port: 6379,
          },
          redis_socket: {
            socket_path: '/home/alice/.redis/redis.sock',
            memory_mb: 128,
          },
        }}
      />
    );

    expect(html).toContain('PostgreSQL Databases');
    expect(html).toContain('alice_laravel');
    expect(html).toContain('Per-User Redis Unix Socket');
    expect(html).toContain('/home/alice/.redis/redis.sock');
    expect(html).toContain('Socket Active');
    expect(html).toContain('Per-User Redis ACL');
    expect(html).toContain('user:alice:*');
    expect(html).toContain('Isolated ACL Active');
  });
});
