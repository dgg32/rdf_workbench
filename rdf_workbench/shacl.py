"""SHACL validation with pyshacl, and a readable report.

Data graph   = union of the enabled graphs whose role is not 'shapes' (ontology, vocabulary, data).
Shapes graph = union of the enabled 'shapes' graphs.
Inference    = none. SHACL checks what is asserted (inferred triples are opt-in, M5).
"""
from __future__ import annotations

import re
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import pyoxigraph as ox
import pyshacl
import rdflib
from rdflib import RDF, BNode, Literal, URIRef
from rdflib.namespace import SH

from .project import XSD_STRING, Project
from .turtle_source import TurtleSource
from .view import Renderer

SEVERITY_ORDER = {"Violation": 0, "Warning": 1, "Info": 2}
# "R1: ...", "R12a: ...", "DQ-3: ..." at the start of sh:message identifies the rule.
RULE_ID = re.compile(r"^\s*([A-Za-z]{1,6}-?\d+[a-z]?)\s*[:：]")


# ----------------------------------------------------------------------------- term conversion
def to_rdflib(t):
    if isinstance(t, ox.NamedNode):
        return URIRef(t.value)
    if isinstance(t, ox.BlankNode):
        return BNode(t.value)  # same id, so report nodes map back to the store
    if isinstance(t, ox.Literal):
        if t.language:
            return Literal(t.value, lang=t.language)
        return Literal(t.value, datatype=URIRef(t.datatype.value))
    raise TypeError(f"Unsupported term {t!r}")


def to_ox(t):
    if isinstance(t, URIRef):
        return ox.NamedNode(str(t))
    if isinstance(t, BNode):
        return ox.BlankNode(str(t))
    if isinstance(t, Literal):
        if t.language:
            return ox.Literal(str(t), language=t.language)
        return ox.Literal(str(t), datatype=ox.NamedNode(str(t.datatype)) if t.datatype else None)
    raise TypeError(f"Unsupported term {t!r}")


def rdflib_graph(p: Project, graphs: list[ox.NamedNode]) -> rdflib.Graph:
    """Merge named graphs into one rdflib graph, with literals as written in the files."""
    g = rdflib.Graph()
    for node in graphs:
        for q in p.store.quads_for_pattern(None, None, None, node):
            g.add((to_rdflib(q.subject), to_rdflib(q.predicate), to_rdflib(p.as_written(q))))
    return g


def _build(p: Project, items) -> rdflib.Graph:
    g = rdflib.Graph()
    for iri, triples in items:
        if triples is None:
            g += rdflib_graph(p, [ox.NamedNode(iri)])
        else:
            for s, pr, o in triples:
                g.add((to_rdflib(s), to_rdflib(pr), to_rdflib(o)))
    return g


def result_key(x: "Result") -> tuple:
    val = None if x.value is None or isinstance(x.value, BNode) else x.value.n3()
    path = str(x.path) if isinstance(x.path, URIRef) else None
    return (str(x.focus), path, str(x.component), val, x.rule)


def new_results(before: "Report", after: "Report") -> list["Result"]:
    """Results in 'after' that 'before' does not have (multiset difference)."""
    seen = Counter(result_key(x) for x in before.results)
    out = []
    for x in after.results:
        k = result_key(x)
        if seen[k]:
            seen[k] -= 1
        else:
            out.append(x)
    return out


# ----------------------------------------------------------------------------- report model
@dataclass
class Result:
    id: int
    focus: object  # rdflib term
    path: object | None
    value: object | None
    component: object
    severity: str
    messages: dict[str, str]  # lang ('' = untagged) -> text
    source_shape: object
    node_shape: object | None  # the IRI NodeShape that owns source_shape
    rule: str
    details: list[dict] = field(default_factory=list)
    query: str | None = None  # sh:select / sh:ask of a SPARQL-based constraint


@dataclass
class Report:
    version: int  # project.version when validated
    conforms: bool
    results: list[Result]
    graph: rdflib.Graph  # the pyshacl results graph
    data_graphs: list[str]
    shapes_graphs: list[str]
    elapsed_ms: float
    use_inferred: bool = False


def _severity(node) -> str:
    return str(node).rsplit("#", 1)[-1] if node is not None else "Violation"


def _messages(g: rdflib.Graph, node, pred=SH.resultMessage) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in g.objects(node, pred):
        out.setdefault(getattr(m, "language", None) or "", str(m))
    return out


_PLACEHOLDER = re.compile(r"\{[?$][A-Za-z_][A-Za-z0-9_]*\}")


def _templates(g: rdflib.Graph, nodes) -> list[tuple[str, re.Pattern]]:
    """(language, pattern) for each language-tagged sh:message on the given shape / constraint nodes.
    {?var} and {$var} placeholders match any text."""
    out = []
    for n in nodes:
        if n is None:
            continue
        for m in g.objects(n, SH.message):
            lang = getattr(m, "language", None)
            if lang:
                parts = _PLACEHOLDER.split(str(m))
                out.append((lang, re.compile("(?s)" + "(.*?)".join(re.escape(x) for x in parts))))
    return out


def _result_messages(results_g: rdflib.Graph, shapes_g: rdflib.Graph, r, shape) -> dict[str, str]:
    """Messages of one result by language. pyshacl (0.40.1) drops the language tags of messages from
    SPARQL-based constraints, so an @en and an @ja message both arrive untagged (and only one of them
    would survive _messages). Each untagged message gets its language back from the tagged template
    in the shapes graph that it matches."""
    msgs: dict[str, str] = {}
    untagged = []
    for m in results_g.objects(r, SH.resultMessage):
        lang = getattr(m, "language", None)
        if lang:
            msgs.setdefault(lang, str(m))
        else:
            untagged.append(str(m))
    if untagged:
        templates = _templates(shapes_g, (results_g.value(r, SH.sourceConstraint), shape))
        for text in sorted(untagged):
            lang = next((lg for lg, pat in templates if pat.fullmatch(text)), "")
            msgs.setdefault(lang, text)
    return msgs


def _owner_node_shape(p: Project, shapes_nodes, shape) -> object | None:
    """Walk up from a (blank) property shape to the IRI shape that contains it."""
    if isinstance(shape, URIRef):
        return shape
    cur = to_ox(shape)
    seen = set()
    while isinstance(cur, ox.BlankNode) and cur not in seen:
        seen.add(cur)
        parents = [q.subject for g in shapes_nodes for q in p.store.quads_for_pattern(None, None, cur, g)]
        if not parents:
            return None
        cur = parents[0]
    return URIRef(cur.value) if isinstance(cur, ox.NamedNode) else None


def validate(p: Project, use_inferred: bool = False, override: dict | None = None) -> Report:
    """override: graph IRI -> (role, triples) to validate instead of the store content
    (or in addition, for a graph being imported), or -> None to leave that graph out."""
    sets: dict[str, tuple[str, list | None]] = {g.iri: (g.role, None) for g in p.enabled()}
    for iri, v in (override or {}).items():
        if v is None:
            sets.pop(iri, None)
        else:
            sets[iri] = v
    data_items = [(iri, t) for iri, (role, t) in sets.items() if role != "shapes"]
    shape_items = [(iri, t) for iri, (role, t) in sets.items() if role == "shapes"]
    if use_inferred and p.reasoning.get("enabled"):  # inferred triples only when reasoning is on
        p.ensure_inferred()
        data_items.append(("urn:workbench:inferred", None))
    else:
        use_inferred = False
    data_nodes = [ox.NamedNode(i) for i, _ in data_items]
    shapes_nodes = [ox.NamedNode(i) for i, _ in shape_items]
    t0 = time.perf_counter()
    data_g = _build(p, data_items)
    shapes_g = _build(p, shape_items)
    conforms, results_g, _ = pyshacl.validate(
        data_g, shacl_graph=shapes_g, inference="none", abort_on_first=False, allow_warnings=True)
    elapsed = (time.perf_counter() - t0) * 1000

    results = []
    reports = list(results_g.subjects(RDF.type, SH.ValidationReport))
    top = [r for rep in reports for r in results_g.objects(rep, SH.result)]
    for i, r in enumerate(top):
        g = results_g
        shape = g.value(r, SH.sourceShape)
        msgs = _result_messages(g, shapes_g, r, shape)
        if not msgs and shape is not None:
            msgs = _messages(shapes_g, shape, SH.message)
        rule = next((m.group(1) for m in (RULE_ID.match(t) for t in msgs.values()) if m), None)
        node_shape = _owner_node_shape(p, shapes_nodes, shape) if shape is not None else None
        if rule is None:
            label = shapes_g.value(shape, SH.name) if shape is not None else None
            rule = str(label) if label else (str(node_shape) if node_shape else "(unnamed shape)")
        details = [{
            "component": g.value(d, SH.sourceConstraintComponent),
            "path": g.value(d, SH.resultPath),
            "value": g.value(d, SH.value),
            "messages": _messages(g, d),
        } for d in g.objects(r, SH.detail)]
        constraint = g.value(r, SH.sourceConstraint)
        query = None
        if constraint is not None:
            q = shapes_g.value(constraint, SH.select) or shapes_g.value(constraint, SH.ask)
            query = str(q) if q is not None else None
        results.append(Result(
            id=i, focus=g.value(r, SH.focusNode), path=g.value(r, SH.resultPath), value=g.value(r, SH.value),
            component=g.value(r, SH.sourceConstraintComponent), severity=_severity(g.value(r, SH.resultSeverity)),
            messages=msgs, source_shape=shape, node_shape=node_shape, rule=rule, details=details, query=query))
    results.sort(key=lambda x: (_rule_sort(x.rule), SEVERITY_ORDER.get(x.severity, 9), str(x.focus), str(x.path)))
    for i, x in enumerate(results):
        x.id = i
    return Report(version=p.version, conforms=bool(conforms), results=results, graph=results_g,
                  data_graphs=[n.value for n in data_nodes], shapes_graphs=[n.value for n in shapes_nodes],
                  elapsed_ms=round(elapsed, 1), use_inferred=use_inferred)


def _rule_sort(rule: str):
    m = re.match(r"([A-Za-z-]*)(\d+)(.*)", rule)
    return (m.group(1), int(m.group(2)), m.group(3)) if m else (rule, 0, "")


# ----------------------------------------------------------------------------- JSON for the UI
def _term(r: Renderer, t):
    if t is None:
        return None
    if isinstance(t, BNode):
        return {"t": "bnode", "id": str(t)}
    return r.term(to_ox(t))


def path_text(r: Renderer, g: rdflib.Graph, path) -> str | None:
    """SPARQL-style text for a SHACL path (IRI, inverse, sequence, alternative, *, +, ?)."""
    if path is None:
        return None
    if isinstance(path, URIRef):
        return r.qname(str(path)) or f"<{path}>"
    inv = g.value(path, SH.inversePath)
    if inv is not None:
        return "^" + path_text(r, g, inv)
    alt = g.value(path, SH.alternativePath)
    if alt is not None:
        return "(" + " | ".join(path_text(r, g, x) for x in rdflib.collection.Collection(g, alt)) + ")"
    for pred, suffix in ((SH.zeroOrMorePath, "*"), (SH.oneOrMorePath, "+"), (SH.zeroOrOnePath, "?")):
        x = g.value(path, pred)
        if x is not None:
            return path_text(r, g, x) + suffix
    if g.value(path, RDF.first) is not None:
        return "/".join(path_text(r, g, x) for x in rdflib.collection.Collection(g, path))
    return "(complex path)"


def report_json(p: Project, rep: Report, lang: str | None = None) -> dict:
    r = Renderer(p, lang)
    data_nodes = [ox.NamedNode(g) for g in rep.data_graphs]
    types_cache: dict = {}

    def focus_types(focus):
        if focus not in types_cache:
            types_cache[focus] = sorted({q.object.value for g in data_nodes
                                         for q in p.store.quads_for_pattern(to_ox(focus), ox.NamedNode(str(RDF.type)), None, g)
                                         if isinstance(q.object, ox.NamedNode)}) if not isinstance(focus, Literal) else []
        return types_cache[focus]

    results = []
    for x in rep.results:
        results.append({
            "id": x.id,
            "rule": x.rule,
            "severity": x.severity,
            "focus": _term(r, x.focus),
            "focus_types": focus_types(x.focus),
            "path": _term(r, x.path) if isinstance(x.path, URIRef) else None,
            "path_text": path_text(r, rep.graph, x.path),
            "value": _term(r, x.value),
            "component": _term(r, x.component),
            "component_short": str(x.component).rsplit("#", 1)[-1].replace("ConstraintComponent", "") if x.component else None,
            "messages": x.messages,
            "source_shape": _term(r, x.source_shape),
            "node_shape": _term(r, x.node_shape),
            "details": [{
                "component_short": str(d["component"]).rsplit("#", 1)[-1].replace("ConstraintComponent", "") if d["component"] else None,
                "path_text": path_text(r, rep.graph, d["path"]),
                "value": _term(r, d["value"]),
                "messages": d["messages"],
            } for d in x.details],
        })
    groups: dict[str, dict] = {}
    for res in results:
        gr = groups.setdefault(res["rule"], {"rule": res["rule"], "results": [], "severity": res["severity"],
                                             "shapes": set()})
        gr["results"].append(res["id"])
        gr["shapes"].add((res["source_shape"] or {}).get("id") or (res["source_shape"] or {}).get("v"))
        if SEVERITY_ORDER.get(res["severity"], 9) < SEVERITY_ORDER.get(gr["severity"], 9):
            gr["severity"] = res["severity"]
    by_focus = Counter(res["focus"]["v"] for res in results if res["focus"] and res["focus"].get("t") == "iri")
    sev = Counter(res["severity"] for res in results)
    return {
        "version": rep.version,
        "stale": rep.version != p.version,
        "conforms": rep.conforms,
        "total": len(results),
        "focus_count": len({str(x.focus) for x in rep.results}),
        "severity_counts": dict(sev),
        "elapsed_ms": rep.elapsed_ms,
        "data_graphs": rep.data_graphs,
        "shapes_graphs": rep.shapes_graphs,
        "use_inferred": rep.use_inferred,
        "groups": [{**g, "count": len(g["results"]), "shapes": len(g["shapes"])} for g in groups.values()],
        "results": results,
        "by_focus": dict(by_focus),
    }


# ----------------------------------------------------------------------------- source panes
def _source(p: Project, graph_iri: str) -> tuple[TurtleSource, str] | None:
    """Source text of a graph. With unsaved edits, the text that would be saved, so the
    highlighted lines match the working copy that was validated."""
    from . import writer
    g = p.graph(graph_iri)
    path = p.path_of(g)
    if path.suffix.lower() != ".ttl" or not path.exists():
        return None
    base = path.resolve().as_uri()
    text = path.read_bytes().decode("utf-8")
    file = g.file
    if g.dirty and g.base_text is not None:
        try:
            text = writer.plan_save(g.base_text, p.triples_of(g), base=base).new_text
            file = f"{g.file} (unsaved)"
        except writer.SaveError:
            pass  # fall back to the file on disk
    return TurtleSource(text, base=base), file


def _pane(ts: TurtleSource, file: str, graph: str, st, highlights: list[tuple[int, int]]) -> dict:
    """A statement's text (with its leading comments) and highlighted line ranges, 1-based in the file."""
    start = st.lead_start
    text = ts.text[start:st.end].replace("\r\n", "\n")
    first_line = ts.line_of(start)
    hl = [[ts.line_of(a), ts.line_of(max(a, b - 1))] for a, b in highlights]
    return {"graph": graph, "file": file, "text": text, "first_line": first_line, "highlight": hl}


def result_detail(p: Project, rep: Report, rid: int) -> dict:
    x = rep.results[rid]
    out: dict = {"shape": None, "data": None, "missing": False}

    # --- the shape, from the shapes file(s)
    for gi in rep.shapes_graphs:
        src = _source(p, gi)
        if not src or x.node_shape is None:
            continue
        ts, file = src
        for st in ts.blocks_for(str(x.node_shape)):
            hl = []
            if isinstance(x.source_shape, BNode):
                path = rep.graph.value(x.source_shape, SH.path)
                spans = ts.bracket_spans_with(st, str(SH.path), str(path)) if isinstance(path, URIRef) else []
                if len(spans) > 1:  # several property shapes on the same path: pick the one with this message
                    msg = next(iter(x.messages.values()), "")[:40]
                    spans = [s for s in spans if msg and msg in ts.text[s[0]:s[1]]] or spans[:1]
                hl = spans[:1]
            out["shape"] = _pane(ts, file, gi, st, hl)
            break
        if out["shape"]:
            break

    # --- the focus node's triples, from the data file(s)
    focus = x.focus
    if isinstance(focus, URIRef):
        for gi in rep.data_graphs:
            if gi.startswith("urn:workbench:"):
                continue
            src = _source(p, gi)
            if not src:
                continue
            ts, file = src
            blocks = ts.blocks_for(str(focus))
            if not blocks:
                continue
            st = blocks[0]
            hl = ts.predicate_spans(st, str(x.path)) if isinstance(x.path, URIRef) else []
            out["data"] = _pane(ts, file, gi, st, hl)
            out["missing"] = isinstance(x.path, URIRef) and not hl
            break
        out["linked"] = _linked_panes(p, rep, x) if out["data"] else []
    return out


_LINKED_MAX = 6


def _linked_panes(p: Project, rep: Report, x: Result) -> list[dict]:
    """The blocks of the resources the focus node links to, so a rule that compares two resources shows both
    sides (a product's price and the listing it must equal). Node-level results (no sh:path, e.g. SPARQL
    constraints) show every linked IRI; a property result only the values of its own path. rdf:type is left
    out. Each pane says through which predicate it is linked. Links whose predicate the result's SPARQL
    query uses come first (the ones the rule compares), the rest in file order."""
    if x.path is not None and not isinstance(x.path, URIRef):
        return []  # a complex path: its values are not plain links of the focus node
    graphs = [p.graph(gi) for gi in rep.data_graphs if not gi.startswith("urn:workbench:")]
    focus = ox.NamedNode(str(x.focus))
    pred = ox.NamedNode(str(x.path)) if isinstance(x.path, URIRef) else None
    links: list[tuple[str, str]] = []
    for g in graphs:
        for q in p.store.quads_for_pattern(focus, pred, None, g.node):
            if isinstance(q.object, ox.NamedNode) and q.predicate.value != str(RDF.type) \
                    and q.object != focus and (q.predicate.value, q.object.value) not in links:
                links.append((q.predicate.value, q.object.value))
    r = Renderer(p)
    sources: dict[str, tuple[TurtleSource, str] | None] = {}
    panes: list[dict] = []
    for via, obj in links:
        if len(panes) >= _LINKED_MAX:
            break
        node = ox.NamedNode(obj)
        for g in graphs:
            if next(iter(p.store.quads_for_pattern(node, None, None, g.node)), None) is None:
                continue  # not described in this graph: do not parse its file
            if g.iri not in sources:
                sources[g.iri] = _source(p, g.iri)
            src = sources[g.iri]
            blocks = src[0].blocks_for(obj) if src else []
            if blocks:
                pane = _pane(src[0], src[1], g.iri, blocks[0], [])
                pane["via"] = r.qname(via) or via
                pane["subject"] = r.qname(obj) or obj
                pane["used"] = _query_uses(x.query, via)
                panes.append(pane)
                break
    return sorted(panes, key=lambda x: (not x["used"], x["file"], x["first_line"]))


def _query_uses(query: str | None, iri: str) -> bool:
    """The query names the predicate, in full or as prefix:local (whatever prefix the shape declares)."""
    if not query:
        return False
    local = re.split(r"[#/]", iri)[-1]
    return f"<{iri}>" in query or bool(local and re.search(r"[A-Za-z0-9_-]*:" + re.escape(local) + r"(?![\w-])", query))


# ----------------------------------------------------------------------------- export
def report_turtle(p: Project, rep: Report) -> str:
    g = rep.graph
    for prefix, ns in p.prefixes().items():
        g.bind(prefix, ns, override=False, replace=False)
    g.bind("sh", str(SH), override=True)
    return g.serialize(format="turtle")


def report_text(p: Project, rep: Report, langs: list[str]) -> str:
    r = Renderer(p)
    def q(t):
        if isinstance(t, URIRef):
            return r.qname(str(t)) or f"<{t}>"
        if isinstance(t, Literal) and t.datatype is not None and str(t.datatype) == XSD_STRING:
            return f'"{t}"'
        return t.n3() if t is not None else "-"
    lines = [
        "SHACL validation report",
        f"pyshacl {pyshacl.__version__}, inference: {'owlrl (inferred graph included)' if rep.use_inferred else 'none'}",
        f"data graphs:   {', '.join(rep.data_graphs)}",
        f"shapes graphs: {', '.join(rep.shapes_graphs)}",
        f"conforms: {rep.conforms}",
        f"results: {len(rep.results)} ({', '.join(f'{n} {s.lower()}s' for s, n in Counter(x.severity for x in rep.results).items()) or 'none'}) "
        f"on {len({str(x.focus) for x in rep.results})} focus nodes",
    ]
    by_rule: dict[str, list[Result]] = {}
    for x in rep.results:
        by_rule.setdefault(x.rule, []).append(x)
    for rule, xs in by_rule.items():
        lines += ["", f"{rule}  ({len(xs)})"]
        for x in xs:
            comp = str(x.component).rsplit("#", 1)[-1] if x.component else "-"
            val = f" | value: {q(x.value)}" if x.value is not None else ""
            lines.append(f"  [{x.severity}] {q(x.focus)}  {path_text(r, rep.graph, x.path) or '-'} ({comp}){val}")
            for lang in langs:
                if lang in x.messages:
                    lines.append(f"      {x.messages[lang]}")
            if not any(lang in x.messages for lang in langs):
                for m in x.messages.values():
                    lines.append(f"      {m}")
    return "\n".join(lines) + "\n"
