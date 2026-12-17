"""Construction AI service — the analysis tools over HTTP.

Only the app service (web/api) calls this, after it has authenticated the user,
checked the role and the project scope, and audited the decision. This service
therefore does no authorization of its own: it checks that the caller holds
AI_SERVICE_TOKEN and computes. The `caller` field is logged, never trusted for
access decisions.

  POST /tools/{name}           run one registered tool        {args, caller}
  POST /insights/{project_id}  risk grading + forecast for the web project page
  GET  /health

Project data comes from the app service's internal API (APP_API_URL +
INTERNAL_API_TOKEN); benchmarks, climate and the regulation corpus from this
service's own database (DATABASE_URL).
"""
from __future__ import annotations

import inspect
import logging
import os
import secrets
import time
from typing import Any

from dotenv import find_dotenv, load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

load_dotenv(find_dotenv(usecwd=True))

from core_tools import forecast, project_source, risk  # noqa: E402
from core_tools.project_source import ProjectDataUnavailable  # noqa: E402
from core_tools.registry import TOOLS  # noqa: E402

log = logging.getLogger("ai_service")


class Caller(BaseModel):
    user_id: str
    role: str
    crew: str | None = None
    surface: str = "unknown"


class ToolRequest(BaseModel):
    args: dict[str, Any] = Field(default_factory=dict)
    caller: Caller | None = None


class InsightsRequest(BaseModel):
    caller: Caller | None = None


def require_service_token(x_service_token: str = Header(default="")) -> None:
    expected = os.getenv("AI_SERVICE_TOKEN", "")
    if not expected:
        raise HTTPException(503, "AI_SERVICE_TOKEN is not configured")
    if not secrets.compare_digest(x_service_token, expected):
        raise HTTPException(401, "invalid service token")


app = FastAPI(title="Construction AI service", version="0.1.0")


@app.get("/health")
def health() -> dict[str, Any]:
    return {"ok": True, "project_source": type(project_source.get_source()).__name__}


@app.post("/tools/{name}", dependencies=[Depends(require_service_token)])
def call_tool(name: str, req: ToolRequest) -> Any:
    fn = TOOLS.get(name)
    if fn is None:
        raise HTTPException(404, f"unknown tool {name!r}")
    try:
        inspect.signature(fn).bind(**req.args)
    except TypeError as exc:
        raise HTTPException(400, f"bad arguments for {name}: {exc}") from exc

    start = time.perf_counter()
    try:
        with project_source.request_scope():
            result = fn(**req.args)
    except ProjectDataUnavailable as exc:
        log.error("tool %s: %s", name, exc)
        raise HTTPException(503, "project data unavailable") from exc
    log.info("tool=%s user=%s surface=%s %.0fms", name,
             req.caller.user_id if req.caller else "-", req.caller.surface if req.caller else "-",
             (time.perf_counter() - start) * 1000)
    return result


@app.post("/insights/{project_id}", dependencies=[Depends(require_service_token)])
def insights(project_id: str, req: InsightsRequest) -> dict[str, Any]:
    """Severity and findings (the delay agent's rules) plus the finish-date forecast."""
    try:
        with project_source.request_scope():
            assessment = risk.assess_project(project_id)
            if "error" in assessment:
                raise HTTPException(404, assessment["error"])
            fc = forecast.forecast_project(project_id)
    except ProjectDataUnavailable as exc:
        log.error("insights %s: %s", project_id, exc)
        raise HTTPException(503, "project data unavailable") from exc

    drivers = sorted(
        (t for t in fc.get("tasks", []) if t.get("status") != "done"),
        key=lambda t: -t.get("criticality_index", 0),
    )[:5]
    return {
        "assessment": assessment,
        "forecast": None if "error" in fc else {
            "project_finish": fc["project_finish"],
            "planned_finish": fc["planned_finish"],
            "prob_finish_by_planned": fc["prob_finish_by_planned"],
            "prob_late_beyond_tolerance": fc["prob_late_beyond_tolerance"],
            "late_tolerance_days": fc["late_tolerance_days"],
            "runs": fc["runs"],
            "method": fc["method"],
            "drivers": drivers,
        },
    }


def main() -> None:
    import uvicorn
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    uvicorn.run(app, host=os.getenv("HOST", "0.0.0.0"), port=int(os.getenv("PORT", "8100")))


if __name__ == "__main__":
    main()
