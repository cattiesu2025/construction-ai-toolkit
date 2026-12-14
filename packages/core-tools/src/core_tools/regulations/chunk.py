"""Clauses -> retrieval chunks.

One chunk per clause. A clause longer than MAX_TOKENS is split at its numbered
sub-clauses "(1)", "(2)", ... (packed greedily); a sub-clause that is still too
long is split at line (paragraph) boundaries, and only a single over-long line
falls back to word windows. Every chunk keeps the clause's id with a
part suffix (WHSR2011-R5-P2), so a citation still names the clause. ("-P" keeps
parts apart from refs that already end in a number, e.g. Schedule 3 clause SCH3-1.)

Each chunk carries a context header "document ref heading / section > part".
It goes into search_text (keyword search) and, by default, into the text that is
embedded, so a short clause such as "(1) Must be not less than 1 m" is still
findable by what it is about. The eval compares embedding with and without it.
"""
from __future__ import annotations

import re
from typing import Any

from core_tools.regulations.parse import Clause

MAX_TOKENS = 400
_SUBCLAUSE = re.compile(r"^\(\d{1,2}\)\s")


def estimate_tokens(text: str) -> int:
    """Rough token count (no tokenizer dependency): ~1.3 tokens per English word."""
    return int(len(text.split()) * 1.3) + 1


def _split_words(text: str, max_tokens: int) -> list[str]:
    words = text.split()
    size = max(1, int(max_tokens / 1.3))
    return [" ".join(words[i:i + size]) for i in range(0, len(words), size)]


def split_text(text: str, max_tokens: int = MAX_TOKENS) -> list[str]:
    if estimate_tokens(text) <= max_tokens:
        return [text]
    blocks: list[list[str]] = [[]]
    for line in text.splitlines():
        if _SUBCLAUSE.match(line) and blocks[-1]:
            blocks.append([])
        blocks[-1].append(line)
    pieces: list[str] = []
    for lines in (b for b in blocks if b):
        block = "\n".join(lines)
        if estimate_tokens(block) <= max_tokens:
            pieces.append(block)
            continue
        for line in lines:  # oversized block (e.g. a list of definitions): line by line
            pieces.extend([line] if estimate_tokens(line) <= max_tokens else _split_words(line, max_tokens))
    packed: list[str] = []
    for piece in pieces:
        if packed and estimate_tokens(packed[-1] + "\n" + piece) <= max_tokens:
            packed[-1] = packed[-1] + "\n" + piece
        else:
            packed.append(piece)
    return packed


def context_header(short_name: str, ref: str, heading: str, path: str) -> str:
    head = f"{short_name} {ref} {heading}"
    return f"{head}\n{path}" if path else head


def chunk_clauses(clauses: list[Clause], doc: dict[str, str],
                  max_tokens: int = MAX_TOKENS) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for clause in clauses:
        parts = split_text(clause.text, max_tokens)
        header = context_header(doc["short_name"], clause.ref, clause.heading, clause.path)
        for i, text in enumerate(parts, start=1):
            clause_id = f"{doc['doc_id']}-{clause.ref}" + (f"-P{i}" if len(parts) > 1 else "")
            rows.append({
                "clause_id": clause_id,
                "doc_id": doc["doc_id"],
                "clause_ref": clause.ref,
                "part": i,
                "path": clause.path,
                "heading": clause.heading,
                "text": text,
                "search_text": f"{header}\n{text}",
                "token_count": estimate_tokens(text),
            })
    return rows


def embedding_text(row: dict[str, Any], with_context: bool = True) -> str:
    return row["search_text"] if with_context else row["text"]
