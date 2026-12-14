"""Compare eval runs: evals/results/*.json -> markdown table (stdout + evals/COMPARISON.md)."""
import json
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
ROWS = [
    ("Judge: correctness (±1 level)", "judge_correctness", "pct"),
    ("Judge: specificity", "judge_specificity", "pct"),
    ("Judge: actionability", "judge_actionability", "pct"),
    ("Alert decision accuracy", "alert_decision_accuracy", "pct"),
    ("Alerted severity exact", "severity_exact", "pct"),
    ("Alerted severity within ±1", "severity_within_one", "pct"),
    ("Invalid tool-call rate", "invalid_tool_call_rate", "pct"),
    ("ReAct investigations run", "investigations", "int"),
    ("Investigations with a grounded root cause", "investigation_grounded_rate", "pct"),
    ("Root causes kept / dropped by grounding", ("root_causes_kept", "root_causes_dropped"), "pair"),
    ("Explanation fell back to template", "llm_explanation_fallback_rate", "pct"),
    ("Avg explanation attempts", "avg_explanation_attempts", "num"),
    ("Tool calls parsed from text", "recovered_text_tool_calls", "int"),
    ("Avg tool calls / case", "avg_tool_calls", "num"),
    ("Latency p50 (s)", "latency_p50_s", "num"),
    ("Latency max (s)", "latency_max_s", "num"),
    ("Agent cost / case (USD)", "agent_cost_per_case_usd", "usd"),
    ("Errors", "errors", "int"),
]


def fmt(v, kind):
    if v is None:
        return "—"
    return {"pct": f"{v:.0%}", "usd": f"${v:.4f}", "num": f"{v:.1f}", "int": str(v)}[kind]


def main() -> None:
    runs = [json.loads(p.read_text()) for p in sorted(RESULTS.glob("*.json"))]
    if not runs:
        raise SystemExit("No runs in evals/results/ — run `uv run run-eval --model ...` first.")
    def run_label(r):
        return f"{r['meta']['agent_model']} ({r['meta'].get('mode', 'autonomous')})"
    head = "| Metric | " + " | ".join(run_label(r) for r in runs) + " |"
    lines = [head, "|---|" + "---|" * len(runs)]
    for label, key, kind in ROWS:
        def cell(r, key=key, kind=kind):
            if kind == "pair":
                a, b = (r["summary"].get(k) for k in key)
                return "—" if a is None else f"{a} / {b}"
            return fmt(r["summary"].get(key), kind)
        lines.append(f"| {label} | " + " | ".join(cell(r) for r in runs) + " |")
    judges = {r["meta"]["judge_model"] for r in runs}
    dates = {r["meta"].get("as_of_date") for r in runs}
    meta = (f"\n{runs[0]['meta']['cases']} cases · as-of {', '.join(sorted(map(str, dates)))} · "
            f"judge: {', '.join(judges)} · "
            + " · ".join(f"{run_label(r)} @ {r['meta']['commit']} {r['meta']['run_at']}" for r in runs))
    table = "\n".join(lines) + "\n" + meta + "\n"
    print(table)
    (Path(__file__).parent / "COMPARISON.md").write_text("# Agent model comparison\n\n" + table)


if __name__ == "__main__":
    main()
