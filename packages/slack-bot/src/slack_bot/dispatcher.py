import slack_bot.config  # noqa: F401
from core_tools.authz import Principal, guarded_call


def dispatch(tool_name: str, tool_input: dict, principal: Principal) -> object:
    """Execute a tool call through the shared authorization layer.

    Raises core_tools.authz.AccessDenied if the principal may not make this call
    (wrong role, project outside their assignment, task outside their crew).
    """
    return guarded_call(principal, tool_name, dict(tool_input), surface="slack")
