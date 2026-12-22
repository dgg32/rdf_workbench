<script>
  // Read-only source excerpt with file line numbers and highlighted line ranges.
  /** @type {{ title: string, pane: {file: string, graph: string, text: string, first_line: number,
   *           highlight: number[][]} | null, note?: string, emptyText?: string, wholeIfNoHighlight?: boolean,
   *           linked?: {file: string, text: string, first_line: number, via: string, subject: string, used: boolean}[] }} */
  let { title, pane, note = '', emptyText = 'No source available.', wholeIfNoHighlight = false, linked = [] } = $props();

  let lines = $derived(pane ? pane.text.replace(/\n$/, '').split('\n') : []);
  // blocks of linked resources (shown below the main block, with their own file line numbers)
  let extra = $derived((linked || []).map((l) => ({ ...l, lines: l.text.replace(/^\n+/, '').replace(/\n$/, '').split('\n'),
    first: l.first_line + (l.text.match(/^\n*/)[0].length) })));

  function isHl(n) {
    if (!pane) return false;
    if (!pane.highlight.length) return wholeIfNoHighlight;
    return pane.highlight.some(([a, b]) => n >= a && n <= b);
  }
  function isComment(line) {
    return /^\s*#/.test(line);
  }
</script>

<div class="pane">
  <div class="head">
    <span class="title">{title}</span>
    {#if pane}<span class="muted mono">{pane.file}:{pane.first_line}</span>{/if}
  </div>
  {#if note}<div class="note">{note}</div>{/if}
  {#if pane}
    <pre class="code">{#each lines as line, i}{@const n = pane.first_line + i}<span class="line" class:hl={isHl(n)} class:comment={isComment(line)}><span class="ln">{n}</span>{line || ' '}
</span>{/each}{#each extra as l}<span class="sep" class:used={l.used}>linked via {l.via}: {l.subject}{l.file !== pane.file ? ` (${l.file})` : ''}{l.used ? ' · used by this rule' : ''}
</span>{#each l.lines as line, i}<span class="line" class:comment={isComment(line)}><span class="ln">{l.first + i}</span>{line || ' '}
</span>{/each}{/each}</pre>
  {:else}
    <div class="muted empty">{emptyText}</div>
  {/if}
</div>

<style>
  .pane { display: flex; flex-direction: column; min-height: 0; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; }
  .head { display: flex; justify-content: space-between; gap: 8px; padding: 4px 10px; background: var(--panel-2); border-bottom: 1px solid var(--border); font-size: 12px; }
  .title { font-weight: 600; }
  .note { padding: 5px 10px; background: color-mix(in srgb, var(--error) 12%, transparent); color: var(--error); font-size: 12px; border-bottom: 1px solid var(--border); }
  .code { margin: 0; padding: 4px 0; overflow: auto; font: 12px/1.5 var(--mono); flex: 1; background: var(--panel); }
  .line { display: block; padding-right: 12px; white-space: pre; }
  .line.comment { color: var(--muted); }
  .line.hl { background: color-mix(in srgb, var(--error) 14%, transparent); box-shadow: inset 3px 0 0 var(--error); }
  .ln { display: inline-block; width: 3.5em; padding-right: 1em; text-align: right; color: var(--muted); opacity: 0.7; user-select: none; }
  .empty { padding: 10px; }
  .sep { display: block; margin-top: 6px; padding: 2px 10px; border-top: 1px dashed var(--border); color: var(--muted); font: italic 11px/1.6 var(--sans, inherit); white-space: pre; }
  .sep.used { color: var(--error); font-weight: 600; }
</style>
