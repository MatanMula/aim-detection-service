from __future__ import annotations

from app.llm import TopicClassifier
from app.models import Topic


def _build_classifier() -> TopicClassifier:
    return TopicClassifier(api_key="test-key")


def test_detect_topics_retries_after_invalid_json(monkeypatch):
    classifier = _build_classifier()
    calls = {"n": 0}

    def fake_completion_text(**kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            return "not-json", False
        return '{"detected_topics":["health"]}', False

    monkeypatch.setattr(classifier, "_completion_text", fake_completion_text)

    detected, diagnostics = classifier.detect_topics_with_diagnostics(
        prompt="How do I treat depression?",
        enabled={"health": True, "finance": False, "legal": False, "hr": False},
    )

    assert detected == [Topic.health]
    assert diagnostics["attempts"] == 2
    assert diagnostics["retries_used"] == 1
    assert diagnostics["failure_reason"] is None


def test_completion_text_uses_non_schema_fallback():
    classifier = _build_classifier()

    class Message:
        def __init__(self, content: str):
            self.content = content

    class Choice:
        def __init__(self, content: str):
            self.message = Message(content)

    class Response:
        def __init__(self, content: str):
            self.choices = [Choice(content)]

    class Completions:
        def create(self, **kwargs):
            if "response_format" in kwargs:
                raise TypeError("response_format unsupported")
            return Response('{"detected_topics":["health"]}')

    class Chat:
        def __init__(self):
            self.completions = Completions()

    class FakeClient:
        def __init__(self):
            self.chat = Chat()

    classifier._client = FakeClient()  # type: ignore[assignment]

    text, used_fallback = classifier._completion_text(
        messages=[{"role": "system", "content": "s"}, {"role": "user", "content": "u"}],
        max_tokens=20,
        timeout_s=2.0,
        schema_name="topic_detection",
        schema={"type": "object"},
    )

    assert used_fallback is True
    assert text == '{"detected_topics":["health"]}'


def test_detect_retry_exhaustion_returns_empty_and_failure_reason(monkeypatch):
    classifier = _build_classifier()

    def fake_completion_text(**kwargs):
        return "definitely-not-json", False

    monkeypatch.setattr(classifier, "_completion_text", fake_completion_text)
    detected, diagnostics = classifier.detect_topics_with_diagnostics(
        prompt="How do I treat depression?",
        enabled={"health": True, "finance": False, "legal": False, "hr": False},
    )

    assert detected == []
    assert diagnostics["attempts"] == 3
    assert diagnostics["retries_used"] == 2
    assert diagnostics["failure_reason"] == "Response was not a valid JSON object."


def test_protect_handles_null_topic(monkeypatch):
    classifier = _build_classifier()

    def fake_completion_text(**kwargs):
        return '{"detected_topic": null}', False

    monkeypatch.setattr(classifier, "_completion_text", fake_completion_text)
    detected, diagnostics = classifier.protect_one_topic_with_diagnostics(
        prompt="Any text",
        enabled={"health": True, "finance": False, "legal": False, "hr": False},
    )

    assert detected == []
    assert diagnostics["attempts"] == 1
    assert diagnostics["retries_used"] == 0
    assert diagnostics["failure_reason"] is None
