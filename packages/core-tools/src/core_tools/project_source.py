"""Where the AI service gets project data it does not own.

Projects, tasks, dependencies, defects and compliance records belong to the app
service (web/api). Two sources serve them in the same row shape (snake_case
keys, ISO date strings, plain numbers):

  ApiProjectSource      the app service's internal API — used when
                        APP_API_URL is set (deployments, docker compose)
  FixtureProjectSource  the bundled sample dataset in data/ — the default, so
                        tests, evals and the CLI run with no other service up

Most tools need several views of one project (tasks, edges, defects, ...).
A `request_scope()` caches each project snapshot for the length of one tool
call or agent run, so a ReAct loop that checks ten things about a project
makes one request and sees one consistent version of the data.
"""
from __future__ import annotations

import contextvars
import csv
import json
import os
from contextlib import contextmanager
from functools import cached_property
from pathlib import Path
from typing import Any, Iterator, Protocol

import httpx

DATA_DIR = Path(__file__).parents[4] / "data"

Row = dict[str, Any]


class Snapshot(dict):
    """{"project": Row, "tasks": [Row], "dependencies": [(pred, succ)],
    "defects": [Row], "compliance": [Row]} — lists sorted by id."""


class ProjectSource(Protocol):
    def list_projects(self) -> list[Row]: ...
    def snapshot(self, project_id: str) -> Snapshot | None: ...
    def tasks_by_ids(self, task_ids: list[str]) -> list[Row]: ...
    def regulation_register(self, keyword: str) -> list[Row]: ...


class ProjectDataUnavailable(RuntimeError):
    """The app service could not be reached or answered with an error."""


# ---------------------------------------------------------------- app service API

class ApiProjectSource:
    """Reads /api/internal on the app service with the internal service token."""

    def __init__(self, base_url: str, token: str, *, client: httpx.Client | None = None,
                 timeout: float = 10.0):
        self._client = client or httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"authorization": f"Bearer {token}"},
            timeout=timeout,
        )

    def _get(self, path: str, **params: Any) -> Any:
        try:
            res = self._client.get(f"/api/internal{path}", params=params or None)
        except httpx.HTTPError as exc:
            raise ProjectDataUnavailable(f"app service unreachable: {exc}") from exc
        if res.status_code == 404:
            return None
        if res.is_error:
            raise ProjectDataUnavailable(f"app service {path} -> HTTP {res.status_code}")
        return res.json()

    def list_projects(self) -> list[Row]:
        return self._get("/projects")

    def snapshot(self, project_id: str) -> Snapshot | None:
        data = self._get(f"/projects/{project_id}/snapshot")
        if data is None:
            return None
        data["dependencies"] = [tuple(e) for e in data["dependencies"]]
        return Snapshot(data)

    def tasks_by_ids(self, task_ids: list[str]) -> list[Row]:
        return self._get("/tasks", ids=",".join(task_ids)) if task_ids else []

    def regulation_register(self, keyword: str) -> list[Row]:
        return self._get("/regulation-register", q=keyword)


# ---------------------------------------------------------------- bundled fixture

def _opt(v: str) -> str | None:
    return v or None


def _num(v: str) -> float:
    return float(v) if v else 0.0


def _bool(v: str) -> bool:
    return v.strip().lower() == "true"


_CONVERT: dict[str, dict[str, Any]] = {
    "projects.csv": {"latitude": float, "longitude": float, "budget_aud": float},
    "tasks.csv": {"actual_start": _opt, "actual_end": _opt, "actual_progress_pct": _num,
                  "is_critical_path": _bool, "notes": _opt},
    "defects.csv": {"task_id": _opt, "resolved_date": _opt, "cost_to_fix_aud": _num},
    "compliance.csv": {"notes": _opt},
}


class FixtureProjectSource:
    """The sample dataset in data/, read once. The same files seed the app service."""

    def __init__(self, data_dir: Path = DATA_DIR):
        self.data_dir = data_dir

    def _csv(self, name: str) -> list[Row]:
        conv = _CONVERT[name]
        with (self.data_dir / name).open(newline="", encoding="utf-8") as fh:
            return [{k: conv.get(k, str)(v) for k, v in row.items()} for row in csv.DictReader(fh)]

    @cached_property
    def _tables(self) -> dict[str, Any]:
        graph = json.loads((self.data_dir / "task_dependencies.json").read_text())
        edges: set[tuple[str, str]] = set()
        for task_id, node in graph.items():
            edges.update((p, task_id) for p in node["predecessors"])
            edges.update((task_id, s) for s in node["successors"])
        return {
            "projects": sorted(self._csv("projects.csv"), key=lambda r: r["project_id"]),
            "tasks": sorted(self._csv("tasks.csv"), key=lambda r: r["task_id"]),
            "defects": sorted(self._csv("defects.csv"), key=lambda r: r["defect_id"]),
            "compliance": sorted(self._csv("compliance.csv"), key=lambda r: r["compliance_id"]),
            "edges": sorted(edges),
        }

    def list_projects(self) -> list[Row]:
        return [dict(r) for r in self._tables["projects"]]

    def snapshot(self, project_id: str) -> Snapshot | None:
        t = self._tables
        project = next((p for p in t["projects"] if p["project_id"] == project_id), None)
        if project is None:
            return None
        tasks = [dict(r) for r in t["tasks"] if r["project_id"] == project_id]
        ids = {r["task_id"] for r in tasks}
        return Snapshot(
            project=dict(project),
            tasks=tasks,
            dependencies=[e for e in t["edges"] if e[1] in ids],
            defects=[dict(r) for r in t["defects"] if r["project_id"] == project_id],
            compliance=[dict(r) for r in t["compliance"] if r["project_id"] == project_id],
        )

    def tasks_by_ids(self, task_ids: list[str]) -> list[Row]:
        wanted = set(task_ids)
        return [dict(r) for r in self._tables["tasks"] if r["task_id"] in wanted]

    def regulation_register(self, keyword: str) -> list[Row]:
        needle = keyword.lower()
        seen: dict[tuple[str, str, str], Row] = {}
        for r in self._tables["compliance"]:
            key = (r["regulation_code"], r["regulation_name"], r["category"])
            if any(needle in v.lower() for v in key):
                seen[key] = {"regulation_code": key[0], "regulation_name": key[1], "category": key[2]}
        return [seen[k] for k in sorted(seen)]


# ---------------------------------------------------------------- selection + caching

_source: ProjectSource | None = None
_scope: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar("project_scope", default=None)


def get_source() -> ProjectSource:
    """APP_API_URL set → the app service; otherwise the bundled fixture."""
    global _source
    if _source is None:
        url = os.getenv("APP_API_URL")
        if url:
            token = os.getenv("INTERNAL_API_TOKEN") or ""
            if not token:
                raise RuntimeError("APP_API_URL is set but INTERNAL_API_TOKEN is not")
            _source = ApiProjectSource(url, token)
        else:
            _source = FixtureProjectSource()
    return _source


def set_source(source: ProjectSource | None) -> None:
    """Replace the source (tests); None re-reads the environment on next use."""
    global _source
    _source = source


@contextmanager
def request_scope() -> Iterator[None]:
    """Cache snapshots until the block ends (one tool call, one agent run)."""
    if _scope.get() is not None:  # nested: reuse the outer cache
        yield
        return
    token = _scope.set({})
    try:
        yield
    finally:
        _scope.reset(token)


def _cached(key: str, load):
    cache = _scope.get()
    if cache is None:
        return load()
    if key not in cache:
        cache[key] = load()
    return cache[key]


def list_projects() -> list[Row]:
    return _cached("projects", lambda: get_source().list_projects())


def snapshot(project_id: str) -> Snapshot | None:
    return _cached(f"snapshot:{project_id}", lambda: get_source().snapshot(project_id))


def tasks_by_ids(task_ids: list[str]) -> list[Row]:
    ids = sorted(set(task_ids))
    return _cached("tasks:" + ",".join(ids), lambda: get_source().tasks_by_ids(ids))


def regulation_register(keyword: str) -> list[Row]:
    return _cached(f"register:{keyword.lower()}", lambda: get_source().regulation_register(keyword))
