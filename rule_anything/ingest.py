"""Read any policy source and pull out its normative clauses.

A *clause* is one sentence or bullet that obliges or forbids something
("Never force-push to main.", "退款超过 500 元必须人工复核"). Every clause gets a
stable id, its document and line, and a strength (``hard`` for must/never,
``soft`` for should). ``gate`` later requires each clause to be covered by a
rule or waived with a reason, so nothing in the policy is silently dropped.

Supported sources: Markdown / text / reStructuredText, HTML, PDF (with
``pypdf``), DOCX (with ``python-docx``), JSON / YAML (OpenAPI specs, tool
schemas, MCP manifests: every ``description``/``summary``/``x-policy`` string),
and agent instruction files (AGENTS.md, CLAUDE.md, .cursorrules, ...).
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import Iterable, Iterator

import yaml

HARD = re.compile(
    r"\b(must|must not|mustn't|never|always|shall|shall not|do not|don't|does not|may not|"
    r"cannot|can't|not allowed|forbidden|prohibited|require|requires|required|"
    r"only|before (?:every|each|any)|at most|no more than|at least|under no circumstances|"
    r"refuse|reject|not permitted|"
    r"needs?\b[^.;\n]{0,40}\b(?:approval|sign-?off|confirmation)|"
    r"(?:approval|sign-?off|confirmation) (?:is|are) (?:needed|required))\b"
    r"|需要[^。；\n]{0,15}(?:批准|审批|同意|确认)|须(?:经)?[^。；\n]{0,10}(?:批准|审批)|"
    r"必须|不得|禁止|严禁|不要|不能|不可|不允许|务必|只能|只允许|仅限|至少|最多|不超过|须经|需经",
    re.IGNORECASE,
)
SOFT = re.compile(r"\b(should|should not|shouldn't|avoid|prefer|recommended)\b|应当|应该|尽量|避免|建议", re.I)

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".rst", ".mdc", ".cursorrules", ""}
STRUCT_SUFFIXES = {".json", ".yaml", ".yml"}
POLICY_KEYS = {"description", "summary", "x-policy", "x-rules", "policy", "rules", "instructions", "notes"}


@dataclass
class Clause:
    id: str
    doc: str
    line: int
    text: str
    strength: str  # hard | soft

    def to_dict(self) -> dict:
        return asdict(self)


def clause_id(doc: str, text: str) -> str:
    norm = re.sub(r"\s+", " ", text.strip().lower())
    return "c-" + hashlib.sha1(f"{doc}\x00{norm}".encode()).hexdigest()[:8]


def normalize(text: str) -> str:
    """Whitespace- and markup-insensitive form used to verify quotes."""
    t = re.sub(r"[`*_>#|]+", " ", text)
    return re.sub(r"\s+", " ", t).strip().lower()


# --------------------------------------------------------------------------- readers


class _HTMLText(HTMLParser):
    BLOCK = {"p", "li", "br", "div", "h1", "h2", "h3", "h4", "h5", "h6", "tr", "section", "dd", "dt", "pre"}

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self._skip += 1
        if tag in self.BLOCK:
            self.parts.append("\n")
        if tag == "li":
            self.parts.append("- ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self._skip -= 1
        if tag in self.BLOCK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def read_lines(path: Path) -> list[tuple[int, str]]:
    """Return ``(line_number, text)`` pairs for any supported document."""
    suf = path.suffix.lower()
    if suf in (".html", ".htm"):
        p = _HTMLText()
        p.feed(path.read_text(encoding="utf-8", errors="replace"))
        text = re.sub(r"[ \t]+", " ", "".join(p.parts))
        return [(i, ln) for i, ln in enumerate(text.splitlines(), 1)]
    if suf == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("reading PDF needs `pip install rule-anything[pdf]`") from e
        out: list[tuple[int, str]] = []
        n = 0
        for page in PdfReader(str(path)).pages:
            for ln in (page.extract_text() or "").splitlines():
                n += 1
                out.append((n, ln))
        return out
    if suf == ".docx":
        try:
            import docx  # type: ignore
        except ImportError as e:  # pragma: no cover
            raise RuntimeError("reading DOCX needs `pip install python-docx`") from e
        return [(i, p.text) for i, p in enumerate(docx.Document(str(path)).paragraphs, 1)]
    return list(enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1))


def _struct_strings(node, pointer: str = "") -> Iterator[tuple[str, str]]:
    if isinstance(node, dict):
        for k, v in node.items():
            p = f"{pointer}/{k}"
            if k in POLICY_KEYS and isinstance(v, str):
                yield p, v
            elif k in POLICY_KEYS and isinstance(v, list) and all(isinstance(x, str) for x in v):
                for i, x in enumerate(v):
                    yield f"{p}/{i}", x
            else:
                yield from _struct_strings(v, p)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _struct_strings(v, f"{pointer}/{i}")


# --------------------------------------------------------------------------- splitting

_SENT = re.compile(r"(?<=[.!?。！？])\s+|(?<=[。！？])")
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)]|\[[ xX]\])\s+")


def _units(lines: list[tuple[int, str]]) -> Iterator[tuple[int, str]]:
    """Bullets stay whole; paragraphs are split into sentences."""
    para: list[tuple[int, str]] = []
    in_code = False

    def flush():
        if not para:
            return
        start = para[0][0]
        text = " ".join(t.strip() for _, t in para)
        for s in _SENT.split(text):
            if s.strip():
                yield start, s.strip()
        para.clear()

    for n, raw in lines:
        if raw.strip().startswith("```"):
            in_code = not in_code
            yield from flush()
            continue
        if in_code:
            continue
        if not raw.strip() or raw.lstrip().startswith("#") or set(raw.strip()) <= set("-=|: "):
            yield from flush()
            continue
        if _BULLET.match(raw):
            yield from flush()
            para.append((n, _BULLET.sub("", raw)))
            continue
        if para and raw.startswith(("  ", "\t")) and not raw.strip().startswith("|"):
            para.append((n, raw))  # continuation of a bullet
            continue
        if raw.strip().startswith("|"):  # table row: each cell can hold a clause
            yield from flush()
            for cell in raw.strip().strip("|").split("|"):
                if cell.strip():
                    yield n, cell.strip()
            continue
        para.append((n, raw))
    yield from flush()


def strength(text: str) -> str | None:
    if HARD.search(text):
        return "hard"
    if SOFT.search(text):
        return "soft"
    return None


def extract(path: Path, root: Path | None = None) -> list[Clause]:
    doc = str(path.relative_to(root)) if root and path.is_relative_to(root) else str(path)
    suf = path.suffix.lower()
    out: list[Clause] = []
    seen: set[str] = set()

    def add(line: int, text: str) -> None:
        text = re.sub(r"\s+", " ", text).strip().strip("*_ ")
        cjk = re.search(r"[\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af]", text)
        if len(text) < (4 if cjk else 8) or len(text) > 600:
            return
        s = strength(text)
        if s is None:
            return
        cid = clause_id(doc, text)
        if cid not in seen:
            seen.add(cid)
            out.append(Clause(cid, doc, line, text, s))

    if suf in STRUCT_SUFFIXES:
        raw = path.read_text(encoding="utf-8")
        data = json.loads(raw) if suf == ".json" else yaml.safe_load(raw)
        for pointer, s in _struct_strings(data):
            line = _find_line(raw, s)
            for _, unit in _units(list(enumerate(s.splitlines(), line))):
                add(line, unit)
        return out
    raw = path.read_text(encoding="utf-8", errors="replace") if suf in (".html", ".htm") else None
    for n, unit in _units(read_lines(path)):
        if raw is not None:  # report the line in the HTML file, not in its extracted text
            n = _find_line(raw, unit[:30]) if unit[:30] in raw else n
        add(n, unit)
    return out


def _find_line(raw: str, s: str) -> int:
    head = s.strip().splitlines()[0][:40] if s.strip() else ""
    idx = raw.find(head) if head else -1
    return raw.count("\n", 0, idx) + 1 if idx >= 0 else 1


def discover(paths: Iterable[str | Path]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            for f in sorted(p.rglob("*")):
                if f.is_file() and not any(part.startswith(".") for part in f.relative_to(p).parts[:-1]):
                    if f.suffix.lower() in TEXT_SUFFIXES | STRUCT_SUFFIXES | {".html", ".htm", ".pdf", ".docx"}:
                        out.append(f)
        elif p.is_file():
            out.append(p)
        else:
            raise FileNotFoundError(p)
    return out


def doc_text(path: Path) -> str:
    """Plain text of a source, used to check that rule quotes really appear in it."""
    if path.suffix.lower() in STRUCT_SUFFIXES:
        return path.read_text(encoding="utf-8")
    return "\n".join(t for _, t in read_lines(path))
