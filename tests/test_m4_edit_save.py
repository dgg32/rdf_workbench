"""M4: editing, comment-preserving save, validate-on-save, import, shapes editor."""
import pyoxigraph as ox
import pytest
from conftest import DATA, LIB

from rdf_workbench import writer

XSD = "http://www.w3.org/2001/XMLSchema#"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"


def iri(v):
    return {"t": "iri", "v": v}


def lit(v, lang=None, dt=None):
    return {"t": "lit", "v": v, "lang": lang, "dt": dt}


def comments(text):
    return [line for line in text.splitlines() if line.lstrip().startswith("#")]


def graph(info, iri_):
    return next(g for g in info["graphs"] if g["iri"] == iri_)


# ----------------------------------------------------------------------------- writer unit tests
def test_noop_save_is_byte_identical(project):
    for g in project.graphs[:4]:
        plan = writer.plan_save(g.base_text, project.triples_of(g))
        assert plan.unchanged, g.file


def test_writer_merges_split_subject_and_handles_anonymous_statements():
    text = """@prefix ex: <http://e/> .
# about a
ex:a ex:p 1 .
ex:a ex:q 2 .
[ ex:r ex:a ] .
"""
    cur = writer.parse_triples(text)
    a = ox.NamedNode("http://e/a")
    cur = [t for t in cur if not (t[0] == a and t[1].value == "http://e/q")]
    cur.append((a, ox.NamedNode("http://e/q"), ox.Literal("3", datatype=ox.NamedNode(XSD + "integer"))))
    plan = writer.plan_save(text, cur)
    assert "# about a" in plan.new_text and "[ ex:r ex:a ] ." in plan.new_text
    assert writer.graph_sig(writer.parse_triples(plan.new_text)) == writer.graph_sig(cur)
    assert any("merged" in w for w in plan.warnings)


def test_writer_refuses_labelled_blank_nodes():
    text = "@prefix ex: <http://e/> .\n_:x ex:p 1 .\nex:a ex:q _:x .\n"
    with pytest.raises(writer.SaveError):
        writer.plan_save(text, writer.parse_triples(text))


# ----------------------------------------------------------------------------- edit + save
def test_edit_then_save_keeps_comments_and_lexical_forms(client, project_dir):
    path = project_dir / "data.ttl"
    before = path.read_text()
    perf = DATA + "report-2025-hillside-err"
    info = client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "remove", "s": iri(perf), "p": iri("lib:visitors"), "o": lit("-450", dt="xsd:integer")},
        {"op": "add", "s": iri(perf), "p": iri("lib:visitors"), "o": lit("450", dt="xsd:integer")},
        {"op": "add", "s": iri(perf), "p": iri("rdfs:comment"), "o": lit("Sign fixed", lang="en")},
    ]}).json()
    assert graph(info, "urn:graph:data")["dirty"] is True

    prev = client.get("/api/graphs/save-preview", params={"iri": "urn:graph:data"}).json()
    assert prev["mode"] == "patch" and prev["counts"] == {"changed": 1, "added": 0, "removed": 0}
    removed = [l for l in prev["diff"].splitlines() if l.startswith("-") and not l.startswith("---")]
    added = [l for l in prev["diff"].splitlines() if l.startswith("+") and not l.startswith("+++")]
    assert removed == ['-    lib:visitors "-450"^^xsd:integer ;', '-    lib:seatUsePct "76.0"^^xsd:decimal .']
    assert added == ['+    lib:visitors "450"^^xsd:integer ;', '+    lib:seatUsePct "76.0"^^xsd:decimal ;',
                     '+    rdfs:comment "Sign fixed"@en .']

    res = client.post("/api/graphs/save", json={"iri": "urn:graph:data"}).json()
    assert res["saved"] is True
    after = path.read_text()
    raw = path.read_bytes()
    assert raw.count(b"\n") == raw.count(b"\r\n")                  # data.ttl keeps its CRLF line endings
    assert comments(after) == comments(before)                     # every comment survives
    assert '"89000.00"^^xsd:decimal' in after                    # lexical form as written
    assert (project_dir / "data.ttl.bak").read_text() == before    # backup of the previous version
    assert graph(res["project"], "urn:graph:data")["dirty"] is False
    # the fixed record no longer violates R3
    rep = client.post("/api/shacl/validate").json()
    assert rep["total"] == 4 and "R3" not in {g["rule"] for g in rep["groups"]}


def test_remove_value_that_is_not_there(client):
    r = client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "remove", "s": iri(DATA + "book-001"), "p": iri("lib:condition"), "o": lit("Nope")}]})
    assert r.status_code == 409


def test_unknown_prefix_is_rejected(client):
    r = client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "add", "s": iri("nope:x"), "p": iri("rdfs:label"), "o": lit("x")}]})
    assert r.status_code == 400 and "Unknown prefix" in r.json()["detail"]


def test_delete_resource_and_discard(client, project_dir):
    r = client.post("/api/resource/delete", json={"graph": "urn:graph:data", "iri": DATA + "book-err-03"}).json()
    assert r["removed"] > 5
    prev = client.get("/api/graphs/save-preview", params={"iri": "urn:graph:data"}).json()
    assert prev["counts"]["removed"] == 1
    assert any("Comments above" in w for w in prev["warnings"])  # its comment header goes with it
    info = client.post("/api/graphs/discard", json={"iri": "urn:graph:data"}).json()
    assert graph(info, "urn:graph:data")["dirty"] is False
    assert client.get("/api/resource", params={"iri": DATA + "book-err-03"}).json()["graphs"] == ["urn:graph:data"]


def test_external_change_conflict(client, project_dir):
    client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "add", "s": iri(DATA + "book-001"), "p": iri("rdfs:comment"), "o": lit("x")}]})
    path = project_dir / "data.ttl"
    path.write_text(path.read_text() + "\n# edited elsewhere\n")
    assert client.post("/api/graphs/save", json={"iri": "urn:graph:data"}).status_code == 409
    assert client.post("/api/graphs/save", json={"iri": "urn:graph:data", "force": True}).json()["saved"]


def test_rewrite_mode_is_explicit(client):
    prev = client.get("/api/graphs/save-preview", params={"iri": "urn:graph:vocabulary", "rewrite": True}).json()
    assert prev["mode"] == "rewrite" and "comment" in prev["warnings"][0]


# ----------------------------------------------------------------------------- validate on save
def test_validate_on_save_asks_before_saving_new_violations(client, project_dir):
    client.post("/api/shacl/settings", json={"mode": "on-save"})
    # break a valid book: drop its author (R1)
    client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "remove", "s": iri(DATA + "book-001"), "p": iri("lib:writtenBy"), "o": iri(DATA + "author-lindqvist")}]})
    before = (project_dir / "data.ttl").read_text()
    r = client.post("/api/graphs/save", json={"iri": "urn:graph:data"}).json()
    assert r["needs_decision"] is True
    assert [(x["rule"], x["focus"]["v"]) for x in r["new_results"]] == [("R1", DATA + "book-001")]
    assert (r["total_before"], r["total_after"]) == (5, 6)
    assert (project_dir / "data.ttl").read_text() == before      # nothing written yet
    r = client.post("/api/graphs/save", json={"iri": "urn:graph:data", "decision": "accept"}).json()
    assert r["saved"] and r["report"]["total"] == 6                # saved anyway, violations shown


def test_validate_on_save_does_not_ask_when_nothing_new(client):
    client.post("/api/shacl/settings", json={"mode": "on-save"})
    client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "add", "s": iri(DATA + "book-001"), "p": iri("rdfs:comment"), "o": lit("ok", lang="en")}]})
    r = client.post("/api/graphs/save", json={"iri": "urn:graph:data"}).json()
    assert r["saved"] is True and r["report"]["total"] == 5


BAD_IMPORT = """@prefix lib: <https://example.org/library/ontology/> .
@prefix data: <https://example.org/library/data/> .
data:book-new a lib:Book ; lib:status "Open" .
"""


def test_import_with_decision(client, tmp_path):
    f = tmp_path / "extra.ttl"
    f.write_text(BAD_IMPORT)
    client.post("/api/shacl/settings", json={"mode": "on-save"})
    r = client.post("/api/graphs/import", json={"path": str(f), "role": "data"}).json()
    assert r["needs_decision"] is True and r["iri"] == "urn:graph:extra"
    assert {x["focus"]["v"] for x in r["new_results"]} == {DATA + "book-new"}
    # "reject" = the client does not confirm: the graph is not part of the project
    assert "urn:graph:extra" not in {g["iri"] for g in client.get("/api/project").json()["graphs"]}
    r = client.post("/api/graphs/import", json={"path": str(f), "role": "data", "decision": "accept"}).json()
    assert r["imported"] == "urn:graph:extra" and r["report"]["total"] > 5
    g = graph(r["project"], "urn:graph:extra")
    assert g["file"] == str(f.resolve()) and g["role"] == "data"


def test_import_in_batch_mode_and_parse_errors(client, project_dir):
    (project_dir / "more.ttl").write_text(BAD_IMPORT)
    r = client.post("/api/graphs/import", json={"path": "more.ttl", "role": "data", "iri": "urn:graph:more"}).json()
    assert r["imported"] == "urn:graph:more" and graph(r["project"], "urn:graph:more")["file"] == "more.ttl"
    (project_dir / "broken.ttl").write_text("@prefix ex: <http://e/> .\nex:a ex:b .\n")
    r = client.post("/api/graphs/import", json={"path": "broken.ttl", "role": "data"})
    assert r.status_code == 400 and r.json()["detail"]["error"]["line"] == 2
    assert client.post("/api/graphs/remove", json={"iri": "urn:graph:more"}).status_code == 200


# ----------------------------------------------------------------------------- shapes editor
def test_shapes_editor_apply_and_save_verbatim(client, project_dir):
    text = client.get("/api/graphs/text", params={"iri": "urn:graph:shapes"}).json()["text"]
    assert text == (project_dir / "shapes.ttl").read_text()
    check = client.post("/api/turtle/check", json={"iri": "urn:graph:shapes", "text": text}).json()
    assert check["ok"] and check["outline"][0]["shape"] == "lib:BookShape"
    bad = client.post("/api/turtle/check", json={"text": text.replace("sh:minInclusive 0 ;", "sh:minInclusive ;", 1)}).json()
    assert bad["ok"] is False and bad["error"]["line"] > 1

    edited = text.replace("sh:minInclusive 0 ;", "sh:minInclusive -1000 ;", 1)  # relax R3 (visitors)
    assert edited != text
    info = client.post("/api/graphs/apply-text", json={"iri": "urn:graph:shapes", "text": edited}).json()
    assert graph(info, "urn:graph:shapes")["dirty"] is True
    assert client.post("/api/shacl/validate").json()["total"] == 4
    client.post("/api/graphs/save", json={"iri": "urn:graph:shapes"})
    assert (project_dir / "shapes.ttl").read_text() == edited   # written exactly as typed
