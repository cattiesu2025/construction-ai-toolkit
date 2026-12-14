"""Retrieval eval for the regulation RAG (core_tools.regulations).

  DATABASE_URL=postgresql+psycopg://... uv run python evals/rag/run_rag_eval.py
  uv run python evals/rag/run_rag_eval.py --configs hybrid:bge-m3 keyword

Question set: evals/rag/questions.json, merged from generated.json (LLM / template)
and manual.json (written by Claude against the regulation text, not human-annotated), split 50/50 into dev and test per question type
with a fixed seed. The split is written once and reused, so test numbers are
never tuned on.

Per configuration:
  * retrieval quality on in-corpus questions: Hit@1, Hit@3, Hit@5, MRR@10
    (a hit = a returned chunk belongs to a gold regulation; refusal disabled)
  * refusal: threshold on the best cosine similarity, chosen on DEV to maximise
    balanced accuracy (answer in-corpus questions, refuse out-of-corpus ones;
    exact "regulation N" questions are never refused), then applied to TEST
  * end-to-end Hit@5 on TEST with refusal on (a wrongly refused question is a miss)
  * latency p50 / p95 of retrieve() including the query embedding

Writes evals/rag/results/<config>.json and evals/RAG_COMPARISON.md.
Run against PostgreSQL (the production backend); every config needs its
embeddings loaded (`import-regulations embed --model <m> [--raw]`).
"""
from __future__ import annotations

import argparse
import json
import random
import re
import statistics
import sys
import time
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "packages" / "core-tools" / "src"))

from core_tools import db  # noqa: E402
from core_tools.regulations.rewrite import rewrite_query  # noqa: E402
from core_tools.regulations.search import retrieve  # noqa: E402

HERE = Path(__file__).parent
QUESTIONS = HERE / "questions.json"
RESULTS = HERE / "results"
REPORT = ROOT / "evals" / "RAG_COMPARISON.md"
SEED = 20261214
K_MAX = 10

# mode:index_key[:keyword_weight][|rewrite=<model spec>]. Rewriting is off unless named.
REWRITER = "ollama:qwen2.5:7b"
RERANKER = "BAAI/bge-reranker-v2-m3"
DEFAULT_CONFIGS = [
    "keyword",
    "vector:bge-m3", "vector:bge-m3@raw", "vector:nomic-embed-text",
    "hybrid:bge-m3:1.0", "hybrid:bge-m3:0.25", "hybrid:nomic-embed-text:1.0",
    f"vector:bge-m3|rewrite={REWRITER}",
    f"vector:bge-m3|rerank_with={RERANKER}",
    f"vector:bge-m3|rewrite={REWRITER}|rerank_with={RERANKER}",
    f"vector:bge-m3|rewrite={REWRITER}|rerank_with={RERANKER}|rerank_query=expanded",
]
IN_CORPUS = ("keyword", "paraphrase", "ref", "scenario")


def build_questions() -> list[dict]:
    if QUESTIONS.exists():
        return json.loads(QUESTIONS.read_text())["items"]
    generated = json.loads((HERE / "generated.json").read_text())["items"]
    manual = json.loads((HERE / "manual.json").read_text())["items"]
    items = generated + [{**m, "author": "manual"} for m in manual]
    rng = random.Random(SEED)
    by_type: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        by_type[it["type"]].append(it)
    out = []
    for qtype in sorted(by_type):
        group = by_type[qtype]
        rng.shuffle(group)
        for i, it in enumerate(group):
            out.append({**it, "split": "dev" if i % 2 == 0 else "test"})
    for n, it in enumerate(out, start=1):
        it["id"] = f"Q{n:03d}"
    QUESTIONS.write_text(json.dumps({"seed": SEED, "items": out}, indent=1, ensure_ascii=False))
    return out


_PART = re.compile(r"-P\d+$")


def chunk_ref(clause_id: str) -> str:
    """WHSR2011-R477-P1 -> R477; WHSR2011-SCH3-1 -> SCH3-1."""
    return _PART.sub("", clause_id).split("-", 1)[1]


def first_hit(refs: list[str], gold: list[str]) -> int | None:
    for rank, ref in enumerate(refs, start=1):
        if ref in gold:
            return rank
    return None


def parse_config(config: str) -> dict:
    base, *opts = config.split("|")
    mode, _, rest = base.partition(":")
    key, _, w = rest.partition(":")
    spec = {"mode": mode, "embed_key": key or None, "keyword_weight": float(w) if w else 0.0,
            "rewrite": None, "rerank_with": None}
    for opt in opts:
        name, _, value = opt.partition("=")
        spec[name] = value
    return spec


def run_config(config: str, questions: list[dict]) -> list[dict]:
    spec = parse_config(config)
    key = spec["embed_key"]
    rewrite_query.cache_clear()   # latency must include the LLM call for every question
    rows = []
    for q in questions:
        t0 = time.perf_counter()
        r = retrieve(q["question"], K_MAX, **spec, apply_refusal=False)
        latency = time.perf_counter() - t0
        if key and "vector" not in r.mode:
            raise SystemExit(f"{config}: vector search did not run ({r.note})")
        refs = [chunk_ref(c) for c in r.clause_ids]
        accepted = q["gold"] + q.get("also_accept", [])
        rows.append({"id": q["id"], "type": q["type"], "split": q["split"], "gold": accepted,
                     "refs": refs, "rank": first_hit(refs, accepted) if q["gold"] else None,
                     "strict_rank": first_hit(refs, q["gold"]) if q["gold"] else None,
                     "best_similarity": r.gate_similarity, "rewritten": r.rewritten,
                     "exact_ref": bool(r.ref_matches), "latency_s": round(latency, 4)})
    return rows


def retrieval_metrics(rows: list[dict], key: str = "rank") -> dict:
    rows = [r for r in rows if r["type"] in IN_CORPUS]
    n = len(rows) or 1
    hit = lambda k: sum(1 for r in rows if r[key] and r[key] <= k) / n  # noqa: E731
    return {"n": len(rows), "hit@1": hit(1), "hit@3": hit(3), "hit@5": hit(5),
            "mrr@10": sum(1 / r[key] for r in rows if r[key]) / n}


def _refused(row: dict, threshold: float) -> bool:
    return (not row["exact_ref"]) and row["best_similarity"] is not None and row["best_similarity"] < threshold


def tune_threshold(dev: list[dict]) -> float | None:
    if not dev or dev[0]["best_similarity"] is None:
        return None
    ins = [r for r in dev if r["type"] in IN_CORPUS]
    outs = [r for r in dev if r["type"] == "out_of_corpus"]
    candidates = sorted({round(r["best_similarity"], 3) for r in dev} | {0.0})
    best = max(candidates, key=lambda t: (
        (sum(not _refused(r, t) for r in ins) / len(ins) + sum(_refused(r, t) for r in outs) / len(outs)) / 2,
        -t))
    return best


def refusal_metrics(rows: list[dict], threshold: float | None) -> dict:
    if threshold is None:
        return {}
    ins = [r for r in rows if r["type"] in IN_CORPUS]
    outs = [r for r in rows if r["type"] == "out_of_corpus"]
    answered_hit5 = sum(1 for r in ins if not _refused(r, threshold) and r["rank"] and r["rank"] <= 5)
    return {"threshold": threshold,
            "ooc_refused": sum(_refused(r, threshold) for r in outs) / len(outs),
            "in_corpus_wrongly_refused": sum(_refused(r, threshold) for r in ins) / len(ins),
            "e2e_hit@5": answered_hit5 / len(ins)}


def summarise(config: str, rows: list[dict]) -> dict:
    dev = [r for r in rows if r["split"] == "dev"]
    test = [r for r in rows if r["split"] == "test"]
    threshold = tune_threshold(dev)
    lat = sorted(r["latency_s"] for r in rows)
    by_type = {t: retrieval_metrics([r for r in test if r["type"] == t]) for t in IN_CORPUS}
    return {"config": config, "test": retrieval_metrics(test), "dev": retrieval_metrics(dev),
            "test_strict": retrieval_metrics(test, "strict_rank"),
            "test_by_type": by_type, "refusal_test": refusal_metrics(test, threshold),
            "latency_p50_s": statistics.median(lat), "latency_p95_s": lat[int(len(lat) * 0.95) - 1]}


def label(config: str) -> str:
    """Config name for a markdown table cell ('|' would split the cell)."""
    return config.replace("|", " + ")


def pct(x: float | None) -> str:
    return "—" if x is None else f"{x * 100:.0f}%"


def write_report(summaries: list[dict], questions: list[dict], backend: str) -> None:
    test = [q for q in questions if q["split"] == "test"]
    counts = {t: sum(1 for q in test if q["type"] == t) for t in (*IN_CORPUS, "out_of_corpus")}
    lines = [
        "# Regulation retrieval comparison",
        "",
        f"Corpus: WHS Regulations 2011 (Cth), compilation No. 29 — 558 regulations, 634 chunks. "
        f"Backend: {backend}. Test split: {len(test)} questions "
        + ", ".join(f"{k} {v}" for k, v in counts.items()) + ". "
        "Thresholds tuned on the dev split only.",
        "",
        "## Retrieval (test, in-corpus questions, refusal off)",
        "",
        "| Config | Hit@1 | Hit@3 | Hit@5 | MRR@10 | Hit@1 / Hit@5 before adjudication | Dev Hit@1 / MRR | p50 latency |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in summaries:
        m = s["test"]
        lines.append(f"| {label(s['config'])} | {pct(m['hit@1'])} | {pct(m['hit@3'])} | {pct(m['hit@5'])} | "
                     f"{m['mrr@10']:.3f} | {pct(s['test_strict']['hit@1'])} / {pct(s['test_strict']['hit@5'])} | "
                     f"{pct(s['dev']['hit@1'])} / {s['dev']['mrr@10']:.3f} | "
                     f"{s['latency_p50_s'] * 1000:.0f} ms |")
    lines += ["", "## Hit@5 by question type (test)", "",
              "| Config | " + " | ".join(f"{t} (n={counts[t]})" for t in IN_CORPUS) + " |",
              "|---|" + "---|" * len(IN_CORPUS)]
    for s in summaries:
        lines.append(f"| {label(s['config'])} | " + " | ".join(pct(s["test_by_type"][t]["hit@5"]) for t in IN_CORPUS) + " |")
    lines += ["", "## Refusal (threshold tuned on dev, applied to test)", "",
              "| Config | Threshold | Out-of-corpus refused | In-corpus wrongly refused | End-to-end Hit@5 |",
              "|---|---|---|---|---|"]
    for s in summaries:
        r = s["refusal_test"]
        if r:
            lines.append(f"| {label(s['config'])} | {r['threshold']:.3f} | {pct(r['ooc_refused'])} | "
                         f"{pct(r['in_corpus_wrongly_refused'])} | {pct(r['e2e_hit@5'])} |")
        else:
            lines.append(f"| {label(s['config'])} | — (no similarity score) | — | — | {pct(s['test']['hit@5'])} |")
    lines += ["", "## Notes", "",
              "- `keyword`: PostgreSQL full-text search (ts_rank_cd, OR-ed terms). `vector`: cosine "
              "similarity (pgvector). `hybrid:<model>:<w>`: both fused by weighted Reciprocal Rank "
              "Fusion (k=60, vector weight 1, keyword weight w). `+ rewrite=<model>`: the question is first restated in regulatory terms by that LLM "
              "(local, via Ollama); retrieval embeds question + terms, refusal still uses the question alone. "
              "`@raw`: chunk embedded without its "
              "\"document / chapter > part / heading\" header. `+ rerank_with=<model>`: cross-encoder "
              "reorders the top 20 (`rerank_query=expanded`: it reads question + rewrite terms).",
              "- Recommended config (chosen on dev): `vector:bge-m3 + rewrite=ollama:qwen2.5:7b`. "
              "Rewrite + rerank tied it on dev (Hit@1 80% vs 78%, MRR 0.859 vs 0.868) at ~6x the "
              "latency, so the reranker stays optional even though it scores higher on test.",
              "- Every config also ranks exact regulation-number matches first.",
              "- Gold labels: generated questions have one gold regulation (the clause they were "
              "written from); another regulation can also answer them, so those hit rates are a lower "
              "bound. Scenario and out-of-corpus questions were written by Claude (the coding assistant) "
              "and labelled by reading the regulation text; they have not been reviewed by a person.",
              "- Adjudication: after the first run, every config's test misses were read against the "
              "regulation text; 5 questions gained an `also_accept` regulation that answers them as asked "
              "(reasons in questions.json). Both scores are shown. Only misses from the first run were "
              "reviewed; the rewrite and rerank configs' new misses were not. Failure analysis: "
              "evals/rag/FAILURES.md.",
              "- Paraphrase questions were rejected automatically if they used a word from the "
              "regulation's heading, so they test meaning rather than word overlap.",
              "- `ref` questions name the regulation (\"What does regulation 299 require?\"); every "
              "config matches the number exactly, so they check the exact-match path, not ranking.",
              f"- Generated {datetime.now(timezone.utc):%Y-%m-%d} by evals/rag/run_rag_eval.py; "
              "per-question results in evals/rag/results/."]
    REPORT.write_text("\n".join(lines) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--configs", nargs="*", default=DEFAULT_CONFIGS)
    parser.add_argument("--reuse", action="store_true",
                        help="score saved per-question results instead of re-running retrieval")
    args = parser.parse_args()
    questions = build_questions()
    RESULTS.mkdir(exist_ok=True)
    backend = db.get_engine().dialect.name
    summaries = []
    for config in args.configs:
        print(f"running {config} on {len(questions)} questions...", file=sys.stderr)
        out = RESULTS / (re.sub(r"[^\w.@=+-]+", "_", config) + ".json")
        if args.reuse and out.exists():
            rows = json.loads(out.read_text())["rows"]
        else:
            rows = run_config(config, questions)
        summary = summarise(config, rows)
        summaries.append(summary)
        out.write_text(json.dumps({"config": config, "summary": summary, "rows": rows}, indent=1))
        t, r = summary["test"], summary["refusal_test"]
        print(f"  test hit@1 {pct(t['hit@1'])} hit@5 {pct(t['hit@5'])} mrr {t['mrr@10']:.3f}"
              + (f" | refusal t={r['threshold']:.3f} ooc {pct(r['ooc_refused'])} "
                 f"wrong {pct(r['in_corpus_wrongly_refused'])}" if r else ""), file=sys.stderr)
    write_report(summaries, questions, backend)
    print(f"wrote {REPORT}", file=sys.stderr)


if __name__ == "__main__":
    main()
