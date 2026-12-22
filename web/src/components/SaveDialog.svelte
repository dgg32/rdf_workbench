<script>
  import { api } from '../lib/api.js';
  import { ui, dirtyGraphs, showReport } from '../lib/state.svelte.js';
  import DecisionPanel from './DecisionPanel.svelte';

  let iri = $state(ui.saveDialog);
  let rewrite = $state(false);
  let force = $state(false);
  let preview = $state(null);
  let err = $state(null);
  let busy = $state(false);
  let decision = $state(null);
  let savedMsg = $state(null);

  let graph = $derived(ui.project.graphs.find((g) => g.iri === iri));
  let choices = $derived.by(() => {
    const d = dirtyGraphs();
    return d.some((g) => g.iri === iri) || !graph ? d : [graph, ...d];
  });

  // switching to another graph starts clean: an "overwrite" or "rewrite" choice never carries over
  let lastIri = iri;
  $effect(() => {
    if (iri !== lastIri) {
      lastIri = iri;
      force = false;
      rewrite = false;
      savedMsg = null;
    }
  });

  $effect(() => {
    const g = iri;
    const rw = rewrite;
    ui.project.version;
    preview = null;
    err = null;
    decision = null;
    if (!g) return;
    api.get('/api/graphs/save-preview', { iri: g, rewrite: rw }).then((p) => (preview = p)).catch((e) => (err = e.message));
  });

  function close() {
    ui.saveDialog = null;
  }

  async function save(accept = false) {
    busy = true;
    err = null;
    try {
      const r = await api.post('/api/graphs/save', { iri, rewrite, force, decision: accept ? 'accept' : null });
      if (r.needs_decision) {
        decision = r;
        return;
      }
      ui.project = r.project;
      savedMsg = `Saved ${graph.file}` + (r.backup ? ` (previous version: ${r.backup.split('/').pop()})` : '');
      decision = null;
      if (r.report) showReport(r.report);
      const next = dirtyGraphs()[0];
      if (next) {
        lastIri = next.iri; // move on, keeping the "Saved …" message; options start clean
        force = false;
        rewrite = false;
        iri = next.iri;
      } else setTimeout(close, 900);
    } catch (e) {
      err = e.message;
    } finally {
      busy = false;
    }
  }

  async function discard() {
    if (!confirm(`Throw away the unsaved changes to ${graph.file} and reload it from disk?`)) return;
    busy = true;
    try {
      ui.project = await api.post('/api/graphs/discard', { iri });
      const next = dirtyGraphs()[0];
      if (next) iri = next.iri; else close();
    } catch (e) {
      err = e.message;
    } finally {
      busy = false;
    }
  }

  function lineClass(l) {
    if (l.startsWith('+++') || l.startsWith('---')) return 'meta';
    if (l.startsWith('@@')) return 'hunk';
    if (l.startsWith('+')) return 'add';
    if (l.startsWith('-')) return 'del';
    return '';
  }

  function keydown(e) {
    if (e.key === 'Escape') close();
  }
</script>

<svelte:window onkeydown={keydown} />

<div class="backdrop" role="presentation" onclick={(e) => e.target === e.currentTarget && close()}>
  <div class="dialog" role="dialog" aria-modal="true" aria-label="Save graph">
    <div class="head">
      <b>Save</b>
      <select bind:value={iri}>
        {#each choices as g (g.iri)}<option value={g.iri}>{g.file} — {g.iri}{g.dirty ? ' (unsaved)' : ''}</option>{/each}
      </select>
      <span class="spacer"></span>
      <button onclick={close} title="Esc">Close</button>
    </div>

    {#if savedMsg}<div class="ok">{savedMsg}</div>{/if}
    {#if err}<div class="error box">{err}</div>{/if}

    {#if preview}
      <div class="summary">
        {#if preview.mode === 'patch'}
          <span>Comment-preserving save:</span>
          <span><b>{preview.counts.changed}</b> changed, <b>{preview.counts.added}</b> added, <b>{preview.counts.removed}</b> removed subject blocks;</span>
          <span class="muted">everything else stays byte for byte.</span>
        {:else}
          <span class="warn">Whole-file rewrite.</span>
        {/if}
        {#if graph?.turtle}
          <label class="muted"><input type="checkbox" bind:checked={rewrite} /> rewrite whole file instead</label>
        {/if}
      </div>
      {#if preview.warnings.length}
        <ul class="warnings">{#each preview.warnings as w}<li>{w}</li>{/each}</ul>
      {/if}
      {#if preview.external_change}
        <div class="conflict">
          {graph.file} was changed on disk after it was loaded.
          <label><input type="checkbox" bind:checked={force} /> overwrite it anyway</label>
          (or close this, Discard changes, and redo the edit on the new version)
        </div>
      {/if}

      <pre class="diff">{#if preview.unchanged}<span class="muted">No differences from the file on disk.</span>{:else}{#each preview.diff.replace(/\r/g, '').split('\n') as l}<span class={lineClass(l)}>{l}
</span>{/each}{/if}</pre>

      {#if decision}
        <DecisionPanel {decision} {busy} what="Saving {graph.file}"
          acceptLabel="Save anyway, then show violations" rejectLabel="Don't save"
          onaccept={() => save(true)} onreject={() => (decision = null)} />
      {:else}
        <div class="buttons">
          <button class="primary" onclick={() => save(false)}
            disabled={busy || preview.unchanged && !graph?.dirty || (preview.external_change && !force)}>
            {busy ? 'Saving…' : `Save ${graph?.file ?? ''}`}</button>
          {#if graph?.dirty}<button class="danger" onclick={discard} disabled={busy}>Discard changes</button>{/if}
          <span class="muted small">
            {ui.project.validation?.mode === 'on-save' ? 'Validate on save is on: new SHACL results are shown before writing.' : ''}
          </span>
        </div>
      {/if}
    {:else if !err}
      <div class="muted pad">Preparing the diff…</div>
    {/if}
  </div>
</div>

<style>
  .backdrop { position: fixed; inset: 0; background: rgb(0 0 0 / 0.35); display: flex; align-items: center; justify-content: center; z-index: 50; padding: 16px; }
  .dialog { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; width: min(1100px, 100%); max-height: 92vh;
    display: flex; flex-direction: column; gap: 8px; padding: 12px 16px; box-shadow: 0 10px 40px rgb(0 0 0 / 0.3); }
  .head { display: flex; gap: 10px; align-items: center; }
  .head select { max-width: 70%; }
  .spacer { flex: 1; }
  .summary { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
  .warnings { margin: 0; padding: 6px 12px 6px 28px; background: color-mix(in srgb, var(--warn) 10%, transparent); border-radius: 6px; color: var(--text); }
  .conflict { padding: 6px 12px; border: 1px solid var(--error); border-radius: 6px; color: var(--error); }
  .diff { flex: 1; min-height: 120px; overflow: auto; margin: 0; padding: 6px 0; font: 12px/1.45 var(--mono);
    border: 1px solid var(--border); border-radius: 6px; background: var(--bg); }
  .diff span { display: block; padding: 0 10px; white-space: pre; }
  .diff .add { background: color-mix(in srgb, var(--ok) 16%, transparent); }
  .diff .del { background: color-mix(in srgb, var(--error) 14%, transparent); }
  .diff .hunk { color: var(--accent); }
  .diff .meta { color: var(--muted); font-weight: 600; }
  .buttons { display: flex; gap: 8px; align-items: center; }
  .primary { background: var(--accent); color: white; border-color: var(--accent); font-weight: 600; }
  .danger { color: var(--error); }
  .ok { color: var(--ok); font-weight: 600; }
  .warn { color: var(--warn); font-weight: 600; }
  .box { padding: 6px 10px; border: 1px solid var(--error); border-radius: 6px; }
  .small { font-size: 12px; }
  .pad { padding: 20px; }
</style>
