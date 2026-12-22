<script>
  // Schema diagram, like Neo4j's schema view: classes as bubbles, object properties as arrows between them.
  // Source "data": the links that occur between instances. Source "ontology": what domain/range declare.
  // d3-force only computes positions; drawing, zoom, pan and dragging are plain SVG + pointer events.
  import { onDestroy, untrack } from 'svelte';
  import { forceSimulation, forceLink, forceManyBody, forceCollide, forceCenter, forceX, forceY } from 'd3-force';
  import { api } from '../lib/api.js';
  import { ui, display, openResource } from '../lib/state.svelte.js';

  const pref = (k, d) => { try { return localStorage.getItem('rdfwb.schema.' + k) ?? d; } catch { return d; } };
  const savePref = (k, v) => { try { localStorage.setItem('rdfwb.schema.' + k, v); } catch { /* ignore */ } };

  let source = $state(pref('source', 'data'));
  let showSub = $state(pref('sub', '1') === '1');
  let showLabels = $state(pref('labels', '1') === '1');
  let showSkos = $state(pref('skos', '0') === '1');
  // SKOS bookkeeping between concepts and their scheme: on every concept class, rarely what you look for
  const SKOS_SCHEME = new Set(['inScheme', 'topConceptOf', 'hasTopConcept'].map((l) => 'http://www.w3.org/2004/02/skos/core#' + l));
  let hidden = $state(new Set()); // per project, remembered in the browser (see setHidden)
  let data = $state.raw(null);
  let err = $state(null);
  let loading = $state(false);

  let nodes = $state.raw([]); // simulation objects: { id, d, r, x, y, fx, fy }
  let frame = $state(0); // bumped on every simulation tick; positions are read through it
  let sim = null;
  let hover = $state(null); // node id
  let selected = $state(null); // { kind: 'node', id } | { kind: 'edge', edge }
  let view = $state({ x: 0, y: 0, k: 1 });
  let svg = $state(null);
  let size = $state({ w: 800, h: 600 });

  const posKey = () => 'pos.' + (ui.project?.root ?? '');
  function loadPinned() {
    try { return JSON.parse(pref(posKey(), '{}')); } catch { return {}; }
  }
  function savePinned() {
    const pinned = {};
    for (const n of nodes) if (n.fx != null) pinned[n.id] = [Math.round(n.fx), Math.round(n.fy)];
    savePref(posKey(), JSON.stringify(pinned));
  }

  // ------------------------------------------------------------------ loading
  $effect(() => {
    const s = source;
    ui.project.version; // changes whenever what is shown changes (data, switches, reasoning)
    ui.lang;
    loading = true;
    err = null;
    api.get('/api/schema', { source: s, lang: ui.lang })
      .then((d) => { data = d; })
      .catch((e) => { err = e.message; data = null; })
      .finally(() => { loading = false; });
  });

  let visibleNodes = $derived(data ? data.nodes.filter((n) => !hidden.has(n.v)) : []);
  let visibleIds = $derived(new Set(visibleNodes.map((n) => n.v)));
  let links = $derived(data ? data.edges.filter((e) => visibleIds.has(e.s) && visibleIds.has(e.o)
    && (showSkos || !SKOS_SCHEME.has(e.p.v))) : []);
  let subs = $derived(data && showSub ? data.subclass.filter((e) => visibleIds.has(e.s) && visibleIds.has(e.o)) : []);

  const radius = (n) => Math.min(54, 34 + 4 * Math.log2(1 + (n.count || 0)));
  // OWL classes are circles; SKOS concept classes and concept schemes are rounded boxes (half width / height)
  const isBox = (d) => d.kind === 'concept' || d.kind === 'scheme';
  const box = (d) => (isBox(d) ? { hw: radius(d) * 1.3, hh: radius(d) * 0.7 } : { hw: 0, hh: 0 });

  // a class name on up to two lines inside its bubble
  function nameLines(text, r) {
    const max = Math.max(7, Math.round(r / 3.4));
    if (text.length <= max) return [text];
    const words = text.split(/\s+/);
    let first = '';
    while (words.length && (first + ' ' + words[0]).trim().length <= max) first = (first + ' ' + words.shift()).trim();
    if (!first) return [short(text, max)];
    const rest = words.join(' ');
    return rest ? [first, short(rest, max)] : [first];
  }

  // (re)build the simulation when what is shown changes; known nodes keep their place
  $effect(() => {
    const vis = visibleNodes;
    const ls = links;
    const ss = subs;
    // read without subscribing: this effect replaces nodes, and the size only matters for new nodes
    const old = new Map(untrack(() => nodes).map((n) => [n.id, n]));
    const pinned = untrack(loadPinned);
    const { w, h } = untrack(() => size);
    const next = vis.map((d, i) => {
      const o = old.get(d.v);
      const p = pinned[d.v];
      const a = (i / Math.max(1, vis.length)) * 2 * Math.PI;
      return {
        id: d.v, d, r: radius(d), ...box(d),
        x: o?.x ?? p?.[0] ?? w / 2 + Math.cos(a) * 200, y: o?.y ?? p?.[1] ?? h / 2 + Math.sin(a) * 200,
        fx: o ? o.fx : p ? p[0] : null, fy: o ? o.fy : p ? p[1] : null,
      };
    });
    nodes = next;
    // one spring per connected pair, however many properties connect them
    const pairs = new Map();
    for (const e of [...ls, ...ss]) {
      if (e.s === e.o) continue;
      const k = [e.s, e.o].sort().join(' ');
      pairs.set(k, { source: e.s, target: e.o, sub: !e.p });
    }
    const linked = new Set([...ls, ...ss].filter((e) => e.s !== e.o).flatMap((e) => [e.s, e.o]));
    sim?.stop();
    sim = forceSimulation(next)
      .force('link', forceLink([...pairs.values()]).id((n) => n.id).distance((l) => (l.sub ? 150 : 230)).strength(0.4))
      .force('charge', forceManyBody().strength(-2200))
      .force('collide', forceCollide().radius((n) => (n.hw || n.r) + 36))
      .force('center', forceCenter(w / 2, h / 2))
      // a gentle pull to the middle; stronger for classes without arrows, which would otherwise drift away
      .force('x', forceX(w / 2).strength((n) => (linked.has(n.id) ? 0.03 : 0.15)))
      .force('y', forceY(h / 2).strength((n) => (linked.has(n.id) ? 0.03 : 0.15)))
      .alpha(old.size ? 0.4 : 1)
      .alphaDecay(0.035)
      .on('tick', () => { frame++; })
      .on('end', () => { if (!fitted) fit(); });
  });
  let fitted = false;
  $effect(() => { source; fitted = false; });
  onDestroy(() => sim?.stop());

  let byId = $derived.by(() => { frame; return new Map(nodes.map((n) => [n.id, n])); });

  // ------------------------------------------------------------------ geometry
  // arrows between the same two classes fan out; arrows in opposite directions bend apart
  let drawn = $derived.by(() => {
    frame;
    const groups = new Map();
    for (const e of links) {
      const k = e.s === e.o ? 'self ' + e.s : [e.s, e.o].sort().join(' ');
      if (!groups.has(k)) groups.set(k, []);
      groups.get(k).push(e);
    }
    const out = [];
    for (const [, list] of groups) {
      list.forEach((e, i) => {
        const a = byId.get(e.s);
        const b = byId.get(e.o);
        if (!a || !b) return;
        out.push({ e, ...(e.s === e.o ? selfLoop(a, i) : curve(a, b, i - (list.length - 1) / 2, e.s < e.o)) });
      });
    }
    return out;
  });

  function curve(a, b, slot, forward) {
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    const len = Math.hypot(dx, dy) || 1;
    // the normal of the canonical direction, so the two directions of a pair do not overlap
    const sgn = forward ? 1 : -1;
    const nx = (-dy / len) * sgn;
    const ny = (dx / len) * sgn;
    const bend = slot * 34;
    const cx = (a.x + b.x) / 2 + nx * bend;
    const cy = (a.y + b.y) / 2 + ny * bend;
    const p0 = rim(a, cx, cy, 2);
    const p2 = rim(b, cx, cy, 7);
    return { d: `M${p0.x},${p0.y} Q${cx},${cy} ${p2.x},${p2.y}`,
      lx: 0.25 * p0.x + 0.5 * cx + 0.25 * p2.x, ly: 0.25 * p0.y + 0.5 * cy + 0.25 * p2.y };
  }
  // the point on a class's outline facing (x, y), pushed out by pad
  function rim(n, x, y, pad) {
    if (!n.hw) return toward(n, x, y, n.r + pad);
    const dx = x - n.x;
    const dy = y - n.y;
    const l = Math.hypot(dx, dy) || 1;
    const t = Math.min(dx ? n.hw / Math.abs(dx) : Infinity, dy ? n.hh / Math.abs(dy) : Infinity);
    return { x: n.x + dx * t + (dx / l) * pad, y: n.y + dy * t + (dy / l) * pad };
  }
  function toward(n, x, y, dist) {
    const dx = x - n.x;
    const dy = y - n.y;
    const l = Math.hypot(dx, dy) || 1;
    return { x: n.x + (dx / l) * dist, y: n.y + (dy / l) * dist };
  }
  function selfLoop(n, i) {
    const top = n.hw ? n.hh : n.r; // the loop sits on top of the shape
    const s = top + 30 + i * 22;
    let p0;
    let p1;
    if (n.hw) {
      p0 = { x: n.x - n.hw * 0.3, y: n.y - n.hh - 1 };
      p1 = { x: n.x + n.hw * 0.3, y: n.y - n.hh - 6 };
    } else {
      const a0 = -Math.PI / 2 - 0.45;
      const a1 = -Math.PI / 2 + 0.45;
      p0 = { x: n.x + Math.cos(a0) * (n.r + 1), y: n.y + Math.sin(a0) * (n.r + 1) };
      p1 = { x: n.x + Math.cos(a1) * (n.r + 6), y: n.y + Math.sin(a1) * (n.r + 6) };
    }
    return { d: `M${p0.x},${p0.y} C${n.x - s * 0.9},${n.y - s * 1.6} ${n.x + s * 0.9},${n.y - s * 1.6} ${p1.x},${p1.y}`,
      lx: n.x, ly: n.y - s * 1.22 };
  }
  function subLine(e) {
    frame;
    const a = byId.get(e.s);
    const b = byId.get(e.o);
    if (!a || !b) return null;
    const p0 = rim(a, b.x, b.y, 2);
    const p2 = rim(b, a.x, a.y, 9);
    return `M${p0.x},${p0.y} L${p2.x},${p2.y}`;
  }

  // ------------------------------------------------------------------ status of an arrow
  function edgeClass(e) {
    if (source === 'data') return e.declared === 'no' ? 'bad' : e.declared == null ? 'undeclared' : e.declared === 'maybe' ? 'maybe' : '';
    return e.used === 'no' ? 'unused' : e.used === 'maybe' ? 'maybe' : '';
  }
  function edgeNote(e) {
    if (source === 'data') {
      return {
        yes: 'Fits the declared domain and range.',
        maybe: 'One end is a more general class than the declared domain/range; some of these links may fit (turn on reasoning to classify them).',
        no: 'Outside the declared domain or range.',
      }[e.declared] ?? 'The ontology declares no domain and range for this property.';
    }
    return {
      yes: `Used ${e.n} time(s) in the data.`,
      maybe: `Used ${e.n} time(s) between more general classes (turn on reasoning to classify them).`,
      no: 'Declared, but not used in the data.',
    }[e.used];
  }

  // ------------------------------------------------------------------ highlight
  let near = $derived.by(() => {
    const id = hover ?? (selected?.kind === 'node' ? selected.id : null);
    if (!id) return null;
    const s = new Set([id]);
    for (const e of links) if (e.s === id || e.o === id) { s.add(e.s); s.add(e.o); }
    for (const e of subs) if (e.s === id || e.o === id) { s.add(e.s); s.add(e.o); }
    return { id, s };
  });
  const dimNode = (id) => near && !near.s.has(id);
  const dimEdge = (e) => near && e.s !== near.id && e.o !== near.id;

  // ------------------------------------------------------------------ pointer: pan, zoom, drag
  let drag = null;
  function toWorld(ev) {
    const rect = svg.getBoundingClientRect();
    return { x: (ev.clientX - rect.left - view.x) / view.k, y: (ev.clientY - rect.top - view.y) / view.k };
  }
  function nodeDown(ev, n) {
    ev.stopPropagation();
    svg.setPointerCapture(ev.pointerId);
    const p = toWorld(ev);
    drag = { kind: 'node', n, dx: n.x - p.x, dy: n.y - p.y, moved: false, sx: ev.clientX, sy: ev.clientY };
  }
  function bgDown(ev) {
    if (ev.button !== 0) return;
    svg.setPointerCapture(ev.pointerId);
    drag = { kind: 'pan', x: ev.clientX - view.x, y: ev.clientY - view.y, moved: false, sx: ev.clientX, sy: ev.clientY };
  }
  function move(ev) {
    if (!drag) return;
    if (Math.hypot(ev.clientX - drag.sx, ev.clientY - drag.sy) > 3) drag.moved = true;
    if (!drag.moved) return;
    if (drag.kind === 'pan') {
      view = { ...view, x: ev.clientX - drag.x, y: ev.clientY - drag.y };
    } else {
      const p = toWorld(ev);
      drag.n.fx = p.x + drag.dx;
      drag.n.fy = p.y + drag.dy;
      sim.alphaTarget(0.2).restart();
    }
  }
  function up() {
    if (!drag) return;
    if (drag.kind === 'node') {
      sim.alphaTarget(0);
      if (drag.moved) savePinned(); // a dragged class stays where it was put
      else selected = { kind: 'node', id: drag.n.id };
    } else if (!drag.moved) {
      selected = null;
    }
    drag = null;
  }
  function wheel(ev) {
    ev.preventDefault();
    const rect = svg.getBoundingClientRect();
    const mx = ev.clientX - rect.left;
    const my = ev.clientY - rect.top;
    const k = Math.min(4, Math.max(0.2, view.k * Math.exp(-ev.deltaY * 0.0015)));
    view = { k, x: mx - ((mx - view.x) / view.k) * k, y: my - ((my - view.y) / view.k) * k };
  }
  function fit() {
    if (!nodes.length) return;
    fitted = true;
    const xs = nodes.map((n) => [n.x - n.r, n.x + n.r]).flat();
    const ys = nodes.map((n) => [n.y - n.r - 60, n.y + n.r]).flat();
    const x0 = Math.min(...xs);
    const x1 = Math.max(...xs);
    const y0 = Math.min(...ys);
    const y1 = Math.max(...ys);
    const k = Math.min(2, 0.92 * Math.min(size.w / (x1 - x0 || 1), size.h / (y1 - y0 || 1)));
    view = { k, x: size.w / 2 - ((x0 + x1) / 2) * k, y: size.h / 2 - ((y0 + y1) / 2) * k };
  }
  function relayout() {
    for (const n of nodes) { n.fx = null; n.fy = null; }
    savePref(posKey(), '{}');
    fitted = false;
    sim?.alpha(1).restart();
  }
  function unpin(n) {
    n.fx = null;
    n.fy = null;
    savePinned();
    sim?.alpha(0.3).restart();
  }

  // ------------------------------------------------------------------ hide / show
  const hiddenKey = () => 'hidden.' + (ui.project?.root ?? '');
  $effect(() => {
    const k = hiddenKey(); // follows the open project
    try { hidden = new Set(JSON.parse(pref(k, '[]'))); } catch { hidden = new Set(); }
  });
  function setHidden(h) {
    hidden = h;
    savePref(hiddenKey(), JSON.stringify([...h]));
  }
  function hide(id) {
    setHidden(new Set([...hidden, id]));
    if (selected?.kind === 'node' && selected.id === id) selected = null;
  }
  function unhide(id) {
    const h = new Set(hidden);
    h.delete(id);
    setHidden(h);
  }
  let nodeById = $derived(new Map((data?.nodes ?? []).map((n) => [n.v, n])));

  let selNode = $derived(selected?.kind === 'node' ? nodeById.get(selected.id) : null);
  let selSim = $derived.by(() => { frame; return selected?.kind === 'node' ? byId.get(selected.id) : null; });
  let selOut = $derived(selNode ? links.filter((e) => e.s === selNode.v) : []);
  let selIn = $derived(selNode ? links.filter((e) => e.o === selNode.v && e.s !== selNode.v) : []);

  function short(text, max = 16) {
    return text.length > max ? text.slice(0, max - 1) + '…' : text;
  }
  const edgeText = (e) => display(e.p) + (e.n ? ` (${e.n})` : '');

  let counts = $derived(data ? {
    classes: visibleNodes.length, links: links.length,
    bad: links.filter((e) => (source === 'data' ? e.declared === 'no' : e.used === 'no')).length,
  } : null);
</script>

<div class="schema">
  <div class="bar">
    <div class="seg" role="group" aria-label="Arrows from">
      <button class:on={source === 'data'} onclick={() => { source = 'data'; savePref('source', 'data'); }}
        title="Links that occur between instances in the data">From data</button>
      <button class:on={source === 'ontology'} onclick={() => { source = 'ontology'; savePref('source', 'ontology'); }}
        title="What rdfs:domain / rdfs:range declare">From ontology</button>
    </div>
    <label><input type="checkbox" bind:checked={showSub} onchange={() => savePref('sub', showSub ? '1' : '0')} /> subclass</label>
    <label><input type="checkbox" bind:checked={showLabels} onchange={() => savePref('labels', showLabels ? '1' : '0')} /> arrow labels</label>
    <label title="skos:inScheme, skos:topConceptOf, skos:hasTopConcept"><input type="checkbox" bind:checked={showSkos}
      onchange={() => savePref('skos', showSkos ? '1' : '0')} /> SKOS scheme links</label>
    <button onclick={fit} title="Zoom to fit">Fit</button>
    <button onclick={relayout} title="Forget dragged positions and lay out again">Re-layout</button>
    {#if counts}
      <span class="muted small">{counts.classes} classes · {counts.links} arrows
        {#if counts.bad}· <span class={source === 'data' ? 'bad-text' : ''}>{counts.bad} {source === 'data' ? 'outside domain/range' : 'unused'}</span>{/if}
        {#if data?.partial?.length}· <span class="partial" title={'No arrow can be drawn for these, because they declare only a domain or only a range:\n'
          + data.partial.map((x) => `${x.p.q ?? x.p.v}: domain ${x.domains.map((d) => d.q ?? d.v).join(', ') || '—'}, range ${x.ranges.map((d) => d.q ?? d.v).join(', ') || '—'}`).join('\n')}>
          {data.partial.length} with only a domain or a range</span>{/if}
      </span>
    {/if}
    {#if loading}<span class="muted small">loading…</span>{/if}
    {#if hidden.size}
      <span class="hidden-list">
        <span class="muted small">Hidden:</span>
        {#each [...hidden] as id (id)}
          <button class="chip-btn" onclick={() => unhide(id)} title="Show again">{display(nodeById.get(id) ?? { v: id })} ×</button>
        {/each}
        <button class="link-btn small" onclick={() => setHidden(new Set())}>show all</button>
      </span>
    {/if}
  </div>
  {#if err}<div class="error pad">{err}</div>{/if}

  <div class="body">
    <div class="canvas" bind:clientWidth={size.w} bind:clientHeight={size.h}>
      {#if data && !visibleNodes.length}
        <div class="empty-msg muted">No classes to show{source === 'data' ? ' (no typed instances in the enabled graphs)' : ''}.</div>
      {/if}
      <svg bind:this={svg} role="application" aria-label="Schema diagram"
        onpointerdown={bgDown} onpointermove={move} onpointerup={up} onpointercancel={up} onwheel={wheel}>
        <defs>
          <marker id="arr" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" class="m-link" />
          </marker>
          <marker id="arr-bad" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" class="m-bad" />
          </marker>
          <marker id="arr-sub" viewBox="0 0 12 12" refX="11" refY="6" markerWidth="11" markerHeight="11" orient="auto-start-reverse">
            <path d="M1,1 L11,6 L1,11 z" class="m-sub" />
          </marker>
        </defs>
        <g transform="translate({view.x},{view.y}) scale({view.k})">
          {#each subs as e (e.s + ' ' + e.o)}
            {@const d = subLine(e)}
            {#if d}<path class="sub" class:dim={dimEdge(e)} {d} marker-end="url(#arr-sub)"><title>subclass of</title></path>{/if}
          {/each}
          {#each drawn as g (g.e.s + g.e.p.v + g.e.o)}
            <path class="link {edgeClass(g.e)}" class:dim={dimEdge(g.e)}
              class:sel={selected?.kind === 'edge' && selected.edge === g.e} d={g.d}
              marker-end={edgeClass(g.e) === 'bad' ? 'url(#arr-bad)' : 'url(#arr)'} />
            <path class="hit" d={g.d} role="button" tabindex="-1" aria-label={edgeText(g.e)}
              onpointerdown={(ev) => { ev.stopPropagation(); selected = { kind: 'edge', edge: g.e }; }}><title>{edgeText(g.e)}</title></path>
          {/each}
          {#if showLabels}
            {#each drawn as g (g.e.s + g.e.p.v + g.e.o)}
              <text class="elabel {edgeClass(g.e)}" class:dim={dimEdge(g.e)} x={g.lx} y={g.ly}
                role="button" tabindex="-1" onpointerdown={(ev) => { ev.stopPropagation(); selected = { kind: 'edge', edge: g.e }; }}>{edgeText(g.e)}</text>
            {/each}
          {/if}
          {#each nodes as n (n.id)}
            {@const x = (frame, n.x)}
            {@const y = (frame, n.y)}
            {@const lines = nameLines(display(n.d), n.hw ? n.hw * 1.05 : n.r)}
            <g class="node" class:dim={dimNode(n.id)} class:empty={!n.d.count} class:sel={selected?.kind === 'node' && selected.id === n.id}
              class:pinned={n.fx != null} class:concept={!!n.hw} transform="translate({x},{y})" role="button" tabindex="-1" aria-label={display(n.d)}
              onpointerdown={(ev) => nodeDown(ev, n)} onpointerenter={() => (hover = n.id)} onpointerleave={() => (hover = null)}
              ondblclick={() => openResource(n.id)}>
              {#if n.hw}
                <rect class="shape" x={-n.hw} y={-n.hh} width={n.hw * 2} height={n.hh * 2} rx="12" />
                {#if n.d.kind === 'scheme'}<rect class="inner" x={-n.hw + 4} y={-n.hh + 4} width={n.hw * 2 - 8} height={n.hh * 2 - 8} rx="9" />{/if}
              {:else}
                <circle class="shape" r={n.r} />
              {/if}
              {#each lines as line, li}
                <text class="nlabel" y={(li - (lines.length - 1) / 2) * 13 + (n.d.count ? -4 : 4)}>{line}</text>
              {/each}
              {#if n.d.count}<text class="ncount" y={(lines.length - 1) * 6.5 + 12}>{n.d.count}</text>{/if}
              <title>{display(n.d)}{n.d.q ? ` (${n.d.q})` : ''} — {n.d.count} instance(s) whose most specific class this is. Click for details, double-click to open, drag to move.</title>
            </g>
          {/each}
        </g>
      </svg>
      <div class="legend muted small">
        {#if source === 'data'}
          <span><i class="sw solid"></i>fits domain/range</span>
          <span><i class="sw maybe"></i>maybe (general class)</span>
          <span><i class="sw bad"></i>outside domain/range</span>
          <span><i class="sw undeclared"></i>no domain/range declared</span>
        {:else}
          <span><i class="sw solid"></i>used in data</span>
          <span><i class="sw maybe"></i>maybe used</span>
          <span><i class="sw unused"></i>not used</span>
        {/if}
        {#if showSub}<span><i class="sw sub"></i>subclass of</span>{/if}
        <span><i class="kind-circle"></i>OWL class</span>
        <span><i class="kind-box"></i>SKOS concept class</span>
        <span><i class="kind-box double"></i>concept scheme</span>
        <span>· scroll to zoom, drag to pan or move</span>
      </div>
    </div>

    {#if selNode}
      <aside class="side">
        <div class="shead">
          <b>{display(selNode)}</b>
          <button class="small" onclick={() => (selected = null)} title="Close">×</button>
        </div>
        <div class="mono small muted">{selNode.q ?? selNode.v}</div>
        <div class="small"><span class="kind-tag {selNode.kind}">{({ class: 'OWL class', concept: 'SKOS concept class', scheme: 'concept scheme' })[selNode.kind]}</span>
          <span title="Instances whose most specific class is this one. The class tree in the Data tab also counts the instances of subclasses, so its numbers can be higher.">
            {selNode.count} instance(s) whose most specific class this is</span></div>
        <div class="actions">
          <button onclick={() => openResource(selNode.v)}>Open in Data</button>
          <button onclick={() => hide(selNode.v)}>Hide</button>
          {#if selSim?.fx != null}<button onclick={() => unpin(selSim)} title="Let the layout place it again">Unpin</button>{/if}
        </div>
        {#if selOut.length}
          <div class="slabel">Outgoing</div>
          {#each selOut as e}
            <button class="row" onclick={() => (selected = { kind: 'edge', edge: e })}>
              <span class="p">{display(e.p)}</span> → {display(nodeById.get(e.o))}{#if e.n}<span class="chip">{e.n}</span>{/if}
            </button>
          {/each}
        {/if}
        {#if selIn.length}
          <div class="slabel">Incoming</div>
          {#each selIn as e}
            <button class="row" onclick={() => (selected = { kind: 'edge', edge: e })}>
              {display(nodeById.get(e.s))} → <span class="p">{display(e.p)}</span>{#if e.n}<span class="chip">{e.n}</span>{/if}
            </button>
          {/each}
        {/if}
        <div class="slabel">Attributes {source === 'data' ? '(literal values)' : '(declared datatype properties)'}</div>
        {#if selNode.attrs.length}
          {#each selNode.attrs as a}
            <button class="row" onclick={() => openResource(a.p.v)}><span class="p">{display(a.p)}</span>{#if a.n}<span class="chip">{a.n}</span>{/if}</button>
          {/each}
        {:else}
          <div class="muted small">None.</div>
        {/if}
      </aside>
    {:else if selected?.kind === 'edge'}
      {@const e = selected.edge}
      <aside class="side">
        <div class="shead">
          <b>{display(e.p)}</b>
          <button class="small" onclick={() => (selected = null)} title="Close">×</button>
        </div>
        <div class="mono small muted">{e.p.q ?? e.p.v}</div>
        <div class="triple">
          <button class="link-btn" onclick={() => (selected = { kind: 'node', id: e.s })}>{display(nodeById.get(e.s))}</button>
          → <span class="p">{display(e.p)}</span> →
          <button class="link-btn" onclick={() => (selected = { kind: 'node', id: e.o })}>{display(nodeById.get(e.o))}</button>
        </div>
        {#if source === 'data'}<div class="small">{e.n} link(s) in the data.</div>{/if}
        <div class="note {edgeClass(e)}">{edgeNote(e)}</div>
        <div class="actions"><button onclick={() => openResource(e.p.v)}>Open property in Data</button></div>
      </aside>
    {/if}
  </div>
</div>

<style>
  .schema { display: flex; flex-direction: column; height: 100%; background: var(--bg); }
  .bar { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; padding: 6px 12px; border-bottom: 1px solid var(--border); background: var(--panel); }
  .bar label { display: flex; gap: 4px; align-items: center; font-size: 12.5px; }
  .seg { display: inline-flex; }
  .seg button { border-radius: 0; }
  .seg button:first-child { border-radius: 5px 0 0 5px; }
  .seg button:last-child { border-radius: 0 5px 5px 0; border-left: none; }
  .seg button.on { background: var(--accent-soft); color: var(--accent); font-weight: 600; }
  .hidden-list { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
  .chip-btn { font-size: 11.5px; padding: 0 6px; border-radius: 10px; }
  .link-btn { border: none; background: none; color: var(--accent); padding: 0 2px; }
  .small { font-size: 12px; }
  .pad { padding: 8px 12px; }
  .bad-text { color: var(--error); }
  .partial { text-decoration: underline dotted; cursor: help; }

  .body { flex: 1; min-height: 0; display: flex; }
  .canvas { position: relative; flex: 1; min-width: 0; overflow: hidden; }
  svg { width: 100%; height: 100%; display: block; touch-action: none; cursor: grab; user-select: none; }
  svg:active { cursor: grabbing; }
  .empty-msg { position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; pointer-events: none; }

  .node { cursor: pointer; outline: none; }
  .hit, .elabel { outline: none; }
  /* OWL classes: blue circles. SKOS concept classes / schemes: green rounded boxes (the Vocabulary colour) */
  .node .shape { fill: var(--accent-soft); stroke: var(--accent); stroke-width: 2; }
  .node.concept .shape { fill: color-mix(in srgb, var(--role-vocabulary) 14%, var(--panel)); stroke: var(--role-vocabulary); }
  .node .inner { fill: none; stroke: var(--role-vocabulary); stroke-width: 1; }
  .node.empty .shape { fill: var(--panel); stroke-dasharray: 4 3; }
  .node.empty:not(.concept) .shape { stroke: var(--muted); }
  .node.pinned .shape { stroke-width: 2.5; }
  .node.sel .shape { stroke-width: 4; }
  .nlabel { font-size: 11px; font-weight: 600; text-anchor: middle; fill: var(--text); pointer-events: none; }
  .ncount { font-size: 10px; text-anchor: middle; fill: var(--muted); pointer-events: none; }

  .link { fill: none; stroke: var(--muted); stroke-width: 1.6; }
  .link.maybe { stroke-dasharray: 6 4; }
  .link.bad { stroke: var(--error); stroke-width: 2; }
  .link.undeclared { stroke: color-mix(in srgb, var(--muted) 55%, transparent); }
  .link.unused { stroke: color-mix(in srgb, var(--muted) 45%, transparent); stroke-dasharray: 2 4; }
  .link.sel { stroke: var(--accent); stroke-width: 3; }
  .hit { fill: none; stroke: transparent; stroke-width: 12; cursor: pointer; }
  .sub { fill: none; stroke: var(--role-vocabulary); stroke-width: 1.4; stroke-dasharray: 5 3; }
  .m-link { fill: var(--muted); }
  .m-bad { fill: var(--error); }
  .m-sub { fill: var(--panel); stroke: var(--role-vocabulary); stroke-width: 1.2; }
  .elabel { font-size: 10.5px; text-anchor: middle; dominant-baseline: middle; fill: var(--text); cursor: pointer;
    paint-order: stroke; stroke: var(--bg); stroke-width: 4px; stroke-linejoin: round; }
  .elabel.bad { fill: var(--error); }
  .elabel.unused, .elabel.undeclared { fill: var(--muted); }
  .dim { opacity: 0.15; }

  .legend { position: absolute; left: 10px; bottom: 8px; display: flex; flex-wrap: wrap; gap: 12px; align-items: center;
    background: color-mix(in srgb, var(--panel) 85%, transparent); padding: 3px 8px; border-radius: 6px; pointer-events: none; }
  .legend span { display: inline-flex; gap: 5px; align-items: center; }
  .sw { display: inline-block; width: 22px; height: 0; border-top: 2px solid var(--muted); }
  .sw.maybe { border-top-style: dashed; }
  .sw.bad { border-top-color: var(--error); }
  .sw.undeclared { border-top-color: color-mix(in srgb, var(--muted) 55%, transparent); }
  .sw.unused { border-top: 2px dotted color-mix(in srgb, var(--muted) 60%, transparent); }
  .sw.sub { border-top: 2px dashed var(--role-vocabulary); }
  .kind-circle, .kind-box { display: inline-block; width: 14px; height: 14px; border: 2px solid var(--accent);
    border-radius: 50%; background: var(--accent-soft); }
  .kind-box { width: 20px; height: 12px; border-radius: 4px; border-color: var(--role-vocabulary);
    background: color-mix(in srgb, var(--role-vocabulary) 14%, var(--panel)); }
  .kind-box.double { outline: 1px solid var(--role-vocabulary); outline-offset: -5px; }

  .side { width: 300px; flex: none; border-left: 1px solid var(--border); background: var(--panel); padding: 10px 12px;
    overflow: auto; display: flex; flex-direction: column; gap: 6px; }
  .shead { display: flex; justify-content: space-between; align-items: center; gap: 8px; }
  .shead b { font-size: 15px; }
  .actions { display: flex; flex-wrap: wrap; gap: 6px; margin: 4px 0; }
  .slabel { font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); margin-top: 6px; }
  .row { display: flex; gap: 4px; align-items: center; text-align: left; border: none; background: none; padding: 2px 4px;
    border-radius: 4px; font-size: 12.5px; }
  .row:hover { background: var(--hover); }
  .p { color: var(--accent); font-style: italic; }
  .triple { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; font-size: 13px; }
  .note { font-size: 12.5px; padding: 6px 8px; border-radius: 6px; background: var(--panel-2); }
  .note.bad { color: var(--error); }
  .kind-tag { font-size: 11px; border: 1px solid var(--accent); color: var(--accent); border-radius: 3px; padding: 0 5px; margin-right: 4px; }
  .kind-tag.concept, .kind-tag.scheme { border-color: var(--role-vocabulary); color: var(--role-vocabulary); }
</style>
