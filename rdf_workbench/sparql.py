"""SPARQL tab: run read-only queries over a chosen set of named graphs, export CSV."""
from __future__ import annotations

import csv
import io
import time
from pathlib import Path

import pyoxigraph as ox

from .project import INFERRED, Project
from .view import Renderer

DEFAULT_LIMIT = 5000  # rows sent to the UI; CSV export has no limit


class QueryError(Exception):
    pass


def scope_nodes(p: Project, graphs: list[str] | None) -> list[ox.NamedNode]:
    """None = all enabled graphs. Otherwise the listed graphs (must be loaded)."""
    if graphs is None:
        return p.enabled_nodes()
    known = {g.iri for g in p.graphs if not g.error}
    if p.reasoning.get("enabled"):
        p.ensure_inferred()
        known.add(INFERRED)
    unknown = [g for g in graphs if g not in known]
    if unknown:
        raise QueryError(f"Unknown graph(s): {', '.join(unknown)}")
    return [ox.NamedNode(g) for g in graphs]


def run(p: Project, query: str, graphs: list[str] | None = None, limit: int = DEFAULT_LIMIT,
        lang: str | None = None) -> dict:
    nodes = scope_nodes(p, graphs)
    t0 = time.perf_counter()
    try:
        result = p.query(query, nodes)
    except SyntaxError as e:
        raise QueryError(f"Syntax error: {e}") from e
    except (OSError, ValueError) as e:
        raise QueryError(str(e)) from e
    r = Renderer(p, lang)
    out: dict
    if isinstance(result, ox.QuerySolutions):
        vars_ = [v.value for v in result.variables]
        rows, truncated = [], False
        for sol in result:
            if len(rows) >= limit:
                truncated = True
                break
            rows.append([None if sol[v] is None else r.term(sol[v]) for v in vars_])
        out = {"type": "select", "vars": vars_, "rows": rows, "truncated": truncated}
    elif isinstance(result, ox.QueryBoolean):
        out = {"type": "ask", "boolean": bool(result)}
    else:  # CONSTRUCT / DESCRIBE
        rows, truncated = [], False
        for t in result:
            if len(rows) >= limit:
                truncated = True
                break
            rows.append([r.term(t.subject), r.term(t.predicate), r.term(t.object)])
        out = {"type": "graph", "vars": ["subject", "predicate", "object"], "rows": rows, "truncated": truncated}
    out["elapsed_ms"] = round((time.perf_counter() - t0) * 1000, 1)
    out["graphs"] = [n.value for n in nodes]
    return out


def to_csv(p: Project, query: str, graphs: list[str] | None = None, qnames: bool = False) -> str:
    """CSV with IRIs (or QNames) and literal lexical forms, like the SPARQL 1.1 CSV format."""
    nodes = scope_nodes(p, graphs)
    try:
        result = p.query(query, nodes)
    except SyntaxError as e:
        raise QueryError(f"Syntax error: {e}") from e
    r = Renderer(p) if qnames else None

    def cell(t) -> str:
        if t is None:
            return ""
        if isinstance(t, ox.NamedNode):
            return (r.qname(t.value) or t.value) if r else t.value
        if isinstance(t, ox.BlankNode):
            return "_:" + t.value
        return t.value

    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\r\n")
    if isinstance(result, ox.QuerySolutions):
        vars_ = [v.value for v in result.variables]
        w.writerow(vars_)
        for sol in result:
            w.writerow([cell(sol[v]) for v in vars_])
    elif isinstance(result, ox.QueryBoolean):
        w.writerow(["boolean"])
        w.writerow(["true" if bool(result) else "false"])
    else:
        w.writerow(["subject", "predicate", "object"])
        for t in result:
            w.writerow([cell(t.subject), cell(t.predicate), cell(t.object)])
    return buf.getvalue()


def stored_queries(p: Project) -> list[dict]:
    """*.rq files in the project folder (top level and queries/), read-only."""
    out = []
    for path in sorted(list(p.root.glob("*.rq")) + list(p.root.glob("queries/*.rq"))):
        out.append({"name": path.stem, "file": str(path.relative_to(p.root)), "text": path.read_text(encoding="utf-8")})
    return out


def default_query(p: Project) -> str:
    lines = [f"PREFIX {k}: <{v}>" for k, v in sorted(p.prefixes().items())]
    return "\n".join(lines) + "\n\nSELECT ?s ?p ?o\nWHERE {\n  ?s ?p ?o\n}\nLIMIT 100\n"
