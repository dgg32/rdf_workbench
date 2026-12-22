<script>
  import { api } from '../lib/api.js';
  import { tick } from 'svelte';
  import {
    ui, display, back, forward, graphRole, ROLE_COLORS, resultsFor, message, showResult, reportStale,
    applyEdit, termIn, openResource, setPref, INFERRED,
  } from '../lib/state.svelte.js';
  import Term from './Term.svelte';
  import ValueInput from './ValueInput.svelte';

  const RDF_TYPE = 'http://www.w3.org/1999/02/22-rdf-syntax-ns#type';
  const KIND_TITLES = { instances: 'Instances', links: 'Links from data', ontology: 'Ontology',
    vocabulary: 'Vocabulary', shapes: 'SHACL shapes' };
  let data = $state(null);
  let err = $state(null);
  let loading = $state(false);
  let shownIri = null;
  // section headings in Incoming links, only when there is more than one kind
  let showKinds = $derived(new Set((data?.incoming ?? []).map((g) => g.kind)).size > 1);

  // refetch on navigation, and in place after edits (project.version changes)
  $effect(() => {
    const iri = ui.current;
    ui.project.version;
    if (iri !== shownIri) { data = null; editing = null; adding = null; }
    shownIri = iri;
    err = null;
    if (!iri) return;
    loading = true;
    api.get('/api/resource', { iri, lang: ui.lang })
      .then((d) => { if (ui.current === iri) data = d; })
      .catch((e) => (err = e.message))
      .finally(() => (loading = false));
  });

  // ------------------------------------------------------------- editing
  let editing = $state(null);   // { pred, idx } value being edited
  let adding = $state(null);    // predicate IRI getting a new value, or '__new' for a new property
  let newPred = $state('');
  let editErr = $state(null);
  let busy = $state(false);
  let propSuggestions = $state([]);
  let creating = $state(null);  // new-resource form

  let writable = $derived((ui.project?.graphs ?? []).filter((g) => !g.error));
  let targetGraph = $derived.by(() => {
    const ok = (iri) => writable.some((g) => g.iri === iri);
    if (ui.writeGraph && ok(ui.writeGraph) && (!data || !data.graphs.length || data.graphs.includes(ui.writeGraph))) return ui.writeGraph;
    return data?.graphs.find(ok) ?? writable.find((g) => g.role === 'data')?.iri ?? writable[0]?.iri;
  });

  $effect(() => {
    if (!ui.editMode || propSuggestions.length) return;
    api.get('/api/tree/properties').then((d) => {
      propSuggestions = d.nodes.map((n) => n.q).filter(Boolean)
        .concat(['rdf:type', 'rdfs:label', 'rdfs:comment', 'skos:prefLabel', 'skos:altLabel', 'skos:definition']);
    }).catch(() => {});
  });

  async function run(fn) {
    busy = true;
    editErr = null;
    try {
      await fn();
      editing = null;
      adding = null;
      newPred = '';
    } catch (e) {
      editErr = e.message;
    } finally {
      busy = false;
    }
  }

  const subj = () => ({ t: 'iri', v: data.resource.v });

  function replaceValue(pred, oldV, newV) {
    return run(() => applyEdit(oldV.g, [
      { op: 'remove', s: subj(), p: { t: 'iri', v: pred }, o: termIn(oldV) },
      { op: 'add', s: subj(), p: { t: 'iri', v: pred }, o: newV },
    ]));
  }
  function removeValue(pred, v) {
    const what = v.t === 'bnode' ? 'this blank node and everything inside it' : 'this value';
    if (v.t === 'bnode' && !confirm(`Remove ${what}?`)) return;
    return run(() => applyEdit(v.g, [{ op: 'remove', s: subj(), p: { t: 'iri', v: pred }, o: termIn(v) }]));
  }
  function addValue(pred, newV) {
    return run(() => applyEdit(targetGraph, [{ op: 'add', s: subj(), p: { t: 'iri', v: pred }, o: newV }]));
  }
  function addProperty(newV) {
    if (!newPred.trim()) { editErr = 'Enter a property (QName or <IRI>).'; return; }
    return run(() => applyEdit(targetGraph, [{ op: 'add', s: subj(), p: { t: 'iri', v: newPred.trim() }, o: newV }]));
  }
  async function deleteResource() {
    const g = targetGraph;
    if (!confirm(`Delete every triple about ${data.resource.q ?? data.resource.v} in ${g}?\n` +
      'Links from other resources to it are kept.')) return;
    await run(async () => {
      const r = await api.post('/api/resource/delete', { graph: g, iri: data.resource.v });
      ui.project = r.project;
      if (!r.removed) throw new Error(`Nothing was deleted: ${g} has no triples about this resource.`);
    });
  }

  function startCreate() {
    const cls = ui.selectedClass;
    creating = { iri: '', type: cls ? (cls) : '', label: '', lang: ui.lang, graph: targetGraph, error: null };
  }
  async function create() {
    const c = creating;
    try {
      const chk = await api.post('/api/resource/check-iri', { text: c.iri });
      if (chk.exists && !confirm(`${chk.iri} already exists. Add these triples to it anyway?`)) return;
      const ops = [];
      if (c.type.trim()) {
        const typeV = c.type.includes('://') && !c.type.startsWith('<') ? `<${c.type.trim()}>` : c.type.trim();
        ops.push({ op: 'add', s: { t: 'iri', v: chk.iri }, p: { t: 'iri', v: RDF_TYPE }, o: { t: 'iri', v: typeV } });
      }
      if (c.label.trim()) {
        ops.push({ op: 'add', s: { t: 'iri', v: chk.iri }, p: { t: 'iri', v: 'http://www.w3.org/2000/01/rdf-schema#label' },
          o: { t: 'lit', v: c.label.trim(), lang: c.lang || null } });
      }
      if (!ops.length) { creating.error = 'Give at least a type or a label.'; return; }
      await applyEdit(c.graph, ops);
      creating = null;
      ui.editMode = true;
      openResource(chk.iri);
    } catch (e) {
      creating.error = e.message;
    }
  }

  function editable(v) {
    return ui.editMode && v.g && writable.some((g) => g.iri === v.g);
  }

  // SHACL results whose focus node is this resource
  let results = $derived(ui.current ? resultsFor(ui.current) : []);
  let canvasEl;

  // Same RDF term: same kind and text; for literals also same language and datatype.
  // Numbers written differently ("1.0" / "1.00") only match when the datatype is the same.
  function sameValue(a, b) {
    if (a.t !== b.t) return false;
    if (a.t !== 'lit') return a.v === b.v;
    if ((a.lang ?? '') !== (b.lang ?? '') || (a.dt?.v ?? '') !== (b.dt?.v ?? '')) return false;
    if (a.v === b.v) return true;
    const x = Number(a.v), y = Number(b.v);
    return a.dt?.v?.endsWith('#decimal') && a.v.trim() !== '' && !Number.isNaN(x) && x === y;
  }
  function hits(pred, v) {
    return results.filter((r) => r.path?.v === pred && r.value && sameValue(r.value, v));
  }
  // results on a path the resource has no value for: the missing property is shown as its own row
  let missing = $derived(data ? results.filter((r) => r.path && ![...data.properties, ...data.lexicalizations]
    .some((g) => g.p.v === r.path.v)) : []);

  $effect(() => {
    if (!data || !results.length) return;
    tick().then(() => canvasEl?.querySelector('.violation')?.scrollIntoView({ block: 'center' }));
  });

  function graphName(g) {
    if (g === INFERRED) return 'inferred';
    return g.replace(/^urn:graph:/, '');
  }

  // Group lexicalisation values by language for the label table.
  function byLang(values) {
    const m = new Map();
    for (const v of values) {
      const k = v.lang ?? '';
      if (!m.has(k)) m.set(k, []);
      m.get(k).push(v);
    }
    return [...m.entries()];
  }

  function copy(text) {
    navigator.clipboard?.writeText(text);
  }
</script>

{#snippet graphTag(g)}
  <span class="gtag" style:--c={ROLE_COLORS[graphRole(g)] ?? 'var(--muted)'} title="asserted in {g}">{graphName(g)}</span>
{/snippet}

{#snippet values(list, pred, canEdit = false)}
  <ul class="values">
    {#each list as v, i}
      {@const h = pred ? hits(pred, v) : []}
      {#if canEdit && editing && editing.pred === pred && editing.idx === i}
        <li><ValueInput initial={v} {busy} error={editErr} defaultLang={ui.lang}
          onsubmit={(nv) => replaceValue(pred, v, nv)} oncancel={() => { editing = null; editErr = null; }} /></li>
      {:else}
        <li class:violation={h.length} class:inferred={v.g === INFERRED}
          title={v.g === INFERRED ? 'inferred (OWL 2 RL), not in any file' : h.map((r) => message(r.messages)).join('\n')}>
          <Term term={v} /> {@render graphTag(v.g)}
          {#each h as r}<button class="rule-chip" onclick={() => showResult(r.id)}>{r.rule}</button>{/each}
          {#if canEdit && editable(v)}
            <span class="ectl">
              {#if v.t !== 'bnode'}<button title="Edit" onclick={() => { editing = { pred, idx: i }; adding = null; editErr = null; }}>✎</button>{/if}
              <button title="Remove" onclick={() => removeValue(pred, v)}>×</button>
            </span>
          {/if}
        </li>
      {/if}
    {/each}
    {#if canEdit && ui.editMode}
      {#if adding === pred}
        <li><ValueInput initial={pred === RDF_TYPE ? { t: 'iri', v: '', q: '' } : null} {busy} error={editErr} defaultLang={ui.lang}
          onsubmit={(nv) => addValue(pred, nv)} oncancel={() => { adding = null; editErr = null; }} /></li>
      {:else}
        <li><button class="addv" onclick={() => { adding = pred; editing = null; editErr = null; }}>+ value</button></li>
      {/if}
    {/if}
  </ul>
{/snippet}

<div class="canvas" bind:this={canvasEl}>
  <div class="nav">
    <button onclick={back} disabled={!ui.history.length} title="Back">←</button>
    <button onclick={forward} disabled={!ui.future.length} title="Forward">→</button>
    {#if loading}<span class="muted">loading…</span>{/if}
    <span class="spacer"></span>
    <button onclick={startCreate} title="Create a new resource">+ New resource</button>
    <button class:on={ui.editMode} onclick={() => { ui.editMode = !ui.editMode; editing = null; adding = null; }}
      title="Edit triples of this resource">{ui.editMode ? 'Done editing' : 'Edit'}</button>
  </div>

  {#if creating}
    <div class="create">
      <b>New resource</b>
      <label>IRI <input type="text" bind:value={creating.iri} placeholder="data:new-thing or <https://…>" /></label>
      <label>Type <input type="text" bind:value={creating.type} placeholder="ex:Brand" /></label>
      <label>Label <input type="text" bind:value={creating.label} /></label>
      <label>Lang <input type="text" class="short" bind:value={creating.lang} /></label>
      <label>Graph
        <select bind:value={creating.graph}>
          {#each writable as g}<option value={g.iri}>{g.iri.replace(/^urn:graph:/, '')}</option>{/each}
        </select>
      </label>
      <button class="primary" onclick={create}>Create</button>
      <button onclick={() => (creating = null)}>Cancel</button>
      {#if creating.error}<div class="error">{creating.error}</div>{/if}
    </div>
  {/if}

  {#if !ui.current}
    <div class="empty muted">Select a resource in the left panel.</div>
  {:else if err}
    <div class="empty error">{err}</div>
  {:else if data}
    <div class="head">
      <h2>{data.resource.label ?? data.resource.q ?? data.resource.local}</h2>
      <div class="iri mono">
        {#if data.resource.q}<span>{data.resource.q}</span> · {/if}
        <span>{data.resource.v}</span>
        <button class="small" onclick={() => copy(data.resource.v)} title="Copy IRI">copy</button>
      </div>
      {#if ui.editMode}
        <div class="editbar">
          <label>New triples go to
            <select value={targetGraph} onchange={(e) => (ui.writeGraph = e.currentTarget.value)}>
              {#each writable as g}<option value={g.iri}>{g.iri.replace(/^urn:graph:/, '')} ({g.role})</option>{/each}
            </select>
          </label>
          {#if data.graphs.includes(targetGraph)}<button class="danger" onclick={deleteResource}
            title="Delete the triples about this resource in {targetGraph}">Delete resource…</button>{/if}
          {#if editErr && !editing && !adding}<span class="error">{editErr}</span>{/if}
        </div>
      {/if}
      <div class="in-graphs">
        {#if data.graphs.length}
          Described in {#each data.graphs as g}{@render graphTag(g)}{/each}
        {:else if data.exists}
          <span class="muted">Only referenced, not described in any enabled graph.</span>
        {:else}
          <span class="warn">Not found in the enabled graphs.</span>
        {/if}
        {#if data.inferred_count}<span class="inferred"> · {data.inferred_count} inferred value{data.inferred_count === 1 ? '' : 's'} (italic)</span>{/if}
      </div>
    </div>

    {#if results.length}
      <section class="shacl-box">
        <h3>SHACL results {#if reportStale()}<span class="stale">(report is out of date)</span>{/if}</h3>
        <ul>
          {#each results as r}
            <li>
              <button class="rule-chip" onclick={() => showResult(r.id)} title="Show in the SHACL report">{r.rule}</button>
              {#if r.path_text}<span class="mono">{r.path_text}</span>{/if}
              <span class="chip">{r.component_short}</span>
              {message(r.messages)}
            </li>
          {/each}
        </ul>
      </section>
    {/if}

    {#if data.types.length || ui.editMode}
      <section>
        <h3>Types</h3>
        {@render values(data.types, RDF_TYPE, true)}
      </section>
    {/if}

    {#if data.lexicalizations.length && ui.editMode}
      <section>
        <h3>Labels</h3>
        <dl>
          {#each data.lexicalizations as group}
            <dt><Term term={group.p} /></dt>
            <dd>{@render values(group.values, group.p.v, true)}</dd>
          {/each}
        </dl>
      </section>
    {:else if data.lexicalizations.length}
      <section>
        <h3>Labels</h3>
        <table class="lex">
          <tbody>
            {#each data.lexicalizations as group}
              {#each byLang(group.values) as [lang, vals], i}
                <tr>
                  <th>{#if i === 0}<Term term={group.p} />{/if}</th>
                  <td class="lang">{#if lang}<span class="chip">{lang}</span>{:else}<span class="muted">—</span>{/if}</td>
                  <td>
                    {#each vals as v, j}{#if j}<span class="muted"> · </span>{/if}<span>{v.v}</span>{/each}
                  </td>
                </tr>
              {/each}
            {/each}
          </tbody>
        </table>
      </section>
    {/if}

    {#if data.properties.length || missing.length || ui.editMode}
      <section>
        <h3>Properties</h3>
        <dl>
          {#each missing as r}
            <dt class="violation"><Term term={r.path} /></dt>
            <dd class="violation missing">
              <span>missing</span>
              <button class="rule-chip" onclick={() => showResult(r.id)}>{r.rule}</button>
              <span class="muted">{message(r.messages)}</span>
              {#if ui.editMode}
                {#if adding === r.path.v}
                  <ValueInput {busy} error={editErr} defaultLang={ui.lang}
                    onsubmit={(nv) => addValue(r.path.v, nv)} oncancel={() => { adding = null; editErr = null; }} />
                {:else}
                  <button class="addv" onclick={() => { adding = r.path.v; editErr = null; }}>+ add</button>
                {/if}
              {/if}
            </dd>
          {/each}
          {#each data.properties as group}
            <dt><Term term={group.p} /> <span class="muted count">{group.values.length > 1 ? group.values.length : ''}</span></dt>
            <dd>{@render values(group.values, group.p.v, true)}</dd>
          {/each}
          {#if ui.editMode}
            <dt class="newprop">
              <input type="text" list="rv-props" bind:value={newPred} placeholder="+ property (QName)" />
              <datalist id="rv-props">{#each propSuggestions as q}<option value={q}></option>{/each}</datalist>
            </dt>
            <dd>
              {#if newPred.trim()}
                <ValueInput {busy} error={editErr} defaultLang={ui.lang} onsubmit={addProperty}
                  oncancel={() => { newPred = ''; editErr = null; }} />
              {:else}<span class="muted small-note">Type a property to add a value.</span>{/if}
            </dd>
          {/if}
        </dl>
      </section>
    {/if}

    <section>
      <h3>Incoming links</h3>
      {#if data.incoming.length}
        <dl>
          {#each data.incoming as group, i}
            {#if showKinds && group.kind !== data.incoming[i - 1]?.kind}
              <div class="kind-head">{KIND_TITLES[group.kind] ?? group.kind}</div>
            {/if}
            <dt><span class="muted">is</span> <Term term={group.p} /> <span class="muted">of</span>
              {#if group.via?.length}<div class="via muted">via {#each group.via as v, i}{#if i} / {/if}<Term term={v} />{/each}</div>{/if}
            </dt>
            <dd>{@render values(group.values)}</dd>
          {/each}
        </dl>
        {#if data.incoming_truncated}<p class="muted">Showing the first 500 incoming links.</p>{/if}
      {:else}
        <p class="muted">Nothing points at this resource.</p>
      {/if}
    </section>
  {/if}
</div>

<style>
  .canvas { height: 100%; overflow: auto; padding: 10px 22px 40px; background: var(--panel); }
  .nav { display: flex; gap: 4px; align-items: center; margin-bottom: 6px; }
  .nav button { padding: 0 8px; }
  .empty { padding: 40px 0; }
  .head { border-bottom: 1px solid var(--border); padding-bottom: 10px; margin-bottom: 6px; }
  h2 { margin: 0 0 3px; font-size: 19px; }
  .iri { color: var(--muted); word-break: break-all; }
  .small { font-size: 11px; padding: 0 6px; margin-left: 6px; }
  .in-graphs { margin-top: 5px; color: var(--muted); font-size: 12px; }
  .warn { color: var(--warn); }
  section { margin-top: 16px; }
  h3 { font-size: 11px; text-transform: uppercase; letter-spacing: 0.06em; color: var(--muted); margin: 0 0 6px; }
  dl { display: grid; grid-template-columns: minmax(140px, max-content) 1fr; gap: 4px 18px; margin: 0; }
  dt { font-weight: 500; }
  dd { margin: 0; min-width: 0; }
  .kind-head { grid-column: 1 / -1; font-size: 11.5px; font-weight: 600; color: var(--muted); margin-top: 8px;
    padding-bottom: 2px; border-bottom: 1px dashed var(--border); }
  .kind-head:first-child { margin-top: 0; }
  .count { font-size: 11px; }
  .values { list-style: none; margin: 0; padding: 0; }
  .values li { padding: 1px 0; }
  .lex { border-collapse: collapse; }
  .lex th { text-align: left; font-weight: 500; padding: 2px 18px 2px 0; vertical-align: top; }
  .lex td { padding: 2px 8px 2px 0; vertical-align: top; }
  .violation { background: color-mix(in srgb, var(--error) 13%, transparent); box-shadow: inset 3px 0 0 var(--error); padding-left: 6px; border-radius: 2px; }
  .missing { color: var(--error); font-weight: 600; }
  .missing .muted { font-weight: 400; }
  .rule-chip {
    font-size: 10.5px; font-weight: 700; padding: 0 6px; margin-left: 6px; border-radius: 3px;
    color: white; background: var(--error); border: none;
  }
  .shacl-box { border: 1px solid color-mix(in srgb, var(--error) 50%, transparent); border-radius: 6px; padding: 8px 12px; }
  .shacl-box h3 { color: var(--error); }
  .shacl-box ul { list-style: none; margin: 0; padding: 0; }
  .shacl-box li { padding: 2px 0; }
  .shacl-box .rule-chip { margin: 0 6px 0 0; }
  .stale { color: var(--warn); text-transform: none; letter-spacing: 0; }
  .nav .spacer { flex: 1; }
  .via { font-size: 11.5px; font-weight: 400; }
  .nav button.on { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
  .editbar { display: flex; gap: 12px; align-items: center; margin-top: 6px; font-size: 12px; color: var(--muted); flex-wrap: wrap; }
  .editbar label { display: flex; gap: 6px; align-items: center; }
  .danger { color: var(--error); border-color: color-mix(in srgb, var(--error) 50%, var(--border)); }
  .ectl { margin-left: 6px; opacity: 0.35; }
  li:hover .ectl { opacity: 1; }
  .ectl button { padding: 0 6px; font-size: 12px; line-height: 1.4; }
  .addv { font-size: 11.5px; padding: 0 8px; color: var(--accent); border-style: dashed; }
  .newprop input { width: 100%; font-family: var(--mono); font-size: 12px; }
  .small-note { font-size: 12px; }
  .create { display: flex; flex-wrap: wrap; gap: 8px; align-items: center; padding: 8px 10px; margin-bottom: 8px;
    border: 1px solid var(--accent); border-radius: 6px; background: var(--accent-soft); }
  .create label { display: flex; gap: 4px; align-items: center; font-size: 12px; }
  .create input { width: 190px; }
  .create input.short { width: 50px; }
  .create .error { flex-basis: 100%; }
  .primary { background: var(--accent); color: white; border-color: var(--accent); font-weight: 600; }
  li.inferred { border-left: 2px dashed var(--role-inferred); padding-left: 6px; }
  .gtag {
    font-size: 10px; padding: 0 5px; border-radius: 3px; margin-left: 6px;
    color: var(--c); border: 1px solid var(--c); opacity: 0.8; white-space: nowrap;
  }
</style>
