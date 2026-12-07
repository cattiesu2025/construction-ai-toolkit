import logging
import anthropic
import slack_bot.config as config  # must be first: triggers sys.path setup
from core_tools.authz import ALL_PROJECTS, AccessDenied
from slack_bot import roles
from slack_bot.dispatcher import dispatch
from slack_bot.tool_defs import filter_tools

log = logging.getLogger(__name__)

_client = anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY)

_SYSTEM_BASE = (
    "You are a construction project assistant integrated into Slack. "
    "Answer questions about project schedule, defects, and compliance using the available tools. "
    "Be concise — Slack messages should be short. Use bullet points where helpful. "
    "If data shows no issues, say so clearly. "
    "Each message is a fresh conversation with no memory of prior exchanges. "
    "Do NOT end replies with follow-up questions or suggestions — "
    "the user must @mention you again to ask more."
)


def handle_mention(user_id: str, text: str) -> str:
    """Process a Slack @mention and return the reply text."""
    principal = roles.get_principal(user_id)
    if principal is None:
        return "You don't have access to this bot. Contact your admin."

    # Only advertise tools the role may call; authz re-checks every call anyway.
    tools = filter_tools(principal.allowed_tools())

    system_prompt = _SYSTEM_BASE
    if principal.projects != ALL_PROJECTS:
        system_prompt += f" This user can access projects: {', '.join(sorted(principal.projects))}."
    if principal.crew:
        system_prompt += f" This user belongs to {principal.crew}; schedule data is limited to that crew."

    messages: list[dict] = [{"role": "user", "content": text}]

    try:
        for _ in range(10):
            response = _client.messages.create(
                model=config.BOT_MODEL,
                max_tokens=1024,
                system=[{"type": "text", "text": system_prompt, "cache_control": {"type": "ephemeral"}}],
                tools=tools,
                messages=messages,
            )

            if response.stop_reason == "end_turn":
                return next(
                    (b.text for b in response.content if hasattr(b, "text")),
                    "Done — no summary produced.",
                )

            if response.stop_reason == "tool_use":
                messages.append({"role": "assistant", "content": response.content})
                tool_results = []
                for block in response.content:
                    if block.type != "tool_use":
                        continue
                    try:
                        result = dispatch(block.name, block.input, principal)
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": str(result),
                        })
                    except AccessDenied as exc:
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": f"Access denied: {exc}. Tell the user they lack permission.",
                            "is_error": True,
                        })
                    except Exception as exc:
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": f"Error: {exc}",
                            "is_error": True,
                        })
                messages.append({"role": "user", "content": tool_results})

    except anthropic.APIError as exc:
        log.error("Claude API error for user %s: %s", user_id, exc)
        return "Something went wrong. Please try again."

    return "Request timed out after too many tool calls. Please try a more specific question."
