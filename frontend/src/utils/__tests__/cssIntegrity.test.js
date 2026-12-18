import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(__dirname, '..', '..');

function parseTopLevelRules(css) {
  const rules = [];
  let i = 0;
  const n = css.length;
  while (i < n) {
    while (i < n && /\s/.test(css[i])) i += 1;
    if (i >= n) break;
    if (css[i] === '/' && css[i + 1] === '*') {
      const end = css.indexOf('*/', i + 2);
      i = end === -1 ? n : end + 2;
      continue;
    }
    const brace = css.indexOf('{', i);
    if (brace === -1) break;
    const selector = css.slice(i, brace).trim();
    let depth = 1;
    let j = brace + 1;
    while (j < n && depth > 0) {
      if (css[j] === '{') depth += 1;
      else if (css[j] === '}') depth -= 1;
      j += 1;
    }
    const body = css.slice(brace + 1, j - 1);
    rules.push({ selector, body });
    i = j;
  }
  return rules;
}

function parseDeclarations(body) {
  const keys = new Set();
  for (const part of body.split(';')) {
    const cleaned = part.replace(/\/\*[\s\S]*?\*\//g, '').trim();
    const idx = cleaned.indexOf(':');
    if (idx > 0) keys.add(cleaned.slice(0, idx).trim().toLowerCase());
  }
  return keys;
}

describe('PR-03 guard: CSS consolidation & clean core pages', () => {
  it('style.css contains zero 100%-superseded duplicate top-level selector blocks', () => {
    const css = fs.readFileSync(path.join(SRC_DIR, 'style.css'), 'utf8');
    const rules = parseTopLevelRules(css).filter(r => !r.selector.startsWith('@'));
    const bySel = new Map();
    for (const r of rules) {
      const norm = r.selector.replace(/\s+/g, ' ');
      if (!bySel.has(norm)) bySel.set(norm, []);
      bySel.get(norm).push(parseDeclarations(r.body));
    }

    const redundant = [];
    for (const [sel, list] of bySel.entries()) {
      if (list.length < 2) continue;
      for (let i = 0; i < list.length - 1; i += 1) {
        const laterKeys = new Set();
        for (let k = i + 1; k < list.length; k += 1) {
          for (const key of list[k]) laterKeys.add(key);
        }
        if (list[i].size > 0 && [...list[i]].every(key => laterKeys.has(key))) {
          redundant.push(sel);
        }
      }
    }
    expect(redundant).toEqual([]);
  });

  it('ui-kit.css stays strictly scoped to .sp-ui-* and @media/@keyframes rules', () => {
    const css = fs.readFileSync(path.join(SRC_DIR, 'ui-kit.css'), 'utf8');
    const rules = parseTopLevelRules(css);
    const unscoped = [];
    for (const { selector } of rules) {
      if (selector.startsWith('@')) continue;
      const parts = selector.split(',').map(s => s.trim()).filter(Boolean);
      for (const part of parts) {
        if (!part.startsWith('.sp-ui-')) {
          unscoped.push(part);
        }
      }
    }
    expect(unscoped).toEqual([]);
  });

  it('core pages (Ssl, Sftp, Databases, PhpConfig) avoid static inline style={{}} clutter', () => {
    for (const page of ['Ssl.jsx', 'Sftp.jsx', 'Databases.jsx', 'PhpConfig.jsx']) {
      const content = fs.readFileSync(path.join(SRC_DIR, 'pages', page), 'utf8');
      const matches = [...content.matchAll(/style=\{\{([^}]+)\}\}/g)]
        .map(m => m[1].trim())
        // Allow dynamic CSS custom property bindings like '--php-cols'
        .filter(expr => !expr.startsWith("'--") && !expr.startsWith('"--'));
      expect(matches, `${page} should not have static inline styles`).toEqual([]);
    }
  });
});
