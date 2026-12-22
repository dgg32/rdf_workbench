"""FastAPI app. Serves the JSON API under /api and the built SPA from web/dist."""
from __future__ import annotations

import asyncio
import os
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
from pydantic import BaseModel

from . import edit_api, schema, shacl, sparql, view
from .project import FORMATS, Project, ProjectError, graph_iri_for, guess_role, user_path

# Refuse any other Host header: a web page whose name is re-pointed to 127.0.0.1 (DNS rebinding) must not reach the API.
LOCAL_HOSTS = ["127.0.0.1", "localhost"]
WEB_DIST = Path(__file__).resolve().parent.parent / "web" / "dist"


class OpenReq(BaseModel):
    path: str


class PathsReq(BaseModel):
    paths: list[str]


class CreateReq(BaseModel):
    path: str
    name: str | None = None
    add_files: bool = True


class GraphToggle(BaseModel):
    enabled: bool


class LangReq(BaseModel):
    lang: str


class SparqlReq(BaseModel):
    query: str
    graphs: list[str] | None = None  # None = all enabled graphs
    limit: int = sparql.DEFAULT_LIMIT
    lang: str | None = None
    qnames: bool = False  # CSV only


class ReasoningReq(BaseModel):
    enabled: bool


class ShaclSettings(BaseModel):
    mode: str | None = None  # batch | on-save
    use_inferred: bool | None = None


class State:
    project: Project | None = None
    report: "shacl.Report | None" = None


def create_app(project_path: str | os.PathLike | None = None) -> FastAPI:
    app = FastAPI(title="RDF Workbench", docs_url="/api/docs", openapi_url="/api/openapi.json")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=LOCAL_HOSTS)
    state = State()
    api_lock = asyncio.Lock()

    @app.middleware("http")
    async def one_request_at_a_time(request, call_next):
        """The project (store, edit state, version counters) is shared mutable state and the sync
        endpoints run in a thread pool. This is a single-user tool, so simply serialise API calls."""
        if not request.url.path.startswith("/api/"):
            return await call_next(request)
        async with api_lock:
            return await call_next(request)
    if project_path:
        state.project = Project.open(project_path)

    def proj() -> Project:
        if state.project is None:
            raise HTTPException(409, "No project open")
        return state.project

    # ------------------------------------------------------------ project
    @app.post("/api/project/open")
    def open_project(req: OpenReq):
        try:
            state.project = Project.open(req.path)
            state.report = None
        except ProjectError as e:
            raise HTTPException(400, str(e))
        return project_info()

    @app.post("/api/project/create")
    def create_project(req: CreateReq):
        try:
            state.project = Project.create(req.path, req.name or None, req.add_files)
            state.report = None
        except ProjectError as e:
            raise HTTPException(400, str(e))
        return project_info()

    @app.post("/api/fs/projects")
    def projects_exist(req: PathsReq):
        """Which of these folders are (still) projects; used to prune the Recent list."""
        out = {}
        for path in req.paths[:50]:
            try:
                out[path] = (Path(path).expanduser() / "project.toml").is_file()
            except (OSError, ValueError):
                out[path] = False
        return out

    @app.get("/api/fs/list")
    def fs_list(path: str | None = None):
        """Folder browser for the Open / New project and Import dialogs (local, single user)."""
        try:
            base = user_path(path) if path else (state.project.root if state.project else Path.home())
        except ProjectError as e:
            raise HTTPException(400, str(e))
        asked = base
        try:
            while not base.is_dir() and base.parent != base:  # a file or a folder still to be created
                base = base.parent
            entries = sorted(base.iterdir(), key=lambda e: e.name.lower())
        except OSError as e:
            raise HTTPException(400, f"Cannot read {base}: {e.strerror or e}")
        dirs, rdf_files = [], []
        for e in entries:
            if e.name.startswith("."):
                continue
            try:
                if e.is_dir():
                    dirs.append({"name": e.name, "path": str(e), "is_project": (e / "project.toml").exists()})
                elif e.suffix.lower() in FORMATS:
                    rdf_files.append({"name": e.name, "path": str(e), "role": guess_role(e.name),
                                      "iri": graph_iri_for(e.name)})
            except OSError:
                continue
        return {"path": str(base), "asked": str(asked), "parent": str(base.parent) if base.parent != base else None,
                "is_project": (base / "project.toml").exists(), "dirs": dirs,
                "rdf_files": rdf_files, "home": str(Path.home())}

    @app.get("/api/project")
    def get_project():
        """The open project, or null when the app was started without one."""
        return project_info() if state.project is not None else None

    def project_info():
        p = proj()
        return {
            "name": p.name,
            "root": str(p.root),
            "display_lang": p.display_lang,
            "version": p.view_version,   # changes when anything shown changes
            "data_version": p.version,   # changes when data / graph switches change (SHACL staleness)
            "inference": p.inference_stats if p.reasoning.get("enabled") else None,
            "graphs": [
                {"iri": g.iri, "file": g.file, "role": g.role, "enabled": g.enabled,
                 "triples": g.triples, "error": g.error, "dirty": g.dirty, "turtle": g.is_turtle}
                for g in p.graphs
            ],
            "languages": languages(p),
            "validation": p.validation,
            "reasoning": p.reasoning,
        }

    @app.post("/api/project/reload")
    def reload_project():
        proj().reload()
        return project_info()

    @app.post("/api/graphs/toggle")
    def toggle_graph(iri: str, req: GraphToggle):
        try:
            proj().set_enabled(iri, req.enabled)
        except ProjectError as e:
            raise HTTPException(404, str(e))
        return project_info()

    @app.post("/api/project/display-lang")
    def set_lang(req: LangReq):
        proj().set_display_lang(req.lang)
        return project_info()

    @app.post("/api/reasoning")
    def set_reasoning(req: ReasoningReq):
        p = proj()
        p.set_reasoning(req.enabled)
        if req.enabled:
            p.ensure_inferred()
        return project_info()

    @app.get("/api/prefixes")
    def prefixes():
        p = proj()
        return {
            "merged": p.prefixes(),
            "per_graph": {g.iri: g.prefixes for g in p.graphs},
            "conflicts": p.prefix_conflicts(),
        }

    # ------------------------------------------------------------ trees
    @app.get("/api/tree/classes")
    def t_classes(lang: str | None = None):
        return view.class_tree(proj(), lang)

    @app.get("/api/tree/schemes")
    def t_schemes(lang: str | None = None):
        return view.schemes(proj(), lang)

    @app.get("/api/tree/concepts")
    def t_concepts(scheme: str | None = None, lang: str | None = None):
        return view.concept_tree(proj(), scheme or None, lang)

    @app.get("/api/tree/properties")
    def t_properties(lang: str | None = None):
        return view.property_tree(proj(), lang)

    @app.get("/api/tree/datatypes")
    def t_datatypes(lang: str | None = None):
        return view.datatypes(proj(), lang)

    @app.get("/api/tree/individuals")
    def t_individuals(cls: str = Query(...), lang: str | None = None):
        return view.individuals(proj(), cls, lang)

    @app.get("/api/tree/collections")
    def t_collections(lang: str | None = None):
        return view.collections(proj(), lang)

    @app.get("/api/schema")
    def schema_diagram(source: str = "data", lang: str | None = None):
        try:
            return schema.schema(proj(), source, lang)
        except ValueError as e:
            raise HTTPException(400, str(e))

    @app.get("/api/tree/shapes")
    def t_shapes(lang: str | None = None):
        return view.shapes(proj(), lang)

    @app.get("/api/resource")
    def resource(iri: str, lang: str | None = None):
        return view.resource(proj(), iri, lang)

    # ------------------------------------------------------------ SHACL
    def report() -> shacl.Report:
        if state.report is None:
            raise HTTPException(404, "No validation report yet")
        return state.report

    @app.post("/api/shacl/validate")
    def shacl_validate(lang: str | None = None):
        p = proj()
        if not p.enabled_nodes(("shapes",)):
            raise HTTPException(400, "No shapes graph is switched on. Mark a graph with role 'shapes' in the Graphs tab.")
        state.report = shacl.validate(p, use_inferred=bool(p.validation.get("use_inferred")))
        return shacl.report_json(p, state.report, lang)

    @app.get("/api/shacl/report")
    def shacl_report(lang: str | None = None):
        if state.report is None:
            return None
        return shacl.report_json(proj(), state.report, lang)

    @app.get("/api/shacl/result/{rid}")
    def shacl_result(rid: int):
        rep = report()
        if not 0 <= rid < len(rep.results):
            raise HTTPException(404, "No such result")
        return shacl.result_detail(proj(), rep, rid)

    @app.get("/api/shacl/report.ttl")
    def shacl_report_ttl():
        return Response(shacl.report_turtle(proj(), report()), media_type="text/turtle; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="validation-report.ttl"'})

    @app.get("/api/shacl/report.txt")
    def shacl_report_txt(langs: str = "en,ja"):
        text = shacl.report_text(proj(), report(), [l for l in langs.split(",") if l])
        return Response(text, media_type="text/plain; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="validation-report.txt"'})

    @app.post("/api/shacl/settings")
    def shacl_settings(req: ShaclSettings):
        p = proj()
        if req.mode is not None:
            if req.mode not in ("batch", "on-save"):
                raise HTTPException(400, "mode must be 'batch' or 'on-save'")
            p.validation["mode"] = req.mode
        if req.use_inferred is not None:
            p.validation["use_inferred"] = req.use_inferred
        p.save_config()
        return project_info()

    edit_api.register(app, state, proj, project_info, None)

    # ------------------------------------------------------------ SPARQL
    @app.post("/api/sparql")
    def run_sparql(req: SparqlReq):
        try:
            return sparql.run(proj(), req.query, req.graphs, req.limit, req.lang)
        except sparql.QueryError as e:
            raise HTTPException(400, str(e))

    @app.post("/api/sparql/csv")
    def sparql_csv(req: SparqlReq):
        try:
            text = sparql.to_csv(proj(), req.query, req.graphs, req.qnames)
        except sparql.QueryError as e:
            raise HTTPException(400, str(e))
        return Response(text, media_type="text/csv; charset=utf-8",
                        headers={"Content-Disposition": 'attachment; filename="results.csv"'})

    @app.get("/api/sparql/stored")
    def stored():
        p = proj()
        return {"default": sparql.default_query(p), "queries": sparql.stored_queries(p)}

    # ------------------------------------------------------------ SPA
    if WEB_DIST.exists():
        app.mount("/assets", StaticFiles(directory=WEB_DIST / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        def spa(path: str):
            if path.startswith("api/"):
                raise HTTPException(404)
            f = (WEB_DIST / path).resolve()  # "..", absolute paths and links must not leave web/dist
            if path and f.is_relative_to(WEB_DIST) and f.is_file():
                return FileResponse(f)
            return FileResponse(WEB_DIST / "index.html")

    return app


def languages(p: Project) -> list[str]:
    """Language tags used by labels, most frequent first."""
    q = view.PREFIXES_SPARQL + """
        SELECT ?lang (COUNT(*) AS ?n) WHERE {
          VALUES ?p { skos:prefLabel skos:altLabel rdfs:label }
          ?s ?p ?l BIND(LCASE(LANG(?l)) AS ?lang) FILTER(?lang != "")
        } GROUP BY ?lang ORDER BY DESC(?n)"""
    return [row["lang"].value for row in p.query(q)]
