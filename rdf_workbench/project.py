"""A project: a project.toml plus the files it lists, each loaded into one named graph.

Files on disk are the source of truth. The store is a cache built from them.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import pyoxigraph as ox

ROLES = ("ontology", "vocabulary", "data", "shapes")
INFERRED = "urn:workbench:inferred"
# The default graph of a query over several graphs: their RDF merge as a set. Oxigraph's own default graph
# over a list of graphs (and use_default_graph_as_union) is a multiset: a triple held by two graphs
# would be matched twice, so COUNT/SUM over it would be too high. Never saved, never listed.
MERGED = "urn:workbench:default"
XSD_STRING = "http://www.w3.org/2001/XMLSchema#string"

FORMATS = {
    ".ttl": ox.RdfFormat.TURTLE,
    ".nt": ox.RdfFormat.N_TRIPLES,
    ".n3": ox.RdfFormat.N3,
    ".rdf": ox.RdfFormat.RDF_XML,
    ".owl": ox.RdfFormat.RDF_XML,
    ".xml": ox.RdfFormat.RDF_XML,
}


class ProjectError(Exception):
    pass


def user_path(path: str | Path) -> Path:
    """A folder or file path typed by the user, made absolute; ProjectError if it cannot be a path at all."""
    try:
        return Path(path).expanduser().resolve()
    except (OSError, ValueError, RuntimeError) as e:  # e.g. an embedded NUL byte, a symlink loop
        raise ProjectError(f"Not a usable path: {path!r} ({e})") from e


def graph_iri_for(filename: str) -> str:
    """The default graph IRI for a file: urn:graph:<stem>, with characters an IRI cannot hold
    (spaces, #, ?, %, quotes, ...) replaced by '-'."""
    stem = Path(filename).stem
    clean = re.sub(r"[^\w.~-]+", "-", stem).strip("-")
    return f"urn:graph:{clean or 'graph'}"


def guess_role(filename: str) -> str:
    """A first guess from the file name; the user can change it in the Graphs tab."""
    n = filename.lower()
    if any(k in n for k in ("shape", "shacl", "constraint")):
        return "shapes"
    if any(k in n for k in ("vocab", "skos", "taxonom", "thesaur", "concept", "scheme", "codelist")):
        return "vocabulary"
    if any(k in n for k in ("ontology", "onto", "schema", "owl", "tbox", "model")) or n.endswith(".owl"):
        return "ontology"
    return "data"


@dataclass
class GraphSpec:
    iri: str
    file: str
    role: str
    enabled: bool = True
    # filled on load
    prefixes: dict[str, str] = field(default_factory=dict)
    triples: int = 0
    error: str | None = None
    # editing state
    base_text: str | None = None  # Turtle text the unedited store content came from (file or applied editor text)
    disk_sha: str | None = None   # hash of the file when it was read, to notice outside changes
    dirty: bool = False           # the store differs from the file on disk

    @property
    def node(self) -> ox.NamedNode:
        return ox.NamedNode(self.iri)

    @property
    def is_turtle(self) -> bool:
        return Path(self.file).suffix.lower() == ".ttl"


@dataclass
class Project:
    root: Path
    name: str
    display_lang: str
    graphs: list[GraphSpec]
    validation: dict
    reasoning: dict
    store: ox.Store = field(default_factory=ox.Store)
    version: int = 0  # bumped whenever store content or graph switches change
    # The store rewrites typed literals to canonical form ("14200000.00"^^xsd:decimal -> "14200000").
    # This maps (graph, subject, predicate, canonical literal) -> the literal as written in the file.
    original_literals: dict = field(default_factory=dict)
    # reasoning (M5): the inferred graph is rebuilt lazily when data or graph switches change
    reasoning_epoch: int = 0
    inference_stats: dict | None = None
    _inferred_key: tuple | None = None
    _merged_key: tuple | None = None

    @property
    def view_version(self) -> int:
        """Changes whenever what the views show changes (data, switches, or the reasoning toggle)."""
        return self.version + self.reasoning_epoch

    # ---------------------------------------------------------------- loading
    @classmethod
    def create(cls, folder: str | Path, name: str | None = None, add_files: bool = True) -> "Project":
        """Make a new project in folder (created if needed). With add_files, every RDF file directly in
        the folder becomes a graph, its role guessed from the file name (change it later in the Graphs tab)."""
        folder = user_path(folder)
        if folder.exists() and not folder.is_dir():
            raise ProjectError(f"{folder} is a file, not a folder")
        if (folder / "project.toml").exists():
            raise ProjectError(f"{folder} already has a project.toml; open it instead")
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise ProjectError(f"Cannot create {folder}: {e.strerror or e}") from e
        graphs = []
        if add_files:
            used = set()
            for f in sorted(folder.iterdir()):
                if f.is_file() and f.suffix.lower() in FORMATS and not f.name.startswith("."):
                    iri = graph_iri_for(f.name)
                    n = 2
                    while iri in used:
                        iri, n = f"{graph_iri_for(f.name)}-{n}", n + 1
                    used.add(iri)
                    graphs.append(GraphSpec(iri=iri, file=f.name, role=guess_role(f.name)))
        proj = cls(root=folder, name=name or folder.name, display_lang="en", graphs=graphs,
                   validation={"mode": "batch", "use_inferred": False}, reasoning={"enabled": False})
        proj.save_config()
        return cls.open(folder)

    @classmethod
    def open(cls, path: str | Path) -> "Project":
        path = user_path(path)
        toml_path = path / "project.toml" if path.is_dir() else path
        if not toml_path.is_file():
            raise ProjectError(f"No project.toml at {toml_path}")
        try:
            cfg = tomllib.loads(toml_path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
            raise ProjectError(f"{toml_path} is not valid TOML: {e}") from e
        except OSError as e:
            raise ProjectError(f"Cannot read {toml_path}: {e.strerror or e}") from e
        meta = cfg.get("project", {})
        graphs = []
        seen = set()
        entries = cfg.get("graph", [])
        if not isinstance(meta, dict) or not isinstance(entries, list) or not all(isinstance(g, dict) for g in entries):
            raise ProjectError(f"{toml_path}: [project] must be a table and graphs must be [[graph]] entries")
        for i, g in enumerate(entries, 1):
            missing = [k for k in ("iri", "file") if not isinstance(g.get(k), str) or not g[k]]
            if missing:
                raise ProjectError(f"{toml_path}: [[graph]] entry {i} has no {' or '.join(missing)}")
            role = g.get("role", "data")
            if role not in ROLES:
                raise ProjectError(f"Graph {g.get('iri')}: unknown role {role!r} (use one of {ROLES})")
            if g["iri"] in seen:
                raise ProjectError(f"Duplicate graph IRI {g['iri']}")
            seen.add(g["iri"])
            graphs.append(GraphSpec(iri=g["iri"], file=g["file"], role=role, enabled=g.get("enabled", True)))
        proj = cls(
            root=toml_path.parent.resolve(),
            name=meta.get("name", toml_path.parent.name),
            display_lang=meta.get("display_lang", "en"),
            graphs=graphs,
            validation=cfg.get("validation", {"mode": "batch", "use_inferred": False}),
            reasoning=cfg.get("reasoning", {"enabled": False}),
        )
        proj.reload()
        return proj

    def reload(self) -> None:
        self.store = ox.Store()
        self.original_literals = {}
        self._inferred_key = None
        self._merged_key = None
        for g in self.graphs:
            self._load_graph(g)
        self.version += 1

    def path_of(self, g: GraphSpec) -> Path:
        return self.root / g.file  # an absolute g.file stays absolute

    def _load_graph(self, g: GraphSpec) -> None:
        path = self.path_of(g)
        fmt = FORMATS.get(path.suffix.lower())
        g.error = None
        g.triples = 0
        g.dirty = False
        g.base_text = None
        if fmt is None:
            g.error = f"Unsupported file type {path.suffix}"
            return
        try:
            data = path.read_bytes()
            parser = ox.parse(input=data, format=fmt, base_iri=path.resolve().as_uri())
            quads = [ox.Quad(q.subject, q.predicate, q.object, g.node) for q in parser]
            g.prefixes = dict(parser.prefixes) if fmt != ox.RdfFormat.N_TRIPLES else {}
        except (OSError, SyntaxError, ValueError) as e:
            g.error = str(e)
            return
        g.disk_sha = hashlib.sha256(data).hexdigest()
        if g.is_turtle:
            g.base_text = data.decode("utf-8")
        self.store.extend(quads)
        g.triples = len(quads)
        self._index_original_literals(quads)

    def _unload_graph(self, g: GraphSpec) -> None:
        try:
            node = g.node
        except ValueError:  # an invalid IRI (e.g. hand-edited project.toml): nothing was ever loaded
            return
        if self.store.contains_named_graph(node):
            self.store.remove_graph(node)
        for k in [k for k in self.original_literals if k[0] == node]:
            del self.original_literals[k]

    def _index_original_literals(self, quads: list[ox.Quad]) -> None:
        """Remember typed literals whose stored (canonical) form differs from the file's text."""
        typed = [q for q in quads if isinstance(q.object, ox.Literal) and not q.object.language
                 and q.object.datatype.value != XSD_STRING]
        if not typed:
            return
        probe = ox.Store()  # round-trip through a scratch store to learn each canonical form
        pred = ox.NamedNode("urn:workbench:probe")
        probe.extend(ox.Quad(ox.NamedNode(f"urn:workbench:probe:{i}"), pred, q.object) for i, q in enumerate(typed))
        for pq in probe:
            q = typed[int(pq.subject.value.rsplit(":", 1)[1])]
            if pq.object.value != q.object.value:
                self.original_literals[(q.graph_name, q.subject, q.predicate, pq.object)] = q.object

    def as_written(self, q: ox.Quad):
        """The object of a stored quad as written in the source file."""
        if isinstance(q.object, ox.Literal) and self.original_literals:
            return self.original_literals.get((q.graph_name, q.subject, q.predicate, q.object), q.object)
        return q.object

    # ---------------------------------------------------------------- editing
    def triples_of(self, g: GraphSpec) -> list[tuple]:
        """The graph's triples with literals as written."""
        return [(q.subject, q.predicate, self.as_written(q)) for q in self.store.quads_for_pattern(None, None, None, g.node)]

    def _touch(self, g: GraphSpec) -> None:
        g.dirty = True
        g.triples = sum(1 for _ in self.store.quads_for_pattern(None, None, None, g.node))
        self.version += 1

    def has_triple(self, g: GraphSpec, s, p, o) -> bool:
        """(s p o) is in the graph; o may be given as written ("1.0" and "1.00"^^xsd:decimal are the same term)."""
        return any(q.object == o or self.as_written(q) == o or q.object == _canonical_or_self(o)
                   for q in self.store.quads_for_pattern(s, p, None, g.node))

    def add_triple(self, g: GraphSpec, s, p, o) -> bool:
        """Add (s p o). Returns False if the graph already holds it (possibly written differently):
        then nothing changes and the file keeps its own lexical form."""
        if self.has_triple(g, s, p, o):
            return False
        q = ox.Quad(s, p, o, g.node)
        self.store.add(q)
        if isinstance(o, ox.Literal) and not o.language and o.datatype.value != XSD_STRING:
            canon = _canonical(o)
            if canon.value != o.value:
                self.original_literals[(g.node, s, p, canon)] = o
        self._touch(g)
        return True

    def remove_triple(self, g: GraphSpec, s, p, o) -> int:
        """Remove (s p o); o may be given as written. A removed blank node loses its whole subtree."""
        removed = 0
        canon = _canonical_or_self(o)
        for q in list(self.store.quads_for_pattern(s, p, None, g.node)):
            if q.object == o or self.as_written(q) == o or q.object == canon:
                self.store.remove(q)
                self.original_literals.pop((g.node, q.subject, q.predicate, q.object), None)
                removed += 1
                if isinstance(q.object, ox.BlankNode):
                    self._remove_orphan_bnode(g, q.object)
        if removed:
            self._touch(g)
        return removed

    def _remove_orphan_bnode(self, g: GraphSpec, b: ox.BlankNode) -> None:
        if any(True for _ in self.store.quads_for_pattern(None, None, b, g.node)):
            return  # still referenced
        for q in list(self.store.quads_for_pattern(b, None, None, g.node)):
            self.store.remove(q)
            self.original_literals.pop((g.node, q.subject, q.predicate, q.object), None)
            if isinstance(q.object, ox.BlankNode):
                self._remove_orphan_bnode(g, q.object)

    def remove_subject(self, g: GraphSpec, s) -> int:
        quads = list(self.store.quads_for_pattern(s, None, None, g.node))
        for q in quads:
            self.remove_triple(g, q.subject, q.predicate, q.object)
        return len(quads)

    def replace_graph_text(self, g: GraphSpec, text: str) -> None:
        """Apply edited Turtle (shapes editor): the text becomes the new base for saving."""
        path = self.path_of(g)
        quads = [ox.Quad(q.subject, q.predicate, q.object, g.node)
                 for q in ox.parse(input=text.encode("utf-8"), format=ox.RdfFormat.TURTLE,
                                   base_iri=path.resolve().as_uri())]  # raises SyntaxError
        self._unload_graph(g)
        self.store.extend(quads)
        self._index_original_literals(quads)
        g.prefixes = _prefixes_of(text)
        g.base_text = text
        self._touch(g)

    def disk_changed(self, g: GraphSpec) -> bool:
        try:
            return hashlib.sha256(self.path_of(g).read_bytes()).hexdigest() != g.disk_sha
        except OSError:
            return True

    def write_file(self, g: GraphSpec, text: str) -> Path | None:
        """Write the file atomically, keeping the previous version as <file>.bak."""
        path = self.path_of(g)
        bak = None
        if path.exists():
            bak = path.with_name(path.name + ".bak")
            shutil.copy2(path, bak)
        tmp = path.with_name(f".{path.name}.tmp")
        data = text.encode("utf-8")
        tmp.write_bytes(data)  # bytes: line endings exactly as in text
        os.replace(tmp, path)
        g.disk_sha = hashlib.sha256(data).hexdigest()
        g.base_text = text if g.is_turtle else None
        g.dirty = False
        g.prefixes = _prefixes_of(text) if g.is_turtle else g.prefixes
        return bak

    def discard(self, g: GraphSpec) -> None:
        self._unload_graph(g)
        self._load_graph(g)
        self.version += 1

    def add_graph(self, iri: str, file: str, role: str, enabled: bool = True) -> GraphSpec:
        if role not in ROLES:
            raise ProjectError(f"Unknown role {role!r} (use one of {ROLES})")
        if any(g.iri == iri for g in self.graphs):
            raise ProjectError(f"A graph {iri} already exists")
        try:
            ox.NamedNode(iri)
        except ValueError:
            raise ProjectError(f"{iri!r} is not a valid graph IRI") from None
        g = GraphSpec(iri=iri, file=file, role=role, enabled=enabled)
        self._load_graph(g)
        if g.error:
            self._unload_graph(g)
            raise ProjectError(f"Could not load {file}: {g.error}")
        self.graphs.append(g)
        self.version += 1
        self.save_config()
        return g

    def remove_graph(self, iri: str) -> None:
        g = self.graph(iri)
        self._unload_graph(g)
        self.graphs.remove(g)
        self.version += 1
        self.save_config()

    def set_role(self, iri: str, role: str) -> None:
        if role not in ROLES:
            raise ProjectError(f"Unknown role {role!r}")
        self.graph(iri).role = role
        self.version += 1
        self.save_config()

    def relative_file(self, path: Path) -> str:
        path = path.resolve()
        try:
            return str(path.relative_to(self.root))
        except ValueError:
            return str(path)

    # ---------------------------------------------------------------- graphs
    def graph(self, iri: str) -> GraphSpec:
        for g in self.graphs:
            if g.iri == iri:
                return g
        raise ProjectError(f"No graph {iri}")

    def enabled(self, roles: tuple[str, ...] | None = None) -> list[GraphSpec]:
        return [g for g in self.graphs if g.enabled and not g.error and (roles is None or g.role in roles)]

    def enabled_nodes(self, roles: tuple[str, ...] | None = None) -> list[ox.NamedNode]:
        """Graph nodes for browsing / querying. With roles=None and reasoning on, the inferred graph is included."""
        nodes = [g.node for g in self.enabled(roles)]
        if roles is None and self.reasoning.get("enabled"):
            self.ensure_inferred()
            nodes.append(ox.NamedNode(INFERRED))
        return nodes

    # ---------------------------------------------------------------- reasoning
    def ensure_inferred(self) -> None:
        from . import reasoning, shacl  # local: both import this module
        key = (self.version, tuple(g.iri for g in self.enabled()))
        if key == self._inferred_key:
            return
        source = [g.node for g in self.enabled() if g.role != "shapes"]
        triples, stats = reasoning.infer(shacl.rdflib_graph(self, source))
        self._drop_inferred()
        self.store.extend(reasoning.to_quads(triples))
        self.inference_stats = stats
        self._inferred_key = key

    def _drop_inferred(self) -> None:
        node = ox.NamedNode(INFERRED)
        if self.store.contains_named_graph(node):
            self.store.remove_graph(node)

    def set_reasoning(self, enabled: bool) -> None:
        if bool(self.reasoning.get("enabled")) == enabled:
            return  # no-op: don't make every view refetch
        self.reasoning["enabled"] = enabled
        if not enabled:
            self._drop_inferred()
            self._inferred_key = None
            self.inference_stats = None
        self.reasoning_epoch += 1
        self.save_config()

    def set_enabled(self, iri: str, enabled: bool) -> None:
        self.graph(iri).enabled = enabled
        self.version += 1
        self.save_config()

    def set_display_lang(self, lang: str) -> None:
        self.display_lang = lang
        self.save_config()

    # ---------------------------------------------------------------- prefixes
    def prefixes(self) -> dict[str, str]:
        """Merged prefix map. The first declaration of a prefix wins (graph order)."""
        merged: dict[str, str] = {}
        for g in self.graphs:
            for p, ns in g.prefixes.items():
                merged.setdefault(p, ns)
        return merged

    def prefix_conflicts(self) -> list[dict]:
        seen: dict[str, dict[str, list[str]]] = {}
        for g in self.graphs:
            for p, ns in g.prefixes.items():
                seen.setdefault(p, {}).setdefault(ns, []).append(g.iri)
        return [
            {"prefix": p, "namespaces": [{"ns": ns, "graphs": gs} for ns, gs in m.items()]}
            for p, m in seen.items()
            if len(m) > 1
        ]

    # ---------------------------------------------------------------- query
    def query(self, sparql: str, graphs: list[ox.NamedNode] | None = None):
        """Run SPARQL with the default graph = union of the given (default: enabled) graphs.

        The same graphs are also available as named graphs for GRAPH ?g { } patterns.
        """
        graphs = self.enabled_nodes() if graphs is None else graphs
        if not graphs:
            # an empty default graph: point at a graph name that holds nothing
            graphs = [ox.NamedNode("urn:workbench:empty")]
        default = graphs if len(graphs) == 1 else [self._merged(graphs)]
        return self.store.query(sparql, default_graph=default, named_graphs=graphs)

    def _merged(self, graphs: list[ox.NamedNode]) -> ox.NamedNode:
        """The set union of the given graphs, as the graph MERGED; rebuilt when data, switches or
        inferred triples change. Blank nodes keep their identity (each file's are its own already)."""
        node = ox.NamedNode(MERGED)
        names = tuple(g.value for g in graphs)
        key = (self.version, names, self._inferred_key if INFERRED in names else None)
        if key != self._merged_key:
            values = " ".join(f"<{n}>" for n in names)
            self.store.update(f"DROP SILENT GRAPH <{MERGED}> ; "
                              f"INSERT {{ GRAPH <{MERGED}> {{ ?s ?p ?o }} }} "
                              f"WHERE {{ VALUES ?g {{ {values} }} GRAPH ?g {{ ?s ?p ?o }} }}")
            self._merged_key = key
        return node

    # ---------------------------------------------------------------- config
    def save_config(self) -> None:
        """Write project.toml. This file belongs to the workbench, so it is rewritten whole,
        except for the comment lines at its top, which are kept."""
        path = self.root / "project.toml"
        header = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.startswith("#"):
                    break
                header.append(line)
        except OSError:
            pass
        lines = (header or ["# RDF Workbench project. Each [[graph]] is one file loaded into one named graph."]) + [
            "",
            "[project]",
            f"name = {_toml_str(self.name)}",
            f"display_lang = {_toml_str(self.display_lang)}",
        ]
        for g in self.graphs:
            lines += [
                "",
                "[[graph]]",
                f"iri = {_toml_str(g.iri)}",
                f"file = {_toml_str(g.file)}",
                f"role = {_toml_str(g.role)}",
                f"enabled = {'true' if g.enabled else 'false'}",
            ]
        for section, values in (("validation", self.validation), ("reasoning", self.reasoning)):
            lines += ["", f"[{section}]"]
            for k, v in values.items():
                lines.append(f"{k} = {_toml_val(v)}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _canonical(lit: ox.Literal) -> ox.Literal:
    probe = ox.Store()
    probe.add(ox.Quad(ox.NamedNode("urn:workbench:probe"), ox.NamedNode("urn:workbench:probe"), lit))
    return next(iter(probe)).object


def _canonical_or_self(t):
    if isinstance(t, ox.Literal) and not t.language:
        try:
            return _canonical(t)
        except (ValueError, TypeError):
            return t
    return t


def _prefixes_of(text: str) -> dict[str, str]:
    try:
        parser = ox.parse(input=text.encode("utf-8"), format=ox.RdfFormat.TURTLE)
        for _ in parser:
            pass
        return dict(parser.prefixes)
    except SyntaxError:
        return {}


def _toml_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return _toml_str(str(v))
