"""Slack identity -> Principal, backed by the shared core_tools user directory."""
import slack_bot.config  # noqa: F401 — triggers sys.path setup
from core_tools.authz import Principal, UserDirectory

_directory = UserDirectory()


def get_principal(slack_user_id: str) -> Principal | None:
    return _directory.by_slack_id(slack_user_id)
