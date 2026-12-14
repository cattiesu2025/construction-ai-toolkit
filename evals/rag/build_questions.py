"""Build the generated part of the regulation-retrieval question set.

  uv run python evals/rag/build_questions.py            # writes evals/rag/generated.json

Three generated types (the hand-written `scenario` and `out_of_corpus` questions
live in evals/rag/manual.json; evals/rag/questions.json is the merged, split set):

  keyword     a question that may reuse the clause's own terms       (LLM, 1 per clause)
  paraphrase  a plain-language question that must NOT use the clause's
              distinctive words: it tests meaning, not word overlap   (LLM, 1 per clause)
  ref         "what does regulation 299 require?" style               (template)

Bias control: an LLM writing a question while looking at the clause tends to
copy its wording, which favours keyword search. Paraphrase questions are
checked mechanically: any heading word (or other banned word) in the question
rejects it. Clauses are sampled stratified by chapter with a fixed seed, and
definitions / one-line administrative clauses are skipped.

The gold answer is the source clause only. Another clause may also answer a
generated question, which makes measured recall a lower bound (see COMPARISON).
"""
from __future__ import annotations

import json
import random
import re
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "packages" / "core-tools" / "src"))

from core_tools.llm import Turn, get_provider  # noqa: E402
from core_tools.regulations.cli import clause_csvs, read_csv  # noqa: E402

OUT = Path(__file__).parent / "generated.json"
GENERATOR = "claude-cli:sonnet"
SEED = 20261214
PER_TYPE = {"keyword": 30, "paraphrase": 30, "ref": 12}
BATCH = 10
_STOP = set("a an and are as at be by for from in is it of on or the to with that this any "
            "other than not under".split())
SKIP_REFS = {"R1", "R2", "R3", "R4", "R5"}       # name, commencement, definitions


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z]+", text.lower()) if len(w) > 3 and w not in _STOP}


def _stem(w: str) -> str:
    return re.sub(r"(ings|ing|ers|er|es|s|ed)$", "", w)


def banned_words(clause: dict) -> set[str]:
    """Heading words: a paraphrase question may not use them (or their simple stems)."""
    return {_stem(w) for w in _words(clause["heading"])}


def violates(question: str, banned: set[str]) -> list[str]:
    return sorted({w for w in _words(question) if _stem(w) in banned})


def load_clauses() -> list[dict]:
    """One entry per regulation (parts joined), with chapter for stratification."""
    by_ref: dict[str, dict] = {}
    for path in clause_csvs():
        for row in read_csv(path):
            ref = row["clause_ref"]
            entry = by_ref.setdefault(ref, {"ref": ref, "doc_id": row["doc_id"], "heading": row["heading"],
                                            "path": row["path"], "text": ""})
            entry["text"] = (entry["text"] + "\n" + row["text"]).strip()
    clauses = [c for c in by_ref.values()
               if c["ref"] not in SKIP_REFS and len(c["text"].split()) >= 40]
    for c in clauses:
        c["chapter"] = c["path"].split(" > ")[0].split("—")[0]
    return clauses


def stratified_sample(clauses: list[dict], n: int, rng: random.Random) -> list[dict]:
    by_ch: dict[str, list[dict]] = defaultdict(list)
    for c in clauses:
        by_ch[c["chapter"]].append(c)
    for group in by_ch.values():
        rng.shuffle(group)
    picked: list[dict] = []
    while len(picked) < n:                       # round-robin over chapters
        for ch in sorted(by_ch):
            if by_ch[ch] and len(picked) < n:
                picked.append(by_ch[ch].pop())
    return picked


_SYSTEM = "You write evaluation questions for a regulation search engine. Reply with JSON only."

_PROMPT = """Below are clauses from the Australian Work Health and Safety Regulations 2011.
For EACH clause write ONE question that a site manager, foreman or safety officer on a
building site might type into a search box, and that this clause answers.

Question type for each clause is given as "type":
- keyword: natural question; it may use the clause's own technical terms.
- paraphrase: describe the real-world situation in everyday words. It MUST NOT use any
  word listed in "banned" (or a form of it) and must not mention regulation numbers.

Rules: one sentence, under 25 words, no regulation numbers, do not quote the clause.

Clauses:
{clauses}

Reply with: {{"items": [{{"ref": "<ref>", "question": "<question>"}}, ...]}}"""


def generate(provider, batch: list[tuple[dict, str]]) -> dict[str, str]:
    payload = [{"ref": c["ref"], "type": t, "heading": c["heading"], "text": c["text"][:2000],
                **({"banned": sorted(banned_words(c))} if t == "paraphrase" else {})}
               for c, t in batch]
    resp = provider.complete(system=_SYSTEM, turns=[Turn.user(_PROMPT.format(
        clauses=json.dumps(payload, indent=1)))], tools=[], max_tokens=4000)
    text = resp.text
    data = json.loads(text[text.find("{"): text.rfind("}") + 1])
    return {i["ref"]: i["question"].strip() for i in data["items"]}


_REF_TEMPLATES = [
    "What does regulation {n} require?",
    "Under r {n}, what do I have to do?",
    "reg {n} obligations",
    "Explain regulation {n} for a site supervisor",
]


def main() -> None:
    rng = random.Random(SEED)
    clauses = load_clauses()
    need = PER_TYPE["keyword"] + PER_TYPE["paraphrase"] + PER_TYPE["ref"]
    picked = stratified_sample(clauses, need + 20, rng)   # spares replace rejected paraphrases
    llm_pool = picked[:need - PER_TYPE["ref"]]
    rest = picked[need - PER_TYPE["ref"]:]
    ref_clauses = [c for c in rest if c["ref"].startswith("R")][:PER_TYPE["ref"]]
    spares = [c for c in rest if c not in ref_clauses]
    types = ["keyword"] * PER_TYPE["keyword"] + ["paraphrase"] * PER_TYPE["paraphrase"]
    rng.shuffle(types)
    todo = list(zip(llm_pool, types))

    provider = get_provider(GENERATOR)
    items: list[dict] = []
    rejected: list[dict] = []
    attempts = 0
    while todo and attempts < 6:
        attempts += 1
        retry: list[tuple[dict, str]] = []
        for i in range(0, len(todo), BATCH):
            batch = todo[i:i + BATCH]
            print(f"generating {i + len(batch)}/{len(todo)} (round {attempts})", file=sys.stderr)
            got = generate(provider, batch)
            for clause, qtype in batch:
                q = got.get(clause["ref"])
                bad = violates(q, banned_words(clause)) if (q and qtype == "paraphrase") else []
                if not q or bad or re.search(r"\b(?:regulation|reg|r)\.?\s*\d", q, re.I):
                    rejected.append({"ref": clause["ref"], "type": qtype, "question": q, "banned_used": bad})
                    retry.append((spares.pop(), qtype) if spares else (clause, qtype))
                    continue
                items.append({"type": qtype, "question": q, "gold": [clause["ref"]],
                              "source_clause": clause["ref"], "author": f"llm:{GENERATOR}"})
        todo = retry

    for k, clause in enumerate(ref_clauses):
        n = clause["ref"].removeprefix("R")
        items.append({"type": "ref", "question": _REF_TEMPLATES[k % len(_REF_TEMPLATES)].format(n=n),
                      "gold": [clause["ref"]], "source_clause": clause["ref"], "author": "template"})

    OUT.write_text(json.dumps({"generator": GENERATOR, "seed": SEED, "items": items,
                               "rejected": rejected}, indent=1, ensure_ascii=False))
    counts = {t: sum(1 for i in items if i["type"] == t) for t in PER_TYPE}
    print(f"wrote {OUT}: {counts}, rejected {len(rejected)}", file=sys.stderr)


if __name__ == "__main__":
    main()
