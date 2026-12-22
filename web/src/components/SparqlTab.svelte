<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { ui, ROLE_COLORS } from '../lib/state.svelte.js';
  import Term from './Term.svelte';

  // The query text and graph scope survive tab switches and reloads (per browser).
  const DRAFT_KEY = 'rdfwb.sparql.' + ui.project.root;
  const SCOPE_KEY = 'rdfwb.sparqlScope.' + ui.project.root;

  let editorEl;
  let view;
  let stored = $state([]);
  let result = $state(null);
  let err = $state(null);
  let running = $state(false);
  let csvQnames = $state(false);
  // null = all enabled graphs; otherwise an explicit list of graph IRIs
  let scope = $state(readJSON(SCOPE_KEY, null));

  function readJSON(key, fallback) {
    try { const v = localStorage.getItem(key); return v === null ? fallback : JSON.parse(v); } catch { return fallback; }
  }
  function writeJSON(key, v) {
    try { localStorage.setItem(key, JSON.stringify(v)); } catch { /* ignore */ }
  }

  let setText = () => {};
  onMount(() => {
    let destroyed = false;
    import('../lib/editor.js').then((m) => {
      if (destroyed) return;
      setText = m.setText;
      mountEditor(m.createEditor);
    });
    return () => {
      destroyed = true;
      view?.destroy();
    };
  });

  function mountEditor(createEditor) {
    const draft = readJSON(DRAFT_KEY, null);
    view = createEditor(editorEl, {
      doc: draft ?? '',
      lang: 'sparql',
      onChange: (text) => writeJSON(DRAFT_KEY, text),
      onRun: runQuery,
    });
    api.get('/api/sparql/stored').then((d) => {
      stored = d.queries;
      if (draft === null) setText(view, d.default);
    });
  }

  function loadStored(e) {
    const name = e.currentTarget.value;
    e.currentTarget.value = '';
    if (name === '__default') {
      api.get('/api/sparql/stored').then((d) => setText(view, d.default));
    } else {
      const q = stored.find((s) => s.file === name);
      if (q) setText(view, q.text);
    }
    view.focus();
  }

  let graphs = $derived([
    ...ui.project.graphs.filter((g) => !g.error),
    ...(ui.project.reasoning?.enabled ? [{ iri: 'urn:workbench:inferred', role: 'inferred', enabled: true }] : []),
  ]);
  let effectiveScope = $derived(scope ?? graphs.filter((g) => g.enabled).map((g) => g.iri));

  function toggleScope(iri, on) {
    const s = new Set(effectiveScope);
    on ? s.add(iri) : s.delete(iri);
    scope = graphs.map((g) => g.iri).filter((g) => s.has(g));
    writeJSON(SCOPE_KEY, scope);
  }
  function resetScope() {
    scope = null;
    writeJSON(SCOPE_KEY, null);
  }

  async function runQuery() {
    running = true;
    err = null;
    try {
      result = await api.post('/api/sparql', { query: view.state.doc.toString(), graphs: scope, lang: ui.lang });
    } catch (e) {
      err = e.message;
      result = null;
    } finally {
      running = false;
    }
  }

  async function exportCsv() {
    err = null;
    try {
      const res = await fetch('/api/sparql/csv', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ query: view.state.doc.toString(), graphs: scope, qnames: csvQnames }),
      });
      if (!res.ok) throw new Error((await res.json()).detail ?? res.statusText);
      const url = URL.createObjectURL(await res.blob());
      const a = Object.assign(document.createElement('a'), { href: url, download: 'results.csv' });
      a.click();
      URL.revokeObjectURL(url);
    } catch (e) {
      err = e.message;
    }
  }

  const isMac = typeof navigator !== 'undefined' && /Mac/.test(navigator.platform);
</script>

<div class="sparql">
  <div class="toolbar">
    <button class="primary" onclick={runQuery} disabled={running} title="Run ({isMac ? '⌘' : 'Ctrl'}+Enter)">
      {running ? 'Running…' : 'Run'}
    </button>
    <select onchange={loadStored} title="Load a query">
      <option value="">Load query…</option>
      <option value="__default">New query with project prefixes</option>
      {#if stored.length}
        <optgroup label="Project .rq files">
          {#each stored as q (q.file)}<option value={q.file}>{q.file}</option>{/each}
        </optgroup>
      {/if}
    </select>
    <div class="spacer"></div>
    <label class="muted"><input type="checkbox" bind:checked={csvQnames} /> QNames in CSV</label>
    <button onclick={exportCsv} title="Download all rows as CSV">Export CSV</button>
  </div>

  <div class="scope">
    <span class="muted">Graphs:</span>
    {#each graphs as g (g.iri)}
      <label class="g" style:--c={ROLE_COLORS[g.role]} title="{g.iri} ({g.role}){g.enabled ? '' : ', switched off in Graphs'}">
        <input type="checkbox" checked={effectiveScope.includes(g.iri)}
          onchange={(e) => toggleScope(g.iri, e.currentTarget.checked)} />
        <span class:off={!g.enabled} class:inferred={g.role === 'inferred'}>{g.iri.replace(/^urn:(graph|workbench):/, '')}</span>
      </label>
    {/each}
    {#if scope}
      <button class="small" onclick={resetScope} title="Use the graphs switched on in the Graphs tab">use enabled graphs</button>
    {:else}
      <span class="muted small-note">(= graphs switched on)</span>
    {/if}
  </div>

  <div class="editor" bind:this={editorEl}></div>

  <div class="results">
    {#if err}
      <pre class="error">{err}</pre>
    {:else if result}
      <div class="meta muted">
        {#if result.type === 'ask'}
          ASK
        {:else}
          {result.rows.length}{result.truncated ? '+' : ''} {result.type === 'graph' ? 'triples' : 'rows'}
          {#if result.truncated}(showing the first {result.rows.length}; Export CSV has all){/if}
        {/if}
        · {result.elapsed_ms} ms · {result.graphs.length} graph{result.graphs.length === 1 ? '' : 's'}
      </div>
      {#if result.type === 'ask'}
        <div class="ask">{result.boolean ? 'true' : 'false'}</div>
      {:else}
        <div class="table-wrap">
          <table>
            <thead>
              <tr><th class="n">#</th>{#each result.vars as v}<th>?{v}</th>{/each}</tr>
            </thead>
            <tbody>
              {#each result.rows as row, i}
                <tr>
                  <td class="n muted">{i + 1}</td>
                  {#each row as cell}<td>{#if cell}<Term term={cell} />{/if}</td>{/each}
                </tr>
              {/each}
            </tbody>
          </table>
        </div>
      {/if}
    {:else}
      <div class="muted pad">Run a query to see results. IRIs in the results open in the Data tab.</div>
    {/if}
  </div>
</div>

<style>
  .sparql { display: grid; grid-template-rows: auto auto minmax(120px, 40%) 1fr; height: 100%; background: var(--panel); }
  .toolbar, .scope { display: flex; align-items: center; gap: 8px; padding: 6px 12px; flex-wrap: wrap; }
  .scope { border-bottom: 1px solid var(--border); padding-top: 0; }
  .primary { background: var(--accent); color: white; border-color: var(--accent); font-weight: 600; }
  .primary:hover:not(:disabled) { background: var(--accent); filter: brightness(1.1); }
  .spacer { flex: 1; }
  label { display: inline-flex; align-items: center; gap: 4px; }
  .g span { color: var(--c); }
  .g .off { text-decoration: line-through; opacity: 0.7; }
  .small { font-size: 11px; padding: 0 6px; }
  .small-note { font-size: 11px; }
  .editor { min-height: 0; overflow: hidden; border-bottom: 1px solid var(--border); }
  .results { min-height: 0; display: flex; flex-direction: column; }
  .meta { padding: 5px 12px; font-size: 12px; }
  .ask { padding: 10px 12px; font-size: 18px; font-weight: 600; }
  .table-wrap { overflow: auto; flex: 1; }
  table { border-collapse: collapse; width: max-content; min-width: 100%; }
  th, td { text-align: left; padding: 3px 10px; border-bottom: 1px solid var(--border); vertical-align: top; max-width: 520px; }
  th { position: sticky; top: 0; background: var(--panel-2); font-family: var(--mono); font-size: 12px; font-weight: 600; }
  .n { text-align: right; width: 1%; }
  pre.error { margin: 10px 12px; white-space: pre-wrap; font-family: var(--mono); font-size: 12px; }
  .pad { padding: 12px; }
</style>
