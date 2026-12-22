"""Regression tests for the issues found in review rounds."""
import shutil

import pyoxigraph as ox
import pytest
from conftest import DATA, FIXTURE, local_client

from rdf_workbench import writer
from rdf_workbench.app import create_app
from rdf_workbench.turtle_source import TurtleSource

XSD = "http://www.w3.org/2001/XMLSchema#"
INT = ox.NamedNode(XSD + "integer")


def lit(v, dt=INT):
    return ox.Literal(v, datatype=dt)


def replace_value(triples, s, p, new):
    return [t for t in triples if not (t[0].value == s and t[1].value == p)] + [(ox.NamedNode(s), ox.NamedNode(p), new)]


def round_trips(text, cur):
    plan = writer.plan_save(text, cur)
    assert writer.graph_sig(writer.parse_triples(plan.new_text)) == writer.graph_sig(cur)
    return plan


# ----------------------------------------------------------------------------- 1.1 "1." terminator
def test_scanner_integer_followed_by_terminator():
    ts = TurtleSource("@prefix ex: <http://e/> .\nex:s ex:n 1.\nex:t ex:m 2 .\nex:u ex:d 1.5.\nex:v ex:f 2.5e3.\n")
    assert [s.subject for s in ts.statements if s.kind == "triples"] == [
        "http://e/s", "http://e/t", "http://e/u", "http://e/v"]


def test_writer_handles_integer_terminator():
    text = "@prefix ex: <http://e/> .\n# one\nex:a ex:n 1.\n# two\nex:b ex:n 2 .\n"
    assert writer.plan_save(text, writer.parse_triples(text)).unchanged
    plan = round_trips(text, replace_value(writer.parse_triples(text), "http://e/b", "http://e/n", lit("3")))
    assert "# one" in plan.new_text and "# two" in plan.new_text and "ex:a ex:n 1." in plan.new_text


def test_save_api_with_integer_terminator(client, project_dir):
    (project_dir / "nums.ttl").write_text("@prefix ex: <http://e/> .\nex:a ex:n 1.\nex:b ex:n 2 .\n")
    client.post("/api/graphs/import", json={"path": "nums.ttl", "role": "data", "iri": "urn:graph:nums"})
    client.post("/api/edit", json={"graph": "urn:graph:nums", "ops": [
        {"op": "add", "s": {"t": "iri", "v": "<http://e/a>"}, "p": {"t": "iri", "v": "<http://e/m>"},
         "o": {"t": "lit", "v": "x"}}]})
    r = client.get("/api/graphs/save-preview", params={"iri": "urn:graph:nums"})
    assert r.status_code == 200 and r.json()["counts"]["changed"] == 1


# ----------------------------------------------------------------------------- 1.2 prefix redefinition
REDEF = "@prefix ex: <http://old/> .\nex:a ex:p 1 .\n@prefix ex: <http://new/> .\nex:b ex:p 2 .\n"


def test_writer_prefix_redefinition_noop_and_edits():
    cur = writer.parse_triples(REDEF)
    assert writer.plan_save(REDEF, cur).unchanged
    # editing the block before the redefinition must use the old ex:
    plan = round_trips(REDEF, replace_value(cur, "http://old/a", "http://old/p", lit("5")))
    assert "ex:a ex:p 5 ." in plan.new_text
    # and after it, the new one
    plan = round_trips(REDEF, replace_value(cur, "http://new/b", "http://new/p", lit("7")))
    assert "ex:b ex:p 7 ." in plan.new_text


# ----------------------------------------------------------------------------- other writer gaps
def test_writer_tab_indentation_is_reused():
    text = "@prefix ex: <http://e/> .\nex:a ex:p 1 ;\n\tex:q 2 .\n"
    cur = writer.parse_triples(text) + [(ox.NamedNode("http://e/a"), ox.NamedNode("http://e/r"), lit("3"))]
    plan = round_trips(text, cur)
    assert "\tex:r 3 ." in plan.new_text


def test_writer_file_with_only_an_anonymous_statement():
    text = "@prefix ex: <http://e/> .\n# only this\n[ ex:p 1 ; ex:q ( 1 2 ) ] .\n"
    cur = writer.parse_triples(text)
    assert writer.plan_save(text, cur).unchanged
    b = next(s for s, p, o in cur if p.value == "http://e/p")
    changed = [t for t in cur if not (t[0] == b and t[1].value == "http://e/p")] + [(b, ox.NamedNode("http://e/p"), lit("9"))]
    plan = round_trips(text, changed)
    assert "[ ex:p 1" not in plan.new_text and "ex:p 9" in plan.new_text


def test_writer_delete_subject_whose_iri_has_a_hash():
    text = "@prefix ex: <http://e/ns#> .\n# about x\n<http://e/ns#x> ex:p 1 .\nex:y ex:p 2 .\n"
    cur = [t for t in writer.parse_triples(text) if t[0].value != "http://e/ns#x"]
    plan = round_trips(text, cur)
    assert "# about x" not in plan.new_text and any("Comments above" in w for w in plan.warnings)


def test_layout_error_message_is_not_internal(monkeypatch):
    """If re-reading the patched text ever disagrees with the graph, the user gets an actionable message."""
    from collections import Counter
    text = "@prefix ex: <http://e/> .\nex:a ex:p 1 .\n"
    cur = writer.parse_triples(text)
    calls = iter([Counter({"a": 1}), Counter({"b": 1})] * 3)
    monkeypatch.setattr(writer, "graph_sig", lambda triples: next(calls))
    with pytest.raises(writer.SaveError) as e:
        writer.plan_save(text, cur + [(ox.NamedNode("http://e/a"), ox.NamedNode("http://e/q"), lit("2"))])
    assert "Internal error" not in str(e.value) and "Rewrite whole file" in str(e.value)


# ----------------------------------------------------------------------------- 1.4 same value, other form
def test_adding_an_existing_value_in_another_form_keeps_the_file_form(client, project_dir):
    perf = DATA + "report-2025-harbour"
    r = client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "add", "s": {"t": "iri", "v": perf}, "p": {"t": "iri", "v": "lib:budgetEUR"},
         "o": {"t": "lit", "v": "142000", "dt": "xsd:decimal"}}]}).json()
    assert next(g for g in r["graphs"] if g["iri"] == "urn:graph:data")["dirty"] is False  # nothing changed
    res = client.get("/api/resource", params={"iri": perf}).json()
    assert [v["v"] for g in res["properties"] if g["p"]["q"] == "lib:budgetEUR" for v in g["values"]] == ["142000.00"]


# ----------------------------------------------------------------------------- 2.2 all-or-nothing edits
def test_edit_batch_is_all_or_nothing(client):
    s = {"t": "iri", "v": DATA + "book-001"}
    r = client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "add", "s": s, "p": {"t": "iri", "v": "rdfs:comment"}, "o": {"t": "lit", "v": "first"}},
        {"op": "remove", "s": s, "p": {"t": "iri", "v": "lib:condition"}, "o": {"t": "lit", "v": "Nope"}}]})
    assert r.status_code == 409
    info = client.get("/api/project").json()
    assert next(g for g in info["graphs"] if g["iri"] == "urn:graph:data")["dirty"] is False


# ----------------------------------------------------------------------------- 1.5 / 2.1 second project
def test_opening_a_second_project_resets_report_and_labels(client, tmp_path):
    client.post("/api/shacl/validate")
    other = tmp_path / "other"
    shutil.copytree(FIXTURE, other)
    voc = other / "vocabulary.ttl"
    voc.write_text(voc.read_text().replace('"Astronomy"@en', '"Astronomy (renamed)"@en'))
    client.post("/api/project/open", json={"path": str(other)})
    assert client.get("/api/shacl/report").json() is None
    tree = client.get("/api/tree/concepts", params={"scheme": "https://example.org/library/vocabulary/scheme-subject"}).json()
    assert "Astronomy (renamed)" in {n["label"] for n in tree["nodes"]}


# ----------------------------------------------------------------------------- 2.10 detail on the working copy
def test_result_detail_uses_unsaved_text(client):
    perf = DATA + "report-2025-hillside-err"
    client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
        {"op": "add", "s": {"t": "iri", "v": perf}, "p": {"t": "iri", "v": "rdfs:comment"},
         "o": {"t": "lit", "v": "under review", "lang": "en"}}]})
    rep = client.post("/api/shacl/validate").json()
    rid = next(r["id"] for r in rep["results"] if r["rule"] == "R3")
    d = client.get(f"/api/shacl/result/{rid}").json()
    assert d["data"]["file"] == "data.ttl (unsaved)" and "under review" in d["data"]["text"]


# ----------------------------------------------------------------------------- unloadable file
def test_save_of_a_graph_that_failed_to_load(project_dir):
    (project_dir / "data.ttl").write_text("@prefix ex: <http://e/> .\nex:a ex:b .\n")
    c = local_client(create_app(project_dir))
    r = c.get("/api/graphs/save-preview", params={"iri": "urn:graph:data"})
    assert r.status_code == 409 and "could not be loaded" in r.json()["detail"]


def test_check_iri_ignores_switched_off_graphs(client):
    iri = "data:donation-2026-10-03"  # only in the llm-example graph, which is switched off
    assert client.post("/api/resource/check-iri", json={"text": iri}).json()["exists"] is False
    client.post("/api/graphs/toggle", params={"iri": "urn:graph:donation-example"}, json={"enabled": True})
    assert client.post("/api/resource/check-iri", json={"text": iri}).json()["exists"] is True


# ============================================================================= round 2
# ----------------------------------------------------------------------------- 2.1 broken project.toml
@pytest.mark.parametrize("toml, msg", [
    ("[[graph]\niri = broken", "not valid TOML"),
    ('[[graph]]\nfile = "data.ttl"\n', "has no iri"),
    ('graph = "x"\n', "[[graph]] entries"),
])
def test_open_a_broken_project_toml_is_a_clear_400(client, tmp_path, toml, msg):
    (tmp_path / "project.toml").write_text(toml)
    r = client.post("/api/project/open", json={"path": str(tmp_path)})
    assert r.status_code == 400 and msg in r.json()["detail"]


# ----------------------------------------------------------------------------- 2.2 odd paths
def test_create_with_unusable_paths_is_a_clear_400(client, tmp_path):
    r = client.post("/api/project/create", json={"path": str(tmp_path) + "/a\x00b"})
    assert r.status_code == 400 and "Not a usable path" in r.json()["detail"]
    (tmp_path / "f.txt").write_text("x")
    r = client.post("/api/project/create", json={"path": str(tmp_path / "f.txt")})
    assert r.status_code == 400 and "is a file, not a folder" in r.json()["detail"]
    assert client.get("/api/fs/list", params={"path": "/a\x00b"}).status_code == 400


# ----------------------------------------------------------------------------- 2.3 graph IRIs from file names
def test_create_turns_awkward_file_names_into_valid_graph_iris(tmp_path):
    folder = tmp_path / "p"
    folder.mkdir()
    for name in ("my data.ttl", "a#b?.ttl", "my_data.ttl"):
        (folder / name).write_text("@prefix ex: <http://e/> .\nex:a ex:p 1 .\n")
    c = local_client(create_app())
    info = c.post("/api/project/create", json={"path": str(folder)}).json()
    graphs = {g["file"]: g for g in info["graphs"]}
    assert graphs["my data.ttl"]["iri"] == "urn:graph:my-data"
    assert graphs["a#b?.ttl"]["iri"] == "urn:graph:a-b"
    assert all(not g["error"] for g in info["graphs"])
    listed = c.get("/api/fs/list", params={"path": str(folder)}).json()
    assert {f["name"]: f["iri"] for f in listed["rdf_files"]}["my data.ttl"] == "urn:graph:my-data"


# ----------------------------------------------------------------------------- 2.4 batches checked as a whole
def test_edit_batch_may_remove_what_it_added(client):
    s = {"t": "iri", "v": DATA + "book-001"}
    add = {"op": "add", "s": s, "p": {"t": "iri", "v": "rdfs:comment"}, "o": {"t": "lit", "v": "tmp"}}
    rem = dict(add, op="remove")
    assert client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [add, rem]}).status_code == 200
    res = client.get("/api/resource", params={"iri": s["v"]}).json()
    assert "tmp" not in [v["v"] for g in res["properties"] for v in g["values"]]
    # removing the same value twice is still refused, and nothing is applied
    r = client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [add, rem, rem]})
    assert r.status_code == 409


# ----------------------------------------------------------------------------- 2.5 / 2.9 IRI input messages
def test_check_iri_messages(client):
    r = client.post("/api/resource/check-iri", json={"text": "_:x"})
    assert r.status_code == 400 and "blank node" in r.json()["detail"]
    assert client.post("/api/resource/check-iri", json={"text": "did:example:123"}).json()["iri"] == "did:example:123"


# ----------------------------------------------------------------------------- 2.10 @base redefinition
BASE_REDEF = "@base <http://old/> .\n<a> <p> 1 .\n@base <http://new/> .\n# about b\n<b> <p> 2 .\n"


def test_writer_base_redefinition():
    cur = writer.parse_triples(BASE_REDEF)
    assert writer.plan_save(BASE_REDEF, cur).unchanged
    plan = round_trips(BASE_REDEF, replace_value(cur, "http://old/a", "http://old/p", lit("5")))
    assert "# about b" in plan.new_text and "<b> <p> 2 ." in plan.new_text
    plan = round_trips(BASE_REDEF, replace_value(cur, "http://new/b", "http://new/p", lit("7")))
    assert "# about b" in plan.new_text and "<a> <p> 1 ." in plan.new_text


# ============================================================================= round 3
# ----------------------------------------------------------------------------- 3.1 import graph IRIs
def test_import_default_iri_is_sanitised_and_bad_iris_are_400(client, project_dir):
    (project_dir / "my data.ttl").write_text("@prefix ex: <http://e/> .\nex:a ex:p 1 .\n")
    r = client.post("/api/graphs/import", json={"path": "my data.ttl", "role": "data"})
    assert r.status_code == 200 and r.json()["imported"] == "urn:graph:my-data"
    (project_dir / "other.ttl").write_text("@prefix ex: <http://e/> .\nex:b ex:p 2 .\n")
    r = client.post("/api/graphs/import", json={"path": "other.ttl", "role": "data", "iri": "has space"})
    assert r.status_code == 400 and "not a valid graph IRI" in r.json()["detail"]


def test_add_graph_with_an_invalid_iri_is_a_project_error(project):
    from rdf_workbench.project import ProjectError
    with pytest.raises(ProjectError, match="not a valid graph IRI"):
        project.add_graph("has space", "data.ttl", "data")


# ----------------------------------------------------------------------------- 3.2 the demo project's defaults
def test_committed_fixture_has_reasoning_off():
    import tomllib
    cfg = tomllib.loads((FIXTURE / "project.toml").read_text())
    assert cfg["reasoning"]["enabled"] is False  # README: reasoning is off by default


def test_saving_project_toml_keeps_its_header_comments(project, project_dir):
    head = (project_dir / "project.toml").read_text().splitlines()[:2]
    assert head[0].startswith("# RDF Workbench project: City Library")
    project.set_reasoning(True)
    assert (project_dir / "project.toml").read_text().splitlines()[:2] == head


# ----------------------------------------------------------------------------- 3.3 replacing a value's notation
def test_replace_keeps_or_changes_the_notation_as_typed(client):
    """The editor starts from the value as written. Submitting it unchanged keeps the file's notation;
    typing the same number in another notation is a deliberate edit, and the file follows it."""
    perf = {"t": "iri", "v": DATA + "report-2025-harbour"}
    pred = {"t": "iri", "v": "lib:budgetEUR"}

    def replace(old, new):
        return client.post("/api/edit", json={"graph": "urn:graph:data", "ops": [
            {"op": "remove", "s": perf, "p": pred, "o": {"t": "lit", "v": old, "dt": "xsd:decimal"}},
            {"op": "add", "s": perf, "p": pred, "o": {"t": "lit", "v": new, "dt": "xsd:decimal"}}]})

    def shown():
        res = client.get("/api/resource", params={"iri": perf["v"]}).json()
        return [v["v"] for g in res["properties"] if g["p"]["q"] == "lib:budgetEUR" for v in g["values"]]

    assert replace("142000.00", "142000.00").status_code == 200 and shown() == ["142000.00"]
    assert replace("142000.00", "142000").status_code == 200 and shown() == ["142000"]


# ----------------------------------------------------------------------------- 3.6 literal shape targets
def test_shapes_list_shows_literal_target_nodes(client, project_dir):
    (project_dir / "more-shapes.ttl").write_text(
        '@prefix sh: <http://www.w3.org/ns/shacl#> .\n@prefix ex: <http://e/> .\n'
        'ex:LitShape a sh:NodeShape ; sh:targetNode "x" ; sh:property [ sh:path ex:p ; sh:minCount 1 ] .\n')
    client.post("/api/graphs/import", json={"path": "more-shapes.ttl", "role": "shapes", "iri": "urn:graph:more"})
    node = next(n for n in client.get("/api/tree/shapes").json()["nodes"] if n["v"] == "http://e/LitShape")
    assert [(t["how"], t["t"], t["v"]) for t in node["targets"]] == [("targetNode", "lit", "x")]
