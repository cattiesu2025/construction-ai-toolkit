"""An in-process stand-in for the app service's tool gateway (web/api /api/tools).

The MCP server and Slack bot tests talk to this through httpx.MockTransport, so
the real AppClient code (headers, status mapping) runs. It authenticates and
scopes like the app service, coarsely — enough to check that the Python
clients pass identity through and surface denials. The real policy is tested
in web/api (Jest) and end to end against the running services.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field

import httpx

from core_tools.app_client import AppClient
from core_tools.registry import TOOLS

WORKER_TOOLS = ["list_projects", "get_schedule_data", "analyze_progress_gap",
                "search_regulations", "get_regulation_clause"]
SLACK_TOKEN = "svc-slack-test"


@dataclass
class User:
    user_id: str
    role: str
    projects: list[str] | str
    crew: str | None = None
    slack_id: str | None = None
    disabled: bool = False

    @property
    def tools(self) -> list[str]:
        return list(TOOLS) if self.role != "worker" else WORKER_TOOLS

    def sees(self, project_id: str) -> bool:
        return self.projects == "*" or project_id in self.projects


@dataclass
class FakeGateway:
    keys: dict[str, User] = field(default_factory=lambda: {
        "cat_admin": User("admin", "admin", "*", slack_id="UADMIN001"),
        "cat_pm": User("pm1", "pm", ["PRJ-001"], slack_id="UPM000001"),
        "cat_worker": User("worker1", "worker", ["PRJ-001"], crew="Alpha Crew", slack_id="UWORKER01"),
    })
    requests: list[httpx.Request] = field(default_factory=list)

    def _caller(self, req: httpx.Request) -> User | None:
        token = req.headers.get("authorization", "").removeprefix("Bearer ")
        if token == SLACK_TOKEN:
            slack_id = req.headers.get("x-on-behalf-of", "").removeprefix("slack:")
            user = next((u for u in self.keys.values() if u.slack_id == slack_id), None)
        else:
            user = self.keys.get(token)
        return None if user is None or user.disabled else user

    def handle(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        user = self._caller(req)
        if user is None:
            return httpx.Response(401, json={"message": "invalid api key", "statusCode": 401})
        path = req.url.path
        if path == "/api/auth/me":
            return httpx.Response(200, json={
                "userId": user.user_id, "name": user.user_id, "role": user.role,
                "projects": user.projects, "crew": user.crew, "agentTools": user.tools,
            })
        if path.startswith("/api/tools/"):
            name = path.removeprefix("/api/tools/")
            args = json.loads(req.content or b"{}")
            if name not in user.tools:
                return httpx.Response(403, json={"message": f"role '{user.role}' may not call '{name}'"})
            if "project_id" in args and not user.sees(args["project_id"]):
                return httpx.Response(403, json={"message": f"no access to project '{args['project_id']}'"})
            result = TOOLS[name](**args)
            if name == "list_projects":
                result = [p for p in result if user.sees(p["project_id"])]
            if name == "get_schedule_data" and user.role == "worker" and "tasks" in result:
                result["tasks"] = [t for t in result["tasks"] if t["crew"] == user.crew]
            return httpx.Response(200, json=result)
        return httpx.Response(404, json={"message": "not found"})

    def client(self, token: str, **kw) -> AppClient:
        http = httpx.Client(transport=httpx.MockTransport(self.handle), base_url="http://app")
        return AppClient(token, client=http, **kw)
