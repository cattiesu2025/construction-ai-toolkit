# Regulation retrieval comparison

Corpus: WHS Regulations 2011 (Cth), compilation No. 29 — 558 regulations, 634 chunks. Backend: postgresql. Test split: 61 questions keyword 15, paraphrase 15, ref 6, scenario 15, out_of_corpus 10. Thresholds tuned on the dev split only.

## Retrieval (test, in-corpus questions, refusal off)

| Config | Hit@1 | Hit@3 | Hit@5 | MRR@10 | Hit@1 / Hit@5 before adjudication | Dev Hit@1 / MRR | p50 latency |
|---|---|---|---|---|---|---|---|
| keyword | 27% | 43% | 49% | 0.381 | 27% / 49% | 33% / 0.454 | 74 ms |
| vector:bge-m3 | 76% | 86% | 88% | 0.817 | 69% / 86% | 65% / 0.749 | 98 ms |
| vector:bge-m3@raw | 76% | 86% | 86% | 0.815 | 71% / 84% | 73% / 0.774 | 98 ms |
| vector:nomic-embed-text | 61% | 76% | 78% | 0.674 | 57% / 76% | 47% / 0.587 | 33 ms |
| hybrid:bge-m3:1.0 | 55% | 78% | 84% | 0.667 | 53% / 82% | 47% / 0.620 | 184 ms |
| hybrid:bge-m3:0.25 | 67% | 84% | 88% | 0.753 | 63% / 84% | 63% / 0.714 | 180 ms |
| hybrid:nomic-embed-text:1.0 | 53% | 69% | 73% | 0.615 | 53% / 71% | 45% / 0.579 | 114 ms |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b | 82% | 90% | 94% | 0.874 | 75% / 90% | 78% / 0.868 | 1095 ms |
| vector:bge-m3 + rerank_with=BAAI/bge-reranker-v2-m3 | 80% | 88% | 92% | 0.850 | 75% / 90% | 71% / 0.785 | 4682 ms |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b + rerank_with=BAAI/bge-reranker-v2-m3 | 82% | 92% | 94% | 0.870 | 76% / 92% | 71% / 0.798 | 6970 ms |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b + rerank_with=BAAI/bge-reranker-v2-m3 + rerank_query=expanded | 88% | 94% | 96% | 0.921 | 84% / 92% | 80% / 0.859 | 6932 ms |

## Hit@5 by question type (test)

| Config | keyword (n=15) | paraphrase (n=15) | ref (n=6) | scenario (n=15) |
|---|---|---|---|---|
| keyword | 73% | 13% | 100% | 40% |
| vector:bge-m3 | 100% | 87% | 100% | 73% |
| vector:bge-m3@raw | 100% | 80% | 100% | 73% |
| vector:nomic-embed-text | 100% | 60% | 100% | 67% |
| hybrid:bge-m3:1.0 | 93% | 80% | 100% | 73% |
| hybrid:bge-m3:0.25 | 100% | 87% | 100% | 73% |
| hybrid:nomic-embed-text:1.0 | 100% | 47% | 100% | 60% |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b | 100% | 80% | 100% | 100% |
| vector:bge-m3 + rerank_with=BAAI/bge-reranker-v2-m3 | 100% | 80% | 100% | 93% |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b + rerank_with=BAAI/bge-reranker-v2-m3 | 100% | 80% | 100% | 100% |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b + rerank_with=BAAI/bge-reranker-v2-m3 + rerank_query=expanded | 100% | 93% | 100% | 93% |

## Refusal (threshold tuned on dev, applied to test)

| Config | Threshold | Out-of-corpus refused | In-corpus wrongly refused | End-to-end Hit@5 |
|---|---|---|---|---|
| keyword | — (no similarity score) | — | — | 49% |
| vector:bge-m3 | 0.517 | 100% | 2% | 86% |
| vector:bge-m3@raw | 0.550 | 100% | 14% | 78% |
| vector:nomic-embed-text | 0.706 | 100% | 33% | 61% |
| hybrid:bge-m3:1.0 | 0.517 | 100% | 2% | 82% |
| hybrid:bge-m3:0.25 | 0.517 | 100% | 2% | 86% |
| hybrid:nomic-embed-text:1.0 | 0.706 | 100% | 33% | 61% |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b | 0.517 | 100% | 2% | 92% |
| vector:bge-m3 + rerank_with=BAAI/bge-reranker-v2-m3 | 0.517 | 100% | 2% | 92% |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b + rerank_with=BAAI/bge-reranker-v2-m3 | 0.517 | 100% | 2% | 94% |
| vector:bge-m3 + rewrite=ollama:qwen2.5:7b + rerank_with=BAAI/bge-reranker-v2-m3 + rerank_query=expanded | 0.517 | 100% | 2% | 94% |

## Notes

- `keyword`: PostgreSQL full-text search (ts_rank_cd, OR-ed terms). `vector`: cosine similarity (pgvector). `hybrid:<model>:<w>`: both fused by weighted Reciprocal Rank Fusion (k=60, vector weight 1, keyword weight w). `+ rewrite=<model>`: the question is first restated in regulatory terms by that LLM (local, via Ollama); retrieval embeds question + terms, refusal still uses the question alone. `@raw`: chunk embedded without its "document / chapter > part / heading" header. `+ rerank_with=<model>`: cross-encoder reorders the top 20 (`rerank_query=expanded`: it reads question + rewrite terms).
- Recommended config (chosen on dev): `vector:bge-m3 + rewrite=ollama:qwen2.5:7b`. Rewrite + rerank tied it on dev (Hit@1 80% vs 78%, MRR 0.859 vs 0.868) at ~6x the latency, so the reranker stays optional even though it scores higher on test.
- Every config also ranks exact regulation-number matches first.
- Gold labels: generated questions have one gold regulation (the clause they were written from); another regulation can also answer them, so those hit rates are a lower bound. Scenario and out-of-corpus questions were written by Claude (the coding assistant) and labelled by reading the regulation text; they have not been reviewed by a person.
- Adjudication: after the first run, every config's test misses were read against the regulation text; 5 questions gained an `also_accept` regulation that answers them as asked (reasons in questions.json). Both scores are shown. Only misses from the first run were reviewed; the rewrite and rerank configs' new misses were not. Failure analysis: evals/rag/FAILURES.md.
- Paraphrase questions were rejected automatically if they used a word from the regulation's heading, so they test meaning rather than word overlap.
- `ref` questions name the regulation ("What does regulation 299 require?"); every config matches the number exactly, so they check the exact-match path, not ranking.
- Generated 2026-12-14 by evals/rag/run_rag_eval.py; per-question results in evals/rag/results/.
