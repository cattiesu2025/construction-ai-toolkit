"""Word (.docx) compilation from the Federal Register of Legislation -> clauses.

Commonwealth drafting styles mark the structure, so no layout guessing is needed:

  ActHead1  Chapter 6—Construction work      | Schedule 3—High risk work licences ...
  ActHead2  Part 6.3—Duties of person conducting business ...
  ActHead3  Division 2—...
  ActHead4  Subdivision 1—...
  ActHead5  289  Meaning of construction work     <- one regulation = one clause
  subsection / paragraph / Definition / notetext / Penalty ...  <- its text
  tables (w:tbl)                                  <- rendered row by row, cells joined with " | "

Refs: regulation 289 -> "R289"; clause k of Schedule 3 -> "SCH3-k".
Front matter, tables of contents (TOC* styles) and the endnotes are skipped.
Chapters and schedules outside `include` are dropped (e.g. mines, major hazard
facilities, chemical classification tables are out of scope for building sites).
"""
from __future__ import annotations

import re
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from core_tools.regulations.parse import Clause

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_REG_HEAD = re.compile(r"^(?P<num>\d{1,3}[A-Z]{0,2})\s+(?P<title>\S.*)$")
_CHAPTER = re.compile(r"^Chapter\s+(?P<id>\d{1,2}[A-Z]?)\b")
_SCHEDULE = re.compile(r"^Schedule\s+(?P<id>\d{1,2}[A-Z]?)\b")
_SKIP_STYLES = ("TOC", "Header", "ENote", "ENotes")
# Boilerplate note after most offence provisions; repeated hundreds of times, says nothing
# about the duty itself and would dominate keyword and vector matches.
_BOILERPLATE = re.compile(r"^Note:\s*Section 12F of the Act provides that strict liability")
REG_REF = r"R\d{1,3}[A-Z]{0,2}"
# "regulation 289", "reg. 289", "r 289", "r.419" in a question -> R289
QUERY_REF = re.compile(r"\b(?:regulation|reg\.?|r\.?)\s*(\d{1,3}[A-Z]{0,2})\b", re.IGNORECASE)


def _text(el: ET.Element) -> str:
    parts: list[str] = []
    for node in el.iter():
        if node.tag == _W + "t":
            parts.append(node.text or "")
        elif node.tag in (_W + "tab", _W + "br"):
            parts.append(" ")
        elif node.tag == _W + "noBreakHyphen":
            parts.append("-")                     # "fitting-out", "asbestos-related"
    return re.sub(r"\s+", " ", "".join(parts)).strip()


def _style(p: ET.Element) -> str:
    st = p.find(f"{_W}pPr/{_W}pStyle")
    return st.get(_W + "val") if st is not None else ""


def _table_lines(tbl: ET.Element) -> list[str]:
    lines = []
    for row in tbl.iter(_W + "tr"):
        cells = [" ".join(t for t in (_text(p) for p in tc.iter(_W + "p")) if t)
                 for tc in row.iter(_W + "tc")]
        cells = [c for c in cells if c]
        if cells:
            lines.append(" | ".join(cells))
    return lines


def _blocks(docx: Path):
    """(style, text) for body paragraphs and ("Table", line) for table rows, in order."""
    with zipfile.ZipFile(docx) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(_W + "body")
    for el in body:
        if el.tag == _W + "p":
            yield _style(el), _text(el)
        elif el.tag == _W + "tbl":
            for line in _table_lines(el):
                yield "Table", line


def parse_docx(docx: Path, include: set[str] | None = None) -> list[Clause]:
    """include: chapter/schedule ids to keep, e.g. {"1", "3", "6", "8", "S3"}; None = all."""
    clauses: list[Clause] = []
    chapter = part = division = subdivision = ""
    unit: str | None = None       # "6" for Chapter 6, "S3" for Schedule 3
    started = False
    current: Clause | None = None

    for style, text in _blocks(docx):
        if style.startswith("ENotesHeading"):
            break                                  # endnotes: amendment history, not law
        if style == "ActHead1":
            started = True
            chapter, part, division, subdivision, current = text, "", "", "", None
            m = _CHAPTER.match(text) or _SCHEDULE.match(text)
            unit = (("S" if text.startswith("Schedule") else "") + m["id"]) if m else None
            continue
        if not started or not text or style.startswith(_SKIP_STYLES):
            continue
        if include is not None and unit not in include:
            current = None
            continue
        if style == "ActHead2":
            part, division, subdivision, current = text, "", "", None
            continue
        if style == "ActHead3":
            division, subdivision, current = text, "", None
            continue
        if style == "ActHead4":
            subdivision, current = text, None
            continue
        if style == "ActHead5" and (m := _REG_HEAD.match(text)):
            ref = (f"SCH{unit[1:]}-{m['num']}" if unit and unit.startswith("S") else f"R{m['num']}")
            current = Clause(ref=ref, heading=m["title"].strip(), section=chapter,
                             part=" > ".join(x for x in (part, division, subdivision) if x))
            clauses.append(current)
            continue
        if _BOILERPLATE.match(text):
            continue
        if current is None and unit and unit.startswith("S") and not part:
            # schedule body before its first numbered clause (usually its main table)
            current = Clause(ref=f"SCH{unit[1:]}", heading=chapter.split("—", 1)[-1].strip(),
                             section=chapter)
            clauses.append(current)
        if current is not None:
            current.lines.append(text)
    return [c for c in clauses if len(c.text) >= 20]


def refs_in_query(query: str) -> list[str]:
    return [f"R{m.group(1).upper()}" for m in QUERY_REF.finditer(query)]
