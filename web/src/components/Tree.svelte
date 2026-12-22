<script>
  // Generic tree built from {nodes, edges:[[child, parent]]}. Roots = nodes without a parent in the set.
  // A node with several parents shows under each of them (SKOS polyhierarchy).
  import { untrack } from 'svelte';
  import { ui, display } from '../lib/state.svelte.js';

  /** @type {{ data: {nodes: any[], edges: string[][]}, selected?: string|null, onselect: (iri: string) => void,
   *           badge?: import('svelte').Snippet<[any]>, expandDepth?: number, empty?: string }} */
  let { data, selected = null, onselect, badge, expandDepth = 1, empty = 'Nothing here.', violations = undefined,
        violationTitle = 'SHACL results on this node' } = $props();

  // SHACL badge: IRI -> number of results (default: results whose focus node is the IRI)
  let vmap = $derived(violations ?? ui.report?.by_focus ?? {});

  let filter = $state('');
  let expanded = $state(new Set());
  let initialised = false;

  let index = $derived.by(() => {
    const byIri = new Map(data.nodes.map((n) => [n.v, n]));
    const children = new Map();
    const hasParent = new Set();
    for (const [c, p] of data.edges) {
      if (!byIri.has(c) || !byIri.has(p)) continue;
      if (!children.has(p)) children.set(p, []);
      children.get(p).push(c);
      hasParent.add(c);
    }
    const order = new Map(data.nodes.map((n, i) => [n.v, i]));
    for (const list of children.values()) list.sort((a, b) => order.get(a) - order.get(b));
    const roots = data.nodes.filter((n) => !hasParent.has(n.v)).map((n) => n.v);
    return { byIri, children, roots };
  });

  // expand the first levels once
  $effect(() => {
    if (initialised) return;
    initialised = true;
    const s = new Set();
    const walk = (iri, depth, seen) => {
      if (depth >= expandDepth || seen.has(iri)) return;
      const kids = index.children.get(iri);
      if (!kids) return;
      s.add(iri);
      for (const k of kids) walk(k, depth + 1, new Set([...seen, iri]));
    };
    for (const r of index.roots) walk(r, 0, new Set());
    expanded = s;
  });

  // Reveal the selected node: expand its ancestors, then scroll it into view.
  let rowsEl = $state();
  $effect(() => {
    const sel = selected;
    if (!sel || !index.byIri.has(sel)) return;
    const parents = new Map();
    for (const [c, p] of data.edges) {
      if (!parents.has(c)) parents.set(c, []);
      parents.get(c).push(p);
    }
    const s = new Set(untrack(() => expanded)); // collapsing by hand must not re-trigger this
    const before = s.size;
    const stack = [...(parents.get(sel) ?? [])];
    const seen = new Set();
    while (stack.length) {
      const p = stack.pop();
      if (seen.has(p)) continue;
      seen.add(p);
      s.add(p);
      stack.push(...(parents.get(p) ?? []));
    }
    if (s.size !== before) expanded = s;
    requestAnimationFrame(() => rowsEl?.querySelector('.row.selected')?.scrollIntoView({ block: 'nearest' }));
  });

  function toggle(iri) {
    const s = new Set(expanded);
    s.has(iri) ? s.delete(iri) : s.add(iri);
    expanded = s;
  }

  function matches(n, f) {
    return [n.label, n.q, n.v, n.local].some((x) => x && x.toLowerCase().includes(f));
  }

  let filtered = $derived.by(() => {
    const f = filter.trim().toLowerCase();
    return f ? data.nodes.filter((n) => matches(n, f)) : null;
  });

  export function expandAll() {
    expanded = new Set(index.children.keys());
  }
  export function collapseAll() {
    expanded = new Set();
  }
</script>

{#snippet row(n, depth, hasKids, isOpen)}
  <div
    class="row"
    class:selected={selected === n.v}
    style:padding-left="{6 + depth * 16}px"
    title={n.v}
    role="treeitem"
    aria-selected={selected === n.v}
    aria-expanded={hasKids ? isOpen : undefined}
    tabindex="-1"
    onclick={() => onselect(n.v)}
    onkeydown={(e) => e.key === 'Enter' && onselect(n.v)}
  >
    {#if hasKids}
      <button class="twisty" aria-label={isOpen ? 'collapse' : 'expand'}
        onclick={(e) => { e.stopPropagation(); toggle(n.v); }}>{isOpen ? '▾' : '▸'}</button>
    {:else}
      <span class="twisty"></span>
    {/if}
    <span class="text" class:nolabel={!n.label && !ui.showIri}>{display(n)}</span>
    {#if badge}{@render badge(n)}{/if}
    {#if vmap[n.v]}<span class="vbadge" title="{vmap[n.v]} {violationTitle}">{vmap[n.v]}</span>{/if}
  </div>
{/snippet}

{#snippet branch(iri, depth, ancestors)}
  {@const n = index.byIri.get(iri)}
  {@const kids = ancestors.has(iri) ? [] : (index.children.get(iri) ?? [])}
  {@const isOpen = expanded.has(iri)}
  {@render row(n, depth, kids.length > 0, isOpen)}
  {#if isOpen}
    {#each kids as k (k)}
      {@render branch(k, depth + 1, new Set([...ancestors, iri]))}
    {/each}
  {/if}
{/snippet}

<div class="tree">
  <div class="tools">
    <input type="search" placeholder="Filter…" bind:value={filter} />
    <button title="Expand all" onclick={expandAll}>+</button>
    <button title="Collapse all" onclick={collapseAll}>−</button>
  </div>
  <div class="rows" role="tree" bind:this={rowsEl}>
    {#if data.nodes.length === 0}
      <div class="muted pad">{empty}</div>
    {:else if filtered}
      {#each filtered as n (n.v)}{@render row(n, 0, false, false)}{/each}
      {#if filtered.length === 0}<div class="muted pad">No match.</div>{/if}
    {:else}
      {#each index.roots as r (r)}{@render branch(r, 0, new Set())}{/each}
    {/if}
  </div>
</div>

<style>
  .tree { display: flex; flex-direction: column; min-height: 0; height: 100%; }
  .tools { display: flex; gap: 4px; padding: 6px; border-bottom: 1px solid var(--border); }
  .tools input { flex: 1; min-width: 0; }
  .tools button { padding: 0 8px; }
  .rows { overflow: auto; flex: 1; padding: 3px 0; }
  .row {
    display: flex; align-items: center; gap: 4px;
    padding: 1px 8px; cursor: pointer; white-space: nowrap;
  }
  .row:hover { background: var(--hover); }
  .row.selected { background: var(--accent-soft); }
  .twisty {
    width: 16px; flex: none; border: none; background: none; padding: 0;
    color: var(--muted); font-size: 11px; text-align: center;
  }
  .text { overflow: hidden; text-overflow: ellipsis; }
  .nolabel { font-style: italic; color: var(--muted); }
  .pad { padding: 10px; }
  .vbadge {
    font-size: 10px; font-weight: 700; line-height: 1.45; padding: 0 5px; border-radius: 8px;
    color: white; background: var(--error);
  }
</style>
