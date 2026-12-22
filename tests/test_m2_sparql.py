"""M2 / acceptance 3: Q1-Q3 in the SPARQL tab return the same rows as queries/results/*.csv.

The reference CSVs were made with rdflib (fixtures/make_references.py) over data + ontology + vocabulary (no shapes, no inference),
with IRIs compacted to data:/voc:/lib: and literals as their lexical form. We run the same queries
through the API over the same three graphs and compare cell by cell, in order (every query has ORDER BY).

One engine difference is allowed: Oxigraph returns canonical lexical forms for numbers
("142000.00"^^xsd:decimal comes back as "142000"), so numeric cells compare by value. A second one: SPARQL 1.1 leaves the order of GROUP_CONCAT undefined,
so the concatenated columns compare as multisets of their members.
"""
import csv
from decimal import Decimal, InvalidOperation

import pytest
from conftest import FIXTURE

QUERIES = ["q1_books_by_top_subject", "q2_find_by_any_label", "q3_events_vs_visitors"]
REFERENCE_SCOPE = ["urn:graph:ontology", "urn:graph:vocabulary", "urn:graph:data"]
COMPACT = {
    "https://example.org/library/data/": "data:",
    "https://example.org/library/vocabulary/": "voc:",
    "https://example.org/library/ontology/": "lib:",
}
CONCAT_SEPARATOR = {"authors": ", "}
NUMERIC = {"http://www.w3.org/2001/XMLSchema#" + t for t in ("integer", "decimal", "double", "float")}


def fmt(term):
    """Format an API result cell the way the reference script did."""
    if term is None:
        return ""
    if term["t"] == "iri":
        for ns, p in COMPACT.items():
            if term["v"].startswith(ns):
                return p + term["v"][len(ns):]
        return term["v"]
    return term["v"]


def same(expected: str, term, column: str | None = None) -> bool:
    actual = fmt(term)
    if actual == expected:
        return True
    sep = CONCAT_SEPARATOR.get(column)
    if sep:
        return sorted(actual.split(sep)) == sorted(expected.split(sep))
    if term and term["t"] == "lit" and (term.get("dt") or {}).get("v") in NUMERIC:
        try:
            return Decimal(actual) == Decimal(expected)
        except InvalidOperation:
            return False
    return False


def expected_rows(name):
    with open(FIXTURE / "queries" / "results" / f"{name}.csv", newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    return rows[0], rows[1:]


def run(client, name, graphs):
    query = (FIXTURE / "queries" / f"{name}.rq").read_text(encoding="utf-8")
    res = client.post("/api/sparql", json={"query": query, "graphs": graphs})
    assert res.status_code == 200, res.text
    return res.json()


@pytest.mark.parametrize("name", QUERIES)
def test_query_matches_reference_csv(client, name):
    header, rows = expected_rows(name)
    out = run(client, name, REFERENCE_SCOPE)
    assert out["type"] == "select"
    assert out["vars"] == header
    assert len(out["rows"]) == len(rows)
    for i, (exp, act) in enumerate(zip(rows, out["rows"])):
        diffs = [(h, e, fmt(a)) for h, e, a in zip(header, exp, act) if not same(e, a, h)]
        assert not diffs, f"{name} row {i}: {diffs}"


@pytest.mark.parametrize("name", QUERIES)
def test_query_same_with_all_enabled_graphs(client, name):
    """Adding the shapes graph (the default scope) must not change the answers."""
    ref = run(client, name, REFERENCE_SCOPE)
    default = run(client, name, None)
    assert set(default["graphs"]) == set(REFERENCE_SCOPE) | {"urn:graph:shapes"}
    assert [[fmt(c) for c in r] for r in default["rows"]] == [[fmt(c) for c in r] for r in ref["rows"]]


def test_csv_export(client):
    query = (FIXTURE / "queries" / "q1_books_by_top_subject.rq").read_text(encoding="utf-8")
    res = client.post("/api/sparql/csv", json={"query": query, "graphs": REFERENCE_SCOPE, "qnames": True})
    assert res.status_code == 200 and res.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(res.text.splitlines()))
    header, expected = expected_rows("q1_books_by_top_subject")
    assert rows[0] == header and rows[1:] == expected  # Q1 has no numbers, so it matches byte for byte
    full = client.post("/api/sparql/csv", json={"query": query, "graphs": REFERENCE_SCOPE}).text
    assert "https://example.org/library/data/book-003" in full


def test_ask_construct_and_errors(client):
    ask = client.post("/api/sparql", json={"query": "ASK { ?s a <http://www.w3.org/2004/02/skos/core#Concept> }"})
    assert ask.json() == {**ask.json(), "type": "ask", "boolean": True}
    con = client.post("/api/sparql", json={"query": "CONSTRUCT { ?s ?p ?o } WHERE { ?s ?p ?o } LIMIT 3"})
    assert con.json()["type"] == "graph" and len(con.json()["rows"]) == 3
    bad = client.post("/api/sparql", json={"query": "SELECT ?s WHERE { ?s ?p }"})
    assert bad.status_code == 400 and "yntax" in bad.json()["detail"]
    unknown = client.post("/api/sparql", json={"query": "ASK {}", "graphs": ["urn:nope"]})
    assert unknown.status_code == 400


def test_named_graph_patterns(client):
    out = client.post("/api/sparql", json={
        "query": "SELECT ?g (COUNT(*) AS ?n) WHERE { GRAPH ?g { ?s ?p ?o } } GROUP BY ?g ORDER BY ?g"}).json()
    assert [r[0]["v"] for r in out["rows"]] == sorted(
        ["urn:graph:data", "urn:graph:ontology", "urn:graph:shapes", "urn:graph:vocabulary"])


def test_stored_queries_listed(client):
    stored = client.get("/api/sparql/stored").json()
    assert {q["name"] for q in stored["queries"]} >= set(QUERIES)
    assert "PREFIX skos:" in stored["default"]
