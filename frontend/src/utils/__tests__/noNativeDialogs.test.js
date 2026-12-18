import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const SRC_DIR = path.resolve(__dirname, '..', '..');

function walkSourceFiles(dir, out = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === '__tests__' || entry.name === 'node_modules') continue;
      walkSourceFiles(full, out);
    } else if (entry.name.endsWith('.js') || entry.name.endsWith('.jsx')) {
      if (entry.name === 'ConfirmDialog.jsx') continue;
      out.push(full);
    }
  }
  return out;
}

function stripCommentsAndStrings(code) {
  let out = '';
  let i = 0;
  const n = code.length;
  while (i < n) {
    const ch = code[i];
    if (ch === '/' && code[i + 1] === '/') {
      while (i < n && code[i] !== '\n') i += 1;
      continue;
    }
    if (ch === '/' && code[i + 1] === '*') {
      i += 2;
      while (i < n && !(code[i] === '*' && code[i + 1] === '/')) i += 1;
      i += 2;
      continue;
    }
    if (ch === "'" || ch === '"' || ch === '`') {
      const q = ch;
      out += ' ';
      i += 1;
      while (i < n) {
        if (code[i] === '\\') {
          i += 2;
          continue;
        }
        if (code[i] === q) {
          i += 1;
          break;
        }
        if (code[i] === '\n') out += '\n';
        i += 1;
      }
      continue;
    }
    out += ch;
    i += 1;
  }
  return out;
}

describe('PR-02 guard: zero native browser confirm/alert/prompt calls', () => {
  it('bans native confirm(), alert(), and prompt() across frontend/src', () => {
    const violations = [];
    const nativeCallRe = /(?<![.\w$])(?:window\.)?(confirm|alert|prompt)\s*\(/g;

    for (const file of walkSourceFiles(SRC_DIR)) {
      const raw = fs.readFileSync(file, 'utf8');
      const cleaned = stripCommentsAndStrings(raw);
      const lines = cleaned.split('\n');
      lines.forEach((line, idx) => {
        if (nativeCallRe.test(line)) {
          violations.push(`${path.relative(SRC_DIR, file)}:${idx + 1}: ${line.trim()}`);
        }
        nativeCallRe.lastIndex = 0;
      });
    }

    expect(violations).toEqual([]);
  });
});
