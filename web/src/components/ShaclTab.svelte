<script>
  import { api } from '../lib/api.js';
  import {
    ui, display, message, validateNow, setShaclMode, reportStale, openResource, setUseInferred,
  } from '../lib/state.svelte.js';
  import Term from './Term.svelte';
  import SourcePane from './SourcePane.svelte';
  import ShapesEditor from './ShapesEditor.svelte';

  let err = $state(null);
  let detail = $state(null);
  let collapsed = $state(new Set());

  async function run() {
    err = null;
    try { await validateNow(); } catch (e) { err = e.message; }
  }

  let report = $derived(ui.report);
  let byId = $derived(new Map((report?.results ?? []).map((r) => [r.id, r])));
  let selected = $derived(byId.get(ui.shaclSelected) ?? null);
  let mode = $derived(ui.project.validation?.mode ?? 'batch');

  $effect(() => {
    const id = ui.shaclSelected;
    const v = report?.version;
    detail = null;
    if (id === null || id === undefined || !report) return;
    api.get(`/api/shacl/result/${id}`).then((d) => {
      if (ui.shaclSelected === id && report?.version === v) detail = d;
    }).catch((e) => (err = e.message));
  });

  function toggleGroup(rule) {
    const s = new Set(collapsed);
    s.has(rule) ? s.delete(rule) : s.add(rule);
    collapsed = s;
  }

  function openFocus(r) {
    if (r.focus?.t === 'iri') openResource(r.focus.v);
  }

  function download(path, params) {
    const url = new URL(path, location.origin);
    for (const [k, v] of Object.entries(params ?? {})) url.searchParams.set(k, v);
    const a = Object.assign(document.createElement('a'), { href: url.toString() });
    a.click();
  }

  function graphNames(list) {
    return list.map((g) => g.replace(/^urn:graph:/, '')).join(' + ');
  }

  const SEV_CLASS = { Violation: 'sev-violation', Warning: 'sev-warning', Info: 'sev-info' };
</script>

<div class="shacl">
  <div class="views">
    <button class:on={ui.shaclView === 'editor'} onclick={() => (ui.shaclView = 'editor')}>Shapes editor</button>
    <button class:on={ui.shaclView === 'report'} onclick={() => (ui.shaclView = 'report')}>Validation</button>
  </div>
  {#if ui.shaclView === 'editor'}
    <div class="editor-wrap"><ShapesEditor /></div>
  {:else}
  <div class="toolbar">
    <button class="primary" onclick={run} disabled={ui.validating}>
      {ui.validating ? 'Validating…' : 'Validate now'}
    </button>
    <div class="seg" role="radiogroup" aria-label="Validation mode">
      <button role="radio" aria-checked={mode === 'batch'} class:on={mode === 'batch'}
        onclick={() => setShaclMode('batch')} title="Validate only when you press Validate now">Batch</button>
      <button role="radio" aria-checked={mode === 'on-save'} class:on={mode === 'on-save'}
        onclick={() => setShaclMode('on-save')}
        title="Also validate when you save or import; you then choose: import anyway and show violations, or reject">
        Validate on save</button>
    </div>
    <label class="muted small" title={ui.project.reasoning?.enabled ? 'Add the inferred triples (OWL 2 RL) to the data graph' : 'Switch Reasoning on first'}>
      <input type="checkbox" checked={!!ui.project.validation?.use_inferred} disabled={!ui.project.reasoning?.enabled}
        onchange={(e) => setUseInferred(e.currentTarget.checked)} />
      include inferred triples
    </label>
    {#if mode === 'on-save'}
      <span class="muted small">Saving or importing first shows new SHACL results; you choose to go ahead or not.</span>
    {/if}
    <div class="spacer"></div>
    {#if report}
      <button onclick={() => download('/api/shacl/report.ttl')}>Export Turtle</button>
      <button onclick={() => download('/api/shacl/report.txt', { langs: [...new Set([ui.lang, 'en', 'ja'])].join(',') })}>Export text</button>
    {/if}
  </div>

  {#if err}<div class="banner error-banner">{err}</div>{/if}

  {#if !report}
    <div class="empty muted">
      No report yet. <b>Validate now</b> checks the switched-on data graphs
      ({graphNames(ui.project.graphs.filter((g) => g.enabled && g.role !== 'shapes').map((g) => g.iri))})
      against the shapes graph(s) ({graphNames(ui.project.graphs.filter((g) => g.enabled && g.role === 'shapes').map((g) => g.iri)) || 'none switched on'}),
      without inference.
    </div>
  {:else}
    <div class="summary">
      {#if report.conforms}
        <span class="ok-badge">Conforms</span>
      {:else}
        <span class="fail-badge">{report.total} result{report.total === 1 ? '' : 's'}</span>
        <span>on <b>{report.focus_count}</b> focus node{report.focus_count === 1 ? '' : 's'}</span>
        {#each Object.entries(report.severity_counts) as [sev, n]}
          <span class="sev-chip {SEV_CLASS[sev]}">{n} {sev}</span>
        {/each}
      {/if}
      <span class="muted">· data: {graphNames(report.data_graphs)} · shapes: {graphNames(report.shapes_graphs)}
        · inference: {report.use_inferred ? 'included' : 'none'} · {report.elapsed_ms} ms</span>
      {#if reportStale()}
        <span class="stale">Data or graph switches changed since this report. <a class="link" onclick={run} role="button" tabindex="0" onkeydown={(e) => e.key === 'Enter' && run()}>Validate again</a></span>
      {/if}
    </div>

    <div class="body">
      <div class="list">
        {#each report.groups as g (g.rule)}
          {@const first = byId.get(g.results[0])}
          <div class="group">
            <button class="group-head {SEV_CLASS[g.severity]}" onclick={() => toggleGroup(g.rule)}>
              <span class="twisty">{collapsed.has(g.rule) ? '▸' : '▾'}</span>
              <span class="rule">{g.rule}</span>
              <span class="count">{g.count}</span>
              <span class="gtitle">{g.shapes === 1 ? message(first.messages).replace(/^\s*[\w-]+\s*[:：]\s*/, '') : `${g.shapes} shapes`}</span>
            </button>
            {#if !collapsed.has(g.rule)}
              {#each g.results as id (id)}
                {@const r = byId.get(id)}
                <div class="result {SEV_CLASS[r.severity]}" class:selected={ui.shaclSelected === id}
                  role="button" tabindex="0"
                  onclick={() => (ui.shaclSelected = id)}
                  onkeydown={(e) => e.key === 'Enter' && (ui.shaclSelected = id)}
                  ondblclick={() => openFocus(r)}>
                  <div class="r1">
                    <span class="focus">{r.focus?.t === 'iri' ? display(r.focus) : r.focus?.v}</span>
                    {#if r.path_text}<span class="path mono">{r.path_text}</span>{/if}
                    <span class="chip" title={r.component?.v}>{r.component_short}</span>
                  </div>
                  <div class="msg">{message(r.messages)}</div>
                  {#if r.value && !(r.value.t === 'iri' && r.value.v === r.focus?.v)}
                    <div class="val">value: <Term term={r.value} /></div>
                  {/if}
                </div>
              {/each}
            {/if}
          </div>
        {/each}
        {#if report.conforms}<div class="empty muted">No results: the data conforms to the shapes.</div>{/if}
      </div>

      <div class="detail">
        {#if selected}
          <div class="dhead {SEV_CLASS[selected.severity]}">
            <span class="sev-chip {SEV_CLASS[selected.severity]}">{selected.severity}</span>
            <b>{selected.rule}</b> — {message(selected.messages)}
          </div>
          <table class="fields">
            <tbody>
              <tr><th>Focus node</th><td>
                {#if selected.focus?.t === 'iri'}
                  <b>{selected.focus.label ?? selected.focus.local}</b>
                  <span class="mono muted">{selected.focus.q ?? selected.focus.v}</span>
                  <button class="small" onclick={() => openFocus(selected)}>Open in resource view</button>
                {:else}<Term term={selected.focus} />{/if}
              </td></tr>
              <tr><th>Path</th><td>{#if selected.path}<Term term={selected.path} /> <span class="mono muted">{selected.path_text}</span>{:else}<span class="muted">— (node-level constraint)</span>{/if}</td></tr>
              <tr><th>Value</th><td>{#if selected.value}<Term term={selected.value} />{:else}<span class="muted">— (no value{detail?.missing ? ': the property is missing' : ''})</span>{/if}</td></tr>
              <tr><th>Constraint</th><td><Term term={selected.component} /></td></tr>
              <tr><th>Source shape</th><td>
                {#if selected.node_shape}<Term term={selected.node_shape} />{/if}
                {#if selected.source_shape?.t === 'bnode'}<span class="muted"> › property shape on {selected.path_text}</span>{/if}
              </td></tr>
              <tr><th>Messages</th><td>
                {#each Object.entries(selected.messages) as [lang, text]}
                  <div class:dim={lang !== ui.lang}><span class="chip">{lang || '—'}</span> {text}</div>
                {/each}
              </td></tr>
              {#if selected.details.length}
                <tr><th>Details</th><td>
                  {#each selected.details as d}
                    <div class="muted">{d.component_short}{d.path_text ? ` on ${d.path_text}` : ''}{#if d.value}: <Term term={d.value} />{/if}
                      {#if message(d.messages)} — {message(d.messages)}{/if}</div>
                  {/each}
                </td></tr>
              {/if}
            </tbody>
          </table>

          <div class="panes">
            <SourcePane title="Source shape" pane={detail?.shape} wholeIfNoHighlight={true}
              emptyText={detail ? 'Shape source not found (not a Turtle file?).' : 'Loading…'} />
            <SourcePane title="Data triples" pane={detail?.data} linked={detail?.linked}
              note={detail?.missing ? `${selected.path_text} is missing on this node.` : ''}
              emptyText={detail ? 'The focus node is not described in a Turtle data file.' : 'Loading…'} />
          </div>
        {:else}
          <div class="empty muted">Select a result. Double-click a result to open its focus node.</div>
        {/if}
      </div>
    </div>
  {/if}
  {/if}
</div>

<style>
  .shacl { display: flex; flex-direction: column; height: 100%; background: var(--panel); }
  .views { display: flex; gap: 2px; padding: 6px 12px 0; border-bottom: 1px solid var(--border); }
  .views button { border: none; border-bottom: 2px solid transparent; border-radius: 0; background: none; padding: 4px 12px; }
  .views button.on { border-bottom-color: var(--accent); color: var(--accent); font-weight: 600; }
  .editor-wrap { flex: 1; min-height: 0; }
  .toolbar { display: flex; align-items: center; gap: 10px; padding: 6px 12px; border-bottom: 1px solid var(--border); flex-wrap: wrap; }
  .primary { background: var(--accent); color: white; border-color: var(--accent); font-weight: 600; }
  .primary:hover:not(:disabled) { background: var(--accent); filter: brightness(1.1); }
  .seg { display: inline-flex; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; }
  .seg button { border: none; border-radius: 0; padding: 3px 12px; }
  .seg button + button { border-left: 1px solid var(--border); }
  .seg button.on { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
  .small { font-size: 11.5px; }
  .spacer { flex: 1; }
  .summary { display: flex; align-items: center; gap: 8px; padding: 8px 12px; flex-wrap: wrap; border-bottom: 1px solid var(--border); }
  .ok-badge, .fail-badge { font-weight: 700; padding: 1px 9px; border-radius: 10px; color: white; }
  .ok-badge { background: var(--ok); }
  .fail-badge { background: var(--error); }
  .stale { color: var(--warn); font-weight: 500; }
  .banner { padding: 6px 12px; }
  .error-banner { color: var(--error); }
  .body { flex: 1; min-height: 0; display: grid; grid-template-columns: minmax(320px, 38%) 1fr; }
  .list { overflow: auto; border-right: 1px solid var(--border); padding-bottom: 20px; }
  .detail { overflow: auto; padding: 10px 16px 24px; display: flex; flex-direction: column; gap: 10px; min-width: 0; }
  .empty { padding: 24px 16px; }

  /* severity colours */
  .sev-violation { --sev: var(--error); }
  .sev-warning { --sev: var(--warn); }
  .sev-info { --sev: var(--accent); }
  .sev-chip { color: white; background: var(--sev); border-radius: 3px; padding: 0 6px; font-size: 11px; font-weight: 600; }

  .group-head {
    display: flex; align-items: baseline; gap: 8px; width: 100%; text-align: left;
    border: none; border-radius: 0; border-bottom: 1px solid var(--border);
    background: var(--panel-2); padding: 6px 10px; box-shadow: inset 4px 0 0 var(--sev);
  }
  .twisty { color: var(--muted); width: 10px; }
  .rule { font-weight: 700; }
  .count { background: var(--sev); color: white; border-radius: 9px; padding: 0 7px; font-size: 11px; font-weight: 700; }
  .gtitle { color: var(--muted); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; flex: 1; min-width: 0; }
  .result { padding: 6px 10px 7px 26px; border-bottom: 1px solid var(--border); cursor: pointer; box-shadow: inset 4px 0 0 color-mix(in srgb, var(--sev) 45%, transparent); }
  .result:hover { background: var(--hover); }
  .result.selected { background: var(--accent-soft); box-shadow: inset 4px 0 0 var(--sev); }
  .r1 { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; }
  .focus { font-weight: 600; }
  .path { color: var(--muted); }
  .msg { font-size: 12px; margin-top: 2px; }
  .val { font-size: 12px; color: var(--muted); margin-top: 1px; }

  .dhead { padding: 8px 10px; border-radius: 6px; background: color-mix(in srgb, var(--sev) 10%, transparent); border-left: 4px solid var(--sev); }
  .fields { border-collapse: collapse; }
  .fields th { text-align: left; font-weight: 500; color: var(--muted); padding: 3px 16px 3px 0; vertical-align: top; white-space: nowrap; }
  .fields td { padding: 3px 0; }
  .fields .small { font-size: 11px; padding: 0 6px; margin-left: 8px; }
  .dim { opacity: 0.7; }
  .panes { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; min-height: 260px; flex: 1; }
  @media (max-width: 1100px) { .panes { grid-template-columns: 1fr; } }
</style>
