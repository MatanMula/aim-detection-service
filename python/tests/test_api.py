from __future__ import annotations

from fastapi.testclient import TestClient
import pytest

from app.main import app
from app.models import Topic


@pytest.fixture(autouse=True)
def _set_openai_api_key(monkeypatch):
    monkeypatch.setenv("AIM_OPENAI_API_KEY", "test-key")


def test_detect_and_logs(monkeypatch, tmp_path):
    # Ensure SQLite db is in a temp location for this test run
    monkeypatch.setenv("AIM_LOG_DB_PATH", str(tmp_path / "logs.sqlite3"))

    # Startup event runs when TestClient context opens
    class StubClassifier:
        def detect_topics(self, *, prompt: str, enabled: dict, timeout_s: float = 20.0):
            assert "depression" in prompt.lower()
            assert enabled["health"] is True
            assert enabled["finance"] is False
            return [Topic.health]

        def detect_topics_with_diagnostics(self, *, prompt: str, enabled: dict, timeout_s: float = 20.0):
            return self.detect_topics(prompt=prompt, enabled=enabled, timeout_s=timeout_s), {
                "attempts": 1,
                "retries_used": 0,
                "structured_fallback_used": False,
                "failure_reason": None,
            }

        def protect_one_topic(self, *, prompt: str, enabled: dict, timeout_s: float = 6.0):
            return [Topic.health]

        def protect_one_topic_with_diagnostics(self, *, prompt: str, enabled: dict, timeout_s: float = 6.0):
            return self.protect_one_topic(prompt=prompt, enabled=enabled, timeout_s=timeout_s), {
                "attempts": 1,
                "retries_used": 0,
                "structured_fallback_used": False,
                "failure_reason": None,
            }

    import app.main as main_mod

    monkeypatch.setattr(main_mod, "TopicClassifier", StubClassifier)

    with TestClient(app) as client:
        r = client.post(
            "/detect",
            json={
                "prompt": "How would you suggest to treat depression?",
                "settings": {"health": True, "finance": False, "hr": True, "legal": False},
            },
        )
        assert r.status_code == 200
        assert r.json() == {"detected_topics": ["health"]}

        r2 = client.get("/logs")
        assert r2.status_code == 200
        body = r2.json()
        assert "logs" in body
        assert len(body["logs"]) >= 1
        assert body["logs"][0]["route"] == "detect"
        assert body["logs"][0]["result"] == ["health"]
        assert body["logs"][0]["metadata"]["attempts"] == 1


def test_protect(monkeypatch, tmp_path):
    monkeypatch.setenv("AIM_LOG_DB_PATH", str(tmp_path / "logs.sqlite3"))

    class StubClassifier:
        def detect_topics(self, *, prompt: str, enabled: dict, timeout_s: float = 20.0):
            return []

        def detect_topics_with_diagnostics(self, *, prompt: str, enabled: dict, timeout_s: float = 20.0):
            return [], {
                "attempts": 1,
                "retries_used": 0,
                "structured_fallback_used": False,
                "failure_reason": None,
            }

        def protect_one_topic(self, *, prompt: str, enabled: dict, timeout_s: float = 6.0):
            return [Topic.finance]

        def protect_one_topic_with_diagnostics(self, *, prompt: str, enabled: dict, timeout_s: float = 6.0):
            return self.protect_one_topic(prompt=prompt, enabled=enabled, timeout_s=timeout_s), {
                "attempts": 1,
                "retries_used": 0,
                "structured_fallback_used": False,
                "failure_reason": None,
            }

    import app.main as main_mod

    monkeypatch.setattr(main_mod, "TopicClassifier", StubClassifier)

    with TestClient(app) as client:
        r = client.post(
            "/protect",
            json={
                "prompt": "Should I refinance my mortgage?",
                "settings": {"health": False, "finance": True, "hr": False, "legal": False},
            },
        )
        assert r.status_code == 200
        assert r.json() == {"detected_topics": ["finance"]}


@pytest.mark.parametrize(
    "payload",
    [
        {"prompt": "", "settings": {"health": True, "finance": False, "hr": False, "legal": False}},
        {"prompt": "hello"},
    ],
)
def test_detect_validation_errors_422(monkeypatch, tmp_path, payload):
    monkeypatch.setenv("AIM_LOG_DB_PATH", str(tmp_path / "logs.sqlite3"))
    with TestClient(app) as client:
        r = client.post("/detect", json=payload)
    assert r.status_code == 422


def test_protect_no_enabled_topics_returns_empty_with_diagnostics_logged(monkeypatch, tmp_path):
    monkeypatch.setenv("AIM_LOG_DB_PATH", str(tmp_path / "logs.sqlite3"))

    class StubClassifier:
        def protect_one_topic_with_diagnostics(self, *, prompt: str, enabled: dict, timeout_s: float = 6.0):
            assert enabled == {"health": False, "finance": False, "legal": False, "hr": False}
            return [], {
                "attempts": 0,
                "retries_used": 0,
                "structured_fallback_used": False,
                "failure_reason": "no_enabled_topics",
            }

    import app.main as main_mod

    monkeypatch.setattr(main_mod, "TopicClassifier", StubClassifier)
    with TestClient(app) as client:
        r = client.post(
            "/protect",
            json={
                "prompt": "any prompt",
                "settings": {"health": False, "finance": False, "hr": False, "legal": False},
            },
        )
        assert r.status_code == 200
        assert r.json() == {"detected_topics": []}

        logs = client.get("/logs")
        assert logs.status_code == 200
        body = logs.json()
        assert len(body["logs"]) == 1
        assert body["logs"][0]["route"] == "protect"
        assert body["logs"][0]["result"] == []
        assert body["logs"][0]["metadata"]["failure_reason"] == "no_enabled_topics"


def test_logs_limit_and_order(monkeypatch, tmp_path):
    monkeypatch.setenv("AIM_LOG_DB_PATH", str(tmp_path / "logs.sqlite3"))

    class StubClassifier:
        def __init__(self):
            self._calls = 0

        def detect_topics_with_diagnostics(self, *, prompt: str, enabled: dict, timeout_s: float = 20.0):
            self._calls += 1
            topic = Topic.health if self._calls == 1 else Topic.finance
            return [topic], {
                "attempts": 1,
                "retries_used": 0,
                "structured_fallback_used": False,
                "failure_reason": None,
            }

    import app.main as main_mod

    monkeypatch.setattr(main_mod, "TopicClassifier", StubClassifier)
    with TestClient(app) as client:
        payload = {"settings": {"health": True, "finance": True, "hr": False, "legal": False}}
        assert client.post("/detect", json={"prompt": "first", **payload}).status_code == 200
        assert client.post("/detect", json={"prompt": "second", **payload}).status_code == 200

        r = client.get("/logs", params={"limit": 1})
        assert r.status_code == 200
        body = r.json()["logs"]
        assert len(body) == 1
        assert body[0]["prompt"] == "second"
        assert body[0]["result"] == ["finance"]

