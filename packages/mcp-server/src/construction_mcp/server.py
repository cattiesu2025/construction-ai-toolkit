"""Construction MCP server with authentication and per-user authorization.

Identity:
  * stdio (local)          — the process runs as the user named by MCP_USER_ID.
  * streamable-http        — every request must carry `Authorization: Bearer <api key>`;
                             keys are issued with `construction-mcp-keygen <user_id>`
                             and stored only as SHA-256 hashes in config/users.json.
Authorization is delegated to core_tools.authz, the same policy the Slack bot uses.
Unidentified callers are denied (fail closed).
"""
import os
import construction_mcp._pathsetup  # noqa: F401 — must be first import
from mcp.server.auth.middleware.bearer_auth import AuthenticatedUser
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.fastmcp import FastMCP
from mcp.types import Tool as MCPTool

from core_tools import audit
from core_tools.authz import (
    Principal, UserDirectory, guard_project_access, guarded_call,
)
from construction_mcp import prompts, resources

SCOPE = "construction"
SURFACE = "mcp"


class ApiKeyVerifier(TokenVerifier):
    """Validates Bearer API keys against the shared user directory."""

    def __init__(self, directory: UserDirectory):
        self.directory = directory

    async def verify_token(self, token: str) -> AccessToken | None:
        principal = self.directory.by_api_key(token)
        if principal is None:
            audit.record(surface=SURFACE, user_id=None, role=None, action="auth",
                         target="bearer", args={}, decision="deny", reason="invalid api key")
            return None
        return AccessToken(token=token, client_id=principal.user_id, scopes=[SCOPE])


class SecureFastMCP(FastMCP):
    """FastMCP that knows who is calling and hides tools the caller may not use."""

    def __init__(self, *args, directory: UserDirectory, **kwargs):
        super().__init__(*args, **kwargs)
        self.directory = directory

    def current_principal(self) -> Principal | None:
        try:
            request = self._mcp_server.request_context.request
        except LookupError:
            request = None
        if request is not None:  # HTTP transport: identity comes only from the token
            user = request.scope.get("user")
            if isinstance(user, AuthenticatedUser):
                return self.directory.by_id(user.access_token.client_id)
            return None
        if self.settings.auth is not None:
            return None  # auth-enabled server: never fall back to a local identity
        user_id = os.getenv("MCP_USER_ID")  # stdio: local process identity
        return self.directory.by_id(user_id) if user_id else None

    async def list_tools(self) -> list[MCPTool]:
        principal = self.current_principal()
        allowed = set(principal.allowed_tools()) if principal else set()
        return [t for t in await super().list_tools() if t.name in allowed]


def build_server(
    *,
    require_auth: bool,
    directory: UserDirectory | None = None,
    public_url: str | None = None,
) -> SecureFastMCP:
    directory = directory or UserDirectory()
    auth_kwargs = {}
    if require_auth:
        url = public_url or os.getenv("MCP_PUBLIC_URL") or f"http://localhost:{os.getenv('PORT', '8000')}"
        auth_kwargs = {
            "token_verifier": ApiKeyVerifier(directory),
            "auth": AuthSettings(issuer_url=url, resource_server_url=url, required_scopes=[SCOPE]),
        }
    server = SecureFastMCP("construction-tools", host="0.0.0.0", directory=directory, **auth_kwargs)

    def call(tool: str, **args):
        return guarded_call(server.current_principal(), tool, args, surface=SURFACE)

    def guard(project_id: str, target: str, action: str, *required: str) -> None:
        guard_project_access(server.current_principal(), project_id, required_tools=required,
                             surface=SURFACE, action=action, target=target)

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

    @server.resource("regulation://{clause_id}")
    def regulation_resource(clause_id: str) -> str:
        """Full text of one regulation clause (e.g. regulation://WHSR2011-R291), with its attribution."""
        return resources.render_clause_markdown(call("get_regulation_clause", clause_id=clause_id))

    @server.resource("project://{project_id}")
    def project_resource(project_id: str) -> str:
        """Full project context — load when discussing a specific project.

        Provides: project details, schedule summary, compliance overview.
        """
        guard(project_id, f"project://{project_id}", "resource", "get_schedule_data", "check_compliance")
        return resources.get_project_summary(project_id)

    @server.resource("schedule://{project_id}")
    def schedule_resource(project_id: str) -> str:
        """Project schedule as a markdown table with overdue indicators."""
        return resources.render_schedule_markdown(call("get_schedule_data", project_id=project_id))

    @server.resource("compliance://{project_id}")
    def compliance_resource(project_id: str) -> str:
        """Project compliance checklist with pass/fail/review status for all regulations."""
        guard(project_id, f"compliance://{project_id}", "resource", "check_compliance")
        return resources.get_compliance_checklist(project_id)

    # ============ PROMPTS ============

    @server.prompt()
    def daily_report_template(project_id: str) -> str:
        """Generate today's site daily report for a project."""
        guard(project_id, "daily_report_template", "prompt", "check_compliance", "find_defects_by_type")
        return prompts.daily_report(project_id)

    @server.prompt()
    def risk_assessment_template(project_id: str) -> str:
        """Run a comprehensive risk assessment for a project."""
        guard(project_id, "risk_assessment_template", "prompt", "check_compliance", "find_defects_by_type")
        return prompts.risk_assessment(project_id)

    return server


# HTTP mode (PORT set) always requires authentication; stdio trusts the local user.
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


def keygen() -> None:
    """CLI: issue a new API key for a user. The plaintext key is shown once."""
    import sys
    if len(sys.argv) != 2:
        sys.exit("usage: construction-mcp-keygen <user_id>")
    directory = UserDirectory()
    try:
        token = directory.add_api_key(sys.argv[1])
    except KeyError as exc:
        sys.exit(str(exc))
    print(f"API key for {sys.argv[1]} (store it now; only its hash is saved to {directory.path}):")
    print(token)


if __name__ == "__main__":
    main()
