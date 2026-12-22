"""Schema diagram: classes as nodes, links between them from the data or from domain/range declarations."""
ONT = "https://example.org/library/ontology/"


def edges(d):
    lab = {n["v"]: n.get("label") or n["local"] for n in d["nodes"]}
    return {(lab[e["s"]], e["p"]["q"], lab[e["o"]]): e for e in d["edges"]}


def test_data_schema_with_reasoning(client):
    client.post("/api/reasoning", json={"enabled": True})
    d = client.get("/api/schema", params={"source": "data"}).json()
    e = edges(d)
    assert e[("Book", "lib:hasSubject", "Subject")]["n"] == 7
    assert e[("Book", "lib:hasSubject", "Subject")]["declared"] == "yes"
    assert e[("Subject", "skos:inScheme", "ConceptScheme")]["declared"] is None  # SKOS: nothing declared
    # each instance once, under its most specific class: no Entity arrows, no inferred super-properties
    assert not any(s == "Entity" for s, _, _ in e) and not any(p == "lib:classifiedBy" for _, p, _ in e)
    counts = {n["v"]: n["count"] for n in d["nodes"]}
    assert counts[ONT + "Book"] == 8 and counts["http://www.w3.org/ns/prov#Entity"] == 0
    attrs = {a["p"]["q"] for n in d["nodes"] if n["v"] == ONT + "Book" for a in n["attrs"]}
    assert {"lib:title", "lib:status"} <= attrs
    assert {"s": ONT + "Book", "o": "http://www.w3.org/ns/prov#Entity"} in d["subclass"]
    kinds = {n.get("label") or n["local"]: n["kind"] for n in d["nodes"]}
    assert kinds["Book"] == kinds["Author"] == "class"
    assert kinds["Subject"] == kinds["Audience"] == kinds["Concept"] == "concept"
    assert kinds["ConceptScheme"] == "scheme"


def test_data_schema_without_reasoning_says_maybe(client):
    client.post("/api/reasoning", json={"enabled": False})
    e = edges(client.get("/api/schema", params={"source": "data"}).json())
    assert e[("Book", "lib:hasSubject", "Concept")]["declared"] == "maybe"
    assert e[("Book", "lib:writtenBy", "Author")]["declared"] == "yes"


def test_ontology_schema_marks_unused_declarations(client):
    e = edges(client.get("/api/schema", params={"source": "ontology"}).json())
    assert e[("Book", "lib:writtenBy", "Author")]["used"] == "yes"
    assert e[("Book", "lib:hasSubject", "Subject")]["used"] == "maybe"  # no reasoning: plain Concepts
    assert e[("Book", "lib:receivedIn", "Donation")]["used"] == "no"
    declared = set(e)
    client.post("/api/reasoning", json={"enabled": True})
    e = edges(client.get("/api/schema", params={"source": "ontology"}).json())
    assert e[("Book", "lib:hasSubject", "Subject")]["used"] == "yes"
    assert set(e) == declared  # only the declarations as written, not domains/ranges the reasoner derived
    assert client.get("/api/schema", params={"source": "nope"}).status_code == 400


def test_schema_edge_cases(client, project_dir):
    """Union-defined classes, mutually-subclassed (equivalent) classes, and properties with only a range."""
    (project_dir / "extra.ttl").write_text("""@prefix owl: <http://www.w3.org/2002/07/owl#> .
@prefix rdfs: <http://www.w3.org/2000/01/rdf-schema#> .
@prefix ex: <http://e/> .
ex:Pet a owl:Class ; owl:equivalentClass [ owl:unionOf ( ex:Cat ex:Dog ) ] .
ex:Cat a owl:Class .
ex:Dog a owl:Class .
ex:A a owl:Class ; rdfs:subClassOf ex:B .
ex:B a owl:Class ; rdfs:subClassOf ex:A .
ex:a1 a ex:A , ex:B .
ex:likes a owl:ObjectProperty ; rdfs:range ex:Cat .
""")
    client.post("/api/graphs/import", json={"path": "extra.ttl", "role": "ontology", "iri": "urn:graph:extra"})
    d = client.get("/api/schema", params={"source": "data"}).json()
    counts = {n["v"]: n["count"] for n in d["nodes"]}
    assert counts["http://e/A"] == counts["http://e/B"] == 1  # equivalent classes: the instance stays
    o = client.get("/api/schema", params={"source": "ontology"}).json()
    assert "http://e/likes" in [x["p"]["v"] for x in o["partial"]]
    assert {"s": "http://e/Cat", "o": "http://e/Pet"} in o["subclass"]  # union members are subclasses
