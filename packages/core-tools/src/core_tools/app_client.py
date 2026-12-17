"""Client for the app service's tool gateway (POST /api/tools/{name}).

The MCP server and the Slack bot do not run tools or decide access: they send
each call to the app service, which authenticates the user, checks role and
project scope, forwards to the AI service, filters the result and audits it.

Identity is sent one of two ways:
  * a personal API key (cat_...) — the MCP server, forwarding its caller's key
  * the Slack bot's service token plus X-On-Behalf-Of: slack:<user id>
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from typing import Any

import httpx


class GatewayError(RuntimeError):
    """The app service is unreachable or failed."""


class NotAuthenticated(GatewayError):
    """401: unknown/disabled user, invalid or revoked key."""


class AccessDenied(GatewayError):
    """403: the user may not make this call (role, project or crew scope)."""


@dataclass(frozen=True)
class Identity:
    user_id: str
    name: str
    role: str
    projects: list[str] | str     # "*" = all projects
    crew: str | None
    tools: list[str] = field(default_factory=list)


def app_api_url() -> str:
    url = os.getenv("APP_API_URL")
    if not url:
        raise GatewayError("APP_API_URL is not set (the app service base URL, e.g. http://localhost:3001)")
    return url.rstrip("/")


class AppClient:
    def __init__(self, token: str, *, base_url: str | None = None, on_behalf_of: str | None = None,
                 surface: str | None = None, client: httpx.Client | None = None, timeout: float = 90.0):
        headers = {"authorization": f"Bearer {token}"}
        if on_behalf_of:
            headers["x-on-behalf-of"] = on_behalf_of
        if surface:
            headers["x-surface"] = surface
        self._headers = headers
        self._client = client or httpx.Client(base_url=base_url or app_api_url(), timeout=timeout)

    @classmethod
    def for_api_key(cls, api_key: str, *, surface: str = "mcp", **kw: Any) -> "AppClient":
        return cls(api_key, surface=surface, **kw)

    @classmethod
    def for_slack_user(cls, slack_user_id: str, **kw: Any) -> "AppClient":
        token = os.getenv("SLACK_BOT_SERVICE_TOKEN", "")
        if not token:
            raise GatewayError("SLACK_BOT_SERVICE_TOKEN is not set")
        return cls(token, on_behalf_of=f"slack:{slack_user_id}", **kw)

    def _request(self, method: str, path: str, json: Any = None) -> Any:
        try:
            res = self._client.request(method, f"/api{path}", json=json, headers=self._headers)
        except httpx.HTTPError as exc:
            raise GatewayError(f"app service unreachable: {exc}") from exc
        body = res.json() if res.headers.get("content-type", "").startswith("application/json") else None
        message = body.get("message") if isinstance(body, dict) else None
        if isinstance(message, list):
            message = "; ".join(map(str, message))
        if res.status_code == 401:
            raise NotAuthenticated(message or "not authenticated")
        if res.status_code == 403:
            raise AccessDenied(message or "access denied")
        if res.status_code in (400, 404):
            # The tool ran into bad input or a missing record: report it like a tool error.
            return {"error": message or res.reason_phrase}
        if res.is_error:
            raise GatewayError(message or f"HTTP {res.status_code}")
        return body

    def whoami(self) -> Identity | None:
        """The caller, or None if the key / Slack user is unknown or disabled."""
        try:
            me = self._request("GET", "/auth/me")
        except NotAuthenticated:
            return None
        return Identity(user_id=me["userId"], name=me["name"], role=me["role"], projects=me["projects"],
                        crew=me["crew"], tools=me["agentTools"])

    def call_tool(self, name: str, args: dict[str, Any] | None = None) -> Any:
        """Run a tool as the caller. Raises AccessDenied / NotAuthenticated / GatewayError."""
        return self._request("POST", f"/tools/{name}", json=args or {})
