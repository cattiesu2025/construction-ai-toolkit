# Agent model comparison

| Metric | claude-cli:sonnet (autonomous) | ollama:qwen2.5:3b (autonomous) | ollama:qwen2.5:7b (autonomous) | claude-cli:sonnet (hybrid) | ollama:qwen2.5:3b (hybrid) | ollama:qwen2.5:7b (hybrid) | rules (hybrid) |
|---|---|---|---|---|---|---|---|
| Judge: correctness (±1 level) | 90% | 35% | 89% | 100% | 100% | 100% | 100% |
| Judge: specificity | 100% | 85% | 100% | 100% | 100% | 100% | 100% |
| Judge: actionability | 100% | 0% | 72% | 100% | 100% | 100% | 70% |
| Alert decision accuracy | 75% | 45% | 17% | 80% | 80% | 80% | 80% |
| Alerted severity exact | 50% | 25% | 11% | 60% | 60% | 60% | 60% |
| Alerted severity within ±1 | 90% | 50% | 39% | 100% | 100% | 100% | 100% |
| Invalid tool-call rate | 0% | 0% | 0% | 0% | 0% | 0% | 0% |
| ReAct investigations run | 0 | 0 | 0 | 11 | 11 | 11 | 0 |
| Investigations with a grounded root cause | — | — | — | 100% | 64% | 100% | — |
| Root causes kept / dropped by grounding | 0 / 0 | 0 / 0 | 0 / 0 | 40 / 0 | 18 / 4 | 26 / 0 | 0 / 0 |
| Explanation fell back to template | — | — | — | 0% | 0% | 0% | — |
| Avg explanation attempts | — | — | — | 1.0 | 1.1 | 1.0 | — |
| Tool calls parsed from text | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Avg tool calls / case | 9.8 | 1.8 | 7.3 | 3.6 | 1.8 | 3.2 | 0.0 |
| Latency p50 (s) | 41.0 | 26.1 | 125.8 | 21.9 | 22.2 | 87.5 | 0.2 |
| Latency max (s) | 61.8 | 149.0 | 141.4 | 36.2 | 78.5 | 131.3 | 0.8 |
| Agent cost / case (USD) | $0.0000 | $0.0000 | $0.0000 | $0.0000 | $0.0000 | $0.0000 | $0.0000 |
| Errors | 0 | 0 | 2 | 0 | 0 | 0 | 0 |

20 cases · as-of 2024-09-30 · judge: claude-cli:sonnet · claude-cli:sonnet (autonomous) @ 4fad6c9 2026-12-13T09:29:30+00:00 · ollama:qwen2.5:3b (autonomous) @ 4fad6c9 2026-12-13T09:43:16+00:00 · ollama:qwen2.5:7b (autonomous) @ 4fad6c9 2026-12-13T10:21:55+00:00 · claude-cli:sonnet (hybrid) @ a499691 2026-12-14T08:15:18+00:00 · ollama:qwen2.5:3b (hybrid) @ 4fad6c9 2026-12-13T19:59:58+00:00 · ollama:qwen2.5:7b (hybrid) @ a499691 2026-12-14T08:37:34+00:00 · rules (hybrid) @ 4fad6c9 2026-12-13T19:43:03+00:00
