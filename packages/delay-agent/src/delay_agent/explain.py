"""LLM explanation of a deterministic risk assessment, with output guards.

The model gets the assessment and must answer with a JSON object
{headline, summary, actions}. Before anything is sent, the reply is checked:

  * it parses as JSON and has the required fields with sane types/sizes
  * it cites every driver of the severity (the IDs behind MEDIUM+ findings)
  * it mentions no task / defect ID that doesn't exist in the project
  * it doesn't claim a severity different from the assessed one

A failing reply goes back to the model with the list of problems (bounded
retries). If it still fails, a template built from the findings is used, so
an alert is never blocked or corrupted by a bad generation.
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from core_tools import data_layer
from core_tools.llm import LLMProvider, Turn, Usage
from core_tools.risk import SEVERITIES

from delay_agent.prompts import EXPLAIN_PROMPT

MAX_CITED_DRIVERS = 3
_ID_RE = re.compile(r"\b([TD]\d{3})\b")
_SEVERITY_CLAIM_RE = re.compile(r"severity\W{0,3}(LOW|MEDIUM|HIGH|CRITICAL)\b", re.IGNORECASE)


@dataclass
class Explanation:
    headline: str
    summary: str
    actions: list[dict[str, str]]
    attempts: int = 0
    fallback_used: bool = False
    guard_failures: list[list[str]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    latency_s: float = 0.0


def _driver_id(finding: dict) -> str | None:
    ev = finding.get("evidence", {})
    return ev.get("defect_id") or ev.get("regulation_code") or finding.get("task_id")


def required_citations(assessment: dict) -> list[str]:
    """IDs the explanation must mention: the drivers of a MEDIUM+ severity."""
    out: list[str] = []
    for f in assessment["findings"]:
        if SEVERITIES.index(f["severity"]) < SEVERITIES.index("MEDIUM"):
            continue
        ident = _driver_id(f)
        if ident and ident not in out:
            out.append(ident)
    return out[:MAX_CITED_DRIVERS]


def _known_ids(project_id: str) -> set[str]:
    return ({t["task_id"] for t in data_layer.tasks_for_project(project_id)}
            | {d["defect_id"] for d in data_layer.defects_for_project(project_id)})


def parse_reply(text: str) -> tuple[dict | None, str | None]:
    """Extract the JSON object from a reply (tolerates fences / surrounding prose)."""
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None, "reply contains no JSON object"
    try:
        data = json.loads(text[start:end + 1])
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON: {exc.msg} at char {exc.pos}"
    if not isinstance(data, dict):
        return None, "top-level JSON value must be an object"
    return data, None


def _normalise_actions(raw: Any) -> list[dict[str, str]] | None:
    if not isinstance(raw, list):
        return None
    out = []
    for item in raw:
        if isinstance(item, str) and item.strip():
            out.append({"action": item.strip(), "owner": "", "due": ""})
        elif isinstance(item, dict) and str(item.get("action", "")).strip():
            out.append({k: str(item.get(k, "")).strip() for k in ("action", "owner", "due")})
        else:
            return None
    return out


def validate(data: dict, assessment: dict, must_cite: list[str], known_ids: set[str]) -> list[str]:
    problems = []
    headline, summary = data.get("headline"), data.get("summary")
    if not isinstance(headline, str) or not headline.strip():
        problems.append('"headline" must be a non-empty string')
    elif len(headline) > 300:
        problems.append('"headline" is too long (max ~25 words)')
    if not isinstance(summary, str) or not summary.strip():
        problems.append('"summary" must be a non-empty string')
    actions = _normalise_actions(data.get("actions"))
    if actions is None or not 1 <= len(actions) <= 5:
        problems.append('"actions" must be a list of 1-5 objects with an "action" field')
    if problems:
        return problems

    text = " ".join([headline, summary, *(" ".join(a.values()) for a in actions)])
    missing = [i for i in must_cite if i not in text]
    if missing:
        problems.append(f"cite these risk drivers by ID: {', '.join(missing)}")
    invented = sorted(set(_ID_RE.findall(text)) - known_ids)
    if invented:
        problems.append(f"these IDs do not exist in this project: {', '.join(invented)}")
    claimed = {m.upper() for m in _SEVERITY_CLAIM_RE.findall(text)}
    if claimed - {assessment["severity"]}:
        problems.append(f"severity is {assessment['severity']} and final; do not state another severity")
    return problems


def template_explanation(assessment: dict) -> Explanation:
    """Deterministic explanation straight from the findings (no LLM)."""
    drivers = [f for f in assessment["findings"]
               if SEVERITIES.index(f["severity"]) >= SEVERITIES.index("MEDIUM")]
    if not drivers:
        return Explanation(
            headline=f"{assessment['project_id']}: no material schedule, defect, compliance or forecast risk.",
            summary="All graded signals are LOW.", actions=[{"action": "Continue routine monitoring",
                                                              "owner": "Project manager", "due": "next review"}])
    due = {"CRITICAL": "immediately", "HIGH": "within 48h", "MEDIUM": "within 1 week"}
    return Explanation(
        headline=(f"{assessment['severity']} risk on {assessment['project_id']}: "
                  f"{drivers[0]['rule']} ({_driver_id(drivers[0]) or drivers[0]['source']})."),
        summary=" ".join(f"[{f['severity']}] {f['summary']}" for f in drivers[:5]),
        actions=[{"action": f"Resolve: {f['summary'][:140]}", "owner": "Project manager",
                  "due": due[f["severity"]]} for f in drivers[:3]],
    )


def _assessment_for_prompt(assessment: dict) -> str:
    slim = {k: assessment[k] for k in ("project_id", "project_name", "as_of", "severity", "should_alert",
                                       "critical_path", "planned_finish", "forecast_finish",
                                       "project_slip_days")}
    slim["findings"] = [{k: f[k] for k in ("severity", "source", "task_id", "rule", "summary", "evidence")}
                        for f in assessment["findings"]]
    return json.dumps(slim, indent=1, default=str)


def explain(provider: LLMProvider, assessment: dict, max_attempts: int = 3,
            max_tokens: int = 1200, root_causes: list[dict] | None = None) -> Explanation:
    must_cite = required_citations(assessment)
    known = _known_ids(assessment["project_id"])
    causes = (f"Verified root causes (from an investigation of the records):\n"
              f"{json.dumps(root_causes, indent=1)}\nUse them to explain WHY, and target the actions at them.\n\n"
              if root_causes else "")
    prompt = (f"Risk assessment:\n{_assessment_for_prompt(assessment)}\n\n" + causes
              + (f"Your explanation must cite: {', '.join(must_cite)}.\n" if must_cite else "")
              + "Reply with the JSON object only.")
    turns = [Turn.user(prompt)]
    usage, latency, failures = Usage(), 0.0, []

    for attempt in range(1, max_attempts + 1):
        resp = provider.complete(system=EXPLAIN_PROMPT, turns=turns, tools=[], max_tokens=max_tokens,
                                 json_mode=True)
        usage += resp.usage
        latency += resp.latency_s
        data, parse_error = parse_reply(resp.text)
        problems = [parse_error] if parse_error else validate(data, assessment, must_cite, known)
        if not problems:
            return Explanation(data["headline"].strip(), data["summary"].strip(),
                               _normalise_actions(data["actions"]), attempt, False, failures,
                               usage, round(latency, 2))
        failures.append(problems)
        turns += [resp.assistant_turn,
                  Turn.user("Your reply failed validation:\n- " + "\n- ".join(problems)
                            + "\nReply again with only the corrected JSON object.")]

    fallback = template_explanation(assessment)
    fallback.attempts, fallback.fallback_used, fallback.guard_failures = max_attempts, True, failures
    fallback.usage, fallback.latency_s = usage, round(latency, 2)
    return fallback


def render_alert(assessment: dict, exp: Explanation, root_causes: list[dict] | None = None) -> str:
    """Slack-ready markdown. Severity and evidence come from the assessment, not the model."""
    lines = [f"*{assessment['project_id']} {assessment.get('project_name') or ''}: {assessment['severity']}*",
             exp.headline, "", exp.summary]
    if root_causes:
        lines += ["", "*Root causes*"]
        lines += [f"• {c['cause']} (evidence: {', '.join(c['evidence'])}; confidence {c['confidence']})"
                  for c in root_causes]
    lines += ["", "*Actions*"]
    for a in exp.actions:
        meta = " · ".join(x for x in (a.get("owner"), a.get("due")) if x)
        lines.append(f"• {a['action']}" + (f" ({meta})" if meta else ""))
    lines += ["", f"_Forecast finish {assessment.get('forecast_finish')} vs planned "
                  f"{assessment.get('planned_finish')} ({assessment.get('project_slip_days')} days slip). "
                  f"As of {assessment.get('as_of')}._"]
    return "\n".join(lines)
