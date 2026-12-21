import fs from 'node:fs';
import path from 'node:path';
import { describe, expect, it } from 'vitest';
import { keptInEnglish, vi } from '../../locales/vi.js';

const SRC_ROOT = path.resolve(import.meta.dirname, '..', '..');
const VN_CHAR_RE = /[àáạảãâầấậẩẫăằắặẳẵèéẹẻẽêềếệểễìíịỉĩòóọỏõôồốộổỗơờớợởỡùúụủũưừứựửữỳýỵỷỹđÀÁẠẢÃÂẦẤẬẨẪĂẰẮẶẲẴÈÉẸẺẼÊỀẾỆỂỄÌÍỊỈĨÒÓỌỎÕÔỒỐỘỔỖƠỜỚỢỞỠÙÚỤỦŨƯỪỨỰỬỮỲÝỴỶỸĐ]/;
const T_CALL_RE = /\bt\(\s*(?:'((?:\\.|[^'])*)'|"((?:\\.|[^"])*)")/g;

function walkJsx(dir, acc = []) {
  for (const entry of fs.readdirSync(dir, { withFileTypes: true })) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      if (entry.name === '__tests__' || entry.name === 'node_modules') continue;
      walkJsx(full, acc);
    } else if (entry.name.endsWith('.jsx')) {
      acc.push(full);
    }
  }
  return acc;
}

describe('PR-25 i18n full coverage & canonical English keys guard', () => {
  const covered = new Set([...Object.keys(vi), ...keptInEnglish]);
  const files = walkJsx(SRC_ROOT);

  it('has zero hardcoded Vietnamese strings inside t(...) keys across frontend/src', () => {
    const violations = [];
    for (const file of files) {
      const text = fs.readFileSync(file, 'utf8');
      for (const match of text.matchAll(T_CALL_RE)) {
        const raw = match[1] ?? match[2] ?? '';
        const key = raw.replace(/\\'/g, "'").replace(/\\"/g, '"');
        if (VN_CHAR_RE.test(key)) {
          violations.push(`${path.relative(SRC_ROOT, file)}: ${key}`);
        }
      }
    }
    expect(violations).toEqual([]);
  });

  it('covers 100% of static t(...) keys in frontend/src via vi.js or keptInEnglish', () => {
    const missing = [];
    for (const file of files) {
      const text = fs.readFileSync(file, 'utf8');
      for (const match of text.matchAll(T_CALL_RE)) {
        const raw = match[1] ?? match[2] ?? '';
        const key = raw.replace(/\\n/g, '\n').replace(/\\'/g, "'").replace(/\\"/g, '"');
        if (key.length > 1 && !covered.has(key)) {
          missing.push(`${path.relative(SRC_ROOT, file)}: ${key}`);
        }
      }
    }
    expect(missing).toEqual([]);
  });

  it('has zero hardcoded Vietnamese text outside t(...) in Licensing.jsx (Y25)', () => {
    const licensingPath = path.join(SRC_ROOT, 'pages', 'Licensing.jsx');
    const text = fs.readFileSync(licensingPath, 'utf8');
    // Strip comments and check entire file has zero Vietnamese diacritics
    const noComments = text.replace(/\/\*[\s\S]*?\*\//g, '').replace(/\/\/[^\n]*/g, '');
    expect(VN_CHAR_RE.test(noComments)).toBe(false);
  });
});
