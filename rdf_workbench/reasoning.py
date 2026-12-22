"""Optional OWL 2 RL reasoning with owlrl (off by default).

Input  = the enabled ontology / vocabulary / data graphs, as asserted (shapes are never reasoned over).
Output = the named graph urn:workbench:inferred, holding only triples that are new, readable and non-trivial.
It is never saved to disk. SHACL ignores it unless "validate inferred triples too" is switched on.
"""
from __future__ import annotations

import time

import owlrl
import pyoxigraph as ox
import rdflib
from rdflib import OWL, RDF, RDFS, BNode, Literal, URIRef

INFERRED = "urn:workbench:inferred"

META = (str(RDF), str(RDFS), str(OWL), "http://www.w3.org/2001/XMLSchema#", "http://www.w3.org/ns/shacl#")
REFLEXIVE = {OWL.sameAs, OWL.equivalentClass, OWL.equivalentProperty, RDFS.subClassOf, RDFS.subPropertyOf}
TRIVIAL_CLASSES = {OWL.Thing, RDFS.Resource}
FILTER_RULES = [
    "triples already asserted",
    "literal subjects and statements about RDF/RDFS/OWL/XSD/SHACL terms themselves",
    "reflexive sameAs / equivalentClass / equivalentProperty / subClassOf / subPropertyOf",
    "x a owl:Thing / rdfs:Resource / owl:Class / rdfs:Class, subClassOf / domain / range owl:Thing",
    "x a [anonymous class expression] (correct, but unreadable)",
]


def _keep(t, asserted) -> bool:
    s, p, o = t
    if t in asserted or isinstance(s, Literal):
        return False
    if isinstance(s, URIRef) and str(s).startswith(META):
        return False
    if p in REFLEXIVE and s == o:
        return False
    if p == RDF.type and (o in TRIVIAL_CLASSES or o in (OWL.Class, RDFS.Class) or isinstance(o, BNode)):
        return False
    if p in (RDFS.subClassOf, RDFS.domain, RDFS.range) and o in TRIVIAL_CLASSES:
        return False
    return True


def infer(asserted_graph: rdflib.Graph) -> tuple[list, dict]:
    """Run OWL 2 RL on a copy; return (inferred rdflib triples, stats)."""
    t0 = time.perf_counter()
    g = rdflib.Graph()
    for t in asserted_graph:
        g.add(t)
    asserted = set(asserted_graph)
    owlrl.DeductiveClosure(owlrl.OWLRL_Semantics, axiomatic_triples=False, datatype_axioms=False).expand(g)
    raw = len(g) - len(asserted)
    out = [t for t in g if _keep(t, asserted)]
    return out, {"raw": raw, "kept": len(out), "ms": round((time.perf_counter() - t0) * 1000)}


def to_quads(triples) -> list[ox.Quad]:
    from .shacl import to_ox
    node = ox.NamedNode(INFERRED)
    out = []
    for s, p, o in triples:
        try:
            out.append(ox.Quad(to_ox(s), to_ox(p), to_ox(o), node))
        except (TypeError, ValueError):
            continue  # a term Oxigraph cannot hold (e.g. an ill-formed literal produced by a rule)
    return out
