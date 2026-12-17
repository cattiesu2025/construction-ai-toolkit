"""Delay detection for one project, in two modes.

hybrid (default)
    1. core_tools.risk grades the project with deterministic rules (CPM float,
       progress gap, defects, compliance): severity + alert decision.
    2. At HIGH or above, a ReAct agent investigates root causes with read-only
       tools; only causes grounded in records it retrieved are kept
       (delay_agent.investigate).
    3. The LLM explains the result as validated JSON (delay_agent.explain).
    4. Code sends the alert.
    With model "rules" no LLM is called at all (no investigation, template text).

autonomous (baseline)
    The original agent: the LLM picks tools, applies the severity rubric from
    its prompt and decides whether to call send_slack_alert. Kept to measure
    what moving those decisions into code changes.
"""
from typing import Any
from delay_agent import config  # must be first: triggers sys.path setup for workspace packages
import time

from delay_agent import notifier
from delay_agent.explain import explain, render_alert, template_explanation
from delay_agent.investigate import Investigation, investigate
from delay_agent.prompts import SYSTEM_PROMPT
from core_tools import (
    clock, compliance, defects, dependencies, history, project_source, risk, schedule, weather,
)
from core_tools.llm import LLMProvider, ToolCall, get_provider, run_tool_loop

RULES_ONLY = "rules"

TOOLS: list[dict] = [
    {
        "name": "get_schedule_data",
        "description": "Get planned vs actual progress for all tasks in a construction project",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"}
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "analyze_progress_gap",
        "description": "Analyse the deviation between planned and actual progress for a specific task, returning delay estimate and downstream impact",
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID e.g. T003"}
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "check_weather_impact",
        "description": "Fetch 7-day weather forecast for a location and assess construction risk (rain, wind, extreme temperature)",
        "input_schema": {
            "type": "object",
            "properties": {
                "date_range": {"type": "string", "description": "Date range e.g. '2024-11-01 to 2024-11-07'"},
                "location": {"type": "string", "description": "Australian city e.g. Sydney, Melbourne, Brisbane, Perth"},
            },
            "required": ["date_range", "location"],
        },
    },
    {
        "name": "get_history_delays",
        "description": "Historical duration-overrun benchmark (P90, real project data) for a task's type, adjusted for the project city's seasonal rain days over the task's window",
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID e.g. T003"},
                "project_id": {"type": "string", "description": "optional, e.g. PRJ-001"},
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "get_task_dependencies",
        "description": "Get the predecessor and successor tasks for a specific task, and assess cascade risk if this task is delayed",
        "input_schema": {
            "type": "object",
            "properties": {
                "task_id": {"type": "string", "description": "Task ID e.g. T003"}
            },
            "required": ["task_id"],
        },
    },
    {
        "name": "list_defects",
        "description": "Defects (open and resolved) in a project with severity, cost to fix and status, optionally only those on one task",
        "input_schema": {
            "type": "object",
            "properties": {
                "project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"},
                "task_id": {"type": "string", "description": "optional, e.g. T003"},
            },
            "required": ["project_id"],
        },
    },
    {
        "name": "check_compliance",
        "description": "Compliance status of a project: non-compliant and in-review regulations (WHS, planning approvals, NCC)",
        "input_schema": {
            "type": "object",
            "properties": {"project_id": {"type": "string", "description": "Project ID e.g. PRJ-001"}},
            "required": ["project_id"],
        },
    },
    {
        "name": "send_slack_alert",
        "description": "Send a delay risk alert to the Slack channel. Only call when severity >= MEDIUM.",
        "input_schema": {
            "type": "object",
            "properties": {
                "message": {"type": "string", "description": "Alert message in markdown"},
                "severity": {
                    "type": "string",
                    "enum": ["LOW", "MEDIUM", "HIGH", "CRITICAL"],
                    "description": "Risk severity level",
                },
            },
            "required": ["message", "severity"],
        },
    },
]

_TOOL_HANDLERS: dict[str, Any] = {
    "get_schedule_data": lambda **kw: schedule.get_schedule_data(**kw),
    "analyze_progress_gap": lambda **kw: schedule.analyze_progress_gap(**kw),
    "check_weather_impact": lambda **kw: weather.check_weather_impact(**kw),
    "get_history_delays": lambda task_id, project_id=None, **_: history.benchmark_for_task(task_id),
    "get_task_dependencies": lambda **kw: dependencies.get_task_dependencies(**kw),
    "list_defects": lambda **kw: defects.list_for_project(**kw),
    "check_compliance": lambda **kw: compliance.check_compliance(**kw),
    "send_slack_alert": lambda **kw: notifier.send_slack_alert(**kw),
}


def _execute(call: ToolCall) -> tuple[str, bool]:
    try:
        return str(_TOOL_HANDLERS[call.name](**call.arguments)), False
    except Exception as exc:
        return f"Error: {exc}", True


def _run_autonomous(project_id: str, max_iterations: int | None,
                    provider: LLMProvider) -> dict[str, Any]:
    max_iter = max_iterations or config.AGENT_MAX_ITERATIONS
    result = run_tool_loop(
        provider,
        system=f"{SYSTEM_PROMPT}\n\nTODAY: {clock.today().isoformat()}. Treat this as the current date; "
               "the data is up to date as of this day.",
        user_message=(
            f"Analyse project {project_id} for schedule risks as of {clock.today().isoformat()}. "
            "If you find any tasks with significant delays (severity >= MEDIUM), send a Slack alert. "
            "End with a concise risk summary."
        ),
        tools=TOOLS,
        execute=_execute,
        max_iterations=max_iter,
    )
    if result.stop_reason == "max_iterations":
        raise RuntimeError(f"Agent exceeded {max_iter} iterations for project {project_id}")

    return {
        "project_id": project_id,
        "mode": "autonomous",
        "model": f"{provider.name}:{provider.model}",
        "summary": result.final_text or "No summary produced.",
        "stop_reason": result.stop_reason,
        "iterations": result.iterations,
        "elapsed_seconds": result.elapsed_s,
        "llm_latency_seconds": result.llm_latency_s,
        "tool_calls": len(result.trace),
        "invalid_tool_calls": result.invalid_tool_calls,
        "recovered_text_tool_calls": result.recovered_text_tool_calls,
        "alerts_sent": [s.arguments.get("severity") for s in result.trace
                        if s.name == "send_slack_alert" and s.ok],
        "trace": [{"tool": s.name, "args": s.arguments, "ok": s.ok, "error": s.error} for s in result.trace],
        "token_usage": {
            "input": result.usage.input_tokens,
            "output": result.usage.output_tokens,
            "cache_read": result.usage.cache_read_tokens,
            "cache_write": result.usage.cache_write_tokens,
            "estimated_cost_usd": result.cost_usd if result.cost_usd is not None else 0.0,
        },
    }


def _run_hybrid(project_id: str, provider: LLMProvider | None) -> dict[str, Any]:
    start = time.perf_counter()
    assessment = risk.assess_project(project_id, config.ALERT_THRESHOLD.upper())
    if "error" in assessment:
        raise ValueError(assessment["error"])

    sev = risk.SEVERITIES.index
    inv = Investigation()
    if provider and sev(assessment["severity"]) >= sev(config.INVESTIGATE_THRESHOLD.upper()):
        inv = investigate(provider, assessment)
    exp = (explain(provider, assessment, root_causes=inv.root_causes) if provider
           else template_explanation(assessment))
    message = render_alert(assessment, exp, inv.root_causes)
    alerts_sent = []
    if assessment["should_alert"]:
        sent = notifier.send_slack_alert(message=message, severity=assessment["severity"])
        if sent.get("ok"):
            alerts_sent.append(assessment["severity"])

    usage = exp.usage
    usage += inv.usage
    cost = provider.cost_usd(usage) if provider else 0.0
    investigated = bool(inv.iterations)
    return {
        "project_id": project_id,
        "mode": "hybrid",
        "model": f"{provider.name}:{provider.model}" if provider else RULES_ONLY,
        "severity": assessment["severity"],
        "summary": message,
        "stop_reason": "fallback" if exp.fallback_used else "end_turn",
        "iterations": inv.iterations + exp.attempts,
        "elapsed_seconds": round(time.perf_counter() - start, 2),
        "llm_latency_seconds": round(exp.latency_s + inv.latency_s, 2),
        "tool_calls": inv.tool_calls,
        "invalid_tool_calls": inv.invalid_tool_calls,
        "investigated": investigated,
        "root_causes": inv.root_causes,
        "root_causes_dropped": inv.dropped,
        "investigation_error": inv.error,
        "recovered_text_tool_calls": 0,
        "explanation_attempts": exp.attempts,
        "guard_failures": exp.guard_failures,
        "fallback_used": exp.fallback_used,
        "alerts_sent": alerts_sent,
        "assessment": assessment,
        "trace": inv.trace,
        "token_usage": {
            "input": usage.input_tokens,
            "output": usage.output_tokens,
            "cache_read": usage.cache_read_tokens,
            "cache_write": usage.cache_write_tokens,
            "estimated_cost_usd": cost if cost is not None else 0.0,
        },
    }


def run_delay_agent(
    project_id: str,
    max_iterations: int | None = None,
    model: str | None = None,
    provider: LLMProvider | None = None,
    mode: str | None = None,
) -> dict[str, Any]:
    """Assess one project and alert if severity >= MEDIUM.

    model: provider spec, e.g. "anthropic:claude-sonnet-4-6", "ollama:qwen2.5:7b", or
           "rules" (hybrid mode only: no LLM). Default AGENT_MODEL.
    mode:  "hybrid" (default, AGENT_MODE) or "autonomous".
    """
    mode = mode or config.AGENT_MODE
    spec = model or config.AGENT_MODEL
    # One consistent snapshot of the project for the whole run (and one fetch
    # from the app service, however many tools the run calls).
    with project_source.request_scope():
        if mode == "hybrid":
            if provider is None and spec != RULES_ONLY:
                provider = get_provider(spec)
            return _run_hybrid(project_id, provider)
        if mode == "autonomous":
            if spec == RULES_ONLY and provider is None:
                raise ValueError('model "rules" needs hybrid mode')
            return _run_autonomous(project_id, max_iterations, provider or get_provider(spec))
    raise ValueError(f"Unknown mode {mode!r}; use 'hybrid' or 'autonomous'")


def _cli() -> None:
    import argparse
    import json
    parser = argparse.ArgumentParser(description="Run the delay agent for one project")
    parser.add_argument("project_id")
    parser.add_argument("--model", help="anthropic:claude-sonnet-4-6, ollama:qwen2.5:7b, or rules")
    parser.add_argument("--mode", choices=["hybrid", "autonomous"])
    args = parser.parse_args()
    out = run_delay_agent(args.project_id, model=args.model, mode=args.mode)
    out.pop("trace")
    out.pop("assessment", None)
    print(json.dumps(out, indent=2))
