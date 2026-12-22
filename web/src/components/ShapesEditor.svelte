<script>
  import { onMount } from 'svelte';
  import { api } from '../lib/api.js';
  import { ui, validateNow } from '../lib/state.svelte.js';

  let shapeGraphs = $derived(ui.project.graphs.filter((g) => g.role === 'shapes' && g.turtle && !g.error));
  let iri = $state(null);
  let editorEl;
  let view = null;
  let cm = null;          // the lazily loaded editor module
  let loadedText = $state('');   // text as last loaded / applied
  let text = $state('');
  let status = $state({ ok: true, error: null });
  let outline = $state([]);
  let err = $state(null);
  let busy = $state(false);
  let msg = $state(null);
  let timer;

  let changed = $derived(text !== loadedText);
  let graph = $derived(ui.project.graphs.find((g) => g.iri === iri));

  onMount(() => {
    let destroyed = false;
    import('../lib/editor.js').then((m) => {
      if (destroyed) return;
      cm = m;
      view = m.createEditor(editorEl, { doc: '', lang: 'turtle', onChange: onChange });
      iri = shapeGraphs[0]?.iri ?? null;
    });
    return () => {
      destroyed = true;
      clearTimeout(timer);
      view?.destroy();
    };
  });

  // load the graph's text when the selection changes
  $effect(() => {
    const g = iri;
    if (!g || !view) return;
    load(g);
  });

  async function load(g) {
    err = null;
    msg = null;
    try {
      const d = await api.get('/api/graphs/text', { iri: g });
      loadedText = d.text;
      text = d.text;
      cm.setText(view, d.text);
      check();
    } catch (e) {
      err = e.message;
    }
  }

  function onChange(t) {
    text = t;
    msg = null;
    clearTimeout(timer);
    timer = setTimeout(check, 350);
  }

  async function check() {
    const t = text;
    try {
      const r = await api.post('/api/turtle/check', { iri, text: t });
      if (t !== text) return; // outdated
      status = r;
      cm.showError(view, r.ok ? null : r.error);
      if (r.ok && r.outline) outline = r.outline;
    } catch (e) {
      err = e.message;
    }
  }

  async function apply(andValidate = false) {
    busy = true;
    err = null;
    try {
      ui.project = await api.post('/api/graphs/apply-text', { iri, text });
      loadedText = text;
      msg = 'Applied to the workspace (not yet saved to disk).';
      if (andValidate) {
        await validateNow();
        msg = `Applied. Validation: ${ui.report.total} result${ui.report.total === 1 ? '' : 's'}.`;
      }
    } catch (e) {
      err = e.message;
    } finally {
      busy = false;
    }
  }

  async function saveFile() {
    if (changed) await apply(false);
    if (!err) ui.saveDialog = iri;
  }

  async function revert() {
    if (changed && !confirm('Throw away the edits in the editor that are not applied yet?')) return;
    await load(iri);
  }

  function goto(line) {
    if (line && view) cm.gotoLine(view, line);
  }

  // the line of 'sh:path <path>' inside a shape, for clicks on a property row
  function propLine(shapeLine, path) {
    if (!shapeLine) return null;
    const lines = text.split('\n');
    for (let i = shapeLine - 1; i < lines.length; i++) {
      if (lines[i].includes('sh:path') && lines[i].includes(path)) return i + 1;
    }
    return shapeLine;
  }

  function langs(msgs) {
    const order = [ui.lang, ...Object.keys(msgs).filter((l) => l !== ui.lang)];
    return order.filter((l) => l in msgs).map((l) => [l, msgs[l]]);
  }
</script>

<div class="se">
  <div class="bar">
    {#if shapeGraphs.length > 1}
      <select bind:value={iri}>{#each shapeGraphs as g}<option value={g.iri}>{g.file}</option>{/each}</select>
    {:else if graph}
      <span class="mono">{graph.file}</span>
    {/if}
    {#if !status.ok}
      <span class="bad">✕ line {status.error.line}, column {status.error.col}: {status.error.message}</span>
    {:else}
      <span class="good">✓ parses</span>
    {/if}
    {#if changed}<span class="warn">edited, not applied</span>{/if}
    {#if graph?.dirty && !changed}<span class="warn">applied, not saved</span>{/if}
    <span class="spacer"></span>
    <button onclick={revert} disabled={busy}>Revert</button>
    <button onclick={() => apply(false)} disabled={busy || !changed || !status.ok}>Apply</button>
    <button onclick={() => apply(true)} disabled={busy || !status.ok}>Apply & validate</button>
    <button class="primary" onclick={saveFile} disabled={busy || !status.ok}>Save…</button>
  </div>
  {#if err}<div class="msg error">{err}</div>{:else if msg}<div class="msg ok">{msg}</div>{/if}
  {#if !shapeGraphs.length}
    <div class="muted pad">No Turtle graph with role "shapes". Set a graph's role in the Graphs tab.</div>
  {/if}

  <div class="body">
    <div class="editor" bind:this={editorEl}></div>
    <div class="outline">
      <div class="ohead">Outline <span class="muted">({outline.length} shapes{status.ok ? '' : ', last valid text'})</span></div>
      {#each outline as s}
        <div class="shape" class:off={s.deactivated}>
          <button class="sname" onclick={() => goto(s.line)} title={s.line ? `line ${s.line}` : ''}>
            <span class="kind">{s.kind === 'NodeShape' ? 'N' : 'P'}</span> {s.shape}
            {#if s.severity && s.severity !== 'Violation'}<span class="chip">{s.severity}</span>{/if}
            {#if s.deactivated}<span class="chip">deactivated</span>{/if}
          </button>
          {#each s.targets as t}<div class="row target">→ {t.kind} <span class="mono">{t.value}</span></div>{/each}
          {#if s.path}<div class="row">path <span class="mono">{s.path}</span></div>{/if}
          {#each s.constraints as c}<div class="row c"><span class="param">{c.param}</span> <span class="mono">{c.value}</span></div>{/each}
          {#each langs(s.messages) as [l, m]}<div class="row m" class:dim={l !== ui.lang}><span class="chip">{l || '—'}</span> {m}</div>{/each}
          {#each s.properties as pr}
            <div class="prop">
              <button class="ppath" onclick={() => goto(propLine(s.line, pr.path))}>{pr.path}</button>
              {#if pr.name}<span class="muted">{pr.name}</span>{/if}
              {#if pr.severity && pr.severity !== 'Violation'}<span class="chip">{pr.severity}</span>{/if}
              <span class="cons">
                {#each pr.constraints as c}<span class="con"><span class="param">{c.param.replace(/^sh:/, '')}</span> {c.value}</span>{/each}
              </span>
              {#each langs(pr.messages) as [l, m]}<div class="row m" class:dim={l !== ui.lang}><span class="chip">{l || '—'}</span> {m}</div>{/each}
            </div>
          {/each}
        </div>
      {/each}
    </div>
  </div>
</div>

<style>
  .se { display: flex; flex-direction: column; height: 100%; min-height: 0; }
  .bar { display: flex; gap: 10px; align-items: center; padding: 6px 12px; border-bottom: 1px solid var(--border); flex-wrap: wrap; }
  .spacer { flex: 1; }
  .good { color: var(--ok); font-weight: 600; }
  .bad { color: var(--error); font-weight: 600; }
  .warn { color: var(--warn); }
  .primary { background: var(--accent); color: white; border-color: var(--accent); font-weight: 600; }
  .msg { padding: 4px 12px; font-size: 12px; }
  .ok { color: var(--ok); }
  .pad { padding: 16px; }
  .body { flex: 1; min-height: 0; display: grid; grid-template-columns: 1fr minmax(320px, 40%); }
  .editor { min-height: 0; overflow: hidden; border-right: 1px solid var(--border); }
  .outline { overflow: auto; padding: 0 0 24px; font-size: 12px; }
  .ohead { position: sticky; top: 0; background: var(--panel-2); padding: 5px 10px; font-weight: 600; border-bottom: 1px solid var(--border); z-index: 1; }
  .shape { padding: 6px 10px 8px; border-bottom: 1px solid var(--border); }
  .shape.off { opacity: 0.55; }
  .sname { border: none; background: none; padding: 0; font-weight: 700; font-family: var(--mono); font-size: 12.5px; color: var(--text); text-align: left; }
  .sname:hover { color: var(--accent); }
  .kind { display: inline-block; width: 16px; text-align: center; border-radius: 3px; color: white; background: var(--role-shapes); font-size: 10px; }
  .row { padding-left: 20px; }
  .target { color: var(--role-ontology); }
  .param { color: var(--role-shapes); font-family: var(--mono); }
  .m { color: var(--text); }
  .dim { color: var(--muted); }
  .prop { margin: 4px 0 0 20px; padding: 3px 0 3px 8px; border-left: 2px solid var(--border); }
  .ppath { border: none; background: none; padding: 0; font-family: var(--mono); font-weight: 600; color: var(--accent); }
  .cons { display: inline-flex; flex-wrap: wrap; gap: 4px 10px; margin-left: 8px; font-family: var(--mono); font-size: 11.5px; }
  .con { white-space: nowrap; max-width: 100%; overflow: hidden; text-overflow: ellipsis; }
  .prop .row { padding-left: 0; }
</style>
