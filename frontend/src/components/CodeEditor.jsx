import React, { useEffect, useRef } from 'react';
import { useThemeName } from '../hooks/useTheme.jsx';
import { aceModeName } from '../utils/appFormatters.js';
import { EDITOR_FONT_FAMILY } from '../utils/appConstants.js';

export const ACE_THEMES = { light: 'ace/theme/textmate', dark: 'ace/theme/tomorrow_night' };
export const aceThemeFor = theme => ACE_THEMES[theme] || ACE_THEMES.light;

let _aceBundlePromise = null;
export function loadAceBundle() {
  if (!_aceBundlePromise) {
    _aceBundlePromise = (async () => {
      const mod = await import('ace-builds/src-noconflict/ace');
      const aceInstance = mod.default || mod;
      await Promise.all([
        import('ace-builds/src-noconflict/ext-language_tools'),
        import('ace-builds/src-noconflict/ext-searchbox'),
        import('ace-builds/src-noconflict/mode-css'),
        import('ace-builds/src-noconflict/mode-html'),
        import('ace-builds/src-noconflict/mode-ini'),
        import('ace-builds/src-noconflict/mode-javascript'),
        import('ace-builds/src-noconflict/mode-json'),
        import('ace-builds/src-noconflict/mode-php'),
        import('ace-builds/src-noconflict/mode-text'),
        import('ace-builds/src-noconflict/mode-yaml'),
        import('ace-builds/src-noconflict/theme-textmate'),
        import('ace-builds/src-noconflict/theme-tomorrow_night'),
      ]);
      return aceInstance;
    })().catch(err => {
      _aceBundlePromise = null;
      throw err;
    });
  }
  return _aceBundlePromise;
}

export function CodeEditor({ value, mode, disabled, onChange, onCursorChange }) {
  const hostRef = useRef(null);
  const editorRef = useRef(null);
  const suppressChangeRef = useRef(false);
  const onChangeRef = useRef(onChange);
  const onCursorChangeRef = useRef(onCursorChange);
  const valueRef = useRef(value);
  const modeRef = useRef(mode);
  const disabledRef = useRef(disabled);
  const themeName = useThemeName();
  const themeRef = useRef(themeName);

  useEffect(() => { onChangeRef.current = onChange; }, [onChange]);
  useEffect(() => { onCursorChangeRef.current = onCursorChange; }, [onCursorChange]);
  useEffect(() => { valueRef.current = value; }, [value]);
  useEffect(() => { modeRef.current = mode; }, [mode]);
  useEffect(() => { disabledRef.current = disabled; }, [disabled]);
  useEffect(() => {
    themeRef.current = themeName;
    editorRef.current?.setTheme(aceThemeFor(themeName));
  }, [themeName]);

  useEffect(() => {
    if (!hostRef.current) return undefined;
    let cancelled = false;
    let cleanupEditor = null;
    loadAceBundle().then(ace => {
      if (cancelled || !hostRef.current) return;
      const editor = ace.edit(hostRef.current, {
        mode: `ace/mode/${aceModeName(modeRef.current)}`,
        theme: aceThemeFor(themeRef.current),
        value: valueRef.current || '',
        readOnly: !!disabledRef.current,
        showPrintMargin: false,
        highlightActiveLine: true,
        fontSize: 13,
        tabSize: 2,
        useSoftTabs: true,
        wrap: false,
        selectionStyle: 'text',
      });

      editor.setOptions({
        enableBasicAutocompletion: true,
        enableLiveAutocompletion: true,
        enableMatchBrackets: true,
        enableSnippets: false,
        fontFamily: EDITOR_FONT_FAMILY,
      });
      editor.session.setUseWorker(false);
      editor.session.setNewLineMode('unix');

      let destroyed = false;
      const reportCursor = () => {
        if (destroyed || !editorRef.current || !onCursorChangeRef.current) return;
        const pos = editorRef.current.getCursorPosition();
        onCursorChangeRef.current({ line: pos.row + 1, column: pos.column + 1 });
      };
      const handleChange = () => {
        if (destroyed || !editorRef.current) return;
        if (!suppressChangeRef.current) {
          if (onChangeRef.current) onChangeRef.current(editorRef.current.getValue());
        }
      };

      editor.session.on('change', handleChange);
      editor.selection.on('changeCursor', reportCursor);
      editorRef.current = editor;
      reportCursor();

      cleanupEditor = () => {
        destroyed = true;
        editor.session.off('change', handleChange);
        editor.selection.off('changeCursor', reportCursor);
        editor.destroy();
        editorRef.current = null;
        if (hostRef.current) hostRef.current.textContent = '';
      };
    }).catch(() => {});

    return () => {
      cancelled = true;
      if (cleanupEditor) cleanupEditor();
    };
  }, []);

  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    const nextValue = value || '';
    if (nextValue === editor.getValue()) return;
    const cursor = editor.getCursorPosition();
    suppressChangeRef.current = true;
    editor.setValue(nextValue, -1);
    const newRow = Math.max(0, Math.min(cursor.row, editor.session.getLength() - 1));
    editor.moveCursorTo(newRow, cursor.column);
    suppressChangeRef.current = false;
  }, [value]);

  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    editor.session.setMode(`ace/mode/${aceModeName(mode)}`);
  }, [mode]);

  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    editor.setReadOnly(!!disabled);
  }, [disabled]);

  return <div className="code-editor-host" ref={hostRef}></div>;
}
