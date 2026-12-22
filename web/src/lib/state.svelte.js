// Global UI state (Svelte 5 runes). One object, imported where needed.
import { api } from './api.js';

function loadPref(key, fallback) {
  try {
    const v = localStorage.getItem('rdfwb.' + key);
    return v === null ? fallback : JSON.parse(v);
  } catch {
    return fallback;
  }
}

function savePref(key, value) {
  try {
    localStorage.setItem('rdfwb.' + key, JSON.stringify(value));
  } catch { /* storage unavailable: preference is per session only */ }
}

export const ui = $state({
  project: null,        // /api/project payload
  error: null,
  lang: 'en',           // display language
  showIri: loadPref('showIri', false),
  topTab: loadPref('topTab', 'data'),
  leftTab: loadPref('leftTab', 'classes'),
  selectedClass: null,  // IRI, drives the Individuals tab
  report: null,         // last SHACL report (/api/shacl/report)
  shaclSelected: null,  // result id selected in the SHACL tab
  validating: false,
  reasoningBusy: false,
  editMode: false,      // resource view editing
  writeGraph: null,     // graph IRI that new triples go to
  saveDialog: null,     // graph IRI whose save dialog is open
  projectDialog: null,  // 'open' | 'new' when the project dialog is shown
  shaclView: 'editor',  // 'editor' | 'report' (SHACL tab; the Shapes editor is the default)
  // resource view navigation
  current: null,        // IRI shown in the canvas
  history: [],
  future: [],
});

export function setPref(key, value) {
  ui[key] = value;
  savePref(key, value);
  if (key === 'topTab' || key === 'leftTab') writeHash();
}

export async function loadProject() {
  try {
    ui.project = await api.get('/api/project');
    if (!ui.project) return; // started without a project: the open / new screen is shown
    ui.lang = ui.project.display_lang;
    ui.error = null;
    rememberProject(ui.project);
    await loadReport();
  } catch (e) {
    ui.project = null;
    ui.error = e.message;
  }
}

/** Forget everything that belongs to the previously open project. */
function resetProjectState() {
  Object.assign(ui, {
    report: null, shaclSelected: null, current: null, history: [], future: [], selectedClass: null,
    writeGraph: null, saveDialog: null, editMode: false, shaclView: 'editor',
  });
  try { history.replaceState(null, '', location.pathname); } catch { /* ignore */ }
}

async function switchTo(project) {
  resetProjectState();
  ui.project = project;
  ui.lang = project.display_lang;
  ui.error = null;
  rememberProject(project);
  await loadReport();
}

export async function openProjectPath(path) {
  await switchTo(await api.post('/api/project/open', { path }));
}

export async function createProject(path, name, addFiles) {
  await switchTo(await api.post('/api/project/create', { path, name, add_files: addFiles }));
  setPref('topTab', 'graphs'); // check the guessed roles first
}

// Recent projects: a per-browser convenience list (most recent first).
export function recentProjects() {
  return loadPref('recent', []);
}

/** Drop recent entries whose folder no longer holds a project.toml (moved or deleted projects). */
export async function pruneRecents() {
  const list = recentProjects();
  if (!list.length) return list;
  try {
    const ok = await api.post('/api/fs/projects', { paths: list.map((r) => r.path) });
    const kept = list.filter((r) => ok[r.path]);
    if (kept.length !== list.length) savePref('recent', kept);
    return kept;
  } catch {
    return list;
  }
}

export function forgetProject(path) {
  savePref('recent', recentProjects().filter((r) => r.path !== path));
}

function rememberProject(project) {
  const list = recentProjects().filter((r) => r.path !== project.root);
  list.unshift({ path: project.root, name: project.name });
  savePref('recent', list.slice(0, 8));
}

export async function loadReport() {
  try {
    ui.report = await api.get('/api/shacl/report', { lang: ui.lang });
  } catch {
    ui.report = null;
  }
}

export async function validateNow() {
  ui.validating = true;
  try {
    ui.report = await api.post('/api/shacl/validate', null, { lang: ui.lang });
    ui.shaclSelected = ui.report.results[0]?.id ?? null;
  } finally {
    ui.validating = false;
  }
}

export async function setShaclMode(mode) {
  ui.project = await api.post('/api/shacl/settings', { mode });
}

/** The report was made before the last change to data or graph switches. */
export function reportStale() {
  return !!ui.report && ui.report.version !== ui.project?.data_version;
}

export function resultsFor(iri) {
  return ui.report ? ui.report.results.filter((r) => r.focus?.v === iri) : [];
}

/** sh:message in the display language, falling back to English, untagged, then any. */
export function message(msgs) {
  if (!msgs) return '';
  return msgs[ui.lang] ?? msgs.en ?? msgs[''] ?? Object.values(msgs)[0] ?? '';
}

/** class IRI -> number of its direct instances that have SHACL results */
export function classViolationCounts() {
  const m = {};
  for (const [focus, types] of new Map((ui.report?.results ?? []).map((r) => [r.focus?.v, r.focus_types]))) {
    if (!focus) continue;
    for (const t of types) m[t] = (m[t] ?? 0) + 1;
  }
  return m;
}

export function showResult(id) {
  ui.shaclSelected = id;
  ui.shaclView = 'report';
  setPref('topTab', 'shacl');
}

export async function setLang(lang) {
  ui.lang = lang;
  ui.project = await api.post('/api/project/display-lang', { lang });
  if (ui.report) await loadReport(); // focus-node labels follow the display language
}

export async function toggleGraph(iri, enabled) {
  ui.project = await api.post('/api/graphs/toggle', { enabled }, { iri });
}

export async function reloadProject() {
  ui.project = await api.post('/api/project/reload');
}

export function openResource(iri) {
  if (!iri || iri === ui.current) return;
  if (ui.current) ui.history.push(ui.current);
  ui.future = [];
  ui.current = iri;
  if (ui.topTab !== 'data') setPref('topTab', 'data');
  writeHash();
}

export function back() {
  if (!ui.history.length) return;
  ui.future.push(ui.current);
  ui.current = ui.history.pop();
  writeHash();
}

export function forward() {
  if (!ui.future.length) return;
  ui.history.push(ui.current);
  ui.current = ui.future.pop();
  writeHash();
}

// URL hash: #tab=data&left=concepts&iri=<IRI>, so a resource can be bookmarked or reopened.
function writeHash() {
  const h = new URLSearchParams();
  h.set('tab', ui.topTab);
  h.set('left', ui.leftTab);
  if (ui.current) h.set('iri', ui.current);
  history.replaceState(null, '', '#' + h.toString());
}

export function readHash() {
  const h = new URLSearchParams(location.hash.slice(1));
  if (h.get('tab')) ui.topTab = h.get('tab');
  if (h.get('left')) ui.leftTab = h.get('left');
  const iri = h.get('iri');
  if (iri && iri !== ui.current) {
    if (ui.current) ui.history.push(ui.current);
    ui.current = iri;
  }
}

/** Text to show for an IRI term, honouring the label / IRI toggle. */
export function display(term) {
  if (!term) return '';
  if (ui.showIri) return term.q || `<${term.v}>`;
  return term.label || term.local || term.v;
}

export const INFERRED = 'urn:workbench:inferred';

export const ROLE_COLORS = {
  inferred: 'var(--role-inferred)',
  ontology: 'var(--role-ontology)',
  vocabulary: 'var(--role-vocabulary)',
  data: 'var(--role-data)',
  shapes: 'var(--role-shapes)',
};

export function graphRole(iri) {
  if (iri === INFERRED) return 'inferred';
  return ui.project?.graphs.find((g) => g.iri === iri)?.role;
}

export async function setReasoning(enabled) {
  ui.reasoningBusy = true;
  try {
    ui.project = await api.post('/api/reasoning', { enabled });
  } finally {
    ui.reasoningBusy = false;
  }
}

export async function setUseInferred(use_inferred) {
  ui.project = await api.post('/api/shacl/settings', { use_inferred });
}

// ----------------------------------------------------------------------------- editing
export async function applyEdit(graph, ops) {
  ui.project = await api.post('/api/edit', { graph, ops });
}

export function dirtyGraphs() {
  return ui.project?.graphs.filter((g) => g.dirty) ?? [];
}

/** After a save or import that came back with a report (validate-on-save): show it. */
export function showReport(report) {
  if (!report) return;
  ui.report = report;
  ui.shaclSelected = report.results[0]?.id ?? null;
  ui.shaclView = 'report';
  setPref('topTab', 'shacl');
}

/** Term JSON as the edit API expects it. */
export function termIn(t) {
  if (t.t === 'iri') return { t: 'iri', v: t.v };
  if (t.t === 'bnode') return { t: 'bnode', id: t.id };
  return { t: 'lit', v: t.v, lang: t.lang ?? null, dt: t.lang ? null : (t.dt?.v ?? t.dt ?? null) };
}
