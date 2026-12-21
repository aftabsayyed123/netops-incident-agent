import pytest


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setenv("LLM_MODE", "fake")
    for name in ("SLACK_BOT_TOKEN", "JIRA_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    from netops import jira, slack
    slack.OUTBOX.clear()
    jira.OUTBOX.clear()
