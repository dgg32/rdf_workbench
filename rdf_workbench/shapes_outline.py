"""Read-only outline of a SHACL shapes graph: NodeShape -> targets -> property paths -> constraints,
with sh:message per language. Built from Turtle text so the editor can refresh it while you type."""
from __future__ import annotations

import rdflib
from rdflib import RDF, RDFS, BNode, Literal, URIRef
from rdflib.collection import Collection
from rdflib.namespace import OWL, SH

from .turtle_source import TurtleSource

TARGETS = [SH.targetClass, SH.targetNode, SH.targetSubjectsOf, SH.targetObjectsOf, SH.target]
META = {SH.property, SH.message, SH.severity, SH.name, SH.description, SH.deactivated, SH.order, SH.group,
        SH.path, RDF.type, *TARGETS}
XSD = "http://www.w3.org/2001/XMLSchema#"


class _Fmt:
    def __init__(self, g: rdflib.Graph, prefixes: dict[str, str]):
        self.g = g
        self.ns = sorted(((ns, p) for p, ns in prefixes.items()), key=lambda x: -len(x[0]))

    def iri(self, v) -> str:
        v = str(v)
        for ns, p in self.ns:
            if v.startswith(ns) and "/" not in v[len(ns):] and "#" not in v[len(ns):]:
                return f"{p}:{v[len(ns):]}"
        return f"<{v}>"

    def term(self, t, depth: int = 0) -> str:
        if isinstance(t, URIRef):
            return self.iri(t)
        if isinstance(t, Literal):
            if t.language:
                return f'"{t}"@{t.language}'
            dt = str(t.datatype) if t.datatype else XSD + "string"
            if dt == XSD + "string":
                return f'"{t}"'
            if dt in (XSD + "integer", XSD + "decimal", XSD + "boolean"):
                return str(t)
            return f'"{t}"^^{self.iri(dt)}'
        if isinstance(t, BNode):
            if self.g.value(t, RDF.first) is not None or t == RDF.nil:
                try:
                    return "( " + " ".join(self.term(x, depth + 1) for x in Collection(self.g, t)) + " )"
                except Exception:  # malformed list
                    pass
            if depth > 4:
                return "[ … ]"
            pos = sorted(self.g.predicate_objects(t), key=lambda po: str(po[0]))
            return "[ " + " ; ".join(f"{self.iri(p)} {self.term(o, depth + 1)}" for p, o in pos) + " ]"
        return str(t)

    def path(self, p) -> str:
        if p is None:
            return "—"
        if isinstance(p, URIRef):
            return self.iri(p)
        g = self.g
        if (x := g.value(p, SH.inversePath)) is not None:
            return "^" + self.path(x)
        if (x := g.value(p, SH.alternativePath)) is not None:
            return "(" + " | ".join(self.path(i) for i in Collection(g, x)) + ")"
        for pred, suf in ((SH.zeroOrMorePath, "*"), (SH.oneOrMorePath, "+"), (SH.zeroOrOnePath, "?")):
            if (x := g.value(p, pred)) is not None:
                return self.path(x) + suf
        if g.value(p, RDF.first) is not None:
            return "/".join(self.path(i) for i in Collection(g, p))
        return self.term(p)


def _messages(g, node) -> dict[str, str]:
    out: dict[str, str] = {}
    for m in g.objects(node, SH.message):
        out.setdefault(getattr(m, "language", None) or "", str(m))
    return out


def _constraints(f: _Fmt, node) -> list[dict]:
    return [{"param": f.iri(p), "value": f.term(o)}
            for p, o in sorted(f.g.predicate_objects(node), key=lambda po: str(po[0]))
            if p not in META and str(p).startswith(str(SH))]


def _severity(g, node) -> str | None:
    s = g.value(node, SH.severity)
    return str(s).rsplit("#", 1)[-1] if s is not None else None


def outline(text: str, base: str | None = None) -> list[dict]:
    g = rdflib.Graph()
    g.parse(data=text, format="turtle", publicID=base)
    ts = TurtleSource(text, base=base)
    f = _Fmt(g, ts.prefixes)

    candidates = set(g.subjects(RDF.type, SH.NodeShape)) | set(g.subjects(RDF.type, SH.PropertyShape))
    for p in TARGETS + [SH.property]:
        candidates |= set(g.subjects(p, None))
    nested = {o for o in g.objects() if isinstance(o, BNode)}  # blank shapes inside others (sh:property, sh:or lists…)
    shapes = []
    for s in candidates:
        if isinstance(s, BNode) and s in nested:
            continue  # shown under its owner
        line = None
        if isinstance(s, URIRef):
            blocks = ts.blocks_for(str(s))
            line = ts.line_of(blocks[0].start) if blocks else None
        kind = "PropertyShape" if (s, RDF.type, SH.PropertyShape) in g or (s, SH.path, None) in g else "NodeShape"
        targets = [{"kind": f.iri(p).split(":", 1)[-1], "value": f.term(o)} for p in TARGETS for o in g.objects(s, p)]
        if (s, RDF.type, RDFS.Class) in g or (s, RDF.type, OWL.Class) in g:
            targets.append({"kind": "implicit class target", "value": f.term(s)})
        props = []
        for ps in g.objects(s, SH.property):
            props.append({
                "path": f.path(g.value(ps, SH.path)),
                "name": str(g.value(ps, SH.name)) if g.value(ps, SH.name) is not None else None,
                "severity": _severity(g, ps),
                "deactivated": str(g.value(ps, SH.deactivated)) == "true",
                "constraints": _constraints(f, ps),
                "messages": _messages(g, ps),
                "ref": f.term(ps) if isinstance(ps, URIRef) else None,
            })
        props.sort(key=lambda x: (x["path"]))
        shapes.append({
            "shape": f.term(s) if isinstance(s, URIRef) else "[ anonymous ]",
            "iri": str(s) if isinstance(s, URIRef) else None,
            "kind": kind,
            "line": line,
            "label": next((str(o) for o in g.objects(s, RDFS.label)), None),
            "targets": targets,
            "severity": _severity(g, s),
            "deactivated": str(g.value(s, SH.deactivated)) == "true",
            "path": f.path(g.value(s, SH.path)) if kind == "PropertyShape" else None,
            "constraints": _constraints(f, s),
            "messages": _messages(g, s),
            "properties": props,
        })
    shapes.sort(key=lambda x: (x["line"] or 10**9, x["shape"]))
    return shapes
