"""The default graph over several graphs is a set (RDF merge), and SPARQL rule messages keep their language."""
import pyoxigraph as ox

from rdf_workbench import shacl
from rdf_workbench.project import MERGED, Project

PREFIX = "@prefix ex: <http://e/> .\n@prefix sh: <http://www.w3.org/ns/shacl#> .\n"
COUNT = "SELECT (COUNT(*) AS ?n) WHERE { ?s ?p ?o }"


def count(p: Project, graphs=None) -> int:
    return int(next(iter(p.query(COUNT, graphs)))["n"].value)


def make(tmp_path, files: dict[str, str]) -> Project:
    for name, text in files.items():
        (tmp_path / name).write_text(PREFIX + text)
    return Project.create(tmp_path)


# ----------------------------------------------------------------------------- gap 4: set merge
def test_triple_in_two_graphs_counts_once(tmp_path):
    p = make(tmp_path, {"a.ttl": "ex:s ex:p ex:o .\n", "b.ttl": "ex:s ex:p ex:o .\nex:t ex:p ex:o .\n"})
    assert count(p) == 2  # Oxigraph's own default graph over [a, b] says 3
    agg = "SELECT (SUM(?v) AS ?n) WHERE { ?s ex:v ?v }".replace("ex:v", "<http://e/v>")
    (tmp_path / "c.ttl").write_text(PREFIX + "ex:s ex:v 5 .\n")
    (tmp_path / "d.ttl").write_text(PREFIX + "ex:s ex:v 5 .\n")
    p.add_graph("urn:graph:c", "c.ttl", "data")
    p.add_graph("urn:graph:d", "d.ttl", "data")
    assert int(next(iter(p.query(agg)))["n"].value) == 5


def test_named_graphs_still_separate(tmp_path):
    p = make(tmp_path, {"a.ttl": "ex:s ex:p ex:o .\n", "b.ttl": "ex:s ex:p ex:o .\n"})
    rows = list(p.query("SELECT ?g WHERE { GRAPH ?g { ?s ?p ?o } } ORDER BY ?g"))
    assert [r["g"].value for r in rows] == ["urn:graph:a", "urn:graph:b"]  # the merged graph is not listed


def test_merge_follows_switches_and_edits(tmp_path):
    p = make(tmp_path, {"a.ttl": "ex:s ex:p ex:o .\n", "b.ttl": "ex:t ex:p ex:o .\n", "c.ttl": "ex:u ex:p ex:o .\n"})
    assert count(p) == 3
    p.set_enabled("urn:graph:c", False)
    assert count(p) == 2
    p.add_triple(p.graph("urn:graph:a"), ox.NamedNode("http://e/x"), ox.NamedNode("http://e/p"), ox.NamedNode("http://e/o"))
    assert count(p) == 3
    assert count(p, [ox.NamedNode("urn:graph:a")]) == 2  # one graph: queried directly
    p.set_enabled("urn:graph:c", True)
    assert count(p) == 4


def test_blank_nodes_of_two_files_stay_apart(tmp_path):
    p = make(tmp_path, {"a.ttl": "[] ex:p ex:o .\n", "b.ttl": "[] ex:p ex:o .\n"})
    assert count(p) == 2


def test_merge_includes_inferred_triples(tmp_path):
    p = make(tmp_path, {
        "onto.ttl": "@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .\nex:A rdfs:subClassOf ex:B .\n",
        "data.ttl": "ex:x a ex:A .\n"})
    p.set_reasoning(True)
    q = "ASK { <http://e/x> a <http://e/B> }"
    assert bool(p.query(q))
    p.set_reasoning(False)
    assert not bool(p.query(q))


def test_merged_graph_is_not_a_project_graph(tmp_path):
    p = make(tmp_path, {"a.ttl": "ex:s ex:p ex:o .\n", "b.ttl": "ex:s ex:p ex:o .\n"})
    count(p)
    assert MERGED not in {g.iri for g in p.graphs}
    assert all(g.triples == 1 for g in p.graphs)


# ----------------------------------------------------------------------------- gap 3: message languages
SHAPES = """
ex:S a sh:NodeShape ;
    sh:targetClass ex:Thing ;
    sh:property [ sh:path ex:name ; sh:minCount 1 ;
        sh:message "R1: A thing needs a name."@en , "R1: 名前が必要です。"@ja ] ;
    sh:sparql [
        sh:message "R2: {$this} has a value of {?v} in ex:bad."@en , "R2: {$this} の ex:bad の値は {?v} です。"@ja ;
        sh:select "SELECT $this ?value ?v WHERE { $this <http://e/bad> ?v . BIND(?v AS ?value) }" ] ;
    sh:sparql [
        sh:message "R3: no language."  ;
        sh:select "SELECT $this WHERE { $this <http://e/bad> ?v }" ] .
"""


def test_sparql_messages_keep_their_language(tmp_path):
    p = make(tmp_path, {"shapes.ttl": SHAPES, "data.ttl": "ex:x a ex:Thing ; ex:bad 7 .\n"})
    rep = shacl.validate(p)
    by_rule = {x.rule: x.messages for x in rep.results}
    assert set(by_rule) == {"R1", "R2", "R3"}
    assert by_rule["R1"] == {"en": "R1: A thing needs a name.", "ja": "R1: 名前が必要です。"}
    assert set(by_rule["R2"]) == {"en", "ja"}
    assert by_rule["R2"]["en"].startswith("R2: http://e/x has a value of 7")
    assert by_rule["R2"]["ja"].startswith("R2: http://e/x の ex:bad の値は 7")
    assert by_rule["R3"] == {"": "R3: no language."}
