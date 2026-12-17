import logging
import slack_bot.config as config  # must be first: triggers sys.path setup
from core_tools import clock
from core_tools.app_client import AccessDenied, GatewayError
from core_tools.llm import ToolCall, get_provider, run_tool_loop
from slack_bot import roles
from slack_bot.dispatcher import dispatch
from slack_bot.tool_defs import filter_tools

log = logging.getLogger(__name__)

_SYSTEM_BASE = (
    "You are a construction project assistant integrated into Slack. "
    "Answer questions about project schedule, defects, and compliance using the available tools. "
    "Be concise — Slack messages should be short. Use bullet points where helpful. "
    "Format for Slack mrkdwn, not Markdown: bold is *single asterisks* (never **double**), "
    "italic is _underscores_, bullets start with •, and there are no # headings or tables. "
    "When asked which projects exist or are running, call list_projects and list all of them. "
    "If data shows no issues, say so clearly. "
    "Each message is a fresh conversation with no memory of prior exchanges. "
    "Do NOT end replies with follow-up questions or suggestions — "
    "the user must @mention you again to ask more."
)


def handle_mention(user_id: str, text: str) -> str:
    """Process a Slack @mention and return the reply text."""
    client = roles.client_for(user_id)
    try:
        me = roles.get_identity(client)
    except GatewayError as exc:
        log.error("app service unavailable for %s: %s", user_id, exc)
        return "Something went wrong. Please try again."
    if me is None:
        return "You don't have access to this bot. Contact your admin."

    # Only advertise tools the role may call; the app service re-checks every call.
    tools = filter_tools(me.tools)

    system_prompt = (_SYSTEM_BASE + f" Today is {clock.today().isoformat()}; treat it as the current "
                     "date when talking about progress and delays.")
    if me.projects != "*":
        system_prompt += f" This user can access projects: {', '.join(sorted(me.projects))}."
    if me.crew:
        system_prompt += f" This user belongs to {me.crew}; schedule data is limited to that crew."

    def execute(call: ToolCall) -> tuple[str, bool]:
        try:
            return str(dispatch(call.name, call.arguments, client)), False
        except AccessDenied as exc:
            return f"Access denied: {exc}. Tell the user they lack permission.", True
        except Exception as exc:
            return f"Error: {exc}", True

    try:
        result = run_tool_loop(
            get_provider(config.BOT_MODEL),
            system=system_prompt,
            user_message=text,
            tools=tools,
            execute=execute,
            max_iterations=10,
            max_tokens=1024,
        )
    except Exception as exc:  # provider down / API error: never leak details into Slack
        log.error("LLM error for user %s: %s", user_id, exc)
        return "Something went wrong. Please try again."

    if result.stop_reason == "max_iterations":
        return "Request timed out after too many tool calls. Please try a more specific question."
    return result.final_text or "Done — no summary produced."
