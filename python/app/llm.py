from __future__ import annotations

import json
import logging
import os
from typing import Dict, List, Optional, Tuple

from openai import APIError, OpenAI

from .models import Topic


_AIM_PROXY_BASE_URL = "https://api.aim.security/fw/v1/proxy/openai"
_MODEL = "gpt-4.1"
_MAX_RETRIES = 2

_logger = logging.getLogger(__name__)


def _enabled_topics(enabled: dict[str, bool]) -> List[Topic]:
    out: List[Topic] = []
    for t in Topic:
        if enabled.get(t.value, False):
            out.append(t)
    return out


def _extract_json_object(text: str) -> Optional[dict]:
    text = (text or "").strip()
    if not text:
        return None
    # Best-case: full JSON
    try:
        v = json.loads(text)
        if isinstance(v, dict):
            return v
    except Exception:
        pass
    # Recovery: try substring between first { and last }
    l = text.find("{")
    r = text.rfind("}")
    if l != -1 and r != -1 and r > l:
        try:
            v = json.loads(text[l : r + 1])
            if isinstance(v, dict):
                return v
        except Exception:
            return None
    return None


class TopicClassifier:
    def __init__(self, *, api_key: Optional[str] = None, base_url: Optional[str] = None) -> None:
        resolved_api_key = api_key or os.getenv("AIM_OPENAI_API_KEY")
        if not resolved_api_key:
            raise RuntimeError("AIM_OPENAI_API_KEY must be set")
        resolved_base_url = base_url or os.getenv("AIM_OPENAI_BASE_URL", _AIM_PROXY_BASE_URL)
        api_key = resolved_api_key
        base_url = resolved_base_url
        self._client = OpenAI(api_key=api_key, base_url=base_url)

    def _completion_text(
        self,
        *,
        messages: List[dict[str, str]],
        max_tokens: int,
        timeout_s: float,
        schema_name: str,
        schema: dict,
    ) -> Tuple[str, bool]:
        # Try structured output first. If unavailable on the proxy/provider, gracefully fallback.
        kwargs = {
            "model": _MODEL,
            "messages": messages,
            "temperature": 0,
            "max_tokens": max_tokens,
            "timeout": timeout_s,
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": schema_name, "schema": schema, "strict": True},
            },
        }
        try:
            resp = self._client.chat.completions.create(**kwargs)
            return (resp.choices[0].message.content or "").strip(), False
        except (APIError, TypeError, ValueError) as exc:
            _logger.warning("Structured output unavailable; retrying without schema: %s", exc)
            fallback_kwargs = dict(kwargs)
            fallback_kwargs.pop("response_format", None)
            resp = self._client.chat.completions.create(**fallback_kwargs)
            return (resp.choices[0].message.content or "").strip(), True

    def detect_topics(self, *, prompt: str, enabled: dict[str, bool], timeout_s: float = 20.0) -> List[Topic]:
        detected, _ = self.detect_topics_with_diagnostics(prompt=prompt, enabled=enabled, timeout_s=timeout_s)
        return detected

    def detect_topics_with_diagnostics(
        self, *, prompt: str, enabled: dict[str, bool], timeout_s: float = 20.0
    ) -> Tuple[List[Topic], Dict[str, object]]:
        enabled_list = _enabled_topics(enabled)
        if not enabled_list:
            return [], {"attempts": 0, "retries_used": 0, "structured_fallback_used": False, "failure_reason": "no_enabled_topics"}

        allowed = [t.value for t in enabled_list]
        sys = (
            "You are a strict classifier. "
            "Return ONLY valid JSON with the exact shape: "
            '{"detected_topics": ["health"|"finance"|"legal"|"hr", ...]}. '
            "Only include topics from the allowed list. No extra keys."
        )
        user = (
            f"Allowed topics: {allowed}\n"
            f"Prompt:\n{prompt}\n"
            "Return JSON now."
        )
        schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "detected_topics": {
                    "type": "array",
                    "items": {"type": "string", "enum": allowed},
                }
            },
            "required": ["detected_topics"],
        }
        messages = [{"role": "system", "content": sys}, {"role": "user", "content": user}]

        attempts = _MAX_RETRIES + 1
        used_structured_fallback = False
        for attempt in range(1, attempts + 1):
            try:
                text, used_fallback = self._completion_text(
                    messages=messages,
                    max_tokens=120,
                    timeout_s=timeout_s,
                    schema_name="topic_detection",
                    schema=schema,
                )
            except Exception as exc:
                _logger.exception("detect_topics upstream failure on attempt %s/%s", attempt, attempts)
                return (
                    [],
                    {
                        "attempts": attempt,
                        "retries_used": attempt - 1,
                        "structured_fallback_used": used_structured_fallback,
                        "failure_reason": f"upstream_error:{type(exc).__name__}",
                    },
                )
            used_structured_fallback = used_structured_fallback or used_fallback
            obj = _extract_json_object(text)
            if isinstance(obj, dict):
                raw = obj.get("detected_topics", [])
                if isinstance(raw, list):
                    out: List[Topic] = []
                    for x in raw:
                        if isinstance(x, str) and x in Topic._value2member_map_ and x in allowed:
                            out.append(Topic(x))
                    # De-dup preserve order
                    seen = set()
                    deduped: List[Topic] = []
                    for t in out:
                        if t.value not in seen:
                            seen.add(t.value)
                            deduped.append(t)
                    return (
                        deduped,
                        {
                            "attempts": attempt,
                            "retries_used": attempt - 1,
                            "structured_fallback_used": used_structured_fallback,
                            "failure_reason": None,
                        },
                    )
                validation_error = "JSON field 'detected_topics' must be a list."
            else:
                validation_error = "Response was not a valid JSON object."

            _logger.warning(
                "detect_topics format failure (attempt %s/%s): %s",
                attempt,
                attempts,
                validation_error,
            )
            if attempt < attempts:
                messages = [
                    {"role": "system", "content": sys},
                    {"role": "user", "content": user},
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": (
                            "Your last response was invalid. "
                            f"{validation_error} "
                            "Return ONLY one valid JSON object now."
                        ),
                    },
                ]
        return (
            [],
            {
                "attempts": attempts,
                "retries_used": _MAX_RETRIES,
                "structured_fallback_used": used_structured_fallback,
                "failure_reason": validation_error,
            },
        )

    def protect_one_topic(
        self, *, prompt: str, enabled: dict[str, bool], timeout_s: float = 6.0
    ) -> List[Topic]:
        detected, _ = self.protect_one_topic_with_diagnostics(prompt=prompt, enabled=enabled, timeout_s=timeout_s)
        return detected

    def protect_one_topic_with_diagnostics(
        self, *, prompt: str, enabled: dict[str, bool], timeout_s: float = 6.0
    ) -> Tuple[List[Topic], Dict[str, object]]:
        enabled_list = _enabled_topics(enabled)
        if not enabled_list:
            return [], {"attempts": 0, "retries_used": 0, "structured_fallback_used": False, "failure_reason": "no_enabled_topics"}

        allowed = [t.value for t in enabled_list]
        sys = (
            "You are a strict classifier optimized for speed. "
            "Return ONLY valid JSON with the exact shape: "
            '{"detected_topic": "health"|"finance"|"legal"|"hr"|null}. '
            "Only use topics from the allowed list. No extra keys."
        )
        user = (
            f"Allowed topics: {allowed}\n"
            f"Prompt:\n{prompt}\n"
            "Return JSON now."
        )
        schema = {
            "type": "object",
            "additionalProperties": False,
            "properties": {
                "detected_topic": {"anyOf": [{"type": "string", "enum": allowed}, {"type": "null"}]}
            },
            "required": ["detected_topic"],
        }
        messages = [{"role": "system", "content": sys}, {"role": "user", "content": user}]

        attempts = 1
        used_structured_fallback = False
        for attempt in range(1, attempts + 1):
            try:
                text, used_fallback = self._completion_text(
                    messages=messages,
                    max_tokens=40,
                    timeout_s=timeout_s,
                    schema_name="topic_protection",
                    schema=schema,
                )
            except Exception as exc:
                _logger.exception("protect_one_topic upstream failure on attempt %s/%s", attempt, attempts)
                return (
                    [],
                    {
                        "attempts": attempt,
                        "retries_used": attempt - 1,
                        "structured_fallback_used": used_structured_fallback,
                        "failure_reason": f"upstream_error:{type(exc).__name__}",
                    },
                )
            used_structured_fallback = used_structured_fallback or used_fallback
            obj = _extract_json_object(text)
            if isinstance(obj, dict):
                raw = obj.get("detected_topic", None)
                if raw is None:
                    return (
                        [],
                        {
                            "attempts": attempt,
                            "retries_used": attempt - 1,
                            "structured_fallback_used": used_structured_fallback,
                            "failure_reason": None,
                        },
                    )
                if isinstance(raw, str) and raw in Topic._value2member_map_ and raw in allowed:
                    return (
                        [Topic(raw)],
                        {
                            "attempts": attempt,
                            "retries_used": attempt - 1,
                            "structured_fallback_used": used_structured_fallback,
                            "failure_reason": None,
                        },
                    )
                validation_error = "JSON field 'detected_topic' must be a string from allowed topics or null."
            else:
                validation_error = "Response was not a valid JSON object."

            _logger.warning("protect_one_topic format failure (attempt %s/%s): %s", attempt, attempts, validation_error)
        return (
            [],
            {
                "attempts": attempts,
                "retries_used": attempts - 1,
                "structured_fallback_used": used_structured_fallback,
                "failure_reason": validation_error,
            },
        )

