<script>
  // Renders one RDF term: clickable IRI, literal with @lang / ^^datatype, blank node (expanded), RDF list.
  import { ui, display, openResource } from '../lib/state.svelte.js';
  import Term from './Term.svelte';

  /** depth: nesting level of blank nodes, used to colour the indentation bars */
  let { term, depth = 0 } = $props();
  const STRINGISH = 'http://www.w3.org/2001/XMLSchema#string';

  // a blank node with properties, or a list holding one: shown as an indented block, not inline
  function complex(t) {
    return t?.t === 'bnode' && (!!t.props || (!!t.list && t.list.some(complex)));
  }
</script>

{#if term.t === 'iri'}
  <a class="iri" class:nolabel={!term.label && !ui.showIri} href={'#' + encodeURIComponent(term.v)}
    title={term.v} onclick={(e) => { e.preventDefault(); openResource(term.v); }}>{display(term)}</a>
{:else if term.t === 'lit'}
  <span class="lit">{term.v}</span>{#if term.lang}<span class="chip lang">@{term.lang}</span>{:else if term.dt && term.dt.v !== STRINGISH}<span
      class="chip" title={term.dt.v}>{term.dt.q ?? term.dt.local}</span>{/if}
{:else if term.t === 'bnode'}
  {#if term.list && complex(term)}
    <!-- a list of structures (sh:or / sh:and / sh:xone ...): one numbered item per row -->
    <span class="items" title="RDF list, {term.list.length} items">
      {#each term.list as item, i}
        <span class="item"><span class="idx">{i + 1}</span><Term term={item} {depth} /></span>
      {/each}
    </span>
  {:else if term.list}
    <span class="list">( {#each term.list as item, i}{#if i}<span class="sep">,{' '}</span>{/if}<Term term={item} {depth} />{/each} )</span>
  {:else if term.props}
    <span class="bnode" style:--bar="var(--depth-{depth % 4})">
      <span class="chip" title="blank node _:{term.id}">[ ]</span>
      <span class="props">
        {#each term.props as pv}
          {#if complex(pv.o)}
            <span class="pv nested"><Term term={pv.p} /><span class="below"><Term term={pv.o} depth={depth + 1} /></span></span>
          {:else}
            <span class="pv"><Term term={pv.p} /> <Term term={pv.o} depth={depth + 1} /></span>
          {/if}
        {/each}
      </span>
    </span>
  {:else}
    <span class="chip">_:{term.id}</span>
  {/if}
{:else if term.t === 'triple'}
  <span class="triple">&lt;&lt; <Term term={term.s} /> <Term term={term.p} /> <Term term={term.o} /> &gt;&gt;</span>
{:else}
  <span class="mono">{term.v}</span>
{/if}

<style>
  .iri { word-break: break-word; }
  .nolabel { font-style: italic; }
  .lit { white-space: pre-wrap; }
  .lang { margin-left: 4px; }
  .chip:not(.lang) { margin-left: 4px; }
  /* each nesting level: a 3px coloured bar, cycling through four colours */
  .bnode {
    --depth-0: var(--accent); --depth-1: var(--role-vocabulary); --depth-2: var(--role-data); --depth-3: var(--role-shapes);
    display: inline-flex; align-items: flex-start; gap: 6px;
    border-left: 3px solid color-mix(in srgb, var(--bar) 55%, transparent); padding: 1px 0 1px 8px; margin: 2px 0;
  }
  .bnode .chip { margin-left: 0; }
  .props { display: flex; flex-direction: column; gap: 1px; }
  .pv.nested { display: flex; flex-direction: column; }
  .below { margin-left: 22px; }
  .items { display: inline-flex; flex-direction: column; gap: 4px; }
  .item { display: flex; align-items: flex-start; gap: 6px; }
  .idx {
    flex: none; min-width: 18px; text-align: center; font-size: 11px; font-weight: 700; line-height: 18px;
    border-radius: 9px; color: var(--muted); border: 1px solid var(--border); margin-top: 3px;
  }
  .sep { color: var(--muted); }
</style>
