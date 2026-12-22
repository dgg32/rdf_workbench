"""Editing, saving, importing and the shapes editor (M4)."""
from __future__ import annotations

import difflib
import re
from pathlib import Path
from typing import Literal

import pyoxigraph as ox
from fastapi import HTTPException
from pydantic import BaseModel

from . import shacl, writer
from .project import FORMATS, GraphSpec, Project, ProjectError, ROLES, graph_iri_for
from .shapes_outline import outline

_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")


# ----------------------------------------------------------------------------- request models
class TermIn(BaseModel):
    t: Literal["iri", "lit", "bnode"]
    v: str | None = None
    id: str | None = None
    lang: str | None = None
    dt: str | None = None  # QName or IRI


class EditOp(BaseModel):
    op: Literal["add", "remove"]
    s: TermIn
    p: TermIn
    o: TermIn


class EditReq(BaseModel):
    graph: str
    ops: list[EditOp]


class DeleteResourceReq(BaseModel):
    graph: str
    iri: str


class SaveReq(BaseModel):
    iri: str
    rewrite: bool = False          # explicit full rewrite (comments lost)
    decision: Literal["accept"] | None = None  # validate-on-save: save anyway
    force: bool = False            # overwrite a file that changed on disk


class IriReq(BaseModel):
    iri: str


class RoleReq(BaseModel):
    iri: str
    role: str


class TextReq(BaseModel):
    iri: str | None = None
    text: str


class ImportReq(BaseModel):
    path: str
    role: str
    iri: str | None = None
    enabled: bool = True
    decision: Literal["accept"] | None = None


# ----------------------------------------------------------------------------- term parsing
def expand(p: Project, v: str) -> str:
    v = v.strip()
    if v.startswith("_:"):
        raise ValueError(f"'{v}' is a blank node label, not an IRI; give the resource an IRI or a QName")
    if v.startswith("<") and v.endswith(">"):
        return v[1:-1]
    if ":" in v:
        prefix, local = v.split(":", 1)
        prefixes = p.prefixes()
        if prefix in prefixes:
            return prefixes[prefix] + local
        if _SCHEME.match(v) and ("//" in v or prefix.lower() in ("urn", "mailto", "tag", "did")):
            return v
        raise ValueError(f"Unknown prefix '{prefix}:'. Declare it in a file, or write the full IRI in <…> "
                         f"(needed for IRI schemes other than http(s), urn, mailto, tag and did)")
    raise ValueError(f"'{v}' is not an IRI or a QName")


def to_term(p: Project, t: TermIn):
    try:
        if t.t == "iri":
            return ox.NamedNode(expand(p, t.v or ""))
        if t.t == "bnode":
            return ox.BlankNode(t.id)
        if t.lang:
            return ox.Literal(t.v or "", language=t.lang)
        return ox.Literal(t.v or "", datatype=ox.NamedNode(expand(p, t.dt)) if t.dt else None)
    except ValueError as e:
        raise HTTPException(400, str(e))


def syntax_error_json(e: SyntaxError) -> dict:
    line, col = getattr(e, "lineno", None) or 1, getattr(e, "offset", None) or 1
    end_line, end_col = getattr(e, "end_lineno", None) or line, getattr(e, "end_offset", None) or col + 1
    msg = str(e.args[0]) if e.args else str(e)
    msg = re.sub(r"^Parser error (at|between) [^:]*:\s*", "", msg)  # the position is reported separately
    return {"line": line, "col": col, "end_line": end_line, "end_col": end_col, "message": msg}


# ----------------------------------------------------------------------------- routes
def register(app, state, proj, project_info, lang_report):
    def graph(iri: str) -> GraphSpec:
        try:
            return proj().graph(iri)
        except ProjectError as e:
            raise HTTPException(404, str(e))

    def gate(p: Project, before: dict, after: dict | None, decision) -> dict | None:
        """Validate-on-save: compare the state without and with the change.
        Returns a decision request if the change adds SHACL results and the user hasn't accepted."""
        if p.validation.get("mode") != "on-save" or not p.enabled_nodes(("shapes",)):
            return None
        use_inf = bool(p.validation.get("use_inferred"))
        rep_before = shacl.validate(p, use_inf, before)
        rep_after = shacl.validate(p, use_inf, after)
        new = shacl.new_results(rep_before, rep_after)
        if not new or decision == "accept":
            return None
        ids = {x.id for x in new}
        js = shacl.report_json(p, rep_after)
        return {"needs_decision": True, "new_results": [r for r in js["results"] if r["id"] in ids],
                "total_before": len(rep_before.results), "total_after": len(rep_after.results)}

    def revalidate_if_on_save(p: Project):
        if p.validation.get("mode") == "on-save" and p.enabled_nodes(("shapes",)):
            state.report = shacl.validate(p, bool(p.validation.get("use_inferred")))
            return shacl.report_json(p, state.report)
        return None

    # --------------------------------------------------------------- triple edits
    @app.post("/api/edit")
    def edit(req: EditReq):
        p = proj()
        g = graph(req.graph)
        ops = [(op.op, to_term(p, op.s), to_term(p, op.p), to_term(p, op.o)) for op in req.ops]
        for kind, s, pr, o in ops:
            if not isinstance(pr, ox.NamedNode):
                raise HTTPException(400, "The predicate must be an IRI")
            if isinstance(s, ox.Literal):
                raise HTTPException(400, "The subject cannot be a literal")
        # walk the batch on paper first, so it is applied completely or not at all; a remove may
        # match the graph as it was or a value added earlier in the same batch
        added, removed = set(), set()
        for kind, s, pr, o in ops:
            key = (s, pr, o)
            if kind == "add":
                added.add(key)
                removed.discard(key)
            else:
                if key in removed or (key not in added and not p.has_triple(g, s, pr, o)):
                    raise HTTPException(409, "A value to remove is not in the graph (it may have changed); "
                                             "nothing was applied")
                added.discard(key)
                removed.add(key)
        for kind, s, pr, o in ops:
            if kind == "add":
                p.add_triple(g, s, pr, o)
            else:
                p.remove_triple(g, s, pr, o)
        return project_info()

    @app.post("/api/resource/delete")
    def delete_resource(req: DeleteResourceReq):
        p = proj()
        g = graph(req.graph)
        n = p.remove_subject(g, ox.NamedNode(req.iri))
        incoming = sum(1 for g in p.graphs for _ in p.store.quads_for_pattern(None, None, ox.NamedNode(req.iri), g.node))
        return {"removed": n, "incoming_left": incoming, "project": project_info()}

    @app.post("/api/resource/check-iri")
    def check_iri(req: TextReq):
        p = proj()
        try:
            iri = expand(p, req.text)
            ox.NamedNode(iri)
        except ValueError as e:
            raise HTTPException(400, str(e))
        used = any(True for g in p.enabled_nodes() for _ in p.store.quads_for_pattern(ox.NamedNode(iri), None, None, g))
        return {"iri": iri, "exists": used}

    # --------------------------------------------------------------- saving
    def build_save(p: Project, g: GraphSpec, rewrite: bool):
        if g.error:
            raise HTTPException(409, f"{g.file} could not be loaded ({g.error}). Fix the file on disk and use "
                                     "Reload from disk; there is nothing to save.")
        current = p.triples_of(g)
        path = p.path_of(g)
        disk_text = path.read_bytes().decode("utf-8") if path.exists() else ""  # no newline translation
        warnings: list[str] = []
        counts = {}
        if g.is_turtle and not rewrite:
            try:
                plan = writer.plan_save(g.base_text or disk_text, current, base=path.resolve().as_uri())
            except writer.SaveError as e:
                raise HTTPException(422, str(e))
            new_text = plan.new_text
            warnings = plan.warnings
            counts = {"changed": plan.changed_subjects, "added": plan.added_subjects, "removed": plan.removed_subjects}
            mode = "patch"
        elif g.is_turtle:
            new_text = writer.full_rewrite(current, g.prefixes)
            warnings = ["Whole-file rewrite: every comment is removed and subjects are re-ordered."]
            mode = "rewrite"
        else:
            fmt = FORMATS[path.suffix.lower()]
            new_text = ox.serialize([ox.Triple(s, pr, o) for s, pr, o in current], format=fmt,
                                    prefixes=g.prefixes or None).decode("utf-8")
            warnings = [f"{path.suffix} files are rewritten as a whole (comments, if any, are lost)."]
            mode = "rewrite"
        diff = "".join(difflib.unified_diff(disk_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                            fromfile=f"{g.file} (on disk)", tofile=f"{g.file} (to be saved)", n=2))
        return new_text, {"mode": mode, "diff": diff, "warnings": warnings, "counts": counts,
                          "external_change": p.disk_changed(g), "unchanged": new_text == disk_text}

    @app.get("/api/graphs/save-preview")
    def save_preview(iri: str, rewrite: bool = False):
        p = proj()
        _, info = build_save(p, graph(iri), rewrite)
        return info

    @app.post("/api/graphs/save")
    def save(req: SaveReq):
        p = proj()
        g = graph(req.iri)
        new_text, info = build_save(p, g, req.rewrite)
        if info["external_change"] and not req.force:
            raise HTTPException(409, f"{g.file} changed on disk since it was loaded. Reload it, or save with overwrite.")
        disk = None
        path = p.path_of(g)
        if path.exists() and g.enabled and g.role in ROLES:
            try:
                disk = [(q.subject, q.predicate, q.object) for q in ox.parse(
                    path=str(path), format=FORMATS[path.suffix.lower()], base_iri=path.resolve().as_uri())]
            except SyntaxError:
                disk = None
        if disk is not None:
            decision = gate(p, {g.iri: (g.role, disk)}, None, req.decision)
            if decision:
                return decision
        bak = p.write_file(g, new_text)
        p.version += 1
        return {"saved": True, "backup": str(bak) if bak else None, "info": info,
                "report": revalidate_if_on_save(p), "project": project_info()}

    @app.post("/api/graphs/discard")
    def discard(req: IriReq):
        proj().discard(graph(req.iri))
        return project_info()

    # --------------------------------------------------------------- graphs
    @app.post("/api/graphs/import")
    def import_graph(req: ImportReq):
        p = proj()
        path = Path(req.path).expanduser()
        if not path.is_absolute():
            path = p.root / path
        if not path.is_file():
            raise HTTPException(400, f"No file at {path}")
        fmt = FORMATS.get(path.suffix.lower())
        if fmt is None:
            raise HTTPException(400, f"Unsupported file type {path.suffix} (use {', '.join(sorted(FORMATS))})")
        if req.role not in ROLES:
            raise HTTPException(400, f"Unknown role {req.role}")
        iri = (req.iri or "").strip() or graph_iri_for(path.name)
        try:
            ox.NamedNode(iri)
        except ValueError:
            raise HTTPException(400, f"{iri!r} is not a valid graph IRI (no spaces, #, ? or quotes), "
                                     f"for example {graph_iri_for(path.name)}")
        if any(g.iri == iri for g in p.graphs):
            raise HTTPException(400, f"A graph {iri} already exists; choose another graph IRI")
        try:
            triples = [(q.subject, q.predicate, q.object)
                       for q in ox.parse(path=str(path), format=fmt, base_iri=path.resolve().as_uri())]
        except SyntaxError as e:
            raise HTTPException(400, {"message": f"{path.name} does not parse", "error": syntax_error_json(e)})
        if req.enabled:
            decision = gate(p, {iri: None}, {iri: (req.role, triples)}, req.decision)
            if decision:
                return {**decision, "iri": iri, "triples": len(triples)}
        try:
            p.add_graph(iri, p.relative_file(path), req.role, req.enabled)
        except ProjectError as e:
            raise HTTPException(400, str(e))
        return {"imported": iri, "report": revalidate_if_on_save(p), "project": project_info()}

    @app.post("/api/graphs/remove")
    def remove_graph(req: IriReq):
        g = graph(req.iri)
        if g.dirty:
            raise HTTPException(409, "This graph has unsaved changes. Save or discard them first.")
        proj().remove_graph(req.iri)
        return project_info()

    @app.post("/api/graphs/role")
    def set_role(req: RoleReq):
        try:
            proj().set_role(req.iri, req.role)
        except ProjectError as e:
            raise HTTPException(400, str(e))
        return project_info()

    # --------------------------------------------------------------- shapes editor
    @app.get("/api/graphs/text")
    def graph_text(iri: str):
        p = proj()
        g = graph(iri)
        if not g.is_turtle:
            raise HTTPException(400, "Only Turtle files can be edited as text")
        if g.dirty:
            new_text, _ = build_save(p, g, False)
        else:
            new_text = g.base_text or ""
        return {"iri": iri, "file": g.file, "text": new_text, "dirty": g.dirty}

    @app.post("/api/turtle/check")
    def check(req: TextReq):
        p = proj()
        base = p.path_of(graph(req.iri)).resolve().as_uri() if req.iri else None
        try:
            for _ in ox.parse(input=req.text.encode("utf-8"), format=ox.RdfFormat.TURTLE, base_iri=base):
                pass
        except SyntaxError as e:
            return {"ok": False, "error": syntax_error_json(e)}
        try:
            return {"ok": True, "outline": outline(req.text, base)}
        except Exception as e:  # rdflib disagreeing with oxigraph should not break the editor
            return {"ok": True, "outline": None, "outline_error": str(e)}

    @app.post("/api/graphs/apply-text")
    def apply_text(req: TextReq):
        p = proj()
        g = graph(req.iri)
        try:
            p.replace_graph_text(g, req.text)
        except SyntaxError as e:
            raise HTTPException(400, {"message": "Turtle does not parse", "error": syntax_error_json(e)})
        return project_info()
