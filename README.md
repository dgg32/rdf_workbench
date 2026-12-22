# RDF Workbench

A local, single-user, Java-free workbench for RDF projects in the style of VocBench:
browse OWL classes, SKOS concepts and properties; query with SPARQL; validate with SHACL; edit and save.

A project is a folder with a `project.toml` that lists files. Click the project name in the header to open
another project or create a new one (optionally adding the RDF files already in the folder, with roles guessed
from the file names). Each file is loaded into one named graph
with a role (`ontology`, `vocabulary`, `data`, `shapes`) and can be switched on or off.

## Run

```sh
make run                       # opens http://127.0.0.1:8765 on fixtures/city-library
make run PROJECT=/path/to/dir  # another project
make start                     # no project: open or create one in the browser
make test
```

Requires [uv](https://docs.astral.sh/uv/). Node is only needed to rebuild the UI (`make web`).
The server binds to 127.0.0.1 only and refuses requests for any other host name. It has no login: it can read
and write the RDF files you can, so do not expose it through a proxy or tunnel.

## Layout

- `rdf_workbench/` backend: `project.py` (project.toml, named graphs), `view.py` (trees, resource view), `schema.py` (schema diagram), `app.py` (API)
- `web/` Svelte 5 SPA; `web/dist` is the built UI served by the backend
- `fixtures/city-library/` demo dataset, entirely invented, with four deliberately broken records; `fixtures/make_references.py` rebuilds its reference results
- `tests/` acceptance tests

## Saving (how files stay the source of truth)

Edits go to an in-memory working copy; the header shows "● N unsaved graphs". **Review & save** shows a diff
against the file on disk before anything is written.

- **Comment-preserving save** (default for `.ttl`): the file text is patched, not re-serialized. Unchanged
  subject blocks stay byte for byte; in a changed block only the changed `predicate objects` runs are
  re-rendered, so comments between other runs survive. Removed subjects lose their block (their comment
  header goes too, and the dialog says so); new subjects are appended at the end. Prefixes are never added
  or removed; an IRI without a declared prefix is written as `<IRI>` and listed as a warning. Literals keep
  their lexical form (`"142000.00"^^xsd:decimal` stays as is), and the file keeps its line endings.
- **Safety net**: the new text is parsed and compared with the graph before writing; any mismatch aborts
  the save. The previous version is kept as `<file>.bak`; the write is atomic. If the file changed on disk
  since it was loaded, saving needs an explicit "overwrite".
- **Rewrite whole file** is a separate, labelled option (comments lost). Non-Turtle files are always
  rewritten as a whole.
- Not supported by the patcher yet: labelled blank nodes (`_:x`); such files fall back to rewrite.

**Validate on save** (SHACL tab): saving or importing first compares SHACL results without and with the
change. If it adds results you choose "save / import anyway, then show violations", or "don't save / reject".

## SPARQL and SHACL details

- **Default graph = RDF merge.** A query's default graph is the set union of the switched-on graphs (or of the
  graphs chosen in the SPARQL tab): a triple held by two graphs is matched once, so `COUNT` and `SUM` are not
  inflated. Oxigraph's own default graph over a list of graphs is a multiset, so the workbench copies the union
  into the hidden graph `urn:workbench:default` (rebuilt when data, switches or inferred triples change; never
  saved, never listed). The graphs themselves stay available to `GRAPH ?g { }`. Blank nodes of different files
  stay apart.
- **Message languages.** pyshacl (0.40.1) drops the language tags of messages from SPARQL-based constraints. The
  report gives each such message its language back from the tagged `sh:message` it matches (`{?var}`
  placeholders match any text), so the language setting works for every rule.

## Reasoning (off by default)

The **Reasoning** switch in the header runs OWL 2 RL (owlrl) over the switched-on ontology, vocabulary and data
graphs (never over shapes). Inferred triples go to the named graph `urn:workbench:inferred`, are shown in italics
with a dashed bar and an "inferred" tag, are included in browsing and SPARQL, and are never saved. Trivial
inferences are filtered (self-sameAs, `owl:Thing` types, statements about RDF/OWL terms, types that are anonymous
class expressions); the Graphs tab shows how many were kept. Trees are transitively reduced, so a class appears
once under its nearest parent. SHACL keeps checking asserted data unless "include inferred triples" is ticked in
the SHACL tab.

## Schema diagram

The **Schema** tab draws the classes as bubbles (sized by instance count) and object properties as arrows, like
Neo4j's schema view. **From data** shows the links that occur between instances, with counts. Each resource
counts once, under its most specific class, and links come from the files only, not from inferred
super-properties. With reasoning on, inferred *types* are used, so a concept defined as "a Concept in the
subject scheme" lands on Subject. Each arrow is checked against the declared domain and range: it
fits, *maybe* fits (one end is a more general class, typical without reasoning), falls outside, or the property
declares nothing. **From ontology** shows what `rdfs:domain` / `rdfs:range` declare (unions expanded) and
whether the data uses each one. Datatype properties are listed per class in the side panel. Scroll to zoom,
drag to pan; dragging a class pins it there (remembered per project in the browser) until "Re-layout". The
SKOS scheme bookkeeping (`inScheme`, `topConceptOf`, `hasTopConcept`) is hidden unless switched on. The
layout uses d3-force (pinned), which only computes positions.

## License

MIT, see [LICENSE](LICENSE).
