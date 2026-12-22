// CodeMirror 6 setup shared by the SPARQL editor (M2) and the Turtle shapes editor (M4).
import { basicSetup } from 'codemirror';
import { EditorView, keymap } from '@codemirror/view';
import { EditorState, Prec } from '@codemirror/state';
import { StreamLanguage, HighlightStyle, syntaxHighlighting } from '@codemirror/language';
import { sparql } from '@codemirror/legacy-modes/mode/sparql';
import { turtle } from '@codemirror/legacy-modes/mode/turtle';
import { tags as t } from '@lezer/highlight';
import { setDiagnostics, lintGutter } from '@codemirror/lint';

const LANGS = {
  sparql: StreamLanguage.define(sparql),
  turtle: StreamLanguage.define(turtle),
};

// Colours come from CSS variables, so the editor follows light / dark mode.
const highlight = HighlightStyle.define([
  { tag: [t.keyword, t.operatorKeyword], color: 'var(--cm-keyword)', fontWeight: '600' },
  { tag: [t.variableName, t.definition(t.variableName)], color: 'var(--cm-var)' },
  { tag: [t.string, t.special(t.string)], color: 'var(--cm-string)' },
  { tag: [t.number, t.bool, t.atom], color: 'var(--cm-number)' },
  { tag: [t.url, t.link], color: 'var(--cm-iri)' },
  { tag: [t.meta, t.typeName, t.tagName], color: 'var(--cm-prefix)' },
  { tag: t.comment, color: 'var(--muted)', fontStyle: 'italic' },
  { tag: [t.operator, t.punctuation, t.bracket], color: 'var(--muted)' },
]);

const theme = EditorView.theme({
  '&': { height: '100%', fontSize: '12.5px', backgroundColor: 'var(--panel)', color: 'var(--text)' },
  '.cm-scroller': { fontFamily: 'var(--mono)', lineHeight: '1.5' },
  '.cm-gutters': { backgroundColor: 'var(--panel-2)', color: 'var(--muted)', borderRight: '1px solid var(--border)' },
  '.cm-activeLine': { backgroundColor: 'var(--hover)' },
  '.cm-activeLineGutter': { backgroundColor: 'var(--hover)' },
  '&.cm-focused .cm-selectionBackground, .cm-selectionBackground, ::selection': {
    backgroundColor: 'var(--accent-soft) !important',
  },
  '.cm-cursor': { borderLeftColor: 'var(--text)' },
  '&.cm-focused': { outline: 'none' },
});

/**
 * @param {HTMLElement} parent
 * @param {{ doc: string, lang: 'sparql'|'turtle', onChange?: (text: string) => void,
 *           onRun?: () => void, readOnly?: boolean }} opts
 */
export function createEditor(parent, { doc, lang, onChange, onRun, readOnly = false }) {
  const extensions = [
    basicSetup,
    LANGS[lang],
    syntaxHighlighting(highlight),
    theme,
    EditorView.lineWrapping,
    EditorState.readOnly.of(readOnly),
    lintGutter(),
    EditorView.updateListener.of((u) => {
      if (u.docChanged && onChange) onChange(u.state.doc.toString());
    }),
  ];
  if (onRun) {
    extensions.push(Prec.highest(keymap.of([{ key: 'Mod-Enter', run: () => (onRun(), true) }])));
  }
  return new EditorView({ parent, state: EditorState.create({ doc, extensions }) });
}

export function setText(view, text) {
  view.dispatch({
    changes: { from: 0, to: view.state.doc.length, insert: text },
    selection: { anchor: 0 },
    scrollIntoView: true,
  });
}

/** Show one parse error ({line, col, end_line, end_col, message}, 1-based) or clear with null. */
export function showError(view, err) {
  const doc = view.state.doc;
  if (!err) {
    view.dispatch(setDiagnostics(view.state, []));
    return;
  }
  const pos = (line, col) => {
    const l = doc.line(Math.min(Math.max(line, 1), doc.lines));
    return Math.min(l.from + Math.max(col - 1, 0), l.to);
  };
  let from = pos(err.line, err.col);
  let to = pos(err.end_line ?? err.line, err.end_col ?? err.col + 1);
  if (to <= from) to = Math.min(from + 1, doc.length);
  if (from >= doc.length) from = Math.max(0, doc.length - 1);
  view.dispatch(setDiagnostics(view.state, [{ from, to, severity: 'error', message: err.message }]));
}

/** Put the cursor at the start of a 1-based line and scroll it to the top area. */
export function gotoLine(view, line) {
  const l = view.state.doc.line(Math.min(Math.max(line, 1), view.state.doc.lines));
  view.dispatch({ selection: { anchor: l.from }, effects: EditorView.scrollIntoView(l.from, { y: 'start', yMargin: 40 }) });
  view.focus();
}
