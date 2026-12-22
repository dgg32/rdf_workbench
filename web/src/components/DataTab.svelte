<script>
  import LeftPanel from './LeftPanel.svelte';
  import ResourceView from './ResourceView.svelte';
</script>

<div class="data">
  <aside><LeftPanel /></aside>
  <section><ResourceView /></section>
</div>

<style>
  .data { display: flex; height: 100%; }
  aside {
    width: 360px; min-width: 220px; max-width: 70vw;
    resize: horizontal; overflow: hidden;
    border-right: 1px solid var(--border);
  }
  section { flex: 1; min-width: 0; }
</style>
