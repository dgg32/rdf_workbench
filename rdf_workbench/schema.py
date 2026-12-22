"""Schema diagram (like Neo4j's schema view): classes as nodes, object properties as arrows between them.

Two sources for the arrows:
- "data": the links that actually occur between instances (subject class -> object class), with counts;
- "ontology": what rdfs:domain / rdfs:range declare (owl:unionOf domains and ranges are expanded).
Each arrow says whether the other source agrees, so gaps between the ontology and the data stand out.
Datatype properties are not arrows; they are listed per class as "attributes".

Links and attributes come from the asserted graphs only (what the files say); types may come from the
inferred graph when reasoning is on. Each resource counts once, under its most specific class(es), so a
Book is not also drawn as an Entity.
"""
from __future__ import annotations

from collections import defaultdict


from . import view
from .project import INFERRED, Project
from .view import META_NAMESPACES, PREFIXES_SPARQL, RDF, RDFS, SKOS, XSD

LITERAL_RANGES = {RDFS + "Literal", RDF + "langString", RDF + "PlainLiteral", RDF + "HTML", RDF + "XMLLiteral"}


def _not_meta(var: str) -> str:
    return " && ".join(f'!STRSTARTS(STR(?{var}), "{ns}")' for ns in META_NAMESPACES)


def schema(p: Project, source: str = "data", lang: str | None = None) -> dict:
    if source not in ("data", "ontology"):
        raise ValueError("source must be 'data' or 'ontology'")
    # Types and class axioms come from every enabled graph, including inferred types when reasoning is on
    # (that is how a concept becomes a Subject); the links themselves only from the asserted graphs.
    q = lambda text: p.query(PREFIXES_SPARQL + text)  # noqa: E731
    asserted = [g.node for g in p.enabled()]
    qa = lambda text: p.query(PREFIXES_SPARQL + text, asserted)  # noqa: E731  declarations as written
    r = view.Renderer(p, lang)

    parents: dict[str, set[str]] = defaultdict(set)
    for row in q("""SELECT ?c ?s WHERE {
                      { ?c rdfs:subClassOf ?s }
                      UNION { ?c owl:equivalentClass/owl:intersectionOf/rdf:rest*/rdf:first ?s }
                      UNION { ?s owl:equivalentClass/owl:unionOf/rdf:rest*/rdf:first ?c }
                      FILTER(isIRI(?c) && isIRI(?s)) }"""):
        if row["c"].value != row["s"].value:
            parents[row["c"].value].add(row["s"].value)
    ancestors = _closure(parents)
    up = lambda c: {c} | ancestors.get(c, set())  # noqa: E731

    # each resource under its most specific class(es)
    types: dict[str, set[str]] = defaultdict(set)
    for row in q(f"SELECT ?i ?c WHERE {{ ?i a ?c FILTER(isIRI(?c) && {_not_meta('c')}) }}"):
        types[row["i"].value].add(row["c"].value)
    # drop a type that is a strict superclass of another type of the same resource (two classes that are
    # subclasses of each other are equivalent: both are kept, so their instances do not vanish)
    strict = lambda sup, sub: sup in ancestors.get(sub, ()) and sub not in ancestors.get(sup, ())  # noqa: E731
    for i, cs in types.items():
        types[i] = {c for c in cs if not any(strict(c, o) for o in cs if o != c)}
    counts: dict[str, int] = defaultdict(int)
    for cs in types.values():
        for c in cs:
            counts[c] += 1

    links: dict[tuple[str, str, str], int] = defaultdict(int)
    for row in q(f"""SELECT ?s ?p ?o WHERE {{ GRAPH ?g {{ ?s ?p ?o }}
                       FILTER(?g != <{INFERRED}> && isIRI(?o) && ?p != rdf:type) }}"""):
        for c1 in types.get(row["s"].value, ()):
            for c2 in types.get(row["o"].value, ()):
                links[(c1, row["p"].value, c2)] += 1
    declared, attr_decl, partial = _declared(qa)

    def fit(c: str, allowed: set[str]) -> str:
        """yes: c is (a subclass of) an allowed class. maybe: c is more general than an allowed class,
        so some of its members may belong to it (common without reasoning). no: unrelated."""
        if allowed & up(c):
            return "yes"
        return "maybe" if any(c in ancestors.get(a, ()) for a in allowed) else "no"

    def worst(*verdicts: str) -> str:
        return "no" if "no" in verdicts else "maybe" if "maybe" in verdicts else "yes"

    def fits(c1: str, prop: str, c2: str):
        """How a data link fits the declared domain and range; None: the ontology says nothing about prop."""
        if prop not in declared:
            return None
        return worst(fit(c1, declared[prop][0]), fit(c2, declared[prop][1]))

    edges = []
    if source == "data":
        for (c1, prop, c2), n in links.items():
            edges.append({"s": c1, "o": c2, "p": r.iri(prop), "n": n, "declared": fits(c1, prop, c2)})
        nodes = set(counts) | {c for c1, _, c2 in links for c in (c1, c2)}
        attrs = _data_attrs(q, types)
    else:
        by_prop: dict[str, list] = defaultdict(list)
        for (c1, p2, c2), n in links.items():
            by_prop[p2].append((c1, c2, n))
        for prop, (doms, rans) in declared.items():
            for d in doms:
                for rg in rans:
                    # yes: data links that fit this domain/range; maybe: only links between more general classes
                    found = {"yes": 0, "maybe": 0}
                    for c1, c2, n in by_prop.get(prop, ()):
                        v = worst(fit(c1, {d}), fit(c2, {rg}))
                        if v != "no":
                            found[v] += n
                    used = "yes" if found["yes"] else "maybe" if found["maybe"] else "no"
                    edges.append({"s": d, "o": rg, "p": r.iri(prop), "n": found["yes"] or found["maybe"], "used": used})
        declared_classes = {row["c"].value for row in qa(f"""
            SELECT DISTINCT ?c WHERE {{ {{ ?c a owl:Class }} UNION {{ ?c a rdfs:Class }}
              UNION {{ ?c rdfs:subClassOf ?_x }} UNION {{ ?_y rdfs:subClassOf ?c }}
              FILTER(isIRI(?c) && {_not_meta('c')}) }}""")}
        nodes = declared_classes | {c for e in edges for c in (e["s"], e["o"])} | set(counts)
        attrs = {c: {prop: None for prop in ps} for c, ps in attr_decl.items()}

    # the superclasses of what is shown keep the hierarchy connected
    for c in list(nodes):
        nodes |= ancestors.get(c, set())
    nodes = {c for c in nodes if not c.startswith(META_NAMESPACES)}
    edges = [e for e in edges if e["s"] in nodes and e["o"] in nodes]

    out_nodes = []
    for c in sorted(nodes, key=lambda c: (r.label(c) or view.local_name(c)).lower()):
        n = r.iri(c)
        n["count"] = counts.get(c, 0)
        # concept: skos:Concept or a class of concepts (a subclass, or defined as "a Concept in scheme X")
        n["kind"] = ("scheme" if SKOS + "ConceptScheme" in up(c) else
                     "concept" if SKOS + "Concept" in up(c) else "class")
        n["attrs"] = [{"p": r.iri(prop), "n": cnt}
                      for prop, cnt in sorted((attrs.get(c) or {}).items(), key=lambda kv: r.qname(kv[0]) or kv[0])]
        out_nodes.append(n)
    sub = sorted(view._reduce({(c, s) for c, ps in parents.items() for s in ps if c in nodes and s in nodes}))
    edges.sort(key=lambda e: (e["s"], e["p"]["v"], e["o"]))
    return {"source": source, "nodes": out_nodes, "edges": edges,
            # object properties that declare only a domain or only a range: no arrow can be drawn for them
            "partial": [{"p": r.iri(prop), "domains": [r.iri(c) for c in sorted(d)], "ranges": [r.iri(c) for c in sorted(rg)]}
                        for prop, (d, rg) in sorted(partial.items())] if source == "ontology" else [],
            "subclass": [{"s": c, "o": s} for c, s in sub], "reasoning": bool(p.reasoning.get("enabled"))}


def _closure(parents: dict[str, set[str]]) -> dict[str, set[str]]:
    out = {}
    for c in parents:
        seen, todo = set(), list(parents[c])
        while todo:
            x = todo.pop()
            if x not in seen and x != c:
                seen.add(x)
                todo.extend(parents.get(x, ()))
        out[c] = seen
    return out


def _data_attrs(q, types: dict[str, set[str]]) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    for row in q(f"""SELECT ?s ?p (COUNT(*) AS ?n) WHERE {{ GRAPH ?g {{ ?s ?p ?o }}
                       FILTER(?g != <{INFERRED}> && isLiteral(?o)) }} GROUP BY ?s ?p"""):
        for c in types.get(row["s"].value, ()):
            out[c][row["p"].value] += int(row["n"].value)
    return out


def _declared(q):
    """Object properties: prop -> (domain classes, range classes). Datatype properties: class -> {props}."""
    def members(pred: str) -> dict[str, set[str]]:
        out: dict[str, set[str]] = defaultdict(set)
        for row in q(f"SELECT ?p ?c WHERE {{ ?p <{pred}> ?c FILTER(isIRI(?c)) }}"):
            out[row["p"].value].add(row["c"].value)
        for row in q(f"SELECT ?p ?c WHERE {{ ?p <{pred}> ?x . ?x owl:unionOf/rdf:rest*/rdf:first ?c FILTER(isIRI(?c)) }}"):
            out[row["p"].value].add(row["c"].value)
        return out

    doms, rans = members(RDFS + "domain"), members(RDFS + "range")
    datatype_props = {row["p"].value for row in q("SELECT ?p WHERE { ?p a owl:DatatypeProperty }")}
    obj, attrs, partial = {}, defaultdict(set), {}
    for prop in set(doms) | set(rans):
        rs = rans.get(prop, set())
        if prop in datatype_props or any(x.startswith(XSD) or x in LITERAL_RANGES for x in rs):
            for d in doms.get(prop, ()):
                attrs[d].add(prop)
        elif doms.get(prop) and rs:
            obj[prop] = (doms[prop], rs)
        else:
            partial[prop] = (doms.get(prop, set()), rs)
    return obj, attrs, partial


