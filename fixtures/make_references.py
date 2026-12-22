"""Rebuild the demo's reference results with rdflib and pyshacl directly (not through the workbench).

    uv run python fixtures/make_references.py
"""
import csv
from pathlib import Path

import pyshacl
import rdflib

ROOT = Path(__file__).resolve().parent / "city-library"
NS = {"https://example.org/library/data/": "data:", "https://example.org/library/vocabulary/": "voc:",
      "https://example.org/library/ontology/": "lib:"}


def fmt(term) -> str:
    if term is None:
        return ""
    for ns, prefix in NS.items():
        if isinstance(term, rdflib.URIRef) and term.startswith(ns):
            return prefix + term[len(ns):]
    return str(term)


g = rdflib.Graph()
for name in ("ontology", "vocabulary", "data"):
    g.parse(ROOT / f"{name}.ttl")
for q in sorted((ROOT / "queries").glob("*.rq")):
    res = g.query(q.read_text(encoding="utf-8"))
    with open(ROOT / "queries" / "results" / f"{q.stem}.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow([str(v) for v in res.vars])
        w.writerows([fmt(c) for c in row] for row in res)
_, report, text = pyshacl.validate(g, shacl_graph=rdflib.Graph().parse(ROOT / "shapes.ttl"), inference="none")
report.serialize(ROOT / "reference" / "validation-report.ttl", format="turtle")
print(text)
