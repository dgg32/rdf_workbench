<script>
  // Inline editor for one RDF object: an IRI (QName or <full IRI>) or a literal with language or datatype.
  // Enter = submit, Esc = cancel.
  import { onMount } from 'svelte';

  /** @type {{ initial?: any, predicate?: boolean, defaultLang?: string, onsubmit: (t: any) => void,
   *           oncancel: () => void, busy?: boolean, error?: string|null, suggestions?: string[] }} */
  let { initial = null, predicate = false, defaultLang = '', onsubmit, oncancel, busy = false, error = null,
        suggestions = [] } = $props();

  const DATATYPES = ['xsd:string', 'rdf:langString', 'xsd:integer', 'xsd:decimal', 'xsd:double', 'xsd:boolean',
    'xsd:date', 'xsd:dateTime', 'xsd:anyURI', 'xsd:gYear'];

  let kind = $state(predicate ? 'iri' : initial?.t === 'lit' ? 'lit' : initial ? 'iri' : 'lit');
  let text = $state(initial ? (initial.t === 'iri' ? (initial.q ?? `<${initial.v}>`) : initial.v) : '');
  let dt = $state(initial?.lang ? 'rdf:langString' : (initial?.dt?.q ?? (initial?.dt?.v ? `<${initial.dt.v}>` : 'xsd:string')));
  let lang = $state(initial?.lang ?? (initial ? '' : defaultLang));
  let inputEl;
  const listId = 'dl-' + Math.random().toString(36).slice(2);

  // a language tag implies rdf:langString
  $effect(() => { if (kind === 'lit' && lang && dt !== 'rdf:langString') dt = 'rdf:langString'; });

  onMount(() => inputEl?.focus());

  function submit() {
    if (!text.trim() && kind === 'iri') return;
    if (kind === 'iri') {
      onsubmit({ t: 'iri', v: text.trim() });
    } else if (dt === 'rdf:langString' || lang) {
      onsubmit({ t: 'lit', v: text, lang: lang.trim() || defaultLang || 'en' });
    } else {
      onsubmit({ t: 'lit', v: text, dt: dt === 'xsd:string' ? null : dt });
    }
  }

  function keydown(e) {
    if (e.key === 'Escape') { e.preventDefault(); oncancel(); }
    if (e.key === 'Enter' && !(e.shiftKey && kind === 'lit')) { e.preventDefault(); submit(); }
  }

  let multiline = $derived(kind === 'lit' && text.includes('\n'));
</script>

<div class="vi" class:busy>
  {#if !predicate}
    <select bind:value={kind} title="Value kind">
      <option value="lit">literal</option>
      <option value="iri">IRI</option>
    </select>
  {/if}
  {#if multiline}
    <textarea bind:this={inputEl} bind:value={text} onkeydown={keydown} rows="3"></textarea>
  {:else}
    <input bind:this={inputEl} type="text" bind:value={text} onkeydown={keydown} list={suggestions.length ? listId : undefined}
      placeholder={kind === 'iri' ? 'ex:Thing or <https://…>' : 'value (Shift+Enter: new line)'} />
  {/if}
  {#if suggestions.length}
    <datalist id={listId}>{#each suggestions as s}<option value={s}></option>{/each}</datalist>
  {/if}
  {#if kind === 'lit'}
    <input class="lang" type="text" bind:value={lang} onkeydown={keydown} placeholder="lang" title="Language tag" />
    <select bind:value={dt} title="Datatype" disabled={!!lang}>
      {#each DATATYPES as d}<option value={d}>{d}</option>{/each}
      {#if !DATATYPES.includes(dt)}<option value={dt}>{dt}</option>{/if}
    </select>
  {/if}
  <button class="ok" onclick={submit} disabled={busy} title="Enter">✓</button>
  <button onclick={oncancel} title="Esc">✕</button>
  {#if error}<div class="err">{error}</div>{/if}
</div>

<style>
  .vi { display: flex; flex-wrap: wrap; gap: 4px; align-items: flex-start; margin: 2px 0; }
  .vi.busy { opacity: 0.6; }
  input[type='text'], textarea { flex: 1; min-width: 180px; font-family: var(--mono); font-size: 12px; }
  .lang { flex: 0 0 56px; min-width: 56px !important; }
  select { font-size: 12px; }
  .ok { color: var(--ok); font-weight: 700; }
  button { padding: 0 8px; }
  .err { flex-basis: 100%; color: var(--error); font-size: 12px; }
</style>
