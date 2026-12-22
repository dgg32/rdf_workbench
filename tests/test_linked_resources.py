"""Result detail: the Data triples pane also shows the resources the focus node links to, so a rule that
compares two resources (a product's price and the listing it must equal) shows both sides."""

from conftest import local_client

from rdf_workbench.app import create_app

TOML = """
[project]
name = "linked"

[[graph]]
iri = "urn:graph:data"
file = "data.ttl"
role = "data"
enabled = true

[[graph]]
iri = "urn:graph:shapes"
file = "shapes.ttl"
role = "shapes"
enabled = true
"""

DATA = """@prefix ex: <http://example.org/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

# a product whose price disagrees with its listing
ex:product a ex:Product ;
    ex:price 166.0 ;
    ex:code "abc" ;
    ex:maker ex:maker1 ;
    ex:listing ex:listing2024 .

ex:maker1 a ex:Maker ; ex:name "Maker" .
ex:listing2024 a ex:Listing ; ex:year "2024"^^xsd:gYear ; ex:listedPrice 150.0 .
"""

SHAPES = """@prefix sh: <http://www.w3.org/ns/shacl#> .
@prefix ex: <http://example.org/> .
@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .

ex:ProductShape a sh:NodeShape ;
    sh:targetClass ex:Product ;
    sh:property [ sh:path ex:code ; sh:pattern "^[0-9]+$" ; sh:message "S1: a code has digits only." ] ;
    sh:property [ sh:path ex:maker ; sh:class ex:Company ; sh:message "S2: the maker is a company." ] ;
    sh:sparql [
        sh:message "S3: the price must equal the listed price." ;
        sh:select \"\"\"
            PREFIX ex: <http://example.org/>
            SELECT $this ?value WHERE {
              $this ex:price ?value .
              FILTER NOT EXISTS { $this ex:listing/ex:listedPrice ?value }
            }\"\"\" ] .
"""


def _client(tmp_path):
    (tmp_path / "project.toml").write_text(TOML)
    (tmp_path / "data.ttl").write_text(DATA)
    (tmp_path / "shapes.ttl").write_text(SHAPES)
    return local_client(create_app(tmp_path))


def _detail(c, rule_text: str) -> dict:
    rep = c.post("/api/shacl/validate").json()
    rid = next(r["id"] for r in rep["results"] if any(rule_text in m for m in r["messages"].values()))
    return c.get(f"/api/shacl/result/{rid}").json()


def test_node_level_result_shows_every_linked_resource(tmp_path):
    d = _detail(_client(tmp_path), "S3:")
    assert "ex:price 166.0" in d["data"]["text"]
    linked = {p["subject"]: p for p in d["linked"]}
    assert set(linked) == {"ex:listing2024", "ex:maker1"}  # rdf:type objects are left out
    lst = linked["ex:listing2024"]
    assert lst["via"] == "ex:listing" and "ex:listedPrice 150.0" in lst["text"]
    assert lst["file"] == "data.ttl" and lst["highlight"] == []
    assert [p["subject"] for p in d["linked"]] == ["ex:listing2024", "ex:maker1"]  # the one the query uses first
    assert linked["ex:listing2024"]["used"] and not linked["ex:maker1"]["used"]
    first = lst["text"].splitlines()[0]  # line numbers are the file's
    assert DATA.splitlines()[lst["first_line"] - 1] == first


def test_property_result_shows_only_its_own_path(tmp_path):
    c = _client(tmp_path)
    d = _detail(c, "S2:")  # sh:class on ex:maker: the maker's block, not the listing's
    assert [p["subject"] for p in d["linked"]] == ["ex:maker1"]
    assert d["linked"][0]["via"] == "ex:maker"
    d = _detail(c, "S1:")  # a literal value links to nothing
    assert d["linked"] == []
