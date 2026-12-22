<script>
  import { api } from '../lib/api.js';
  import { ui } from '../lib/state.svelte.js';

  let data = $state(null);
  let err = $state(null);
  $effect(() => {
    ui.project.version; // refetch after imports / applied edits
    api.get('/api/prefixes').then((d) => (data = d)).catch((e) => (err = e.message));
  });

  // prefix -> graphs that declare it with that namespace
  let rows = $derived.by(() => {
    if (!data) return [];
    const out = [];
    for (const [prefix, ns] of Object.entries(data.merged)) {
      const graphs = Object.entries(data.per_graph).filter(([, m]) => m[prefix] === ns).map(([g]) => g);
      out.push({ prefix, ns, graphs });
    }
    return out.sort((a, b) => a.prefix.localeCompare(b.prefix));
  });
</script>

<div class="page">
  <h2>Namespaces</h2>
  <p class="muted">Prefixes as declared in each file. Saving a file writes back exactly the prefixes that file declared.</p>
  {#if err}<p class="error">{err}</p>{/if}
  {#if data}
    {#if data.conflicts.length}
      <div class="conflicts">
        <b>Prefix conflicts</b> — the same prefix maps to different namespaces:
        <ul>
          {#each data.conflicts as c}
            <li><code>{c.prefix}:</code>
              {#each c.namespaces as n}<div class="mono">{n.ns} <span class="muted">in {n.graphs.join(', ')}</span></div>{/each}
            </li>
          {/each}
        </ul>
      </div>
    {/if}
    <table>
      <thead><tr><th>Prefix</th><th>Namespace</th><th>Declared in</th></tr></thead>
      <tbody>
        {#each rows as r (r.prefix)}
          <tr>
            <td class="mono">{r.prefix}:</td>
            <td class="mono">{r.ns}</td>
            <td class="muted">{r.graphs.map((g) => g.replace(/^urn:graph:/, '')).join(', ')}</td>
          </tr>
        {/each}
      </tbody>
    </table>
  {/if}
</div>

<style>
  .page { padding: 16px 24px; overflow: auto; height: 100%; }
  h2 { margin: 0 0 4px; font-size: 17px; }
  table { border-collapse: collapse; margin: 12px 0; background: var(--panel); }
  th, td { text-align: left; padding: 4px 14px; border-bottom: 1px solid var(--border); }
  th { font-size: 11px; color: var(--muted); text-transform: uppercase; letter-spacing: 0.05em; }
  .conflicts { border: 1px solid var(--warn); border-radius: 6px; padding: 8px 12px; margin: 10px 0; }
</style>
