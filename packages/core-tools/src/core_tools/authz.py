"""Shared authorization layer: who may call which tool, on which data.

Every user-facing surface (Slack bot, MCP server) resolves the caller to a
Principal and then calls guarded_call(). The policy lives here once, so the
surfaces cannot drift apart.

Three checks, in order:
  1. Authentication  — the caller must map to a known, enabled user.
  2. Tool permission — the user's role must allow the tool (RBAC).
  3. Data scope      — project_id / task_id arguments must fall inside the
                       user's assigned projects; workers are further limited
                       to tasks of their own crew (and results are filtered).
Every decision, allow or deny, is written to the audit log.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from core_tools import audit, data_layer
from core_tools.registry import TOOLS

_ROOT = Path(__file__).parents[4]
DEFAULT_USERS_FILE = _ROOT / "config" / "users.json"

# ---------------------------------------------------------------- policy

ALL_PROJECTS = "*"

ROLE_TOOLS: dict[str, frozenset[str]] = {
    "admin": frozenset(TOOLS),
    "pm": frozenset({
        "list_projects", "get_schedule_data", "analyze_progress_gap", "get_all_defects",
        "find_defects_by_type", "check_compliance", "lookup_regulation",
        "forecast_project", "search_regulations", "get_regulation_clause",
    }),
    # Building-code text is public reference data and safety clauses matter on site.
    "worker": frozenset({"list_projects", "get_schedule_data", "analyze_progress_gap",
                         "search_regulations", "get_regulation_clause"}),
}

# How each tool's arguments are scoped. None = reference data, no project scope.
TOOL_SCOPE: dict[str, str | None] = {
    "list_projects": "result",  # no arguments; the result is cut to the user's projects
    "get_schedule_data": "project",
    "analyze_progress_gap": "task",
    "get_all_defects": "project",
    "find_defects_by_type": "project",
    "check_compliance": "project",
    "lookup_regulation": None,
    "forecast_project": "project",
    "search_regulations": None,      # public building-code text
    "get_regulation_clause": None,
}


class AccessDenied(Exception):
    """Raised when a principal is not allowed to perform an action."""


@dataclass(frozen=True)
class Principal:
    user_id: str
    name: str
    role: str
    projects: frozenset[str] | str  # ALL_PROJECTS or explicit set
    crew: str | None = None

    def can_see_project(self, project_id: str) -> bool:
        return self.projects == ALL_PROJECTS or project_id in self.projects

    def allowed_tools(self) -> list[str]:
        allowed = ROLE_TOOLS.get(self.role, frozenset())
        return [name for name in TOOLS if name in allowed]  # stable order


# ---------------------------------------------------------------- user directory

def hash_api_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_api_key() -> str:
    return "cat_" + secrets.token_urlsafe(32)


class UserDirectory:
    """Users loaded from a JSON file; reloaded automatically when the file changes.

    API keys are stored only as SHA-256 hashes, never in plaintext.
    """

    def __init__(self, path: Path | str | None = None):
        self.path = Path(path or os.getenv("USERS_FILE") or DEFAULT_USERS_FILE)
        self._lock = threading.Lock()
        self._mtime: float | None = None
        self._raw: list[dict[str, Any]] = []
        self._principals: dict[str, Principal] = {}

    # -- loading
    def _ensure_loaded(self) -> None:
        mtime = self.path.stat().st_mtime
        if mtime == self._mtime:
            return
        with self._lock:
            if mtime == self._mtime:
                return
            raw = json.loads(self.path.read_text())["users"]
            principals = {}
            for entry in raw:
                p = _parse_user(entry)
                if p.user_id in principals:
                    raise ValueError(f"Duplicate user id {p.user_id!r} in {self.path}")
                principals[p.user_id] = p
            self._raw, self._principals, self._mtime = raw, principals, mtime

    def _enabled(self) -> list[dict[str, Any]]:
        self._ensure_loaded()
        return [u for u in self._raw if not u.get("disabled")]

    # -- lookups
    def by_id(self, user_id: str) -> Principal | None:
        for u in self._enabled():
            if u["id"] == user_id:
                return self._principals[user_id]
        return None

    def by_slack_id(self, slack_id: str) -> Principal | None:
        for u in self._enabled():
            if u.get("slack_id") == slack_id:
                return self._principals[u["id"]]
        return None

    def by_api_key(self, token: str) -> Principal | None:
        if not token:
            return None
        digest = hash_api_key(token)
        match = None
        # Compare against every stored hash in constant time; don't short-circuit.
        for u in self._enabled():
            for stored in u.get("api_key_sha256", []):
                if hmac.compare_digest(stored, digest):
                    match = u["id"]
        return self._principals[match] if match else None

    # -- key management (used by the keygen CLI)
    def add_api_key(self, user_id: str) -> str:
        data = json.loads(self.path.read_text())
        for u in data["users"]:
            if u["id"] == user_id:
                token = generate_api_key()
                u.setdefault("api_key_sha256", []).append(hash_api_key(token))
                self.path.write_text(json.dumps(data, indent=2) + "\n")
                self._mtime = None
                return token
        raise KeyError(f"Unknown user id {user_id!r}")


def _parse_user(entry: dict[str, Any]) -> Principal:
    uid = entry.get("id")
    role = entry.get("role")
    if not uid or role not in ROLE_TOOLS:
        raise ValueError(f"Invalid user entry (id/role): {entry!r}")
    projects = entry.get("projects")
    if projects == ALL_PROJECTS:
        if role != "admin":
            raise ValueError(f"Only admins may have access to all projects: {uid}")
        scope: frozenset[str] | str = ALL_PROJECTS
    elif isinstance(projects, list) and projects:
        scope = frozenset(projects)
    else:
        raise ValueError(f"User {uid} must list projects (or '*' for admin)")
    crew = entry.get("crew")
    if role == "worker" and not crew:
        raise ValueError(f"Worker {uid} must have a crew")
    return Principal(user_id=uid, name=entry.get("name", uid), role=role, projects=scope, crew=crew)


# ---------------------------------------------------------------- authorization

def authorize(principal: Principal | None, tool_name: str, args: dict[str, Any]) -> None:
    """Raise AccessDenied unless principal may call tool_name with args."""
    if principal is None:
        raise AccessDenied("unauthenticated")
    if tool_name not in TOOLS:
        raise AccessDenied(f"unknown tool {tool_name!r}")
    if tool_name not in ROLE_TOOLS.get(principal.role, frozenset()):
        raise AccessDenied(f"role {principal.role!r} may not call {tool_name!r}")

    scope = TOOL_SCOPE.get(tool_name)
    if scope == "project":
        _check_project(principal, args.get("project_id"))
    elif scope == "task":
        _check_task(principal, args.get("task_id"))


def _check_project(principal: Principal, project_id: Any) -> None:
    if not isinstance(project_id, str) or not principal.can_see_project(project_id):
        raise AccessDenied(f"no access to project {project_id!r}")


def _check_task(principal: Principal, task_id: Any) -> None:
    if not isinstance(task_id, str):
        raise AccessDenied("task_id required")
    row = data_layer.get_task(task_id)
    if row is None:
        if principal.projects == ALL_PROJECTS:
            return  # let the tool report "not found"
        # Same message as a scope failure: don't reveal whether the task exists.
        raise AccessDenied(f"no access to task {task_id!r}")
    if not principal.can_see_project(row["project_id"]):
        raise AccessDenied(f"no access to task {task_id!r}")
    if principal.role == "worker" and row["assigned_crew"] != principal.crew:
        raise AccessDenied(f"no access to task {task_id!r}")


def scope_result(principal: Principal, tool_name: str, result: Any) -> Any:
    """Filter a tool result down to what the principal may see."""
    if tool_name == "list_projects" and isinstance(result, list):
        result = [p for p in result if principal.can_see_project(p["project_id"])]
    if (
        principal.role == "worker"
        and tool_name == "get_schedule_data"
        and isinstance(result, dict)
        and "tasks" in result
    ):
        tasks = [t for t in result["tasks"] if t.get("crew") == principal.crew]
        result = dict(result)
        result["tasks"] = tasks
        # Recompute aggregates so totals don't leak other crews' data.
        result["total_tasks"] = len(tasks)
        result["overdue_tasks"] = sum(1 for t in tasks if t.get("overdue"))
        result["critical_path_overdue"] = sum(
            1 for t in tasks if t.get("overdue") and t.get("is_critical_path")
        )
        result["scoped_to_crew"] = principal.crew
    return result


def guarded_call(
    principal: Principal | None,
    tool_name: str,
    args: dict[str, Any],
    *,
    surface: str,
) -> Any:
    """Authorize, execute, scope and audit one tool call. Raises AccessDenied."""
    uid = principal.user_id if principal else None
    role = principal.role if principal else None
    try:
        authorize(principal, tool_name, args)
    except AccessDenied as exc:
        audit.record(surface=surface, user_id=uid, role=role, action="tool",
                     target=tool_name, args=args, decision="deny", reason=str(exc))
        raise

    start = time.perf_counter()
    try:
        result = scope_result(principal, tool_name, TOOLS[tool_name](**args))
    except Exception as exc:
        audit.record(surface=surface, user_id=uid, role=role, action="tool",
                     target=tool_name, args=args, decision="error",
                     reason=f"{type(exc).__name__}: {exc}",
                     duration_ms=(time.perf_counter() - start) * 1000)
        raise
    audit.record(surface=surface, user_id=uid, role=role, action="tool",
                 target=tool_name, args=args, decision="allow",
                 duration_ms=(time.perf_counter() - start) * 1000,
                 result_size=_size(result))
    return result


def guard_project_access(
    principal: Principal | None,
    project_id: str,
    *,
    required_tools: tuple[str, ...],
    surface: str,
    action: str,
    target: str,
) -> None:
    """Authorize non-tool access (MCP resources/prompts) to a project's data.

    The principal must be allowed every tool in required_tools — i.e. a
    resource that bundles schedule + compliance data needs both permissions.
    """
    uid = principal.user_id if principal else None
    role = principal.role if principal else None
    try:
        if principal is None:
            raise AccessDenied("unauthenticated")
        allowed = ROLE_TOOLS.get(principal.role, frozenset())
        missing = [t for t in required_tools if t not in allowed]
        if missing:
            raise AccessDenied(f"role {principal.role!r} lacks {', '.join(missing)}")
        _check_project(principal, project_id)
    except AccessDenied as exc:
        audit.record(surface=surface, user_id=uid, role=role, action=action,
                     target=target, args={"project_id": project_id},
                     decision="deny", reason=str(exc))
        raise
    audit.record(surface=surface, user_id=uid, role=role, action=action,
                 target=target, args={"project_id": project_id}, decision="allow")


def _size(result: Any) -> int | None:
    if isinstance(result, list):
        return len(result)
    if isinstance(result, dict) and isinstance(result.get("tasks"), list):
        return len(result["tasks"])
    return None
