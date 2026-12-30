/**
 * Curated SPanel-compatible Docker & Docker Compose starter templates and quick exec presets.
 * Every Compose template follows SPanel's sandbox allowlist (`backend/app/services/compose.py`):
 * - Prebuilt images only (no `build:`), relative bind mounts (`./...`), named volumes for DB/Redis,
 *   unprivileged Nginx (`nginxinc/nginx-unprivileged:1.27-alpine` on port 8080), and `.env` interpolation.
 */

export const DOCKER_STARTER_TEMPLATES = [
  {
    id: 'fullstack_ai',
    label: 'Full-Stack AI (Node + pgvector + Redis + Nginx)',
    description: 'Node.js API & Worker + PostgreSQL 16 (pgvector) + Redis 7 + Nginx SPA/WebSocket router.',
    kind: 'compose',
    name: 'ai-platform',
    memory_limit_mb: '1024',
    cpu_limit: '1',
    web_service: 'web',
    container_port: '8080',
    env: [
      'POSTGRES_USER=app_user',
      'POSTGRES_DB=app_db',
      'POSTGRES_PASSWORD=ChangeMeStrongDbPass2026!',
      'REDIS_PASSWORD=ChangeMeStrongRedisPass2026!',
      'DATABASE_URL=postgresql://app_user:ChangeMeStrongDbPass2026!@postgres:5432/app_db',
      'REDIS_URL=redis://:ChangeMeStrongRedisPass2026!@redis:6379',
    ].join('\n'),
    compose_source: `services:
  postgres:
    image: pgvector/pgvector:pg16
    mem_limit: 512m
    environment:
      POSTGRES_USER: \${POSTGRES_USER:-app_user}
      POSTGRES_PASSWORD: \${POSTGRES_PASSWORD}
      POSTGRES_DB: \${POSTGRES_DB:-app_db}
    volumes:
      - pg_data:/var/lib/postgresql/data
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U \${POSTGRES_USER:-app_user} -d \${POSTGRES_DB:-app_db}"]
      interval: 10s
      timeout: 5s
      retries: 5

  redis:
    image: redis:7-alpine
    mem_limit: 256m
    command: ["redis-server", "--requirepass", "\${REDIS_PASSWORD}", "--appendonly", "yes"]
    volumes:
      - redis_data:/data

  backend:
    image: node:22-alpine
    working_dir: /app
    command: ["node", "--env-file=.env", "dist/index.js"]
    mem_limit: 1024m
    depends_on:
      - postgres
      - redis
    environment:
      NODE_ENV: production
      PORT: "4000"
      BACKUP_STORAGE_DIR: /app/backups
      DATABASE_URL: \${DATABASE_URL}
      REDIS_URL: \${REDIS_URL}
    volumes:
      - ./backend:/app
    expose:
      - "4000"

  worker:
    image: node:22-alpine
    working_dir: /app
    command: ["node", "--env-file=.env", "dist/worker.js"]
    mem_limit: 512m
    depends_on:
      - postgres
      - redis
    environment:
      NODE_ENV: production
      BACKUP_STORAGE_DIR: /app/backups
      DATABASE_URL: \${DATABASE_URL}
      REDIS_URL: \${REDIS_URL}
    volumes:
      - ./backend:/app

  web:
    image: nginxinc/nginx-unprivileged:1.27-alpine
    mem_limit: 256m
    depends_on:
      - backend
    volumes:
      - ./public_html:/usr/share/nginx/html:ro
      - ./nginx.conf:/etc/nginx/conf.d/default.conf:ro
    ports:
      - "8080:8080"

volumes:
  pg_data:
  redis_data:
`,
  },
  {
    id: 'node_pg_redis',
    label: 'Node.js API + PostgreSQL + Redis',
    description: 'Node.js 22 backend directly exposed behind domain + PostgreSQL 16 + Redis 7.',
    kind: 'compose',
    name: 'node-stack',
    memory_limit_mb: '1024',
    cpu_limit: '1',
    web_service: 'app',
    container_port: '3000',
    env: [
      'POSTGRES_USER=app_user',
      'POSTGRES_DB=app_db',
      'POSTGRES_PASSWORD=ChangeMeStrongDbPass2026!',
      'REDIS_PASSWORD=ChangeMeStrongRedisPass2026!',
    ].join('\n'),
    compose_source: `services:
  postgres:
    image: postgres:16-alpine
    mem_limit: 512m
    environment:
      POSTGRES_USER: \${POSTGRES_USER:-app_user}
      POSTGRES_PASSWORD: \${POSTGRES_PASSWORD}
      POSTGRES_DB: \${POSTGRES_DB:-app_db}
    volumes:
      - pg_data:/var/lib/postgresql/data

  redis:
    image: redis:7-alpine
    mem_limit: 256m
    command: ["redis-server", "--requirepass", "\${REDIS_PASSWORD}"]
    volumes:
      - redis_data:/data

  app:
    image: node:22-alpine
    working_dir: /app
    command: ["node", "dist/index.js"]
    mem_limit: 512m
    depends_on:
      - postgres
      - redis
    environment:
      NODE_ENV: production
      PORT: "3000"
      DATABASE_URL: postgresql://\${POSTGRES_USER:-app_user}:\${POSTGRES_PASSWORD}@postgres:5432/\${POSTGRES_DB:-app_db}
      REDIS_URL: redis://:\${REDIS_PASSWORD}@redis:6379
    volumes:
      - ./app:/app
    ports:
      - "3000:3000"

volumes:
  pg_data:
  redis_data:
`,
  },
  {
    id: 'n8n',
    label: 'n8n Automation (Docker)',
    description: 'Single-container n8n workflow automation ready for HTTPS webhooks.',
    kind: 'docker',
    name: 'n8n',
    image: 'n8nio/n8n:latest',
    container_port: '5678',
    memory_limit_mb: '1024',
    cpu_limit: '1',
    env: [
      'GENERIC_TIMEZONE=Asia/Ho_Chi_Minh',
      'N8N_SECURE_COOKIE=true',
    ].join('\n'),
  },
  {
    id: 'uptime_kuma',
    label: 'Uptime Kuma (Docker)',
    description: 'Self-hosted uptime monitoring dashboard on a single container.',
    kind: 'docker',
    name: 'uptime-kuma',
    image: 'louislam/uptime-kuma:1',
    container_port: '3001',
    memory_limit_mb: '512',
    cpu_limit: '1',
    env: 'TZ=Asia/Ho_Chi_Minh',
  },
];

export const DOCKER_EXEC_PRESETS = [
  {
    id: 'pg_init_sql',
    label: 'Import SQL file (psql)',
    serviceHint: 'postgres',
    command: 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"',
    stdinRelPath: 'infra/postgres/init.sql',
  },
  {
    id: 'pg_list_tables',
    label: 'List PostgreSQL tables',
    serviceHint: 'postgres',
    command: 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "\\dt"',
    stdinRelPath: '',
  },
  {
    id: 'node_npm_ci',
    label: 'Install Node prod deps',
    serviceHint: 'backend',
    command: 'npm ci --omit=dev',
    stdinRelPath: '',
  },
  {
    id: 'inspect_app_dir',
    label: 'Inspect /app files',
    serviceHint: 'backend',
    command: 'ls -la /app',
    stdinRelPath: '',
  },
];
