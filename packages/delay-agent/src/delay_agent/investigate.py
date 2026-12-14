"""ReAct root-cause investigation for high-severity projects.

The rules (core_tools.risk) say WHAT is wrong and how bad it is. They can't say
WHY: whether the late piling is late because of the asbestos found on the task
before it, a rock band, or a design overrun upstream. That question is
open-ended — which records matter depends on what the last one showed — so it
is the one place in the pipeline where a ReAct loop fits: the model reasons,
calls a read-only tool, observes the result, and decides what to look at next.

The loop is boxed in:
  * read-only tools only; the severity and the alert stay with the rules
  * bounded iterations
  * the final answer is JSON, and every root cause must cite evidence IDs that
    exist in the project AND appeared in a tool result the model actually saw.
    Ungrounded causes are dropped, so the alert never carries a guess
  * if nothing survives, the alert goes out without a root-cause section

Regulation clauses (core_tools.regulations, WHS Regulations 2011) can be searched
and cited as supporting evidence, e.g. the asbestos-removal duties behind a
remediation that held up a task. A clause_id counts as grounded only if a search in this loop returned it,
and a cause citing clauses must still cite at least one project record: the code
explains a requirement, it is never by itself why a task is late.

Weather is deliberately not offered: the weather tool returns the live 7-day
forecast, which says nothing about why a task fell behind months ago.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from core_tools import compliance, data_layer, defects, dependencies, history, regulations, schedule
from core_tools.llm import LLMProvider, ToolCall, Usage, run_tool_loop

_ID_RE = re.compile(r"^(T\d{3}|D\d{3}|[A-Z][A-Z0-9]+(?:-[A-Z0-9]+)+)$")

INVESTIGATE_PROMPT = """You are a construction delay investigator. A rules engine has already graded this
project; its findings are below. Your job is to find the ROOT CAUSES behind the
most severe findings: why the late task is late, and how findings connect
(e.g. a defect on a predecessor that consumed the schedule, a design overrun that
delayed a start, a pattern that matches historical delays for this task type).

Work in a Reason -> Act -> Observe loop:
- Before each tool call, state in one sentence what you are checking and why.
- Use the tools to verify; follow the dependency chain upstream when a task is late.
- Stop when you can explain the top findings, or after a few checks.
- A "forecast" finding is a risk that has not happened yet: the simulated schedules
  finish late, often because of tasks that have not started. Explain why the tasks
  it names drive the end date: how that task type overran in history, how little
  float its dependencies leave, any open defect or approval on it or its predecessors.

Rules:
- Base every cause on records you retrieved with the tools. Do not guess.
- Cite evidence by exact ID: task IDs (T003), defect IDs (D001), regulation codes.
- search_regulations is optional. Use it only after you have retrieved a defect or
  compliance item whose fix depends on a legal requirement, with that item's own
  description as the query, at most once per item. Cite a clause_id it returns next to
  the project record, never instead of one. Skip it if no retrieved item needs it.
- Do not grade severity; that is already decided.

When done, reply with ONLY this JSON object:
{"root_causes": [{"finding": "<task/defect ID it explains>",
                  "cause": "<one or two sentences: cause -> effect>",
                  "evidence": ["<ID>", "..."],
                  "confidence": "high|medium|low"}]}
Give 1 to 4 root causes."""

# Task-level tools also accept project_id: small models add it unprompted, and
# rejecting the call as invalid wasted most of qwen2.5:3b's iterations. It is
# checked, not ignored — a task from another project is an error.
_TASK_ARGS = {"task_id": {"type": "string", "description": "e.g. T003"},
              "project_id": {"type": "string", "description": "optional, e.g. PRJ-001"}}

TOOLS: list[dict] = [
    {"name": "get_schedule_data",
     "description": "Planned vs actual progress, critical path and forecast finish for every task in a project",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "analyze_progress_gap",
     "description": "Planned vs actual progress, progress gap and projected delay for one task",
     "input_schema": {"type": "object", "properties": _TASK_ARGS, "required": ["task_id"]}},
    {"name": "get_task_dependencies",
     "description": "Predecessors and successors of a task, its float, forecast slip and cascade risk",
     "input_schema": {"type": "object", "properties": _TASK_ARGS, "required": ["task_id"]}},
    {"name": "list_defects",
     "description": "Defects (open and resolved) in a project, optionally only those on one task",
     "input_schema": {"type": "object", "properties": {
         "project_id": {"type": "string"},
         "task_id": {"type": "string", "description": "optional, e.g. T001"}},
         "required": ["project_id"]}},
    {"name": "get_history_delays",
     "description": "Historical duration-overrun benchmark (P90) for a task's type, adjusted for "
                    "the project city's seasonal rain days over the task's window",
     "input_schema": {"type": "object", "properties": _TASK_ARGS, "required": ["task_id"]}},
    {"name": "check_compliance",
     "description": "Compliance status of a project: non-compliant and in-review regulations",
     "input_schema": {"type": "object", "properties": {"project_id": {"type": "string"}},
                      "required": ["project_id"]}},
    {"name": "search_regulations",
     "description": "Search WHS regulation text for the legal requirement behind a defect or "
                    "compliance item you already retrieved; query with that item's description. "
                    "Returns clause_ids, headings and text",
     "input_schema": {"type": "object", "properties": {
         "query": {"type": "string", "description": "what the requirement is about"},
         "top_k": {"type": "integer", "description": "1-10, default 5"}},
         "required": ["query"]}},
]

def _task_tool(fn):
    def call(task_id: str, project_id: str | None = None) -> dict:
        if project_id is not None:
            task = data_layer.get_task(task_id)
            if task is not None and task["project_id"] != project_id:
                return {"error": f"Task {task_id} belongs to {task['project_id']}, not {project_id}"}
        return fn(task_id)
    return call


_HANDLERS = {
    "get_schedule_data": schedule.get_schedule_data,
    "analyze_progress_gap": _task_tool(schedule.analyze_progress_gap),
    "get_task_dependencies": _task_tool(dependencies.get_task_dependencies),
    "list_defects": defects.list_for_project,
    "get_history_delays": _task_tool(history.benchmark_for_task),
    "check_compliance": compliance.check_compliance,
    "search_regulations": regulations.search_regulations,
}


@dataclass
class Investigation:
    root_causes: list[dict[str, Any]] = field(default_factory=list)
    dropped: list[dict[str, Any]] = field(default_factory=list)   # causes that failed grounding
    error: str | None = None
    tool_calls: int = 0
    invalid_tool_calls: int = 0
    iterations: int = 0
    trace: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    latency_s: float = 0.0


def _known_ids(project_id: str) -> set[str]:
    return ({t["task_id"] for t in data_layer.tasks_for_project(project_id)}
            | {d["defect_id"] for d in data_layer.defects_for_project(project_id)}
            | {c["regulation_code"] for c in data_layer.compliance_for_project(project_id)})


def _parse(text: str) -> tuple[list | None, str | None]:
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None, "final answer contains no JSON object"
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON: {exc.msg}"
    causes = data.get("root_causes") if isinstance(data, dict) else None
    if not isinstance(causes, list):
        return None, '"root_causes" must be a list'
    return causes, None


def ground(causes: list, known: set[str], observed: str,
           project_id: str | None = None,
           clause_ids: set[str] = frozenset()) -> tuple[list[dict], list[dict]]:
    """Keep causes whose evidence IDs all exist in the project and were seen by the agent.

    "Seen" means the ID appears in ``observed``: the rules' findings the agent was
    given (code already retrieved those records) plus every tool result. Evidence
    entries that are not ID-shaped ("Critical Path Analysis") are labels, not
    claims about a record, and the project's own ID names the scope, not a record:
    both are stripped. An ID-shaped entry that doesn't exist in this project or
    was never seen is a fabricated or unverified reference, and drops the whole
    cause. A cause needs at least one grounded ID.

    ``clause_ids`` are building-code clauses returned by searches in this loop
    (they are known and seen by construction). They support a cause but cannot
    carry it alone: a cause citing only clauses is dropped.
    """
    known = known | clause_ids
    kept, dropped = [], []
    for c in causes[:4]:
        if not isinstance(c, dict) or not str(c.get("cause", "")).strip():
            dropped.append({"cause": c, "reason": "malformed"})
            continue
        evidence = [e for e in (str(x).strip() for x in c.get("evidence") or [])
                    if _ID_RE.match(e) and e != project_id]
        if not evidence:
            dropped.append({**c, "reason": "no record ID cited"})
            continue
        if all(e in clause_ids for e in evidence):
            dropped.append({**c, "reason": "cites only code clauses, no project record"})
            continue
        bad = [e for e in evidence if e not in known]
        unseen = [e for e in evidence if e not in bad and e not in observed]
        if bad or unseen:
            reason = (f"unknown IDs {bad}" if bad else "") + (f" not retrieved {unseen}" if unseen else "")
            dropped.append({**c, "reason": reason.strip()})
            continue
        conf = str(c.get("confidence", "")).lower()
        kept.append({"finding": str(c.get("finding", "")).strip(), "cause": str(c["cause"]).strip(),
                     "evidence": evidence, "confidence": conf if conf in ("high", "medium", "low") else "medium"})
    return kept, dropped


# 8 tool rounds before search_regulations existed; +2 so a project with two regulated
# defects can search both without starving the investigation (evals/COMPARISON.md).
MAX_ITERATIONS = 10


def investigate(provider: LLMProvider, assessment: dict, max_iterations: int = MAX_ITERATIONS) -> Investigation:
    project_id = assessment["project_id"]
    observations: list[str] = []
    retrieved_clauses: set[str] = set()

    def execute(call: ToolCall) -> tuple[str, bool]:
        try:
            result = _HANDLERS[call.name](**call.arguments)
            out = json.dumps(result, default=str)
        except Exception as exc:  # noqa: BLE001 — surface any tool failure to the model
            return f"Error: {exc}", True
        if call.name == "search_regulations" and isinstance(result, dict):
            retrieved_clauses.update(r["clause_id"] for r in result.get("results", []))
        observations.append(out)
        return out, False

    findings = [{k: f[k] for k in ("severity", "source", "task_id", "summary")}
                for f in assessment["findings"] if f["severity"] != "LOW"]
    findings_text = json.dumps(findings, indent=1)
    user = (f"Project {project_id} ({assessment.get('project_name')}), as of {assessment.get('as_of')}, "
            f"graded {assessment['severity']}.\nFindings:\n{findings_text}\n\n"
            "Investigate the root causes, then give the JSON answer.")
    loop = run_tool_loop(provider, system=INVESTIGATE_PROMPT, user_message=user, tools=TOOLS,
                         execute=execute, max_iterations=max_iterations, max_tokens=1500)
    inv = Investigation(tool_calls=len(loop.trace), invalid_tool_calls=loop.invalid_tool_calls,
                        iterations=loop.iterations, usage=loop.usage, latency_s=loop.llm_latency_s,
                        trace=[{"tool": s.name, "args": s.arguments, "ok": s.ok} for s in loop.trace])
    if loop.stop_reason == "max_iterations":
        inv.error = f"no final answer within {max_iterations} iterations"
        return inv
    if not observations:
        inv.error = "answered without retrieving any records"
        return inv
    causes, err = _parse(loop.final_text)
    if err:
        inv.error = err
        return inv
    inv.root_causes, inv.dropped = ground(causes, _known_ids(project_id),
                                          "\n".join([findings_text, *observations]), project_id,
                                          clause_ids=retrieved_clauses)
    if not inv.root_causes:
        inv.error = "no root cause was grounded in retrieved records"
    return inv
