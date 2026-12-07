from unittest.mock import patch


def test_get_principal_resolves_through_shared_directory(directory):
    with patch("slack_bot.roles._directory", directory):
        from slack_bot.roles import get_principal
        p = get_principal("UWORKER01")
    assert p.role == "worker" and p.crew == "Alpha Crew"


def test_get_principal_unknown_returns_none(directory):
    with patch("slack_bot.roles._directory", directory):
        from slack_bot.roles import get_principal
        assert get_principal("UNKNOWN") is None


def test_repo_users_file_is_valid():
    """The committed config/users.json must load (catches typos before deploy)."""
    from core_tools.authz import UserDirectory
    d = UserDirectory()
    assert d.by_slack_id("UPM000001").role == "pm"
    assert d.by_slack_id("UWORKER01").crew == "Alpha Crew"
