<script>
  import { onMount } from 'svelte';
  import { ui, setPref, loadProject, setLang, readHash, dirtyGraphs, setReasoning } from './lib/state.svelte.js';
  import SaveDialog from './components/SaveDialog.svelte';
  import ProjectDialog from './components/ProjectDialog.svelte';
  import DataTab from './components/DataTab.svelte';
  import GraphsTab from './components/GraphsTab.svelte';
  import NamespacesTab from './components/NamespacesTab.svelte';
  import SparqlTab from './components/SparqlTab.svelte';
  import ShaclTab from './components/ShaclTab.svelte';
  import SchemaTab from './components/SchemaTab.svelte';

  const TABS = [
    ['data', 'Data'],
    ['sparql', 'SPARQL'],
    ['schema', 'Schema'],
    ['shacl', 'SHACL'],
    ['graphs', 'Graphs / Import-Export'],
    ['namespaces', 'Namespaces'],
  ];

  onMount(() => {
    readHash();
    loadProject();
    window.addEventListener('hashchange', readHash);
    return () => window.removeEventListener('hashchange', readHash);
  });

  let langs = $derived.by(() => {
    const l = [...(ui.project?.languages ?? [])];
    if (!l.includes(ui.lang)) l.unshift(ui.lang);
    return l;
  });
</script>

{#if !ui.project}
  {#if ui.error}
    <div class="startup-error">Could not load the project: {ui.error}
      <button onclick={loadProject}>Retry</button></div>
  {/if}
  <ProjectDialog inline={true} />
{:else}
  <div class="shell">
    <header>
      <button class="name" title="{ui.project.root} — open or create a project" onclick={() => (ui.projectDialog = 'open')}>
        {ui.project.name} <span class="muted">▾</span>
      </button>
      <nav>
        {#each TABS as [id, label]}
          <button class:active={ui.topTab === id} onclick={() => setPref('topTab', id)}>{label}</button>
        {/each}
      </nav>
      <div class="spacer"></div>
      {#if dirtyGraphs().length}
        <button class="unsaved" onclick={() => (ui.saveDialog = dirtyGraphs()[0].iri)}
          title={dirtyGraphs().map((g) => g.file).join(', ')}>
          ● {dirtyGraphs().length} unsaved graph{dirtyGraphs().length === 1 ? '' : 's'} — Review & save
        </button>
      {/if}
      <label class="reason" class:on={ui.project.reasoning?.enabled}
        title={ui.project.inference ? `OWL 2 RL (owlrl): ${ui.project.inference.kept} inferred triples shown (${ui.project.inference.raw} raw, trivial ones filtered), ${ui.project.inference.ms} ms. Inferred values are italic. SHACL still checks asserted data unless you choose otherwise.` : 'OWL 2 RL reasoning with owlrl. Off: you see asserted triples only.'}>
        <input type="checkbox" checked={!!ui.project.reasoning?.enabled} disabled={ui.reasoningBusy}
          onchange={(e) => setReasoning(e.currentTarget.checked)} />
        Reasoning
        {#if ui.reasoningBusy}<span class="muted">…</span>
        {:else if ui.project.inference}<span class="chip">+{ui.project.inference.kept} inferred</span>{/if}
      </label>
      <label title="Display language for labels; falls back to the local name">
        Lang
        <select value={ui.lang} onchange={(e) => setLang(e.currentTarget.value)}>
          {#each langs as l}<option value={l}>{l}</option>{/each}
        </select>
      </label>
      <label title="Show QNames / IRIs instead of labels">
        <input type="checkbox" checked={ui.showIri} onchange={(e) => setPref('showIri', e.currentTarget.checked)} />
        IRIs
      </label>
    </header>
    <main>
      {#key ui.lang}
        {#if ui.topTab === 'data'}
          <DataTab />
        {:else if ui.topTab === 'graphs'}
          <GraphsTab />
        {:else if ui.topTab === 'namespaces'}
          <NamespacesTab />
        {:else if ui.topTab === 'sparql'}
          <SparqlTab />
        {:else if ui.topTab === 'shacl'}
          <ShaclTab />
        {:else if ui.topTab === 'schema'}
          <SchemaTab />
        {/if}
      {/key}
    </main>
  </div>
  {#if ui.saveDialog}<SaveDialog />{/if}
  {#if ui.projectDialog}<ProjectDialog />{/if}
{/if}

<svelte:window onbeforeunload={(e) => { if (ui.project && dirtyGraphs().length) { e.preventDefault(); e.returnValue = ''; } }} />

<style>
  .startup-error { max-width: 720px; margin: 16px auto 0; padding: 6px 12px; border: 1px solid var(--error);
    border-radius: 6px; color: var(--error); display: flex; gap: 10px; align-items: center; justify-content: space-between; }
  .shell { display: flex; flex-direction: column; height: 100%; }
  header {
    display: flex; align-items: center; gap: 14px;
    padding: 6px 12px; background: var(--panel); border-bottom: 1px solid var(--border);
  }
  .name { font-size: 14px; font-weight: 700; border: none; background: none; padding: 3px 6px; }
  .name:hover { background: var(--hover); }
  nav { display: flex; gap: 2px; }
  nav button { border: none; background: none; padding: 5px 11px; border-radius: 5px; }
  nav button.active { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
  .spacer { flex: 1; }
  .reason.on { color: var(--text); }
  .unsaved { color: var(--warn); border-color: var(--warn); font-weight: 600; }
  label { display: flex; align-items: center; gap: 5px; color: var(--muted); }
  main { flex: 1; min-height: 0; }
</style>
