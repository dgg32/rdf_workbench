"""M5: OWL 2 RL reasoning toggle (off by default), inferred triples shown separately, SHACL on asserted data."""
from conftest import DATA, LIB

from rdf_workbench import view
from rdf_workbench.project import INFERRED, Project

PROV_ENTITY = "http://www.w3.org/ns/prov#Entity"


def counts(project):
    return {n["v"]: n.get("count") for n in view.class_tree(project)["nodes"]}


def test_reasoning_off_by_default(client, project):
    assert project.reasoning.get("enabled") is False
    assert not project.store.contains_named_graph(__import__("pyoxigraph").NamedNode(INFERRED))
    assert client.get("/api/project").json()["inference"] is None
    assert counts(project)[PROV_ENTITY] == 0


def test_toggle_on_adds_inferred_graph(client, project_dir):
    info = client.post("/api/reasoning", json={"enabled": True}).json()
    assert info["reasoning"]["enabled"] is True and info["inference"]["kept"] > 50
    assert 'enabled = true' in (project_dir / "project.toml").read_text().split("[reasoning]")[1]
    # inferred types roll instance counts up the class tree
    tree = client.get("/api/tree/classes").json()
    by = {n["v"]: n["count"] for n in tree["nodes"]}
    assert by[PROV_ENTITY] >= 8 and by[LIB + "Audience"] == 2
    # inferred values are marked with the inferred graph
    r = client.get("/api/resource", params={"iri": DATA + "book-001"}).json()
    types = {t["v"]: t["g"] for t in r["types"]}
    assert types[LIB + "Book"] == "urn:graph:data" and types[PROV_ENTITY] == INFERRED
    assert r["inferred_count"] > 0
    # SPARQL sees the inferred graph by default
    q = f"ASK {{ <{DATA}book-001> a <{PROV_ENTITY}> }}"
    assert client.post("/api/sparql", json={"query": q}).json()["boolean"] is True
    assert client.post("/api/sparql", json={"query": q, "graphs": ["urn:graph:data"]}).json()["boolean"] is False
    # ...and off again
    client.post("/api/reasoning", json={"enabled": False})
    assert client.post("/api/sparql", json={"query": q}).json()["boolean"] is False


def test_class_tree_is_transitively_reduced(project):
    project.set_reasoning(True)
    edges = view.class_tree(project)["edges"]
    parents = {}
    for c, p in edges:
        parents.setdefault(c, set()).add(p)
    # Book sits under prov:Entity only once, not also under every ancestor
    assert parents[LIB + "Book"] == {PROV_ENTITY}


def test_trivial_inferences_are_filtered(project):
    import pyoxigraph as ox
    project.set_reasoning(True)
    project.ensure_inferred()
    inferred = list(project.store.quads_for_pattern(None, None, None, ox.NamedNode(INFERRED)))
    for q in inferred:
        assert not (q.subject == q.object and q.predicate.value.endswith(("sameAs", "subClassOf", "equivalentClass")))
        assert q.object.value != "http://www.w3.org/2002/07/owl#Thing"
        assert not isinstance(q.subject, ox.Literal)


def test_shacl_runs_on_asserted_data_unless_chosen(client):
    client.post("/api/reasoning", json={"enabled": True})
    rep = client.post("/api/shacl/validate").json()
    assert rep["use_inferred"] is False and INFERRED not in rep["data_graphs"] and rep["total"] == 5
    client.post("/api/shacl/settings", json={"use_inferred": True})
    rep = client.post("/api/shacl/validate").json()
    assert rep["use_inferred"] is True and INFERRED in rep["data_graphs"] and rep["total"] == 5
    # with reasoning off, "use inferred" has no effect
    client.post("/api/reasoning", json={"enabled": False})
    assert client.post("/api/shacl/validate").json()["use_inferred"] is False


def test_inferred_triples_are_never_saved(client, project_dir):
    client.post("/api/reasoning", json={"enabled": True})
    client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "add", "s": {"t": "iri", "v": DATA + "book-001"}, "p": {"t": "iri", "v": "rdfs:comment"},
         "o": {"t": "lit", "v": "checked", "lang": "en"}}]})
    prev = client.get("/api/graphs/save-preview", params={"iri": "urn:graph:data"}).json()
    added = [l for l in prev["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
    assert len(added) == 2 and "prov:Entity" not in prev["diff"]  # the edited run + the new comment only


def test_edits_refresh_inferences(project):
    import pyoxigraph as ox
    project.set_reasoning(True)
    g = project.graph("urn:graph:data")
    new = ox.NamedNode(DATA + "book-new")
    project.add_triple(g, new, ox.NamedNode("http://www.w3.org/1999/02/22-rdf-syntax-ns#type"),
                       ox.NamedNode(LIB + "Book"))
    assert counts(project)[PROV_ENTITY] == 9


def test_acceptance_queries_unchanged_by_reasoning(client):
    from conftest import FIXTURE
    client.post("/api/reasoning", json={"enabled": True})
    for name in ["q1_books_by_top_subject", "q2_find_by_any_label", "q3_events_vs_visitors"]:
        q = (FIXTURE / "queries" / f"{name}.rq").read_text()
        a = client.post("/api/sparql", json={"query": q, "graphs": ["urn:graph:ontology", "urn:graph:vocabulary", "urn:graph:data"]}).json()
        b = client.post("/api/sparql", json={"query": q}).json()
        assert [[c and c["v"] for c in r] for r in a["rows"]] == [[c and c["v"] for c in r] for r in b["rows"]]
