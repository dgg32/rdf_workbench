<script>
  import { api } from '../lib/api.js';
  import { ui, toggleGraph, reloadProject, showReport, dirtyGraphs, ROLE_COLORS } from '../lib/state.svelte.js';
  import DecisionPanel from './DecisionPanel.svelte';
  import PathPicker from './PathPicker.svelte';

  let browsing = $state(false);
  let browsePath = $state('');

  const ROLES = ['ontology', 'vocabulary', 'data', 'shapes'];

  let busy = $state(false);
  let err = $state(null);
  let imp = $state({ path: '', role: 'data', iri: '', enabled: true });
  let decision = $state(null);
  let importMsg = $state(null);

  async function run(fn) {
    busy = true;
    err = null;
    try { await fn(); } catch (e) { err = e.message; } finally { busy = false; }
  }

  // same rules as the server's guess_role, for the role select after picking a file
  function guessRole(path) {
    const n = path.split('/').pop().toLowerCase();
    if (/shape|shacl|constraint/.test(n)) return 'shapes';
    if (/vocab|skos|taxonom|thesaur|concept|scheme|codelist/.test(n)) return 'vocabulary';
    if (/ontology|onto|schema|owl|tbox|model/.test(n)) return 'ontology';
    return 'data';
  }

  function suggestIri() {
    // same rule as the server's graph_iri_for: characters an IRI cannot hold become '-'
    const stem = imp.path.split('/').pop().replace(/\.[^.]+$/, '');
    if (!stem) return '';
    return `urn:graph:${stem.replace(/[^\p{L}\p{N}_.~-]+/gu, '-').replace(/^-+|-+$/g, '') || 'graph'}`;
  }

  async function doImport(accept = false) {
    await run(async () => {
      importMsg = null;
      const r = await api.post('/api/graphs/import', {
        path: imp.path.trim(), role: imp.role, iri: imp.iri.trim() || null, enabled: imp.enabled,
        decision: accept ? 'accept' : null,
      });
      if (r.needs_decision) {
        decision = r;
        return;
      }
      decision = null;
      ui.project = r.project;
      importMsg = `Imported ${r.imported}.`;
      imp = { path: '', role: imp.role, iri: '', enabled: true };
      if (r.report) showReport(r.report);
    });
  }

  function reject() {
    importMsg = `Import of ${decision.iri} rejected; the project is unchanged.`;
    decision = null;
  }

  async function setRole(iri, role) {
    await run(async () => (ui.project = await api.post('/api/graphs/role', { iri, role })));
  }

  async function remove(g) {
    if (!confirm(`Remove ${g.iri} from the project?\nThe file ${g.file} is not deleted.`)) return;
    await run(async () => (ui.project = await api.post('/api/graphs/remove', { iri: g.iri })));
  }

  async function reload() {
    if (dirtyGraphs().length && !confirm('Reloading from disk throws away all unsaved changes. Continue?')) return;
    await run(reloadProject);
  }
</script>

<div class="page">
  <h2>Named graphs</h2>
  <p class="muted">
    Each file is one named graph. Switched-off graphs are left out of browsing, SPARQL and validation.
    Project folder: <code>{ui.project.root}</code>
  </p>
  <table>
    <thead>
      <tr><th>On</th><th>Graph IRI</th><th>Role</th><th>File</th><th class="num">Triples</th><th></th></tr>
    </thead>
    <tbody>
      {#each ui.project.graphs as g (g.iri)}
        <tr class:off={!g.enabled}>
          <td>
            <input type="checkbox" checked={g.enabled} disabled={busy}
              onchange={(e) => run(() => toggleGraph(g.iri, e.currentTarget.checked))} />
          </td>
          <td class="mono">{g.iri}</td>
          <td>
            <select class="role" style:--c={ROLE_COLORS[g.role]} value={g.role} disabled={busy}
              onchange={(e) => setRole(g.iri, e.currentTarget.value)}>
              {#each ROLES as r}<option value={r}>{r}</option>{/each}
            </select>
          </td>
          <td class="mono">{g.file}{#if g.dirty}<span class="dirty" title="unsaved changes"> ●</span>{/if}</td>
          <td class="num">{g.triples}</td>
          <td class="actions">
            {#if g.error}<span class="error" title={g.error}>parse error: {g.error}</span>{/if}
            {#if g.dirty}<button class="primary" onclick={() => (ui.saveDialog = g.iri)}>Review & save</button>{/if}
            <button onclick={() => remove(g)} disabled={busy || g.dirty} title="Remove from the project (the file stays)">Remove</button>
          </td>
        </tr>
      {/each}
      {#if ui.project.reasoning?.enabled}
        <tr class="inferred-row">
          <td><input type="checkbox" checked disabled title="Switch off with Reasoning in the header" /></td>
          <td class="mono">urn:workbench:inferred</td>
          <td><span class="inferred">inferred</span></td>
          <td class="muted">not saved; OWL 2 RL over the ontology, vocabulary and data graphs</td>
          <td class="num">{ui.project.inference?.kept ?? '…'}</td>
          <td class="muted small">{ui.project.inference ? `${ui.project.inference.raw - ui.project.inference.kept} trivial filtered · ${ui.project.inference.ms} ms` : ''}</td>
        </tr>
      {/if}
    </tbody>
  </table>
  <p>
    <button disabled={busy} onclick={reload} title="Re-read every file from disk">Reload all from disk</button>
  </p>
  {#if err}<p class="error">{err}</p>{/if}

  <h2>Import a file</h2>
  <p class="muted">
    The file is referenced where it is (not copied) and loaded into a new named graph.
    {#if ui.project.validation?.mode === 'on-save'}
      Validate on save is on: if the import adds SHACL results you choose to import anyway or reject.
    {:else}
      Validation mode is Batch: the file is imported without validation.
    {/if}
  </p>
  <div class="import">
    <label class="grow">File path <input type="text" bind:value={imp.path} placeholder="/absolute/path/file.ttl or path relative to the project" /></label>
    <button onclick={() => (browsing = !browsing)}>{browsing ? 'Hide browser' : 'Browse…'}</button>
    <label>Role
      <select bind:value={imp.role}>{#each ROLES as r}<option value={r}>{r}</option>{/each}</select>
    </label>
    <label>Graph IRI <input type="text" bind:value={imp.iri} placeholder={suggestIri() || 'urn:graph:…'} /></label>
    <label><input type="checkbox" bind:checked={imp.enabled} /> switched on</label>
    <button class="primary" disabled={busy || !imp.path.trim() || !!decision} onclick={() => doImport(false)}>Import</button>
  </div>
  {#if browsing}
    <div class="browser">
      <PathPicker mode="file" bind:path={browsePath}
        onpick={(f) => { imp.path = f; imp.role = guessRole(f); browsing = false; }} />
      <div class="muted small">Click a file to choose it. Its role is guessed from the name; change it before importing.</div>
    </div>
  {/if}
  {#if importMsg}<p class="ok">{importMsg}</p>{/if}
  {#if decision}
    <DecisionPanel {decision} {busy} what="Importing {decision.iri} ({decision.triples} triples)"
      acceptLabel="Import anyway, then show violations" rejectLabel="Reject import"
      onaccept={() => doImport(true)} onreject={reject} />
  {/if}
</div>

<style>
  .page { padding: 16px 24px; overflow: auto; height: 100%; }
  h2 { margin: 18px 0 4px; font-size: 17px; }
  h2:first-child { margin-top: 0; }
  table { border-collapse: collapse; margin: 12px 0; background: var(--panel); }
  th, td { text-align: left; padding: 5px 12px; border-bottom: 1px solid var(--border); }
  th { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
  .num { text-align: right; }
  .off td { opacity: 0.55; }
  .role { color: var(--c); border-color: var(--c); font-size: 12px; padding: 1px 4px; }
  .dirty { color: var(--warn); }
  .actions { display: flex; gap: 6px; align-items: center; }
  .primary { background: var(--accent); color: white; border-color: var(--accent); font-weight: 600; }
  .import { display: flex; flex-wrap: wrap; gap: 10px; align-items: flex-end; margin: 8px 0 12px; max-width: 1100px; }
  .import label { display: flex; flex-direction: column; gap: 3px; font-size: 12px; color: var(--muted); }
  .import label:has(input[type='checkbox']) { flex-direction: row; align-items: center; }
  .grow { flex: 1; min-width: 280px; }
  .browser { max-width: 720px; margin-bottom: 12px; display: flex; flex-direction: column; gap: 4px; }
  .ok { color: var(--ok); }
  .small { font-size: 12px; }
</style>
