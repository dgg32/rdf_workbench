"""Read-only views over a project: labels, QNames, left-panel trees, resource view.

Everything works on the union of the enabled graphs. A tree with no matching data is empty.
"""
from __future__ import annotations

import re
from collections import defaultdict

import pyoxigraph as ox

from .project import INFERRED, Project

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
RDFS = "http://www.w3.org/2000/01/rdf-schema#"
OWL = "http://www.w3.org/2002/07/owl#"
SKOS = "http://www.w3.org/2004/02/skos/core#"
SH = "http://www.w3.org/ns/shacl#"
XSD = "http://www.w3.org/2001/XMLSchema#"

RDF_TYPE = ox.NamedNode(RDF + "type")
RDF_FIRST = ox.NamedNode(RDF + "first")
RDF_REST = ox.NamedNode(RDF + "rest")
RDF_NIL = ox.NamedNode(RDF + "nil")

PREFIXES_SPARQL = f"""
PREFIX rdf: <{RDF}>
PREFIX rdfs: <{RDFS}>
PREFIX owl: <{OWL}>
PREFIX skos: <{SKOS}>
PREFIX sh: <{SH}>
"""

# Lexicalisation predicates, in the order the resource view shows them.
LEX_PREDICATES = [SKOS + "prefLabel", SKOS + "altLabel", SKOS + "hiddenLabel", RDFS + "label"]
LABEL_PREDICATES = [SKOS + "prefLabel", RDFS + "label"]  # used for display, in priority order

# Namespaces whose terms are vocabulary machinery, not domain classes.
META_NAMESPACES = (RDF, RDFS, OWL, SH, XSD)

_LOCAL_OK = re.compile(r"^[A-Za-z_][A-Za-z0-9_\-.]*(?<!\.)$|^$")
MAX_BNODE_DEPTH = 6


def local_name(iri: str) -> str:
    s = iri.rstrip("/#")
    for sep in ("#", "/", ":"):
        i = s.rfind(sep)
        if 0 <= i < len(s) - 1:
            return s[i + 1:]
    return iri


class Renderer:
    """Turns pyoxigraph terms into JSON for the UI, with QName and display label."""

    def __init__(self, project: Project, lang: str | None = None):
        self.p = project
        self.lang = (lang or project.display_lang or "en").lower()
        prefixes = project.prefixes()
        self._ns = sorted(((ns, p) for p, ns in prefixes.items()), key=lambda x: -len(x[0]))
        self._labels = self._label_index()

    # ------------------------------------------------------------- labels
    def _label_index(self) -> dict[str, str]:
        # cached on the project itself (keyed by what is shown and the language), so a reopened
        # project can never be served another project's labels
        cache = self.p.__dict__.setdefault("_label_cache", {})
        key = (self.p.view_version, self.lang)
        if key in cache:
            return cache[key]
        # rank: preferred predicate first; a tag matching the display language beats an untagged one
        best: dict[str, tuple[int, str]] = {}
        q = PREFIXES_SPARQL + """
            SELECT ?s ?p ?l WHERE {
              VALUES ?p { skos:prefLabel rdfs:label }
              ?s ?p ?l FILTER(isIRI(?s) && isLiteral(?l))
            }"""
        for row in self.p.query(q):
            s, pred, lit = row["s"].value, row["p"].value, row["l"]
            lang = (lit.language or "").lower()
            if lang and not (lang == self.lang or lang.startswith(self.lang + "-")):
                continue
            rank = LABEL_PREDICATES.index(pred) + (0 if lang else 10)
            if s not in best or rank < best[s][0] or (rank == best[s][0] and lit.value < best[s][1]):
                best[s] = (rank, lit.value)
        index = {s: v for s, (_, v) in best.items()}
        for k in [k for k in cache if k[0] != self.p.view_version]:  # keep only the current version
            del cache[k]
        cache[key] = index
        return index

    def label(self, iri: str) -> str | None:
        return self._labels.get(iri)

    def qname(self, iri: str) -> str | None:
        for ns, prefix in self._ns:
            if iri.startswith(ns):
                local = iri[len(ns):]
                if _LOCAL_OK.match(local):
                    return f"{prefix}:{local}"
        return None

    # ------------------------------------------------------------- terms
    def iri(self, iri: str) -> dict:
        return {"t": "iri", "v": iri, "q": self.qname(iri), "label": self.label(iri), "local": local_name(iri)}

    def term(self, t, graph_nodes: list[ox.NamedNode] | None = None, depth: int = 0) -> dict:
        if isinstance(t, ox.NamedNode):
            return self.iri(t.value)
        if isinstance(t, ox.Literal):
            out = {"t": "lit", "v": t.value}
            if t.language:
                out["lang"] = t.language
            else:
                out["dt"] = self.iri(t.datatype.value) if t.datatype else None
            return out
        if isinstance(t, ox.BlankNode):
            out: dict = {"t": "bnode", "id": t.value}
            if graph_nodes is not None and depth < MAX_BNODE_DEPTH:
                items = self.rdf_list(t, graph_nodes)
                if items is not None:
                    out["list"] = [self.term(i, graph_nodes, depth + 1) for i in items]
                else:
                    quads = sorted(self.quads(t, None, None, graph_nodes), key=lambda q: _reading_order(q.predicate.value, self.qname(q.predicate.value)))
                    out["props"] = [
                        {"p": self.iri(q.predicate.value), "o": self.term(self.p.as_written(q), graph_nodes, depth + 1)}
                        for q in quads
                    ]
            return out
        if isinstance(t, ox.Triple):  # RDF-star quoted triple
            return {"t": "triple", "s": self.term(t.subject), "p": self.term(t.predicate), "o": self.term(t.object)}
        return {"t": "unknown", "v": str(t)}

    def quads(self, s, p, o, graph_nodes):
        for g in graph_nodes:
            yield from self.p.store.quads_for_pattern(s, p, o, g)

    def rdf_list(self, node, graph_nodes) -> list | None:
        """Items of a well-formed RDF list starting at node, or None."""
        items, seen = [], set()
        while node != RDF_NIL:
            if node in seen or not isinstance(node, ox.BlankNode):
                return None
            seen.add(node)
            first = [q.object for q in self.quads(node, RDF_FIRST, None, graph_nodes)]
            rest = [q.object for q in self.quads(node, RDF_REST, None, graph_nodes)]
            if len(first) != 1 or len(rest) != 1:
                return None
            items.append(first[0])
            node = rest[0]
        return items


# =============================================================================
# Left-panel trees. Each returns {"nodes": [...], "edges": [[child, parent], ...]}.
# The UI builds the tree: roots are nodes without a parent inside the node set.
# =============================================================================

def _reduce(edges: set[tuple[str, str]]) -> set[tuple[str, str]]:
    """Transitive reduction: drop child->ancestor edges already implied by a longer path.
    With reasoning on, subClassOf is transitive and every class would otherwise appear under all ancestors."""
    parents: dict[str, set[str]] = defaultdict(set)
    for c, p in edges:
        if c != p:
            parents[c].add(p)
    memo: dict[str, set[str]] = {}

    def ancestors(n: str) -> set[str]:
        if n in memo:
            return memo[n]
        memo[n] = set()  # cycle guard
        out: set[str] = set()
        stack, seen = list(parents.get(n, ())), set()
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            out.add(x)
            stack.extend(parents.get(x, ()))
        memo[n] = out
        return out

    keep = set()
    for c, ps in parents.items():
        for p in ps:
            if not any(p in ancestors(q) and q not in ancestors(p) for q in ps if q != p):
                keep.add((c, p))
    return keep


def _tree(r: Renderer, iris: dict[str, dict], edges: set[tuple[str, str]], reduce: bool = False) -> dict:
    if reduce:
        edges = _reduce({(c, p) for c, p in edges if c in iris and p in iris})
    nodes = []
    for iri, extra in sorted(iris.items(), key=lambda kv: (r.label(kv[0]) or local_name(kv[0])).lower()):
        n = r.iri(iri)
        n.update(extra)
        nodes.append(n)
    return {"nodes": nodes, "edges": sorted([c, p] for c, p in edges if c in iris and p in iris and c != p)}


def class_tree(p: Project, lang: str | None = None) -> dict:
    r = Renderer(p, lang)
    meta = " || ".join(f'STRSTARTS(STR(?c), "{ns}")' for ns in META_NAMESPACES)
    q = PREFIXES_SPARQL + f"""
        SELECT ?c (COUNT(DISTINCT ?i) AS ?n) WHERE {{
          {{ ?c a owl:Class }} UNION {{ ?c a rdfs:Class }} UNION {{ ?c rdfs:subClassOf ?_x }}
          UNION {{ ?_y rdfs:subClassOf ?c }}
          UNION {{ ?_z a ?c FILTER(!({meta})) }}
          FILTER(isIRI(?c))
          OPTIONAL {{ ?i a ?c }}
        }} GROUP BY ?c"""
    iris = {row["c"].value: {"count": int(row["n"].value)} for row in p.query(q)}
    edges = {(row["c"].value, row["s"].value) for row in p.query(
        PREFIXES_SPARQL + "SELECT ?c ?s WHERE { ?c rdfs:subClassOf ?s FILTER(isIRI(?c) && isIRI(?s)) }")}
    return _tree(r, iris, edges, reduce=True)


def schemes(p: Project, lang: str | None = None) -> dict:
    r = Renderer(p, lang)
    q = PREFIXES_SPARQL + """
        SELECT ?s (COUNT(DISTINCT ?c) AS ?n) WHERE {
          ?s a skos:ConceptScheme FILTER(isIRI(?s))
          OPTIONAL { { ?c skos:inScheme ?s } UNION { ?c skos:topConceptOf ?s } UNION { ?s skos:hasTopConcept ?c } }
        } GROUP BY ?s"""
    iris = {row["s"].value: {"count": int(row["n"].value)} for row in p.query(q)}
    return _tree(r, iris, set())


def concept_tree(p: Project, scheme: str | None, lang: str | None = None) -> dict:
    """Concepts of one scheme (or all concepts if scheme is None), linked by broader/narrower."""
    r = Renderer(p, lang)
    if scheme:
        s = f"<{scheme}>"
        member = f"{{ ?c skos:inScheme {s} }} UNION {{ ?c skos:topConceptOf {s} }} UNION {{ {s} skos:hasTopConcept ?c }}"
        top = f"BIND(EXISTS {{ {{ ?c skos:topConceptOf {s} }} UNION {{ {s} skos:hasTopConcept ?c }} }} AS ?top)"
    else:
        member = "{ ?c a skos:Concept } UNION { ?c skos:inScheme ?_s } UNION { ?c skos:topConceptOf ?_s }"
        top = "BIND(EXISTS { ?c skos:topConceptOf ?_t } AS ?top)"
    q = PREFIXES_SPARQL + f"SELECT DISTINCT ?c ?top WHERE {{ {member} FILTER(isIRI(?c)) {top} }}"
    iris: dict[str, dict] = {}
    for row in p.query(q):
        iris.setdefault(row["c"].value, {"top": False})
        if row["top"].value == "true":
            iris[row["c"].value]["top"] = True
    edges = {(row["c"].value, row["b"].value) for row in p.query(PREFIXES_SPARQL + """
        SELECT DISTINCT ?c ?b WHERE { { ?c skos:broader ?b } UNION { ?b skos:narrower ?c }
                                      FILTER(isIRI(?c) && isIRI(?b)) }""")}
    # a top concept is a root of its scheme even if it has a broader concept elsewhere
    tops = {c for c, e in iris.items() if e["top"]}
    edges = {(c, b) for c, b in edges if c not in tops}
    return _tree(r, iris, edges, reduce=True)


PROPERTY_KINDS = {
    OWL + "ObjectProperty": "object",
    OWL + "DatatypeProperty": "datatype",
    OWL + "AnnotationProperty": "annotation",
    OWL + "OntologyProperty": "ontology",
    RDF + "Property": "property",
}


def property_tree(p: Project, lang: str | None = None) -> dict:
    r = Renderer(p, lang)
    values = " ".join(f"<{t}>" for t in PROPERTY_KINDS)
    iris: dict[str, dict] = {}
    for row in p.query(f"""SELECT ?p ?t WHERE {{ VALUES ?t {{ {values} }} ?p a ?t FILTER(isIRI(?p)) }}"""):
        kind = PROPERTY_KINDS[row["t"].value]
        cur = iris.setdefault(row["p"].value, {"kind": kind})
        if cur["kind"] == "property":  # a more specific OWL kind wins over rdf:Property
            cur["kind"] = kind
    for row in p.query(PREFIXES_SPARQL + """
            SELECT DISTINCT ?p WHERE { { ?p rdfs:subPropertyOf ?_x } UNION { ?_y rdfs:subPropertyOf ?p }
                                       FILTER(isIRI(?p)) }"""):
        iris.setdefault(row["p"].value, {"kind": "property"})
    edges = {(row["c"].value, row["s"].value) for row in p.query(
        PREFIXES_SPARQL + "SELECT ?c ?s WHERE { ?c rdfs:subPropertyOf ?s FILTER(isIRI(?c) && isIRI(?s)) }")}
    return _tree(r, iris, edges, reduce=True)


def datatypes(p: Project, lang: str | None = None) -> dict:
    """Declared rdfs:Datatype IRIs plus every datatype used by a literal, with usage counts."""
    r = Renderer(p, lang)
    iris: dict[str, dict] = {}
    for row in p.query(PREFIXES_SPARQL + "SELECT ?d WHERE { ?d a rdfs:Datatype FILTER(isIRI(?d)) }"):
        iris[row["d"].value] = {"declared": True, "count": 0}
    for row in p.query("""SELECT ?d (COUNT(*) AS ?n) WHERE { ?s ?p ?o FILTER(isLiteral(?o)) BIND(DATATYPE(?o) AS ?d) }
                          GROUP BY ?d"""):
        e = iris.setdefault(row["d"].value, {"declared": False, "count": 0})
        e["count"] = int(row["n"].value)
    return _tree(r, iris, set())


def individuals(p: Project, cls: str, lang: str | None = None) -> dict:
    r = Renderer(p, lang)
    iris = {row["i"].value: {} for row in p.query(f"SELECT DISTINCT ?i WHERE {{ ?i a <{cls}> FILTER(isIRI(?i)) }}")}
    return _tree(r, iris, set())


def collections(p: Project, lang: str | None = None) -> dict:
    """skos:Collection / skos:OrderedCollection with their members as children."""
    r = Renderer(p, lang)
    iris: dict[str, dict] = {}
    for row in p.query(PREFIXES_SPARQL + """
            SELECT DISTINCT ?c ?ordered WHERE {
              { ?c a skos:Collection } UNION { ?c a skos:OrderedCollection }
              BIND(EXISTS { ?c a skos:OrderedCollection } AS ?ordered) FILTER(isIRI(?c)) }"""):
        iris[row["c"].value] = {"collection": True, "ordered": row["ordered"].value == "true"}
    edges = set()
    if iris:
        for row in p.query(PREFIXES_SPARQL + """
                SELECT DISTINCT ?c ?m WHERE { { ?c skos:member ?m } UNION { ?c skos:memberList/rdf:rest*/rdf:first ?m }
                                              FILTER(isIRI(?m)) }"""):
            if row["c"].value in iris:
                iris.setdefault(row["m"].value, {"collection": False})
                edges.add((row["m"].value, row["c"].value))
    return _tree(r, iris, edges)


def shapes(p: Project, lang: str | None = None) -> dict:
    """SHACL shapes with an IRI: node shapes, named property shapes, and anything with a target.
    Each carries what it targets and how many property shapes it has; named property shapes sit
    under the node shapes that use them."""
    r = Renderer(p, lang)
    iris: dict[str, dict] = {}
    for row in p.query(PREFIXES_SPARQL + """
            SELECT DISTINCT ?s ?kind WHERE {
              { ?s a sh:NodeShape BIND("node" AS ?kind) } UNION { ?s a sh:PropertyShape BIND("property" AS ?kind) }
              UNION { ?s sh:targetClass|sh:targetNode|sh:targetSubjectsOf|sh:targetObjectsOf ?_t BIND("node" AS ?kind) }
              FILTER(isIRI(?s)) }"""):
        e = iris.setdefault(row["s"].value, {"kind": row["kind"].value, "props": 0, "targets": []})
        if row["kind"].value == "node":
            e["kind"] = "node"
    if not iris:
        return {"nodes": [], "edges": []}
    edges = set()
    for row in p.query(PREFIXES_SPARQL + "SELECT ?s ?ps WHERE { ?s sh:property ?ps FILTER(isIRI(?s)) }"):
        e = iris.get(row["s"].value)
        if e is not None:
            e["props"] += 1
            if isinstance(row["ps"], ox.NamedNode) and row["ps"].value in iris:
                edges.add((row["ps"].value, row["s"].value))
    for row in p.query(PREFIXES_SPARQL + """
            SELECT ?s ?how ?t WHERE {
              VALUES ?how { sh:targetClass sh:targetNode sh:targetSubjectsOf sh:targetObjectsOf }
              ?s ?how ?t FILTER(isIRI(?s)) } ORDER BY ?s ?how ?t"""):
        e = iris.get(row["s"].value)
        if e is not None:
            t = r.term(row["t"])  # usually an IRI; sh:targetNode may also be a literal
            t["how"] = local_name(row["how"].value)
            e["targets"].append(t)
    return _tree(r, iris, edges)


# =============================================================================
# Resource view
# =============================================================================

def resource(p: Project, iri: str, lang: str | None = None, incoming_limit: int = 500) -> dict:
    r = Renderer(p, lang)
    graphs = p.enabled_nodes()
    node = ox.NamedNode(iri)

    types: list[dict] = []
    lex: dict[str, list[dict]] = defaultdict(list)
    props: dict[str, list[dict]] = defaultdict(list)
    defined_in: set[str] = set()
    for g in graphs:
        for q in p.store.quads_for_pattern(node, None, None, g):
            defined_in.add(g.value)
            val = r.term(p.as_written(q), graphs)
            val["g"] = g.value
            pred = q.predicate.value
            if q.predicate == RDF_TYPE:
                types.append(val)
            elif pred in LEX_PREDICATES and isinstance(q.object, ox.Literal):
                lex[pred].append(val)
            else:
                props[pred].append(val)

    # Incoming links. A blank-node subject (a restriction, a list cell, a property shape) is shown as the
    # named resource that owns it, with the predicate path in between ("via").
    incoming: dict[tuple, list[dict]] = defaultdict(list)
    seen_in: set = set()
    n_in = 0
    truncated = False
    for g in graphs:
        for q in p.store.quads_for_pattern(None, None, node, g):
            if n_in >= incoming_limit:
                truncated = True
                break
            subj, pred, via = q.subject, q.predicate.value, []
            if isinstance(subj, ox.BlankNode):
                owner, chain = _owner_chain(p, subj, graphs)
                if owner is not None:
                    path = [c for c in chain + [pred] if c not in (RDF + "first", RDF + "rest")]
                    if path:
                        subj, pred, via = owner, path[-1], path[:-1]
            key = (pred, tuple(via))
            if (key, subj, g.value) in seen_in:
                continue
            seen_in.add((key, subj, g.value))
            val = r.term(subj, graphs)
            val["g"] = g.value
            incoming[key].append(val)
            n_in += 1

    def sort_vals(vals):
        return sorted(vals, key=lambda v: (v.get("lang", ""), (v.get("label") or v.get("q") or v.get("v") or "").lower()))

    def group(d):
        return [{"p": r.iri(pred), "values": sort_vals(vals)}
                for pred, vals in sorted(d.items(), key=lambda kv: (r.qname(kv[0]) or kv[0]).lower())]

    def group_in(d):
        out = [{"p": r.iri(pred), "via": [r.iri(v) for v in via], "kind": link_kind(via[0] if via else pred),
                "values": sort_vals(vals)} for (pred, via), vals in d.items()]
        return sorted(out, key=lambda g: (LINK_KINDS.index(g["kind"]), len(g["via"]),
                                          (g["p"].get("q") or g["p"]["v"]).lower()))

    lexicalizations = []
    for pred in LEX_PREDICATES:
        if pred in lex:
            lexicalizations.append({"p": r.iri(pred), "values": sort_vals(lex[pred])})

    inferred_count = sum(1 for grp in (types, *lex.values(), *props.values()) for v in grp if v["g"] == INFERRED)
    return {
        "inferred_count": inferred_count,
        "resource": r.iri(iri),
        "exists": bool(defined_in) or n_in > 0,
        "graphs": sorted(defined_in),
        "types": sort_vals(types),
        "lexicalizations": lexicalizations,
        "properties": group(props),
        "incoming": group_in(incoming),
        "incoming_truncated": truncated,
    }


# Properties of a [ ] block, in the order a person reads them: what it is (rdf:type), what it is about
# (owl:onProperty, sh:path), then the constraints, then the human-readable notes (messages, labels).
_ABOUT = {OWL + "onProperty", SH + "path", SH + "targetClass", SH + "targetNode",
          SH + "targetSubjectsOf", SH + "targetObjectsOf"}
_NOTES = {SH + "message", SH + "name", SH + "description", SH + "severity", RDFS + "label", RDFS + "comment",
          SKOS + "prefLabel", SKOS + "definition"}


def _reading_order(pred: str, qname: str | None) -> tuple:
    rank = 0 if pred == RDF_TYPE.value else 1 if pred in _ABOUT else 3 if pred in _NOTES else 2
    name = (qname or pred).lower()
    m = re.match(r"(.*:)(min|max)(.*)", name)  # keep each min/max pair together, min first
    return (rank, m[1] + "m" + m[3], m[2] == "max") if m else (rank, name, False)


# Incoming links are shown in these sections, in this order (see link_kind).
LINK_KINDS = ["instances", "links", "ontology", "vocabulary", "shapes"]


def link_kind(pred: str) -> str:
    """What kind of link a predicate makes, judged by the predicate that leaves the linking resource."""
    if pred == RDF_TYPE.value:
        return "instances"
    if pred.startswith(SH):
        return "shapes"
    if pred.startswith(SKOS):
        return "vocabulary"
    if pred.startswith((RDF, RDFS, OWL)):
        return "ontology"
    return "links"


def _owner_chain(p: Project, b: ox.BlankNode, graphs, max_depth: int = 12):
    """Walk up from a blank node to the named resource that contains it.
    Returns (owner or None, predicates from the owner down to b)."""
    chain, cur, seen = [], b, set()
    while isinstance(cur, ox.BlankNode):
        if cur in seen or len(chain) >= max_depth:
            return None, []
        seen.add(cur)
        # A blank node normally has one parent (Turtle [ ] / ( ) syntax). If it is shared, the first parent
        # found is used; the "via" path is then one of several valid ones.
        parent = next((q for g in graphs for q in p.store.quads_for_pattern(None, None, cur, g)), None)
        if parent is None:
            return cur, chain[::-1]  # a top-level [ ... ] statement owns it
        chain.append(parent.predicate.value)
        cur = parent.subject
    return cur, chain[::-1]
