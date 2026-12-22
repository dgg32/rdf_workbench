<script>
  import { api } from '../lib/api.js';
  import { ui, setPref, openResource, display, classViolationCounts } from '../lib/state.svelte.js';
  import Tree from './Tree.svelte';

  const TABS = [
    ['classes', 'Classes'],
    ['concepts', 'Concepts'],
    ['schemes', 'Schemes'],
    ['properties', 'Properties'],
    ['datatypes', 'Datatypes'],
    ['individuals', 'Individuals'],
    ['collections', 'Collections'],
    ['shapes', 'Shapes'],
  ];

  const KIND_ICON = { object: 'O', datatype: 'D', annotation: 'A', ontology: 'Ont', property: 'P' };

  let classes = $state(null);
  let schemes = $state(null);
  let scheme = $state(loadScheme());
  let concepts = $state(null);
  let properties = $state(null);
  let datatypes = $state(null);
  let individuals = $state(null);
  let collections = $state(null);
  let shapes = $state(null);
  let err = $state(null);

  function loadScheme() {
    try { return localStorage.getItem('rdfwb.scheme') ?? ''; } catch { return ''; }
  }

  async function load(path, params) {
    try {
      return await api.get(path, { lang: ui.lang, ...params });
    } catch (e) {
      err = e.message;
      return { nodes: [], edges: [] };
    }
  }

  // Lazy-load each tab the first time it is shown (the panel remounts on project/lang change).
  $effect(() => {
    const t = ui.leftTab;
    if ((t === 'classes' || t === 'individuals') && !classes) load('/api/tree/classes').then((d) => (classes = d));
    if ((t === 'concepts' || t === 'schemes') && !schemes) {
      load('/api/tree/schemes').then((d) => {
        schemes = d;
        if (scheme && scheme !== '*' && !d.nodes.some((n) => n.v === scheme)) scheme = '';
        if (!scheme) scheme = d.nodes[0]?.v ?? '*';
      });
    }
    if (t === 'properties' && !properties) load('/api/tree/properties').then((d) => (properties = d));
    if (t === 'datatypes' && !datatypes) load('/api/tree/datatypes').then((d) => (datatypes = d));
    if (t === 'collections' && !collections) load('/api/tree/collections').then((d) => (collections = d));
    if (t === 'shapes' && !shapes) load('/api/tree/shapes').then((d) => (shapes = d));
  });

  $effect(() => {
    if (!scheme) return;
    try { localStorage.setItem('rdfwb.scheme', scheme); } catch { /* ignore */ }
    concepts = null;
    load('/api/tree/concepts', { scheme: scheme === '*' ? '' : scheme }).then((d) => (concepts = d));
  });

  $effect(() => {
    const c = ui.selectedClass;
    individuals = null;
    if (c) load('/api/tree/individuals', { cls: c }).then((d) => (individuals = d));
  });

  // After an edit / import / graph switch: refetch what is loaded, in place (trees keep their expanded state).
  let loadedVersion = ui.project.version;
  $effect(() => {
    const v = ui.project.version;
    if (v === loadedVersion) return;
    loadedVersion = v;
    if (classes) load('/api/tree/classes').then((d) => (classes = d));
    if (schemes) load('/api/tree/schemes').then((d) => (schemes = d));
    if (properties) load('/api/tree/properties').then((d) => (properties = d));
    if (datatypes) load('/api/tree/datatypes').then((d) => (datatypes = d));
    if (collections) load('/api/tree/collections').then((d) => (collections = d));
    if (shapes) load('/api/tree/shapes').then((d) => (shapes = d));
    if (concepts && scheme) load('/api/tree/concepts', { scheme: scheme === '*' ? '' : scheme }).then((d) => (concepts = d));
    if (individuals && ui.selectedClass) load('/api/tree/individuals', { cls: ui.selectedClass }).then((d) => (individuals = d));
  });

  function selectClass(iri) {
    ui.selectedClass = iri;
    openResource(iri);
  }

  let classesWithInstances = $derived(classes ? classes.nodes.filter((n) => n.count > 0) : []);
  let selectedClassNode = $derived(classes?.nodes.find((n) => n.v === ui.selectedClass));
</script>

{#snippet count(n)}
  {#if n.count}<span class="chip">{n.count}</span>{/if}
{/snippet}

{#snippet propKind(n)}
  <span class="kind k-{n.kind}" title="{n.kind} property">{KIND_ICON[n.kind] ?? '?'}</span>
{/snippet}

{#snippet dtBadge(n)}
  {#if n.declared}<span class="chip" title="declared as rdfs:Datatype">decl</span>{/if}
  {#if n.count}<span class="chip" title="literals using it">{n.count}</span>{/if}
{/snippet}

{#snippet conceptBadge(n)}
  {#if n.top}<span class="chip" title="top concept of the scheme">top</span>{/if}
{/snippet}

{#snippet shapeBadge(n)}
  {#if n.kind === 'property'}<span class="kind k-shape" title="property shape">P</span>{/if}
  {#each n.targets as t}<span class="target" title="sh:{t.how} {t.q ?? t.v}">→ {display(t)}</span>{/each}
  {#if n.props}<span class="chip" title="property shapes (sh:property)">{n.props}</span>{/if}
{/snippet}

{#snippet collBadge(n)}
  {#if n.collection}<span class="chip">{n.ordered ? 'ordered' : 'collection'}</span>{/if}
{/snippet}

<div class="panel">
  <div class="tabs">
    {#each TABS as [id, label]}
      <button class:active={ui.leftTab === id} onclick={() => setPref('leftTab', id)}>{label}</button>
    {/each}
  </div>
  {#if err}<div class="error pad">{err}</div>{/if}

  <div class="body">
    {#if ui.leftTab === 'classes'}
      {#if classes}
        <div class="split">
          <div class="top">
            <Tree data={classes} selected={ui.selectedClass} onselect={selectClass} badge={count}
              violations={classViolationCounts()} violationTitle="instances with SHACL results"
              empty="No classes in the enabled graphs." />
          </div>
          <div class="bottom">
            <div class="subhead">Instances {#if selectedClassNode}of <b>{display(selectedClassNode)}</b>{/if}</div>
            {#if !ui.selectedClass}
              <div class="muted pad">Select a class.</div>
            {:else if individuals}
              <Tree data={individuals} selected={ui.current} onselect={openResource} empty="No direct instances." />
            {/if}
          </div>
        </div>
      {/if}
    {:else if ui.leftTab === 'concepts'}
      <div class="col">
        <div class="picker">
          <select bind:value={scheme} title="Concept scheme">
            {#each schemes?.nodes ?? [] as s (s.v)}<option value={s.v}>{display(s)}</option>{/each}
            <option value="*">(all concepts)</option>
          </select>
          {#if scheme && scheme !== '*'}
            <button class="link-btn" onclick={() => openResource(scheme)} title="Open the scheme">↗</button>
          {/if}
        </div>
        {#if concepts}
          {#key scheme}
            <Tree data={concepts} selected={ui.current} onselect={openResource} badge={conceptBadge}
              empty="No concepts in this scheme." />
          {/key}
        {/if}
      </div>
    {:else if ui.leftTab === 'schemes'}
      {#if schemes}
        <Tree data={schemes} selected={ui.current} onselect={openResource} badge={count} empty="No concept schemes." />
      {/if}
    {:else if ui.leftTab === 'properties'}
      {#if properties}
        <Tree data={properties} selected={ui.current} onselect={openResource} badge={propKind} empty="No properties." />
      {/if}
    {:else if ui.leftTab === 'datatypes'}
      {#if datatypes}
        <Tree data={datatypes} selected={ui.current} onselect={openResource} badge={dtBadge} empty="No datatypes." />
      {/if}
    {:else if ui.leftTab === 'individuals'}
      <div class="col">
        <div class="picker">
          <select value={ui.selectedClass ?? ''} onchange={(e) => (ui.selectedClass = e.currentTarget.value || null)}
            title="Class">
            <option value="">— choose a class —</option>
            {#each classesWithInstances as c (c.v)}<option value={c.v}>{display(c)} ({c.count})</option>{/each}
          </select>
        </div>
        {#if individuals}
          {#key ui.selectedClass}
            <Tree data={individuals} selected={ui.current} onselect={openResource} empty="No direct instances." />
          {/key}
        {/if}
      </div>
    {:else if ui.leftTab === 'collections'}
      {#if collections}
        <Tree data={collections} selected={ui.current} onselect={openResource} badge={collBadge}
          empty="No skos:Collection in the enabled graphs." />
      {/if}
    {:else if ui.leftTab === 'shapes'}
      {#if shapes}
        <Tree data={shapes} selected={ui.current} onselect={openResource} badge={shapeBadge}
          empty="No SHACL shapes with an IRI in the enabled graphs." />
      {/if}
    {/if}
  </div>
</div>

<style>
  .panel { display: flex; flex-direction: column; height: 100%; background: var(--panel); }
  .tabs { display: flex; flex-wrap: wrap; gap: 2px; padding: 6px; border-bottom: 1px solid var(--border); }
  .tabs button { border: none; background: none; padding: 2px 7px; font-size: 12px; }
  .tabs button.active { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
  .body { flex: 1; min-height: 0; }
  .split { display: grid; grid-template-rows: 3fr 2fr; height: 100%; }
  .top, .bottom { min-height: 0; }
  .bottom { border-top: 2px solid var(--border); display: flex; flex-direction: column; }
  .bottom > :global(.tree) { flex: 1; }
  .subhead { padding: 5px 8px; font-size: 12px; color: var(--muted); border-bottom: 1px solid var(--border); }
  .col { display: flex; flex-direction: column; height: 100%; }
  .col > :global(.tree) { flex: 1; min-height: 0; }
  .picker { display: flex; gap: 4px; padding: 6px 6px 0; }
  .picker select { flex: 1; min-width: 0; }
  .link-btn { padding: 0 8px; }
  .pad { padding: 10px; }
  .kind {
    font-size: 9.5px; font-weight: 700; border-radius: 3px; padding: 0 4px;
    color: white; background: var(--muted);
  }
  .k-object { background: var(--role-ontology); }
  .k-datatype { background: var(--role-vocabulary); }
  .k-annotation { background: var(--role-data); }
  .k-shape { background: var(--role-shapes); }
  .target { color: var(--muted); font-size: 11.5px; white-space: nowrap; }
</style>
