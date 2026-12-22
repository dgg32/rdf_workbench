"""M3 / acceptance 2: batch SHACL validation gives exactly 5 results on 4 focus nodes,
matching the reference report (pyshacl run directly)."""
from collections import Counter

import pytest
import rdflib
from conftest import DATA, LIB, FIXTURE
from rdflib.namespace import SH

from rdf_workbench import shacl, view

EXPECTED = Counter({
    (DATA + "book-err-01", LIB + "writtenBy", "MinCount"): 1,
    (DATA + "book-err-01", LIB + "acquiredOn", "MinCount"): 1,
    (DATA + "book-err-02", LIB + "hasSubject", "Node"): 1,
    (DATA + "report-2025-hillside-err", LIB + "visitors", "MinInclusive"): 1,
    (DATA + "book-err-03", None, "Or"): 1,
})
EXPECTED_RULES = {DATA + "book-err-01": ["R1", "R1"], DATA + "book-err-02": ["R2"],
                  DATA + "report-2025-hillside-err": ["R3"], DATA + "book-err-03": ["R4"]}


def short(component) -> str:
    return str(component).rsplit("#", 1)[-1].replace("ConstraintComponent", "")


def reference_keys(path) -> Counter:
    """(focus, path, component) of the top-level results of a reference report."""
    g = rdflib.Graph().parse(path)
    out = Counter()
    for rep in g.subjects(rdflib.RDF.type, SH.ValidationReport):
        for r in g.objects(rep, SH.result):
            p = g.value(r, SH.resultPath)
            out[(str(g.value(r, SH.focusNode)), str(p) if p is not None else None,
                 short(g.value(r, SH.sourceConstraintComponent)))] += 1
    return out


def api_keys(report) -> Counter:
    return Counter((r["focus"]["v"], r["path"]["v"] if r["path"] else None, r["component_short"])
                   for r in report["results"])


@pytest.mark.parametrize("ref", ["validation-report.ttl"])
def test_reference_reports_agree_with_expectation(ref):
    assert reference_keys(FIXTURE / "reference" / ref) == EXPECTED


def test_batch_validation_5_results_on_4_focus_nodes(client):
    rep = client.post("/api/shacl/validate").json()
    assert rep["conforms"] is False
    assert rep["total"] == 5 and rep["focus_count"] == 4
    assert rep["severity_counts"] == {"Violation": 5}
    assert api_keys(rep) == EXPECTED
    # the data graph is ontology + vocabulary + data (as in the reference run); shapes separately
    assert set(rep["data_graphs"]) == {"urn:graph:ontology", "urn:graph:vocabulary", "urn:graph:data"}
    assert rep["shapes_graphs"] == ["urn:graph:shapes"]


def test_results_grouped_by_rule_with_bilingual_messages(client):
    rep = client.post("/api/shacl/validate").json()
    assert [(g["rule"], g["count"]) for g in rep["groups"]] == [("R1", 2), ("R2", 1), ("R3", 1), ("R4", 1)]
    by_focus = {}
    for r in rep["results"]:
        by_focus.setdefault(r["focus"]["v"], []).append(r["rule"])
        assert r["messages"]["en"].startswith(r["rule"] + ":")
        assert r["messages"]["ja"].startswith(r["rule"] + ":")
    assert by_focus == EXPECTED_RULES
    assert rep["by_focus"] == {k: len(v) for k, v in EXPECTED_RULES.items()}
    r3 = next(r for r in rep["results"] if r["rule"] == "R3")
    assert r3["value"]["v"] == "-450" and r3["focus_types"] == [LIB + "BranchReport"]
    r2 = next(r for r in rep["results"] if r["rule"] == "R2")
    assert r2["value"] == {**r2["value"], "t": "lit", "v": "Space stuff"}
    assert r2["node_shape"]["q"] == "lib:BookShape"


def test_matches_reference_values(client):
    """Offending values agree with the pyshacl reference report."""
    rep = client.post("/api/shacl/validate").json()
    g = rdflib.Graph().parse(FIXTURE / "reference" / "validation-report.ttl")
    ref_values = {}
    for r in g.objects(None, SH.result):
        v = g.value(r, SH.value)
        ref_values[(str(g.value(r, SH.focusNode)), short(g.value(r, SH.sourceConstraintComponent)))] = (
            str(v) if v is not None else None)
    ours = {(r["focus"]["v"], r["component_short"]): (r["value"]["v"] if r["value"] else None)
            for r in rep["results"]}
    assert ours == ref_values


def test_result_detail_shows_shape_and_data_source(client):
    rep = client.post("/api/shacl/validate").json()
    ids = {(r["focus"]["q"], r["path_text"]): r["id"] for r in rep["results"]}
    # R1 writtenBy: missing property; the property shape [ sh:path lib:writtenBy ... ] is highlighted
    d = client.get(f"/api/shacl/result/{ids[('data:book-err-01', 'lib:writtenBy')]}").json()
    assert d["missing"] is True
    lines = d["shape"]["text"].splitlines()
    a, b = d["shape"]["highlight"][0]
    hl = "\n".join(lines[a - d["shape"]["first_line"]: b - d["shape"]["first_line"] + 1])
    assert "sh:path lib:writtenBy" in hl and "R1:" in hl and "lib:acquiredOn" not in hl
    assert "data:book-err-01" in d["data"]["text"] and d["data"]["file"] == "data.ttl"
    # R3: the offending triple is highlighted in the data source
    d = client.get(f"/api/shacl/result/{ids[('data:report-2025-hillside-err', 'lib:visitors')]}").json()
    assert d["missing"] is False
    a, _ = d["data"]["highlight"][0]
    assert "-450" in d["data"]["text"].splitlines()[a - d["data"]["first_line"]]


def test_exports(client):
    client.post("/api/shacl/validate")
    ttl = client.get("/api/shacl/report.ttl")
    assert ttl.status_code == 200
    g = rdflib.Graph().parse(data=ttl.text, format="turtle")
    assert len(list(g.objects(None, SH.result))) == 5
    txt = client.get("/api/shacl/report.txt").text
    assert "results: 5 (5 violations) on 4 focus nodes" in txt
    for line in ("R1: A book needs at least one lib:writtenBy",
                 "R3: lib:visitors は0以上の xsd:integer 1件でなければなりません。",
                 '| value: "Space stuff"'):
        assert line in txt


def test_donation_example_adds_no_results(client):
    """Reference run 2: data + examples/donated-book.ttl gives the same 5 results."""
    client.post("/api/graphs/toggle", params={"iri": "urn:graph:donation-example"}, json={"enabled": True})
    rep = client.post("/api/shacl/validate").json()
    assert api_keys(rep) == EXPECTED


def test_report_goes_stale_and_shapes_are_required(client):
    client.post("/api/shacl/validate")
    client.post("/api/graphs/toggle", params={"iri": "urn:graph:donation-example"}, json={"enabled": True})
    assert client.get("/api/shacl/report").json()["stale"] is True
    client.post("/api/graphs/toggle", params={"iri": "urn:graph:shapes"}, json={"enabled": False})
    assert client.post("/api/shacl/validate").status_code == 400


def test_mode_setting_persists(client, project_dir):
    info = client.post("/api/shacl/settings", json={"mode": "on-save"}).json()
    assert info["validation"]["mode"] == "on-save"
    assert 'mode = "on-save"' in (project_dir / "project.toml").read_text()


def test_resource_view_shows_literals_as_written(project):
    r = view.resource(project, DATA + "report-2025-harbour")
    vals = {g["p"]["q"]: [v["v"] for v in g["values"]] for g in r["properties"]}
    assert vals["lib:budgetEUR"] == ["142000.00"]  # the store alone would say "142000"
