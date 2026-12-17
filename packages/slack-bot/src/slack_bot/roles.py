"""Slack identity → the app service's view of that user.

The Slack bot keeps no user list: the app service maps the Slack id to a user
(users.slack_id) and answers with their role, projects, crew and tools.
"""
import slack_bot.config  # noqa: F401 — triggers sys.path setup
from core_tools.app_client import AppClient, Identity


def client_for(slack_user_id: str) -> AppClient:
    return AppClient.for_slack_user(slack_user_id)


def get_identity(client: AppClient) -> Identity | None:
    return client.whoami()
