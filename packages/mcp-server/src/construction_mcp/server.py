"""Construction MCP server — a client of the app service's tool gateway.

Identity:
  * streamable-http  — every request carries `Authorization: Bearer <api key>`
                       (a personal key issued by the app service: web Permissions
                       page or `npm run keygen --workspace api -- <user>`).
  * stdio (local)    — the process acts as the owner of MCP_API_KEY.

This server holds no user list, no policy and no data. Each tool call is sent,
with the caller's key, to the app service (APP_API_URL), which authenticates,
checks role and project scope, runs the tool on the AI service, filters the
result and audits it. Unidentified callers are denied (fail closed).
"""
import os
import time
from typing import Any, Callable

import construction_mcp._pathsetup  # noqa: F401 — must be first import
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.types import Tool as MCPTool

from core_tools.app_client import AccessDenied, AppClient, Identity
from construction_mcp import prompts, resources

SCOPE = "construction"
IDENTITY_TTL_SECONDS = 30

ClientFactory = Callable[[str], AppClient]


def default_client_factory(api_key: str) -> AppClient:
    return AppClient.for_api_key(api_key, surface="mcp")


class IdentityCache:
    """Short-lived cache of key → identity, so listing tools does not cost a round trip
    per request. Authorization never relies on it: the gateway re-checks every call."""

    def __init__(self, factory: ClientFactory, ttl: float = IDENTITY_TTL_SECONDS):
        self.factory, self.ttl = factory, ttl
        self._entries: dict[str, tuple[float, Identity | None]] = {}

    def get(self, api_key: str) -> Identity | None:
        hit = self._entries.get(api_key)
        if hit and hit[0] > time.monotonic():
            return hit[1]
        identity = self.factory(api_key).whoami()
        self._entries[api_key] = (time.monotonic() + self.ttl, identity)
        return identity


class ApiKeyVerifier(TokenVerifier):
    """Validates Bearer API keys with the app service."""

    def __init__(self, identities: IdentityCache):
        self.identities = identities

    async def verify_token(self, token: str) -> AccessToken | None:
        identity = self.identities.get(token)
        if identity is None:
            return None  # the app service records the failed attempt
        return AccessToken(token=token, client_id=identity.user_id, scopes=[SCOPE])


class SecureFastMCP(FastMCP):
    """FastMCP that knows the caller's key and hides tools the caller may not use."""

    def __init__(self, *args, client_factory: ClientFactory, **kwargs):
        super().__init__(*args, **kwargs)
        self.client_factory = client_factory
        self.identities = IdentityCache(client_factory)

    def current_api_key(self) -> str | None:
        try:
            request = self._mcp_server.request_context.request
        except LookupError:
            request = None
        if request is not None:  # HTTP transport: identity comes only from the token
            user = request.scope.get("user")
            return user.access_token.token if isinstance(user, AuthenticatedUser) else None
        if self.settings.auth is not None:
            return None  # auth-enabled server: never fall back to a local identity
        return os.getenv("MCP_API_KEY") or None  # stdio: local process identity

    def current_client(self) -> AppClient:
        key = self.current_api_key()
        if not key:
            raise AccessDenied("unauthenticated: no API key")
        return self.client_factory(key)

    async def list_tools(self) -> list[MCPTool]:
        key = self.current_api_key()
        identity = self.identities.get(key) if key else None
        allowed = set(identity.tools) if identity else set()
        return [t for t in await super().list_tools() if t.name in allowed]


def build_server(
    *,
    require_auth: bool,
    client_factory: ClientFactory | None = None,
    public_url: str | None = None,
) -> SecureFastMCP:
    factory = client_factory or default_client_factory
    auth_kwargs: dict[str, Any] = {}
    if require_auth:
        url = public_url or os.getenv("MCP_PUBLIC_URL") or f"http://localhost:{os.getenv('PORT', '8000')}"
        auth_kwargs = {
            "token_verifier": ApiKeyVerifier(IdentityCache(factory)),
            "auth": AuthSettings(issuer_url=url, resource_server_url=url, required_scopes=[SCOPE]),
        }
    server = SecureFastMCP("construction-tools", host="0.0.0.0", client_factory=factory, **auth_kwargs)

    def call(tool: str, **args):
        """Run a tool as the caller; the app service authorizes and audits it."""
        return server.current_client().call_tool(tool, args)

    def project_row(project_id: str) -> dict | None:
        return next((p for p in call("list_projects") if p["project_id"] == project_id), None)

    # ============ TOOLS ============

    @server.tool()
    def list_projects() -> list[dict]:
        """List every project you can access, with name, client, city, type,
        manager, start and planned end dates, and status as of today
        (not_started, in_progress, completed)."""
        return call("list_projects")

    @server.tool()
    def find_defects_by_type(project_id: str, defect_type: str) -> list[dict]:
        """Find all defects of a specific type in a project.

        Args:
            project_id: The project identifier e.g. 'PRJ-001'
            defect_type: Type of defect — 'structural', 'electrical', 'plumbing', 'finish', 'civil'
        """
        return call("find_defects_by_type", project_id=project_id, defect_type=defect_type)

    @server.tool()
    def check_compliance(project_id: str) -> dict:
        """Check compliance status for an Australian construction project against NCC and state standards.

        Args:
            project_id: The project identifier e.g. 'PRJ-001'
        """
        return call("check_compliance", project_id=project_id)

    @server.tool()
    def lookup_regulation(keyword: str) -> list[dict]:
        """Search the regulation register by keyword: returns code, name and category of
        matching NCC / state regulations (no regulation text, no project status — use
        check_compliance for a project's compliance status).

        Args:
            keyword: Search keyword e.g. 'fire safety', 'structural', 'WHS', 'heritage'
        """
        return call("lookup_regulation", keyword=keyword)

    @server.tool()
    def get_schedule_data(project_id: str) -> dict:
        """Get planned vs actual schedule for all tasks in a project.

        Args:
            project_id: The project identifier e.g. 'PRJ-001'
        """
        return call("get_schedule_data", project_id=project_id)

    @server.tool()
    def analyze_progress_gap(task_id: str) -> dict:
        """Analyse the deviation between planned and actual progress for a specific task.

        Args:
            task_id: Task ID e.g. 'T003'
        """
        return call("analyze_progress_gap", task_id=task_id)

    @server.tool()
    def forecast_project(project_id: str, on_date: str | None = None) -> dict:
        """Monte Carlo forecast of a project's finish date: P10/P50/P80/P90, the
        probability of finishing by the planned date, each task's finish range
        and criticality, and (with on_date) which tasks are likely in progress
        that day. Durations come from real project data (DSLIB) adjusted for
        the city's seasonal rain days.

        Args:
            project_id: The project identifier e.g. 'PRJ-001'
            on_date: optional ISO date e.g. '2025-03-01'
        """
        args = {"project_id": project_id}
        if on_date:
            args["on_date"] = on_date
        return call("forecast_project", **args)

    @server.tool()
    def search_regulations(query: str, top_k: int = 5, source: str | None = None) -> dict:
        """Search the text of Australian work health and safety regulations (WHS Regulations
        2011, the model the states follow) for clauses relevant to a question, e.g. asbestos
        removal, falls, excavation, scaffolding licences. Hybrid retrieval (keyword + vector).
        Cite clause_ids from the results only; an empty result means the loaded regulations
        do not cover the question.

        Args:
            query: The question in plain words
            top_k: Number of clauses, 1-10
            source: Optional source filter: 'WHS' (or 'NCC' where loaded locally)
        """
        args = {"query": query, "top_k": top_k}
        if source:
            args["source"] = source
        return call("search_regulations", **args)

    @server.tool()
    def get_regulation_clause(clause_id: str) -> dict:
        """Full text of one regulation clause.

        Args:
            clause_id: e.g. 'WHSR2011-R291', or a bare ref such as 'R291'
        """
        return call("get_regulation_clause", clause_id=clause_id)

    # ============ RESOURCES ============
    # Each resource is assembled from tool calls, so it needs every permission
    # those calls need, checked by the gateway call by call.

    @server.resource("regulation://{clause_id}")
    def regulation_resource(clause_id: str) -> str:
        """Full text of one regulation clause (e.g. regulation://WHSR2011-R291), with its attribution."""
        return resources.render_clause_markdown(call("get_regulation_clause", clause_id=clause_id))

    @server.resource("project://{project_id}")
    def project_resource(project_id: str) -> str:
        """Full project context — load when discussing a specific project.

        Provides: project details, schedule summary, compliance overview.
        """
        schedule = call("get_schedule_data", project_id=project_id)
        comp = call("check_compliance", project_id=project_id)
        return resources.render_project_summary(project_id, project_row(project_id), schedule, comp)

    @server.resource("schedule://{project_id}")
    def schedule_resource(project_id: str) -> str:
        """Project schedule as a markdown table with overdue indicators."""
        return resources.render_schedule_markdown(call("get_schedule_data", project_id=project_id))

    @server.resource("compliance://{project_id}")
    def compliance_resource(project_id: str) -> str:
        """Project compliance checklist with pass/fail/review status for all regulations."""
        return resources.render_compliance_checklist(project_id, call("check_compliance", project_id=project_id))

    # ============ PROMPTS ============
    # A prompt only names tools; the caller must still be allowed to run them.
    # Requiring check_compliance here keeps roles without it from getting a
    # workflow they cannot complete.

    @server.prompt()
    def daily_report_template(project_id: str) -> str:
        """Generate today's site daily report for a project."""
        call("check_compliance", project_id=project_id)
        return prompts.daily_report(project_id, project_row(project_id))

    @server.prompt()
    def risk_assessment_template(project_id: str) -> str:
        """Run a comprehensive risk assessment for a project."""
        call("check_compliance", project_id=project_id)
        return prompts.risk_assessment(project_id, project_row(project_id))

    return server


# HTTP mode (PORT set) always requires authentication; stdio acts as MCP_API_KEY's owner.
mcp = build_server(require_auth=bool(os.getenv("PORT")))


def main() -> None:
    global mcp
    if port_env := os.getenv("PORT"):
        if mcp.settings.auth is None:  # PORT appeared after import: rebuild with auth
            mcp = build_server(require_auth=True)
        mcp.settings.port = int(port_env)
        mcp.run(transport="streamable-http")
    else:
        mcp.run(transport="stdio")


if __name__ == "__main__":
    main()
