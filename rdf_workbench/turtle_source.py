"""Turtle source scanner: splits a .ttl file into top-level statements with exact character spans.

It is not a full parser (pyoxigraph does the parsing). It only knows enough Turtle to find where each
statement starts and ends, which subject it describes, and where nested [ ... ] blocks are. That lets the
UI show the source text of a shape or a resource, and lets the save writer (M4) patch only changed blocks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import urljoin

_WS = re.compile(r"\s+")
_WORD_END = re.compile(r"""[\s<>"'#\[\](),;]""")
_LOCAL_ESC = re.compile(r"\\([_~.\-!$&'()*+,;=/?#@%])")


@dataclass
class Token:
    kind: str  # iri | string | word | punct | comment
    text: str
    start: int
    end: int


@dataclass
class Statement:
    kind: str  # directive | triples
    start: int  # first character of the statement (excluding leading comments)
    end: int  # one past the terminating '.' (or the end of a SPARQL-style directive)
    tokens: list[Token] = field(default_factory=list)
    subject: str | None = None  # resolved IRI of the subject, None for [ ] subjects / directives
    prefixes: dict[str, str] = field(default_factory=dict)  # prefixes in force at this statement
    base: str | None = None  # base IRI in force at this statement
    header: str = ""  # text of the directives before this statement, to re-parse it alone
    lead_start: int = 0  # start of the comments / blank lines directly above (they belong to the block)


def tokenize(text: str) -> list[Token]:
    toks: list[Token] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c.isspace():
            i = _WS.match(text, i).end()
            continue
        if c == "#":
            j = text.find("\n", i)
            j = n if j < 0 else j
            toks.append(Token("comment", text[i:j], i, j))
            i = j
            continue
        if c == "<":
            j = text.find(">", i)
            j = n - 1 if j < 0 else j
            toks.append(Token("iri", text[i:j + 1], i, j + 1))
            i = j + 1
            continue
        if c in "\"'":
            q3 = text[i:i + 3]
            if q3 in ('"""', "'''"):
                j = i + 3
                while j < n and text[j:j + 3] != q3:
                    j += 2 if text[j] == "\\" else 1
                j = min(n, j + 3)
            else:
                j = i + 1
                while j < n and text[j] != c and text[j] != "\n":
                    j += 2 if text[j] == "\\" else 1
                j = min(n, j + 1)
            toks.append(Token("string", text[i:j], i, j))
            i = j
            continue
        if c in "[](),;":
            toks.append(Token("punct", c, i, i + 1))
            i += 1
            continue
        # a word: prefixed name, keyword, number, @lang, ^^datatype, '.'
        m = _WORD_END.search(text, i + 1)
        j = n if m is None else m.start()
        word = text[i:j]
        # a trailing '.' ends the statement unless the word is a number like "1." (not valid Turtle anyway)
        if word == ".":
            toks.append(Token("punct", ".", i, j))
        elif word.endswith(".") and not _is_number(word):
            k = j - 1
            while k > i and text[k - 1] == ".":
                k -= 1
            toks.append(Token("word", text[i:k], i, k))
            for d in range(k, j):
                toks.append(Token("punct", ".", d, d + 1))
        else:
            toks.append(Token("word", word, i, j))
        i = j
    return toks


_NUMBER = re.compile(r"[+-]?(\d+\.\d+([eE][+-]?\d+)?|\.\d+([eE][+-]?\d+)?|\d+[eE][+-]?\d+|\d+)")


def _is_number(w: str) -> bool:
    """Turtle INTEGER / DECIMAL / DOUBLE. "1." is not a number: it is INTEGER 1 followed by the terminator."""
    return bool(_NUMBER.fullmatch(w))


class TurtleSource:
    def __init__(self, text: str, base: str | None = None):
        self.text = text
        self.base = base
        self.prefixes: dict[str, str] = {}
        self.statements: list[Statement] = []
        self._split()

    # ---------------------------------------------------------------- splitting
    def _split(self) -> None:
        toks = tokenize(self.text)
        cur: list[Token] = []
        depth = 0
        prev_end = 0
        for t in toks:
            if t.kind == "comment" and not cur:
                continue
            if t.kind != "comment":
                cur.append(t)
            if t.kind == "punct" and t.text in "[(":
                depth += 1
            elif t.kind == "punct" and t.text in "])":
                depth = max(0, depth - 1)
            first = cur[0].text if cur else ""
            sparql_directive = first.upper() in ("PREFIX", "BASE") and not first.startswith("@")
            done = (t.kind == "punct" and t.text == "." and depth == 0) or (
                sparql_directive and t.kind == "iri")
            if done:
                st = self._make(cur, prev_end)
                self.statements.append(st)
                prev_end = st.end
                cur = []
        if cur:  # unterminated trailing statement
            self.statements.append(self._make(cur, prev_end))

    def _make(self, toks: list[Token], prev_end: int) -> Statement:
        first = toks[0]
        st = Statement(kind="triples", start=first.start, end=toks[-1].end, tokens=toks)
        st.lead_start = self._lead_start(prev_end, first.start)
        low = first.text.lower()
        if low in ("@prefix", "prefix") and len(toks) >= 3:
            st.kind = "directive"
            name = toks[1].text[:-1] if toks[1].text.endswith(":") else toks[1].text
            self.prefixes[name] = self._iri_text(toks[2].text)
        elif low in ("@base", "base") and len(toks) >= 2:
            st.kind = "directive"
            self.base = self._iri_text(toks[1].text)
        else:
            st.subject = self.resolve(first)
        st.prefixes = dict(self.prefixes)
        st.base = self.base
        st.header = "".join(self.text[d.start:d.end] + "\n" for d in self.statements if d.kind == "directive")
        return st

    def _lead_start(self, prev_end: int, start: int) -> int:
        """Comments and blank lines between two statements belong to the next one,
        except for the rest of the previous statement's last line."""
        nl = self.text.find("\n", prev_end, start)
        return start if nl < 0 else nl + 1

    def _iri_text(self, t: str, base: str | None = None) -> str:
        base = self.base if base is None else base
        iri = t[1:-1] if t.startswith("<") else t
        return urljoin(base, iri) if base and not re.match(r"^[a-zA-Z][\w+.-]*:", iri) else iri

    # ---------------------------------------------------------------- resolving
    def resolve(self, tok: Token, st: Statement | None = None) -> str | None:
        """The IRI a token denotes, or None for anything else. st: the statement it is in, whose prefixes and
        base apply (default: those in force at the end of the file)."""
        prefixes = self.prefixes if st is None else st.prefixes
        if tok.kind == "iri":
            return self._iri_text(tok.text, None if st is None else st.base)
        if tok.kind == "word":
            if tok.text == "a":
                return "http://www.w3.org/1999/02/22-rdf-syntax-ns#type"
            if ":" in tok.text and not tok.text.startswith(("@", "^^", "_:")) and not _is_number(tok.text):
                pfx, local = tok.text.split(":", 1)
                if pfx in prefixes:
                    return prefixes[pfx] + _LOCAL_ESC.sub(r"\1", local)
        return None

    def blocks_for(self, subject: str) -> list[Statement]:
        return [s for s in self.statements if s.subject == subject]

    # ---------------------------------------------------------------- spans inside a statement
    def runs(self, st: Statement) -> list[tuple[str | None, int, int]]:
        """All top-level 'predicate objects' runs of a statement: (predicate IRI, start, end)."""
        out = []
        toks = st.tokens
        depth = 0
        expect_pred = False
        for i, t in enumerate(toks):
            if i == 0:
                expect_pred = True
                continue
            if t.kind == "punct" and t.text in "[(":
                depth += 1
            elif t.kind == "punct" and t.text in "])":
                depth -= 1
            elif depth == 0 and t.kind == "punct" and t.text == ";":
                expect_pred = True
                continue
            if depth == 0 and expect_pred and t.kind in ("iri", "word"):
                expect_pred = False
                out.append((self.resolve(t, st), t.start, self._run_end(toks, i)))
        return out

    def predicate_spans(self, st: Statement, predicate: str) -> list[tuple[int, int]]:
        """Character spans of 'predicate objects' runs at the top level of the statement."""
        return [(a, b) for p, a, b in self.runs(st) if p == predicate]

    def _run_end(self, toks: list[Token], i: int) -> int:
        depth = 0
        end = toks[i].end
        for t in toks[i + 1:]:
            if t.kind == "punct" and t.text in "[(":
                depth += 1
            elif t.kind == "punct" and t.text in "])":
                if depth == 0:
                    break
                depth -= 1
            elif depth == 0 and t.kind == "punct" and t.text in ";.":
                break
            end = t.end
        return end

    def bracket_spans_with(self, st: Statement, predicate: str, value: str) -> list[tuple[int, int]]:
        """Spans of [ ... ] blocks in the statement that contain 'predicate value' directly,
        e.g. the property shape with sh:path ex:aboutBrand."""
        toks = st.tokens
        out = []
        stack: list[int] = []
        hits: dict[int, bool] = {}
        for i, t in enumerate(toks):
            if t.kind == "punct" and t.text == "[":
                stack.append(i)
            elif t.kind == "punct" and t.text == "]" and stack:
                open_i = stack.pop()
                if hits.pop(open_i, False):
                    out.append((toks[open_i].start, t.end))
            elif (stack and self.resolve(t, st) == predicate and i + 1 < len(toks)
                  and self.resolve(toks[i + 1], st) == value):
                hits[stack[-1]] = True
        return out

    def line_of(self, pos: int) -> int:
        return self.text.count("\n", 0, pos) + 1
