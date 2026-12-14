"""Query rewriting: site language → the vocabulary of the regulations.

Workers ask "the crew is jackhammering all day, what about their hearing?" or
"do the leads need RCD testing?"; the regulations say "exposure standard for
noise" and "flexible extension cord". The failure analysis (evals/rag/FAILURES.md)
found 5 of 12 retrieval misses were this gap. The prompt's slang examples were
chosen so that none appears in any eval question (no tuning on the test set). An LLM restates the question as
regulatory search terms; retrieval embeds the original question plus those terms.

The rewrite only steers ranking. Refusal is decided on the original question, so
a rewriter that dresses an off-topic question in WHS terms cannot make it pass.

REGULATION_REWRITE_MODEL picks the model (a get_provider spec, e.g.
"ollama:qwen2.5:7b"); unset = no rewriting. Any LLM failure falls back to the
original question.
"""
from __future__ import annotations

import os
from functools import lru_cache

from core_tools.llm import LLMError, Turn, get_provider

ENV = "REGULATION_REWRITE_MODEL"

SYSTEM = """You turn a question from a construction site into search terms for the Australian \
Work Health and Safety Regulations 2011.

Output ONE line: 3-8 terms or short phrases, separated by semicolons, that restate THIS question \
in formal regulatory wording. Every term must come from the question's own subject; never add \
topics the question does not mention.

Translate slang and trade words into formal terms. For example, a "sparky" does "electrical \
work"; a "bobcat" or "skid steer" is "powered mobile plant"; a "dogman" does "dogging"; an \
"angle grinder" cutting stone raises "respirable crystalline silica".
Include the duty the question asks about (for example licence, notice to the regulator, records, \
training, signage, inspection, permit), not only the hazard.

Do not answer the question. No regulation numbers. Output only the line."""


def rewrite_model() -> str | None:
    return os.environ.get(ENV) or None


@lru_cache(maxsize=2048)
def rewrite_query(query: str, model: str) -> str:
    """Regulatory search terms for query; raises LLMError if the model fails."""
    resp = get_provider(model).complete(system=SYSTEM, turns=[Turn.user(query)], tools=[], max_tokens=120)
    line = " ".join(resp.text.split())
    if not line:
        raise LLMError("empty rewrite")
    return line[:400]


def expanded_query(query: str, model: str | None) -> tuple[str, str | None, str | None]:
    """(text to retrieve with, the rewrite or None, a note if rewriting failed)."""
    if not model:
        return query, None, None
    try:
        terms = rewrite_query(query, model)
    except (LLMError, ValueError) as exc:
        return query, None, f"query rewrite unavailable ({exc}); searched the question as asked"
    return f"{query}\n{terms}", terms, None
