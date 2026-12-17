import slack_bot.config  # noqa: F401
from core_tools.app_client import AppClient


def dispatch(tool_name: str, tool_input: dict, client: AppClient) -> object:
    """Run a tool as the Slack user, through the app service's gateway.

    The gateway authorizes (role, project, crew), filters the result and audits
    the call. Raises core_tools.app_client.AccessDenied when the user may not.
    """
    return client.call_tool(tool_name, dict(tool_input))
