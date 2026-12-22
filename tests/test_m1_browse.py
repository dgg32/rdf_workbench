"""M1: load four files into named graphs; trees and resource view are sensible."""
from conftest import DATA, LIB, VOC

from rdf_workbench import view
from rdf_workbench.project import Project


def by_iri(tree):
    return {n["v"]: n for n in tree["nodes"]}


def test_four_files_in_four_named_graphs(project: Project):
    enabled = {g.iri: g for g in project.enabled()}
    assert set(enabled) == {"urn:graph:ontology", "urn:graph:vocabulary", "urn:graph:data", "urn:graph:shapes"}
    assert {g.role for g in enabled.values()} == {"ontology", "vocabulary", "data", "shapes"}
    for g in enabled.values():
        assert g.error is None and g.triples > 0
        # every triple of the file sits in its own graph
        assert len(list(project.store.quads_for_pattern(None, None, None, g.node))) == g.triples


def test_concept_tree_astronomy_under_science(project):
    tree = view.concept_tree(project, VOC + "scheme-subject")
    nodes = by_iri(tree)
    assert VOC + "sub-astronomy" in nodes and VOC + "sub-science" in nodes
    assert [VOC + "sub-astronomy", VOC + "sub-science"] in tree["edges"]
    assert nodes[VOC + "sub-science"]["top"] is True
    assert nodes[VOC + "sub-astronomy"]["label"] == "Astronomy"


def test_concept_labels_follow_display_language(project):
    nodes = by_iri(view.concept_tree(project, VOC + "scheme-subject", lang="ja"))
    assert nodes[VOC + "sub-science"]["label"] == "科学"
    # a language with no labels falls back to the local name in the UI (label is None)
    nodes = by_iri(view.concept_tree(project, VOC + "scheme-subject", lang="fr"))
    assert nodes[VOC + "sub-science"]["label"] is None
    assert nodes[VOC + "sub-science"]["local"] == "sub-science"


def test_class_tree_with_instance_counts(project):
    nodes = by_iri(view.class_tree(project))
    assert nodes[LIB + "Book"]["count"] == 8
    assert nodes[LIB + "Author"]["count"] == 3
    assert nodes[LIB + "Book"]["q"] == "lib:Book"


def test_schemes_properties_datatypes(project):
    schemes = by_iri(view.schemes(project))
    assert schemes[VOC + "scheme-subject"]["count"] == 6
    props = by_iri(view.property_tree(project))
    assert props[LIB + "writtenBy"]["kind"] == "object"
    assert props[LIB + "visitors"]["kind"] == "datatype"
    dts = by_iri(view.datatypes(project))
    assert dts["http://www.w3.org/2001/XMLSchema#date"]["count"] > 0


def test_individuals_of_class(project):
    inds = by_iri(view.individuals(project, LIB + "Book"))
    assert DATA + "book-err-01" in inds and len(inds) == 8


def test_resource_view(project):
    r = view.resource(project, DATA + "book-err-02")
    assert r["exists"] and r["graphs"] == ["urn:graph:data"]
    assert [t["q"] for t in r["types"]] == ["lib:Book"]
    preds = {g["p"]["q"]: g["values"] for g in r["properties"]}
    # R2 defect: hasSubject is a literal
    assert preds["lib:hasSubject"][0]["t"] == "lit"
    # incoming links are a separate section
    astronomy = view.resource(project, VOC + "sub-astronomy")
    incoming = {g["p"]["q"] for g in astronomy["incoming"]}
    assert "lib:hasSubject" in incoming
    lex = {g["p"]["q"]: {v.get("lang") for v in g["values"]} for g in astronomy["lexicalizations"]}
    assert lex["skos:prefLabel"] >= {"en", "ja"}


def test_resource_view_expands_blank_nodes_and_lists(project):
    r = view.resource(project, LIB + "condition")
    ranges = {g["p"]["q"]: g["values"] for g in r["properties"]}["rdfs:range"]
    bnode = ranges[0]
    assert bnode["t"] == "bnode"
    one_of = {p["p"]["q"]: p["o"] for p in bnode["props"]}["owl:oneOf"]
    assert [i["v"] for i in one_of["list"]] == ["Good", "Worn", "Damaged"]


def test_disabling_a_graph_hides_its_triples(project):
    project.set_enabled("urn:graph:data", False)
    assert DATA + "book-err-01" not in by_iri(view.individuals(project, LIB + "Book"))
    project.set_enabled("urn:graph:data", True)
    # the switch is persisted in project.toml
    assert Project.open(project.root).graph("urn:graph:data").enabled is True


def test_api_smoke(client):
    info = client.get("/api/project").json()
    assert len(info["graphs"]) == 5 and set(info["languages"][:2]) == {"en", "ja"}
    tree = client.get("/api/tree/concepts", params={"scheme": VOC + "scheme-subject"}).json()
    assert [VOC + "sub-astronomy", VOC + "sub-science"] in tree["edges"]
    res = client.get("/api/resource", params={"iri": DATA + "book-err-01"}).json()
    assert res["resource"]["q"] == "data:book-err-01"
    r = client.post("/api/graphs/toggle", params={"iri": "urn:graph:shapes"}, json={"enabled": False})
    assert [g["enabled"] for g in r.json()["graphs"] if g["iri"] == "urn:graph:shapes"] == [False]


def test_shapes_list(client):
    """The Shapes tab lists the named SHACL shapes with what they target."""
    t = client.get("/api/tree/shapes").json()
    by = {n["q"]: n for n in t["nodes"]}
    s = by["lib:BookShape"]
    assert s["kind"] == "node" and s["props"] == 5
    assert [(x["how"], x["q"]) for x in s["targets"]] == [("targetClass", "lib:Book")]


def test_incoming_links_are_grouped_by_kind(client):
    res = client.get("/api/resource", params={"iri": "https://example.org/library/ontology/Book"}).json()
    kinds = [g["kind"] for g in res["incoming"]]
    assert kinds == sorted(kinds, key=["instances", "links", "ontology", "vocabulary", "shapes"].index)
    by = {(g["p"]["q"], tuple(v["q"] for v in g["via"])): g["kind"] for g in res["incoming"]}
    assert by[("rdf:type", ())] == "instances" and by[("rdfs:domain", ())] == "ontology"
    assert by[("sh:class", ("sh:property",))] == "shapes" and by[("owl:unionOf", ("rdfs:domain",))] == "ontology"


def test_blank_node_properties_in_reading_order(client):
    O = "https://example.org/library/ontology/"
    res = client.get("/api/resource", params={"iri": O + "Subject"}).json()
    eq = next(g for g in res["properties"] if g["p"]["q"] == "owl:equivalentClass")["values"][0]
    assert [pv["p"]["q"] for pv in eq["props"]] == ["rdf:type", "owl:intersectionOf"]
    restriction = next(pv for pv in eq["props"] if pv["p"]["q"] == "owl:intersectionOf")["o"]["list"][1]
    assert [pv["p"]["q"] for pv in restriction["props"]] == ["rdf:type", "owl:onProperty", "owl:hasValue"]
    shape = client.get("/api/resource", params={"iri": O + "BookShape"}).json()
    ps = next(g for g in shape["properties"] if g["p"]["q"] == "sh:property")["values"]
    status = next(v for v in ps if any(pv["p"]["q"] == "sh:in" for pv in v["props"]))
    assert [pv["p"]["q"] for pv in status["props"]] == [
        "sh:path", "sh:in", "sh:minCount", "sh:maxCount", "sh:message", "sh:message"]
