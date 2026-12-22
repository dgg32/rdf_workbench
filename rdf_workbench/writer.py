"""Comment-preserving Turtle save.

rdflib / Oxigraph serializers rewrite the whole file: comments vanish, prefixes and subject order change.
This writer instead patches the original text:

  * unchanged subject blocks are kept byte for byte, comments included;
  * in a changed block, only the changed 'predicate objects' runs are re-rendered;
    unchanged runs (and the comments between them) stay as they were;
  * removed subjects lose their block, new subjects are appended at the end;
  * prefixes are never added or removed (an IRI without a declared prefix is written as <IRI>).

Every comment that has to go is reported. Before anything is written, the new text is parsed and
compared with the graph (literals as written); if they differ the save is refused.
"""
from __future__ import annotations

import difflib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field

import pyoxigraph as ox

from .turtle_source import Statement, TurtleSource, tokenize

RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
XSD = "http://www.w3.org/2001/XMLSchema#"
RDF_TYPE = RDF + "type"

_PN_LOCAL = re.compile(r"^[A-Za-z0-9_](?:[A-Za-z0-9_\-.]*[A-Za-z0-9_\-])?$|^$")
_INT = re.compile(r"^[+-]?\d+$")
_DEC = re.compile(r"^[+-]?\d*\.\d+$")
_DBL = re.compile(r"^[+-]?(\d+\.?\d*|\.\d+)[eE][+-]?\d+$")


class SaveError(Exception):
    pass


LAYOUT_MSG = ("This file's layout cannot be patched safely, so nothing was written. "
              "Use 'Rewrite whole file' (comments are lost) or simplify the file")


@dataclass
class SavePlan:
    old_text: str
    new_text: str
    warnings: list[str] = field(default_factory=list)
    changed_subjects: int = 0
    added_subjects: int = 0
    removed_subjects: int = 0

    @property
    def unchanged(self) -> bool:
        return self.old_text == self.new_text

    def diff(self, name: str) -> str:
        return "".join(difflib.unified_diff(
            self.old_text.splitlines(keepends=True), self.new_text.splitlines(keepends=True),
            fromfile=f"{name} (on disk)", tofile=f"{name} (to be saved)", n=2))


# ============================================================================= signatures
Triple = tuple  # (subject, predicate, object) pyoxigraph terms


def index(triples) -> dict:
    idx = defaultdict(list)
    for s, p, o in triples:
        idx[s].append((p, o))
    return idx


def term_sig(t, idx, seen=frozenset()):
    """Structural signature: blank nodes are compared by what they contain, not by their id."""
    if isinstance(t, ox.NamedNode):
        return ("I", t.value)
    if isinstance(t, ox.Literal):
        return ("L", t.value, t.language or "", "" if t.language else t.datatype.value)
    if isinstance(t, ox.BlankNode):
        if t in seen:
            return ("B", "cycle")
        seen = seen | {t}
        return ("B", tuple(sorted((p.value, term_sig(o, idx, seen)) for p, o in idx.get(t, []))))
    return ("?", str(t))


def desc_sig(s, idx) -> tuple:
    return tuple(sorted((p.value, term_sig(o, idx)) for p, o in idx.get(s, [])))


def graph_sig(triples) -> Counter:
    """Multiset of named-subject descriptions and top-level blank-node descriptions."""
    idx = index(triples)
    referenced = {o for _, _, o in triples if isinstance(o, ox.BlankNode)}
    out = Counter()
    for s in idx:
        if isinstance(s, ox.NamedNode):
            out[("S", s.value, desc_sig(s, idx))] += 1
        elif s not in referenced:
            out[("A", term_sig(s, idx))] += 1
    return out


def parse_triples(text: str, base: str | None = None) -> list[Triple]:
    return [(q.subject, q.predicate, q.object)
            for q in ox.parse(input=text.encode("utf-8"), format=ox.RdfFormat.TURTLE, base_iri=base)]


# ============================================================================= rendering
class Renderer:
    def __init__(self, prefixes: dict[str, str], idx: dict, indent: str = "    "):
        self.use_prefixes(prefixes)
        self.idx = idx
        self.indent = indent
        self.refcount = Counter(o for pos in idx.values() for _, o in pos if isinstance(o, ox.BlankNode))
        self.labelled: dict[ox.BlankNode, str] = {}
        self.unprefixed: set[str] = set()
        self.quote_typed = False  # write numbers / booleans as "1"^^xsd:integer instead of 1

    def use_prefixes(self, prefixes: dict[str, str]) -> None:
        self.ns = sorted(((ns, p) for p, ns in prefixes.items()), key=lambda x: -len(x[0]))

    def iri(self, v: str, predicate: bool = False) -> str:
        if predicate and v == RDF_TYPE:
            return "a"
        for ns, p in self.ns:
            if v.startswith(ns) and _PN_LOCAL.match(v[len(ns):]):
                return f"{p}:{v[len(ns):]}"
        self.unprefixed.add(v)
        return f"<{v}>"

    @staticmethod
    def quote(v: str) -> str:
        if "\n" in v:
            body = v.replace("\\", "\\\\").replace('"""', '\\"\\"\\"')
            if body.endswith('"'):
                body = body[:-1] + '\\"'
            return f'"""{body}"""'
        return '"' + v.replace("\\", "\\\\").replace('"', '\\"').replace("\r", "\\r").replace("\t", "\\t") + '"'

    def literal(self, lit: ox.Literal) -> str:
        if lit.language:
            return f"{self.quote(lit.value)}@{lit.language}"
        dt = lit.datatype.value
        v = lit.value
        if dt == XSD + "string":
            return self.quote(v)
        if self.quote_typed:
            return f"{self.quote(v)}^^{self.iri(dt)}"
        if (dt == XSD + "integer" and _INT.match(v)) or (dt == XSD + "decimal" and _DEC.match(v)) \
                or (dt == XSD + "double" and _DBL.match(v)) or (dt == XSD + "boolean" and v in ("true", "false")):
            return v
        return f"{self.quote(v)}^^{self.iri(dt)}"

    def rdf_list(self, b) -> list | None:
        items, seen = [], set()
        while not (isinstance(b, ox.NamedNode) and b.value == RDF + "nil"):
            if not isinstance(b, ox.BlankNode) or b in seen or self.refcount[b] > 1:
                return None
            seen.add(b)
            pos = self.idx.get(b, [])
            first = [o for p, o in pos if p.value == RDF + "first"]
            rest = [o for p, o in pos if p.value == RDF + "rest"]
            if len(pos) != 2 or len(first) != 1 or len(rest) != 1:
                return None
            items.append(first[0])
            b = rest[0]
        return items

    def obj(self, o, depth: int) -> str:
        if isinstance(o, ox.NamedNode):
            return self.iri(o.value)
        if isinstance(o, ox.Literal):
            return self.literal(o)
        if isinstance(o, ox.BlankNode):
            if self.refcount[o] > 1:  # shared blank node: needs a label and its own block
                return self.labelled.setdefault(o, f"_:b{len(self.labelled) + 1}")
            items = self.rdf_list(o)
            if items is not None:
                return "( " + " ".join(self.obj(i, depth + 1) for i in items) + " )" if items else "()"
            pos = self.idx.get(o, [])
            if not pos:
                return "[]"
            inner = self.indent * (depth + 1)
            runs = self.runs(pos, depth + 1)
            return "[\n" + inner + (" ;\n" + inner).join(runs) + "\n" + self.indent * depth + "]"
        raise SaveError(f"Cannot write term {o!r} in Turtle")

    def run(self, p, objs, depth: int) -> str:
        return self.iri(p.value, predicate=True) + " " + ", ".join(self.obj(o, depth) for o in objs)

    def runs(self, pos, depth: int, order: list[str] | None = None) -> list[str]:
        by_p: dict = {}
        for p, o in pos:
            by_p.setdefault(p, []).append(o)
        rank = {v: i for i, v in enumerate(order or [])}
        keys = sorted(by_p, key=lambda p: (p.value != RDF_TYPE, rank.get(p.value, len(rank)), self.iri(p.value)))
        return [self.run(p, by_p[p], depth) for p in keys]

    def block(self, subject_text: str, pos) -> str:
        runs = self.runs(pos, 1)
        return subject_text + " " + (" ;\n" + self.indent).join(runs) + " ."

    def labelled_blocks(self) -> list[str]:
        out, done = [], set()
        while len(done) < len(self.labelled):
            for b, label in list(self.labelled.items()):
                if b not in done:
                    done.add(b)
                    out.append(self.block(label, self.idx.get(b, [])))
        return out


# ============================================================================= the patcher
def plan_save(old_text: str, current: list[Triple], base: str | None = None) -> SavePlan:
    """Keep the file's line endings: work on LF text, convert back to CRLF at the end if the file uses it."""
    if "\r\n" in old_text:
        plan = _plan_save(old_text.replace("\r\n", "\n"), current, base)
        plan.old_text = old_text
        plan.new_text = plan.new_text.replace("\n", "\r\n")
        return plan
    return _plan_save(old_text, current, base)


def _plan_save(old_text: str, current: list[Triple], base: str | None = None) -> SavePlan:
    ts = TurtleSource(old_text, base=base)
    if any(t.kind == "word" and t.text.startswith("_:") for st in ts.statements for t in st.tokens):
        raise SaveError("This file uses labelled blank nodes (_:x). Comment-preserving save does not "
                        "support them yet; use 'Rewrite whole file' instead.")
    cur_idx = index(current)
    referenced = {o for _, _, o in current if isinstance(o, ox.BlankNode)}
    rend = Renderer(ts.prefixes, cur_idx, _detect_indent(old_text, ts))
    plan = SavePlan(old_text=old_text, new_text=old_text)
    edits: list[tuple[int, int, str]] = []  # (start, end, replacement) on old_text

    def parse_part(text: str, st: Statement) -> list[Triple]:
        """Re-read one statement (or part of it) with the directives in force at that statement."""
        try:
            return parse_triples(st.header + text, base)
        except SyntaxError as e:
            raise SaveError(f"{LAYOUT_MSG} (could not re-read the statement at line {ts.line_of(st.start)}: {e})") from e

    # top-level [ ... ] statements are matched by content
    cur_anon = Counter()
    anon_nodes = defaultdict(list)
    for s in cur_idx:
        if isinstance(s, ox.BlankNode) and s not in referenced:
            sig = term_sig(s, cur_idx)
            cur_anon[sig] += 1
            anon_nodes[sig].append(s)

    blocks_by_subject: dict[str, list[Statement]] = defaultdict(list)
    for st in ts.statements:
        if st.kind == "triples" and st.subject:
            blocks_by_subject[st.subject].append(st)

    for st in ts.statements:
        if st.kind != "triples":
            continue
        if st.subject is None:
            triples = parse_part(old_text[st.start:st.end], st)
            idx = index(triples)
            refd = {o for _, _, o in triples if isinstance(o, ox.BlankNode)}
            sigs = [term_sig(s, idx) for s in idx if isinstance(s, ox.BlankNode) and s not in refd]
            if all(cur_anon[sig] > 0 for sig in sigs):
                for sig in sigs:
                    cur_anon[sig] -= 1
            else:
                edits.append(_delete_block(old_text, st, plan, "anonymous statement"))
                plan.removed_subjects += 1
            continue

        s_iri = st.subject
        blocks = blocks_by_subject[s_iri]
        if st is not blocks[0]:
            continue  # handled with the first block
        node = ox.NamedNode(s_iri)
        orig_idx = index(t for b in blocks for t in parse_part(old_text[b.start:b.end], b))
        if desc_sig(node, orig_idx) == desc_sig(node, cur_idx):
            continue
        if node not in cur_idx:
            for b in blocks:
                edits.append(_delete_block(old_text, b, plan, b.tokens[0].text))
            plan.removed_subjects += 1
            continue
        plan.changed_subjects += 1
        if len(blocks) > 1:
            subj_text = st.tokens[0].text
            rend.use_prefixes(st.prefixes)
            edits.append((st.start, st.end, rend.block(subj_text, cur_idx[node])))
            rend.use_prefixes(ts.prefixes)
            for b in blocks[1:]:
                edits.append(_delete_block(old_text, b, plan, subj_text))
            plan.warnings.append(f"{subj_text} was described in {len(blocks)} statements; they were merged into one "
                                 f"(line {ts.line_of(st.start)}).")
            _warn_comments(old_text, st.start, st.end, plan, ts, f"inside {subj_text}")
            continue
        rend.use_prefixes(st.prefixes)  # render replaced runs with the prefixes in force at this block
        edits.extend(_patch_runs(old_text, ts, st, node, cur_idx, rend, parse_part, plan))
        rend.use_prefixes(ts.prefixes)

    # new named subjects, in a stable order, then new anonymous statements
    new_blocks = []
    for s in sorted((s for s in cur_idx if isinstance(s, ox.NamedNode) and s.value not in blocks_by_subject),
                    key=lambda n: n.value):
        new_blocks.append(rend.block(rend.iri(s.value), cur_idx[s]))
        plan.added_subjects += 1
    for sig, n in cur_anon.items():
        for b in anon_nodes[sig][:n]:
            new_blocks.append("[ " + (" ;\n" + rend.indent).join(rend.runs(cur_idx[b], 1)) + " ] .")
            plan.added_subjects += 1
    new_blocks += rend.labelled_blocks()

    text = _apply(old_text, edits)
    if new_blocks:
        text = text.rstrip("\n") + "\n\n" + "\n\n".join(new_blocks) + "\n"
    plan.new_text = text
    if rend.unprefixed:
        plan.warnings.append("No prefix declared for: " + ", ".join(sorted(rend.unprefixed)[:8])
                             + (" …" if len(rend.unprefixed) > 8 else "") + " (written as full IRIs; no prefix was added).")

    # safety net: the new text must parse back to exactly the current graph
    try:
        back = parse_triples(text, base)
    except SyntaxError as e:
        raise SaveError(f"{LAYOUT_MSG} (the patched text does not parse: {e}).") from e
    if graph_sig(back) != graph_sig(current):
        missing = graph_sig(current) - graph_sig(back)
        extra = graph_sig(back) - graph_sig(current)
        raise SaveError(f"{LAYOUT_MSG} (re-reading the patched text gives a different graph: "
                        f"{sum(missing.values())} descriptions missing, {sum(extra.values())} unexpected).")
    return plan


def full_rewrite(current: list[Triple], prefixes: dict[str, str], header_comment: str = "") -> str:
    """Explicit 'rewrite whole file' action: canonical layout, all comments lost."""
    idx = index(current)
    rend = Renderer(prefixes, idx)
    referenced = {o for _, _, o in current if isinstance(o, ox.BlankNode)}
    out = [header_comment] if header_comment else []
    out += [f"@prefix {p}: <{ns}> ." for p, ns in sorted(prefixes.items())]
    out.append("")
    for s in sorted((s for s in idx if isinstance(s, ox.NamedNode)), key=lambda n: n.value):
        out += [rend.block(rend.iri(s.value), idx[s]), ""]
    for s in idx:
        if isinstance(s, ox.BlankNode) and s not in referenced:
            out += ["[ " + (" ;\n" + rend.indent).join(rend.runs(idx[s], 1)) + " ] .", ""]
    out += rend.labelled_blocks()
    text = "\n".join(out).rstrip("\n") + "\n"
    if graph_sig(parse_triples(text)) != graph_sig(current):
        raise SaveError("Internal error: rewritten file does not match the graph. Nothing was written.")
    return text


# ============================================================================= helpers
def _detect_indent(text: str, ts: TurtleSource) -> str:
    for st in ts.statements:
        if st.kind == "triples":
            m = re.search(r"\n([ \t]+)\S", text[st.start:st.end])
            if m:
                return m.group(1)
    return "    "


def _apply(text: str, edits: list[tuple[int, int, str]]) -> str:
    out, pos = [], 0
    for a, b, rep in sorted(edits, key=lambda e: (e[0], e[1])):
        if a < pos:
            raise SaveError("Internal error: overlapping edits. Nothing was written.")
        out += [text[pos:a], rep]
        pos = b
    out.append(text[pos:])
    return "".join(out)


def _delete_block(text: str, st: Statement, plan: SavePlan, what: str) -> tuple[int, int, str]:
    start = st.lead_start
    end = st.end
    # also take the rest of the line and one following blank line
    nl = text.find("\n", end)
    end = len(text) if nl < 0 else nl + 1
    if text[end:end + 1] == "\n":
        end += 1
    lead = text[start:st.start]
    if "#" in lead or "#" in text[st.end:end]:
        plan.warnings.append(f"Comments above/at {what} (line {text.count(chr(10), 0, start) + 1}) are removed with it.")
    _warn_comments(text, st.start, st.end, plan, None, f"inside {what}")
    return (start, end, "")


def _warn_comments(text: str, a: int, b: int, plan: SavePlan, ts, where: str) -> None:
    comments = [t for t in tokenize(text[a:b]) if t.kind == "comment"]
    if comments:
        line = text.count("\n", 0, a + comments[0].start) + 1
        plan.warnings.append(f"{len(comments)} comment(s) {where} (from line {line}) are lost: "
                             + "; ".join(c.text.strip()[:60] for c in comments[:3]))


def _patch_runs(text, ts: TurtleSource, st: Statement, node, cur_idx, rend: Renderer, parse_part, plan):
    """Re-render only the predicate runs of one subject block that changed."""
    runs = ts.runs(st)  # [(predicate IRI, start, end)]
    subj_text = st.tokens[0].text
    orig_by_p: dict[str, Counter] = defaultdict(Counter)
    run_idx_by_p: dict[str, list[int]] = defaultdict(list)
    orig_objs_by_p: dict[str, list] = defaultdict(list)  # document order, for stable output
    for i, (pred, a, b) in enumerate(runs):
        part = parse_part(subj_text + " " + text[a:b] + " .", st)
        idx = index(part)
        for p, o in idx.get(node, []):
            orig_by_p[p.value][term_sig(o, idx)] += 1
            orig_objs_by_p[p.value].append(term_sig(o, idx))
        run_idx_by_p[pred].append(i)

    cur_by_p: dict[str, list] = defaultdict(list)
    for p, o in cur_idx[node]:
        cur_by_p[p.value].append(o)

    replacement: dict[int, str | None] = {}  # run index -> new text (None = delete)
    for pred, ids in run_idx_by_p.items():
        cur_objs = cur_by_p.get(pred, [])
        cur_count = Counter(term_sig(o, cur_idx) for o in cur_objs)
        if cur_count == orig_by_p[pred]:
            continue
        if not cur_objs:
            for i in ids:
                replacement[i] = None
            continue
        # keep the original order for values that stay, append new ones
        rank = {}
        for k, sig in enumerate(orig_objs_by_p[pred]):
            rank.setdefault(sig, k)
        ordered = sorted(cur_objs, key=lambda o: rank.get(term_sig(o, cur_idx), len(rank)))
        # keep the file's style: if the run wrote typed literals as "x"^^dt, do so again
        rend.quote_typed = any("^^" in text[runs[i][1]:runs[i][2]] for i in ids)
        replacement[ids[0]] = rend.run(ox.NamedNode(pred), ordered, 1)
        rend.quote_typed = False
        for i in ids[1:]:
            replacement[i] = None
        for i in ids:
            _warn_comments(text, runs[i][1], runs[i][2], plan, ts, f"inside {subj_text} {rend.iri(pred, True)}")

    new_preds = [p for p in cur_by_p if p not in run_idx_by_p]
    order = [p for p in [RDF_TYPE] if p in new_preds] + sorted((p for p in new_preds if p != RDF_TYPE),
                                                                key=lambda p: rend.iri(p, True))
    added = [rend.run(ox.NamedNode(p), cur_by_p[p], 1) for p in order]

    # rebuild the statement: subject, kept/replaced runs with their original separators, new runs, end
    pieces = [text[st.start:runs[0][1]]] if runs else [subj_text + " "]
    first_kept = True
    for i, (pred, a, b) in enumerate(runs):
        rep = replacement.get(i, text[a:b])
        sep = text[runs[i - 1][2]:a] if i > 0 else ""  # ';' plus the comments directly above run i
        if rep is None or first_kept:
            if "#" in sep:
                plan.warnings.append(f"Comment before {subj_text} {rend.iri(pred, True)} "
                                     f"(line {ts.line_of(a)}) is removed.")
        if rep is None:
            continue
        if not first_kept:
            pieces.append(sep)
        pieces.append(rep)
        first_kept = False
    for run in added:
        pieces.append((" ;\n" + rend.indent) if not first_kept else "")
        pieces.append(run)
        first_kept = False
    last_end = runs[-1][2] if runs else st.start
    pieces.append(text[last_end:st.end])
    return [(st.start, st.end, "".join(pieces))]
