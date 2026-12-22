<script>
  // Server-side folder browser (the browser cannot see local paths). mode 'dir': choose a folder;
  // mode 'file': choose an RDF file. The path field can also be typed into (Enter to go there).
  import { api } from '../lib/api.js';

  /** @type {{ mode?: 'dir'|'file', path?: string, listing?: any, onpick?: (path: string) => void,
   *           onopen?: (path: string) => void }} */
  let { mode = 'dir', path = $bindable(''), listing = $bindable(null), onpick, onopen } = $props();

  let typed = $state(path);
  let err = $state(null);
  let seq = 0; // only the newest request may update the listing
  let timer;

  // listing.asked_raw: the text this listing was fetched for, so the dialog can tell whether it is current
  async function fetchListing(p) {
    const n = ++seq;
    const l = await api.get('/api/fs/list', { path: p || undefined });
    if (n !== seq) return null;
    listing = { ...l, asked_raw: p || l.path };
    return listing;
  }

  async function go(p) {
    clearTimeout(timer);
    err = null;
    try {
      const l = await fetchListing(p);
      if (!l) return;
      // keep a typed folder that does not exist yet (New project creates it); otherwise where we are
      path = p && l.asked !== l.path ? p : l.path;
      typed = path;
      listing.asked_raw = path;
    } catch (e) {
      err = e.message;
    }
  }

  // typing: refresh the listing shortly after the last keystroke, without touching the text being typed
  function typing() {
    path = typed;
    clearTimeout(timer);
    timer = setTimeout(() => {
      err = null;
      fetchListing(typed.trim()).catch((e) => (err = e.message));
    }, 250);
  }

  // first listing
  $effect(() => {
    if (!listing) go(path);
  });

  function keydown(e) {
    if (e.key === 'Enter') { e.preventDefault(); go(typed.trim()); }
  }
</script>

<div class="picker">
  <div class="bar">
    <button title="Up one folder" disabled={!listing?.parent} onclick={() => go(listing.parent)}>↑</button>
    <button title="Home folder" onclick={() => go(listing?.home ?? '~')}>⌂</button>
    <input type="text" class="mono" bind:value={typed} onkeydown={keydown}
      oninput={typing} placeholder="/path/to/folder" spellcheck="false" />
  </div>
  {#if err}<div class="error">{err}</div>{/if}
  {#if listing}
    <div class="list">
      {#each listing.dirs as d (d.path)}
        <button class="item dir" class:project={d.is_project} onclick={() => go(d.path)}
          ondblclick={() => d.is_project && onopen?.(d.path)}
          title={d.is_project ? 'RDF Workbench project (double-click to open)' : d.path}>
          <span class="icon">{d.is_project ? '◆' : '▸'}</span> {d.name}
          {#if d.is_project}<span class="chip">project</span>{/if}
        </button>
      {/each}
      {#each listing.rdf_files as f (f.path)}
        {#if mode === 'file'}
          <button class="item file" onclick={() => onpick?.(f.path)} title={f.path}>
            <span class="icon">·</span> {f.name}
          </button>
        {:else}
          <div class="item file dim"><span class="icon">·</span> {f.name}</div>
        {/if}
      {/each}
      {#if !listing.dirs.length && !listing.rdf_files.length}
        <div class="muted pad">Empty folder{mode === 'file' ? ' (no RDF files)' : ''}.</div>
      {/if}
    </div>
  {/if}
</div>

<style>
  .picker { display: flex; flex-direction: column; gap: 6px; min-height: 0; }
  .bar { display: flex; gap: 4px; }
  .bar input { flex: 1; min-width: 0; font-size: 12px; }
  .bar button { padding: 0 9px; }
  .list { border: 1px solid var(--border); border-radius: 6px; overflow: auto; max-height: 280px; min-height: 120px; background: var(--bg); }
  .item { display: flex; gap: 6px; align-items: center; width: 100%; text-align: left; border: none; border-radius: 0;
    background: none; padding: 3px 10px; font-size: 12.5px; }
  button.item:hover { background: var(--hover); }
  .icon { width: 12px; color: var(--muted); }
  .project .icon { color: var(--accent); }
  .project { font-weight: 600; }
  .dim { color: var(--muted); }
  .pad { padding: 10px; }
  .error { color: var(--error); font-size: 12px; }
</style>
