from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class Topic(str, Enum):
    health = "health"
    finance = "finance"
    legal = "legal"
    hr = "hr"


class Settings(BaseModel):
    health: bool = Field(default=False)
    finance: bool = Field(default=False)
    legal: bool = Field(default=False)
    hr: bool = Field(default=False)


class DetectRequest(BaseModel):
    prompt: str = Field(min_length=1, max_length=20_000)
    settings: Settings


class DetectResponse(BaseModel):
    detected_topics: List[Topic]


class LogRow(BaseModel):
    time: str
    route: str
    prompt: str
    result: List[Topic]
    metadata: Optional[Dict[str, Any]] = None


class LogsResponse(BaseModel):
    logs: List[LogRow]

