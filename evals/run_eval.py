"""Eval runner for the delay detection agent (LLM-as-judge + objective checks).

    uv run run-eval                                   # all cases, AGENT_MODEL, hybrid mode
    uv run run-eval 3 --model ollama:qwen2.5:7b       # first 3 cases on a local model
    uv run run-eval --model rules --no-judge          # deterministic rules only, $0
    uv run run-eval --model ollama:qwen2.5:7b --mode autonomous   # LLM-driven baseline

The judge is pinned (JUDGE_MODEL, default claude-sonnet-4-6) so runs of
different agent models are scored by the same grader. Slack alerts are forced
into dry-run. Results go to evals/results/<model>.json; compare runs with
`uv run python evals/compare.py`.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

os.environ["SLACK_DRY_RUN"] = "1"  # before delay_agent.config is imported
# Delay figures grow every day, so "today" is pinned to the data snapshot: the
# latest event in the sample data is 2024-09-25 (last defect report / compliance
# check). Evaluating at a later date makes every in-progress task years late.
# Applied in run_eval() (not at import) so importing this module has no side effects.
EVAL_AS_OF = os.getenv("AS_OF_DATE") or os.getenv("EVAL_AS_OF", "2024-09-30")

from core_tools.llm import Turn, get_provider  # noqa: E402
from delay_agent import config  # noqa: E402
from delay_agent.agent import run_delay_agent  # noqa: E402

EVALS_DIR = Path(__file__).parent
RESULTS_DIR = EVALS_DIR / "results"
JUDGE_MODEL = os.getenv("JUDGE_MODEL", "anthropic:claude-sonnet-4-6")
SEVERITIES = ["LOW", "MEDIUM", "HIGH", "CRITICAL"]

_JUDGE_PROMPT = """You are evaluating an AI construction delay detection agent's output.

Agent output:
<output>
{output}
</output>

Expected severity: {expected_severity}
Should have sent alert: {should_alert}
Key signals that should appear: {key_signals}

Score each dimension 0 or 1:
1. correctness: Did the agent identify the correct severity level (or one level adjacent is ok)?
2. specificity: Does the output cite specific numbers, task IDs, dates, or percentages?
3. actionability: Does the output include concrete recommended actions with timeframes?

Respond ONLY with valid JSON:
{{"correctness": 0_or_1, "specificity": 0_or_1, "actionability": 0_or_1, "reasoning": "brief explanation"}}"""


def llm_judge(judge, agent_output: str, expected_severity: str, should_alert: bool,
              key_signals: list[str]) -> tuple[dict, float]:
    prompt = _JUDGE_PROMPT.format(output=agent_output[:3000], expected_severity=expected_severity,
                                  should_alert=should_alert, key_signals=", ".join(key_signals))
    resp = judge.complete(system="", turns=[Turn.user(prompt)], tools=[], max_tokens=512)
    text = resp.text.strip()
    try:
        scores = json.loads(text)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", text, re.DOTALL)
        scores = json.loads(match.group()) if match else {
            "correctness": 0, "specificity": 0, "actionability": 0, "reasoning": "parse error"}
    return scores, judge.cost_usd(resp.usage) or 0.0


def objective_checks(agent: dict, case: dict) -> dict:
    """Judge-free metrics derived from what the agent actually did."""
    alerted = [s for s in agent["alerts_sent"] if s in SEVERITIES]
    severity = max(alerted, key=SEVERITIES.index) if alerted else "LOW"
    gap = abs(SEVERITIES.index(severity) - SEVERITIES.index(case["expected_severity"]))
    return {
        "alert_decision_correct": int(bool(alerted) == case["should_alert"]),
        "alerted_severity": severity,
        "severity_exact": int(gap == 0),
        "severity_within_one": int(gap <= 1),
    }


def run_eval(test_cases_path: str | None = None, max_cases: int | None = None,
             model: str | None = None, mode: str | None = None, use_judge: bool = True) -> dict:
    model = model or config.AGENT_MODEL
    mode = mode or config.AGENT_MODE
    os.environ["AS_OF_DATE"] = EVAL_AS_OF
    cases = json.loads(Path(test_cases_path or EVALS_DIR / "test_cases.json").read_text())[:max_cases]
    judge = get_provider(JUDGE_MODEL) if use_judge else None
    print(f"Eval: {len(cases)} cases | mode={mode} | agent={model} | "
          f"judge={JUDGE_MODEL if use_judge else 'off'} | as-of={EVAL_AS_OF}\n", flush=True)

    results = []
    for i, case in enumerate(cases, 1):
        print(f"[{i}/{len(cases)}] {case['id']} — {case['project_id']} (expected {case['expected_severity']})", flush=True)
        try:
            agent = run_delay_agent(case["project_id"], model=model, mode=mode)
        except Exception as exc:
            print(f"  AGENT ERROR: {type(exc).__name__}: {exc}")
            results.append({"id": case["id"], "project_id": case["project_id"], "error": f"{type(exc).__name__}: {exc}"})
            continue
        try:
            if judge is None:
                scores, judge_cost, judge_error = None, 0.0, None
            else:
                scores, judge_cost = llm_judge(judge, agent["summary"], case["expected_severity"],
                                               case["should_alert"], case["key_signals"])
                judge_error = None
        except Exception as exc:  # keep the (possibly expensive) agent run; re-judge later
            scores, judge_cost, judge_error = None, 0.0, f"{type(exc).__name__}: {str(exc)[:200]}"
            print(f"  JUDGE ERROR (agent output kept, use --rejudge): {judge_error}")
        checks = objective_checks(agent, case)
        results.append({
            "id": case["id"], "project_id": case["project_id"],
            "expected_severity": case["expected_severity"], "should_alert": case["should_alert"],
            "key_signals": case["key_signals"],
            "scores": scores, "judge_error": judge_error, "checks": checks,
            "agent_cost_usd": agent["token_usage"]["estimated_cost_usd"], "judge_cost_usd": judge_cost,
            "elapsed_seconds": agent["elapsed_seconds"], "iterations": agent["iterations"],
            "tool_calls": agent["tool_calls"], "invalid_tool_calls": agent["invalid_tool_calls"],
            "recovered_text_tool_calls": agent["recovered_text_tool_calls"],
            "explanation_attempts": agent.get("explanation_attempts"),
            "fallback_used": agent.get("fallback_used"),
            "guard_failures": agent.get("guard_failures"),
            "investigated": agent.get("investigated"),
            "root_causes": agent.get("root_causes"),
            "root_causes_dropped": agent.get("root_causes_dropped"),
            "investigation_error": agent.get("investigation_error"),
            "trace": agent.get("trace"),
            "tokens": agent["token_usage"], "summary": agent["summary"],
        })
        judged = f"{scores['correctness']}/{scores['specificity']}/{scores['actionability']}" if scores else "—"
        print(f"  judge c/s/a={judged} | alerted={checks['alerted_severity']}"
              f" alert_ok={checks['alert_decision_correct']}"
              f" | {agent['elapsed_seconds']}s ${agent['token_usage']['estimated_cost_usd']:.4f}", flush=True)

    run = {"meta": _meta(model, mode, len(cases)), "summary": summarize(results), "results": results}
    _save(run)
    return run


def _path(model: str, mode: str) -> Path:
    return RESULTS_DIR / f"{mode}_{re.sub(r'[^A-Za-z0-9.-]+', '_', model)}.json"


def _save(run: dict) -> None:
    _print_summary(run["summary"])
    RESULTS_DIR.mkdir(exist_ok=True)
    out = _path(run["meta"]["agent_model"], run["meta"]["mode"])
    out.write_text(json.dumps(run, indent=2))
    print(f"\nResults saved to {out}")


def rejudge(model: str, mode: str) -> dict:
    """Score saved agent outputs that have no judge scores yet (no agent re-run)."""
    run = json.loads(_path(model, mode).read_text())
    judge = get_provider(JUDGE_MODEL)
    for r in run["results"]:
        if r.get("summary") and r.get("scores") is None:
            print(f"re-judging {r['id']}", flush=True)
            try:
                r["scores"], r["judge_cost_usd"] = llm_judge(
                    judge, r["summary"], r["expected_severity"], r["should_alert"], r["key_signals"])
                r["judge_error"] = None
            except Exception as exc:
                r["judge_error"] = f"{type(exc).__name__}: {str(exc)[:200]}"
                print(f"  JUDGE ERROR: {r['judge_error']}")
    run["summary"] = summarize(run["results"])
    run["meta"]["judge_model"] = JUDGE_MODEL
    _save(run)
    return run


def summarize(results: list[dict]) -> dict:
    ok = [r for r in results if "checks" in r]       # agent completed
    judged = [r for r in ok if r.get("scores")]       # and the judge scored it
    n = len(ok)

    def avg(f):
        return round(sum(f(r) for r in ok) / n, 3) if n else None

    def javg(key):
        return round(sum(r["scores"][key] for r in judged) / len(judged), 3) if judged else None
    times = sorted(r["elapsed_seconds"] for r in ok)
    # hybrid runs with an LLM (the rules-only model makes no explanation attempts)
    hybrid = [r for r in ok if r.get("explanation_attempts")]
    inv = [r for r in ok if r.get("investigated")]
    return {
        "cases": len(results), "completed": n, "errors": len(results) - n, "judged": len(judged),
        "judge_correctness": javg("correctness"),
        "judge_specificity": javg("specificity"),
        "judge_actionability": javg("actionability"),
        "alert_decision_accuracy": avg(lambda r: r["checks"]["alert_decision_correct"]),
        "severity_exact": avg(lambda r: r["checks"]["severity_exact"]),
        "severity_within_one": avg(lambda r: r["checks"]["severity_within_one"]),
        "avg_tool_calls": avg(lambda r: r["tool_calls"]),
        "invalid_tool_call_rate": round(sum(r["invalid_tool_calls"] for r in ok)
                                        / max(1, sum(r["tool_calls"] for r in ok)), 3) if n else None,
        "recovered_text_tool_calls": sum(r["recovered_text_tool_calls"] for r in ok),
        "llm_explanation_fallback_rate": (
            round(sum(1 for r in hybrid if r["fallback_used"]) / len(hybrid), 3) if hybrid else None),
        "avg_explanation_attempts": (
            round(sum(r["explanation_attempts"] for r in hybrid) / len(hybrid), 2) if hybrid else None),
        "investigations": len(inv),
        "investigation_grounded_rate": (
            round(sum(1 for r in inv if r["root_causes"]) / len(inv), 3) if inv else None),
        "root_causes_kept": sum(len(r["root_causes"] or []) for r in inv),
        "root_causes_dropped": sum(len(r["root_causes_dropped"] or []) for r in inv),
        "latency_p50_s": times[n // 2] if n else None,
        "latency_max_s": times[-1] if n else None,
        "agent_cost_total_usd": round(sum(r["agent_cost_usd"] for r in ok), 4),
        "agent_cost_per_case_usd": avg(lambda r: r["agent_cost_usd"]),
        "judge_cost_total_usd": round(sum(r.get("judge_cost_usd") or 0 for r in ok), 4),
    }


def _meta(model: str, mode: str, n: int) -> dict:
    try:
        commit = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                                text=True, cwd=EVALS_DIR).stdout.strip()
    except OSError:
        commit = None
    return {"agent_model": model, "mode": mode, "judge_model": JUDGE_MODEL, "as_of_date": EVAL_AS_OF, "cases": n, "commit": commit,
            "run_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}


def _print_summary(s: dict) -> None:
    print("\n" + "=" * 60 + "\nEVAL SUMMARY\n" + "=" * 60)
    for k, v in s.items():
        print(f"{k:28s} {v}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Run the delay-agent eval")
    parser.add_argument("max_cases", nargs="?", type=int)
    parser.add_argument("--model", help="agent model spec, e.g. ollama:qwen2.5:7b")
    parser.add_argument("--mode", choices=["hybrid", "autonomous"], help="default: AGENT_MODE (hybrid)")
    parser.add_argument("--no-judge", action="store_true", help="skip the LLM judge (objective checks only)")
    parser.add_argument("--rejudge", action="store_true",
                        help="score saved outputs of --model/--mode that have no judge scores; no agent re-run")
    args = parser.parse_args(argv)
    if args.rejudge:
        rejudge(args.model or config.AGENT_MODEL, args.mode or config.AGENT_MODE)
    else:
        run_eval(max_cases=args.max_cases, model=args.model, mode=args.mode, use_judge=not args.no_judge)


if __name__ == "__main__":
    main()
