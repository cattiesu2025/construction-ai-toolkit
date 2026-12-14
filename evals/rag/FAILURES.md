# Failure analysis: default retrieval (bge-m3 vectors + exact regulation numbers), test split

The first run had 16 of 51 in-scope questions without the gold regulation at rank 1: Hit@1 69%.
Each miss was read against the regulation text. The top-1 misses of every other config were read the same way, so the relabelling does not favour one config.

## 1. Label problems: 5 questions, now adjudicated

In each case the regulation ranked above the gold one also answers the question as asked. It was added to `also_accept` in `questions.json`; the strict scores are still reported.

| Question | Gold | Also correct | Why |
|---|---|---|---|
| Q004: extra details in a union's notice of entry over a suspected contravention | R28 | R29 | R29's entry under s120 also requires particulars of the suspected contravention |
| Q012: when to give a worker their health monitoring report | R441 (asbestos) | R412 (lead), R375 (hazardous chemicals) | The same duty in identical words; the question names no substance |
| Q056: keeping the site safety document after a serious injury | R313 (WHS management plan) | R303 (SWMS) | Both are kept 2 years after a notifiable incident |
| Q102: checking for asbestos before demolishing an old structure | R451, R452 | R453 | Domestic or non-domestic is not stated |
| Q110: refurbishing a 1970s building with fibro | R456, R422 | R457 | Domestic or non-domestic is not stated |

After adjudication: **Hit@1 76%, Hit@5 88%, MRR 0.817**.

## 2. Remaining misses: 12 questions

| Cause | Count | Questions | Example |
|---|---|---|---|
| Right topic, wrong duty: a sibling regulation from the same Part wins | 6 | Q016, Q078, Q098, Q102, Q106, Q122 | "Can our own crew break out asbestos?" returns asbestos waste and emergency clauses, not the licence requirement (R458/R485). "Does the scaffold labourer need a ticket?" ranks R225 (scaffold inspection) above SCH3 (licence classes) |
| Site slang with no regulatory term | 4 | Q052, Q062, Q076, Q104 | "jackhammering all day … their hearing" never says *noise*: R57 is not in the top 20, while "noise exposure hearing loss jackhammer" puts it at rank 1. "written dust safety document" for a silica risk control plan pulls in asbestos clauses |
| Word sense | 1 | Q114 | "Do the **leads** need RCD protection" retrieves the *lead* (Pb) regulations. With "extension cords" instead, R164 is at rank 1 |
| Procedure question matched to its subject | 1 | Q068 | Asks how an exemption application for engineered stone is handled (R689C, Chapter 11 exemptions) but gets the engineered stone ban itself (R529D) |

Three regulations recur as noise across configs: R5 (Definitions, 30+ chunks), R6A, and R399/R400 (lead hygiene facilities).

## What this points to

- **Wrong-duty misses: 6 of 12.** Topic retrieval works; the ranking among sibling regulations does not. A cross-encoder reranker over the top 20 addresses exactly this, because it reads question and clause together.
- **Slang and word sense: 5 of 12.** This is a vocabulary gap between site language and legal drafting. Rewriting the query into regulatory terms before embedding ("jackhammer, hearing" → "noise exposure, hearing loss") fixes both probes above. It could be done with the same LLM that already runs the tool loop.
- **Not the cause:**
  - Keyword fusion: it fixes none of the 12 and breaks others (see RAG_COMPARISON.md).
  - The chunk context header: with it removed (`@raw`), the same questions fail.

## 3. After query rewriting and reranking

Two follow-ups were tried against these failures. Each was chosen on dev; both are in RAG_COMPARISON.md.

**Query rewriting** (`regulations/rewrite.py`). Before the question is embedded, the local qwen2.5:7b restates it as regulatory search terms. Retrieval embeds the question plus those terms. Refusal still uses the question alone, so a rewrite cannot let an off-topic question through.
- Results: dev Hit@1 65% → 78%; test 76% → 82%, Hit@5 88% → 94%. Latency p50 0.1 s → 1.1 s.
- On test it fixes Q104 (jackhammer → "noise exposure; audiometric testing", from not in the top 10 to rank 1), Q052, Q078 and Q102. It lifts Q114 ("leads" → "residual current device", to rank 2), Q098 (rank 10 → 5) and Q106 (to rank 5).
- Caveats:
  - The prompt's slang examples (sparky, bobcat, dogman, angle grinder) appear in no eval question. They were still written after reading these failures.
  - Rewriting also costs some places. Q024 drops from 1 to 2. Q062 drops from 4 to 6, because the 7B model never says "confined space".

**Cross-encoder reranking** (`regulations/rerank.py`, BAAI/bge-reranker-v2-m3 over the top 20):
- Alone: dev Hit@1 71%, below rewriting at 78%.
- Combined with rewriting:
  - When the reranker reads the question plus the rewrite terms, dev Hit@1 is 80% but MRR is 0.859, a tie with rewriting alone (78%, 0.868).
  - On test the same setup scores higher: 88% / 96%. It fixes the sibling-duty cases Q016, Q098 and Q122, but drops Q106 to rank 9.
- Latency is about 7 s against 1.1 s.

**Decision.** The default is rewriting only, because the dev split was the deciding evidence. The reranker is optional (`REGULATION_RERANK_MODEL`). Picking it on its test score would have meant tuning on the test set. With 51 dev questions, the dev results cannot separate the two; a larger dev set could change this decision.
