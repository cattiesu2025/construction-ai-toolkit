"""PDF -> clauses for NCC 2022.

NCC 2022 numbers every provision as <Section letter><Part number><type><n>:
C3D3 is Section C, Part C3, Deemed-to-Satisfy clause 3. Types: G governing,
O objective, F functional statement, P performance requirement, V verification
method, D deemed-to-satisfy. Specifications number clauses S<spec>C<n> (S5C2).

The parser walks the extracted text line by line:
  * "Section C Fire resistance"        -> current section
  * "Part C3 Protection of openings"   -> current part
  * "Specification 5 Fire-resisting construction" -> current specification
  * "C3D3 Fire doors"                  -> starts a clause; following lines are its text
Page furniture (running headers/footers, page numbers) and table-of-contents
lines (dot leaders) are removed first. A clause ref printed more than once (table
of contents, cross-reference at line start) keeps the occurrence with the most text.

Parsing quality depends on the PDF's text layer; check with
`import-regulations parse --sample 10` before loading.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

CLAUSE_REF = r"(?:[A-J]\d{1,2}[GOFPVD]\d{1,2}|S\d{1,2}C\d{1,2})"
_CLAUSE_HEAD = re.compile(rf"^(?P<ref>{CLAUSE_REF})\s+(?P<heading>[A-Z(][^\n]{{1,150}})$")
_PART_HEAD = re.compile(r"^Part\s+(?P<ref>[A-J]\d{1,2})\s+(?P<title>\S.{1,150})$")
_SECTION_HEAD = re.compile(r"^Section\s+(?P<ref>[A-J])\s+(?P<title>\S.{1,150})$")
_SPEC_HEAD = re.compile(r"^Specification\s+(?P<num>\d{1,2})\s+(?P<title>\S.{1,150})$")
_DOT_LEADER = re.compile(r"\.{4,}\s*\d+\s*$")
_PAGE_NO = re.compile(r"^(?:Page\s+)?\d{1,4}$", re.IGNORECASE)
_MAX_HEADING_WORDS = 16


@dataclass
class Clause:
    ref: str
    heading: str
    section: str = ""
    part: str = ""
    lines: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(self.lines).strip()

    @property
    def path(self) -> str:
        return " > ".join(p for p in (self.section, self.part) if p)


def extract_pages(pdf_path: Path) -> list[str]:
    from pypdf import PdfReader
    return [page.extract_text() or "" for page in PdfReader(str(pdf_path)).pages]


def _clean(line: str) -> str:
    return re.sub(r"\s+", " ", line).strip()


def strip_page_furniture(pages: list[str], min_share: float = 0.3) -> list[list[str]]:
    """Lines per page with running headers/footers, page numbers and TOC lines removed.

    A header/footer is a line that recurs on at least `min_share` of pages.
    """
    page_lines = [[_clean(l) for l in p.splitlines()] for p in pages]
    page_lines = [[l for l in lines if l] for lines in page_lines]
    counts = Counter(l for lines in page_lines for l in set(lines))
    threshold = max(3, int(len(pages) * min_share))
    furniture = {l for l, n in counts.items() if n >= threshold}
    return [
        [l for l in lines if l not in furniture and not _PAGE_NO.match(l) and not _DOT_LEADER.search(l)]
        for lines in page_lines
    ]


def _is_heading(heading: str) -> bool:
    words = heading.split()
    return 0 < len(words) <= _MAX_HEADING_WORDS and not heading.rstrip().endswith((".", ",", ";", ":"))


def parse_lines(lines: list[str]) -> list[Clause]:
    section = part = ""
    clauses: list[Clause] = []
    current: Clause | None = None
    for line in lines:
        if m := _SECTION_HEAD.match(line):
            section, part, current = f"Section {m['ref']} {m['title']}", "", None
            continue
        if m := _PART_HEAD.match(line):
            part, current = f"Part {m['ref']} {m['title']}", None
            continue
        if m := _SPEC_HEAD.match(line):
            part, current = f"Specification {m['num']} {m['title']}", None
            continue
        m = _CLAUSE_HEAD.match(line)
        if m and _is_heading(m["heading"]):
            current = Clause(ref=m["ref"], heading=m["heading"].strip(), section=section, part=part)
            clauses.append(current)
            continue
        if current is not None:
            current.lines.append(line)
    return _dedupe(clauses)


def _dedupe(clauses: list[Clause]) -> list[Clause]:
    best: dict[str, Clause] = {}
    order: list[str] = []
    for c in clauses:
        if c.ref not in best:
            order.append(c.ref)
            best[c.ref] = c
        elif len(c.text) > len(best[c.ref].text):
            best[c.ref] = c
    return [best[r] for r in order if len(best[r].text) >= 20]


def parse_pdf(pdf_path: Path) -> list[Clause]:
    pages = strip_page_furniture(extract_pages(pdf_path))
    return parse_lines([l for page in pages for l in page])
