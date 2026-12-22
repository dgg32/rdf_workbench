<script>
  // Validate-on-save: the change adds SHACL results. The user decides; nothing is rejected silently.
  import { display, message } from '../lib/state.svelte.js';

  /** @type {{ decision: {new_results: any[], total_before: number, total_after: number}, what: string,
   *           acceptLabel: string, rejectLabel: string, onaccept: () => void, onreject: () => void, busy?: boolean }} */
  let { decision, what, acceptLabel, rejectLabel, onaccept, onreject, busy = false } = $props();
</script>

<div class="decision">
  <div class="title">
    {what} adds <b>{decision.new_results.length}</b> SHACL result{decision.new_results.length === 1 ? '' : 's'}
    <span class="muted">({decision.total_before} → {decision.total_after} in total)</span>
  </div>
  <ul>
    {#each decision.new_results as r}
      <li>
        <span class="rule">{r.rule}</span>
        <b>{r.focus?.t === 'iri' ? display(r.focus) : r.focus?.v}</b>
        {#if r.path_text}<span class="mono muted">{r.path_text}</span>{/if}
        <span class="chip">{r.component_short}</span>
        <div class="msg">{message(r.messages)}</div>
      </li>
    {/each}
  </ul>
  <div class="buttons">
    <button class="accept" onclick={onaccept} disabled={busy}>{acceptLabel}</button>
    <button onclick={onreject} disabled={busy}>{rejectLabel}</button>
  </div>
</div>

<style>
  .decision { border: 1px solid var(--warn); border-radius: 6px; padding: 10px 12px; background: color-mix(in srgb, var(--warn) 8%, transparent); }
  .title { margin-bottom: 6px; }
  ul { list-style: none; margin: 0 0 10px; padding: 0; max-height: 240px; overflow: auto; }
  li { padding: 4px 0; border-bottom: 1px solid var(--border); }
  .rule { background: var(--error); color: white; font-weight: 700; font-size: 10.5px; border-radius: 3px; padding: 0 6px; margin-right: 6px; }
  .msg { font-size: 12px; margin-top: 2px; }
  .buttons { display: flex; gap: 8px; }
  .accept { background: var(--warn); color: white; border-color: var(--warn); font-weight: 600; }
</style>
