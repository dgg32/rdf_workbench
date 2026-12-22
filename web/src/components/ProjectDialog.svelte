<script>
  // Open an existing project or create a new one. Used as a modal (from the header) and inline (no project yet).
  import { onMount } from 'svelte';
  import { ui, openProjectPath, createProject, recentProjects, dirtyGraphs, pruneRecents, forgetProject } from '../lib/state.svelte.js';
  import PathPicker from './PathPicker.svelte';

  /** @type {{ inline?: boolean }} */
  let { inline = false } = $props();

  const ROLE_COLORS = { ontology: 'var(--role-ontology)', vocabulary: 'var(--role-vocabulary)',
    data: 'var(--role-data)', shapes: 'var(--role-shapes)' };

  let tab = $state(ui.projectDialog === 'new' ? 'new' : 'open');
  let path = $state(ui.project?.root ? ui.project.root.replace(/\/[^/]+$/, '') : '');
  let listing = $state(null);
  let name = $state('');
  let addFiles = $state(true);
  let busy = $state(false);
  let err = $state(null);
  let recents = $state(recentProjects());
  onMount(() => { pruneRecents().then((r) => (recents = r)); });

  // the listing is for the folder in the path field (PathPicker refreshes it as you type)
  const norm = (p) => (p || '').trim().replace(/(.)\/+$/, '$1');
  let exists = $derived(!!listing && listing.asked === listing.path && norm(listing.asked_raw) === norm(path));
  let isProject = $derived(exists && listing.is_project);

  function guard() {
    const d = dirtyGraphs();
    return !d.length || confirm(`${d.length} graph(s) have unsaved changes (${d.map((g) => g.file).join(', ')}).\n` +
      'Switching projects throws them away. Continue?');
  }

  async function run(fn) {
    if (!guard()) return;
    busy = true;
    err = null;
    try {
      await fn();
      ui.projectDialog = null;
    } catch (e) {
      err = e.message;
    } finally {
      busy = false;
    }
  }

  const open = (p) => run(async () => {
    try {
      await openProjectPath(p);
    } catch (e) {
      if (/project\.toml/.test(e.message)) { // gone since it was listed: drop it from Recent
        forgetProject(p);
        recents = recentProjects();
      }
      throw e;
    }
  });
  const create = () => run(() => createProject(path, name.trim() || null, addFiles));

  function close() {
    ui.projectDialog = null;
  }
</script>

{#snippet body()}
  <div class="tabs">
    <button class:on={tab === 'open'} onclick={() => (tab = 'open')}>Open project</button>
    <button class:on={tab === 'new'} onclick={() => (tab = 'new')}>New project</button>
    {#if !inline}<span class="spacer"></span><button onclick={close}>Close</button>{/if}
  </div>

  {#if tab === 'open'}
    {#if recents.length}
      <div class="section">
        <div class="label">Recent</div>
        {#each recents as r (r.path)}
          <button class="recent" class:current={r.path === ui.project?.root} onclick={() => open(r.path)} disabled={busy}>
            <b>{r.name}</b> <span class="mono muted">{r.path}</span>
          </button>
        {/each}
      </div>
    {/if}
    <div class="section">
      <div class="label">Browse — folders marked ◆ are projects (double-click to open)</div>
      <PathPicker bind:path bind:listing onopen={open} />
    </div>
    <div class="actions">
      <button class="primary" disabled={busy || !isProject} onclick={() => open(path)}>
        {busy ? 'Opening…' : 'Open'}
      </button>
      {#if listing && exists && !isProject}
        <span class="muted">No project.toml in this folder.
          <a class="link" role="button" tabindex="0" onclick={() => (tab = 'new')}
            onkeydown={(e) => e.key === 'Enter' && (tab = 'new')}>Create a project here?</a></span>
      {/if}
    </div>
  {:else}
    <div class="section">
      <div class="label">Folder for the new project (type a new folder name at the end to create it)</div>
      <PathPicker bind:path bind:listing />
    </div>
    <div class="form">
      <label>Name <input type="text" bind:value={name} placeholder={path.split('/').pop() || 'project name'} /></label>
      <label class="check"><input type="checkbox" bind:checked={addFiles} disabled={!exists} />
        Add the RDF files in this folder as named graphs</label>
    </div>
    {#if addFiles && exists && listing.rdf_files.length}
      <div class="preview">
        {#each listing.rdf_files as f}
          <div><span class="role" style:--c={ROLE_COLORS[f.role]}>{f.role}</span> <span class="mono">{f.name}</span>
            <span class="muted">→ {f.iri}</span></div>
        {/each}
        <div class="muted small">Roles are guessed from the file names; change them later in the Graphs tab.</div>
      </div>
    {/if}
    <div class="actions">
      <button class="primary" disabled={busy || !path.trim() || isProject} onclick={create}>
        {busy ? 'Creating…' : exists ? 'Create project here' : 'Create folder and project'}
      </button>
      {#if isProject}<span class="warn">This folder is already a project; open it instead.</span>{/if}
    </div>
  {/if}
  {#if err}<div class="error">{err}</div>{/if}
{/snippet}

<svelte:window onkeydown={(e) => !inline && e.key === 'Escape' && close()} />

{#if inline}
  <div class="inline">
    <h1>RDF Workbench</h1>
    {@render body()}
  </div>
{:else}
  <div class="backdrop" role="presentation" onclick={(e) => e.target === e.currentTarget && close()}>
    <div class="dialog" role="dialog" aria-modal="true" aria-label="Open or create a project">{@render body()}</div>
  </div>
{/if}

<style>
  .inline { max-width: 720px; margin: 48px auto; padding: 0 16px; display: flex; flex-direction: column; gap: 10px; }
  .inline h1 { font-size: 20px; margin: 0 0 6px; }
  .backdrop { position: fixed; inset: 0; background: rgb(0 0 0 / 0.35); display: flex; align-items: center; justify-content: center; z-index: 50; padding: 16px; }
  .dialog { background: var(--panel); border: 1px solid var(--border); border-radius: 8px; width: min(720px, 100%); max-height: 92vh; overflow: auto;
    display: flex; flex-direction: column; gap: 10px; padding: 12px 16px 16px; box-shadow: 0 10px 40px rgb(0 0 0 / 0.3); }
  .tabs { display: flex; gap: 2px; border-bottom: 1px solid var(--border); }
  .tabs button { border: none; border-bottom: 2px solid transparent; border-radius: 0; background: none; padding: 5px 12px; }
  .tabs button.on { border-bottom-color: var(--accent); color: var(--accent); font-weight: 600; }
  .spacer { flex: 1; }
  .section { display: flex; flex-direction: column; gap: 4px; }
  .label { font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); }
  .recent { display: flex; gap: 10px; align-items: baseline; text-align: left; border: none; background: none; padding: 3px 4px; border-radius: 4px; }
  .recent:hover { background: var(--hover); }
  .recent.current b::after { content: ' (open)'; font-weight: 400; color: var(--muted); }
  .form { display: flex; flex-wrap: wrap; gap: 14px; align-items: center; }
  .form label { display: flex; gap: 6px; align-items: center; }
  .preview { border: 1px solid var(--border); border-radius: 6px; padding: 6px 10px; font-size: 12.5px; display: flex; flex-direction: column; gap: 2px; }
  .role { color: var(--c); border: 1px solid var(--c); border-radius: 3px; padding: 0 5px; font-size: 11px; display: inline-block; min-width: 70px; text-align: center; }
  .actions { display: flex; gap: 10px; align-items: center; }
  .primary { background: var(--accent); color: white; border-color: var(--accent); font-weight: 600; }
  .warn { color: var(--warn); }
  .error { color: var(--error); }
  .small { font-size: 11.5px; }
</style>
