from __future__ import annotations

from contextlib import asynccontextmanager
import os
import time
from typing import Any, Dict, Optional

from fastapi import FastAPI
from prometheus_client import CONTENT_TYPE_LATEST, Counter, Histogram, generate_latest
from starlette.requests import Request
from starlette.responses import Response

from . import db
from .llm import TopicClassifier
from .models import DetectRequest, DetectResponse, LogsResponse, LogRow, Topic


def _settings_dict(settings_obj: Any) -> Dict[str, bool]:
    # Pydantic v2 model_dump is available; keep tolerant to allow easy mocking.
    if hasattr(settings_obj, "model_dump"):
        return settings_obj.model_dump()
    if isinstance(settings_obj, dict):
        return {k: bool(v) for k, v in settings_obj.items()}
    return {}


_classifier: Optional[TopicClassifier] = None
_db_conn = None

_REQUEST_COUNT = Counter(
    "aim_http_requests_total",
    "Total number of HTTP requests",
    ["method", "path"],
)
_ERROR_COUNT = Counter(
    "aim_http_errors_total",
    "Total number of HTTP errors",
    ["method", "path", "status_code"],
)
_REQUEST_LATENCY_SECONDS = Histogram(
    "aim_http_request_latency_seconds",
    "HTTP request latency in seconds",
    ["method", "path"],
)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    global _db_conn, _classifier
    db_path = os.getenv("AIM_LOG_DB_PATH", "logs.sqlite3")
    _db_conn = db.connect(db_path)
    db.init_db(_db_conn)
    _classifier = TopicClassifier()
    try:
        yield
    finally:
        if _db_conn is not None:
            _db_conn.close()


app = FastAPI(title="Aim Detection Service", lifespan=_lifespan)


@app.middleware("http")
async def _metrics_middleware(request: Request, call_next: Any) -> Response:
    method = request.method
    path = request.url.path
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        _REQUEST_COUNT.labels(method=method, path=path).inc()
        _ERROR_COUNT.labels(method=method, path=path, status_code="500").inc()
        _REQUEST_LATENCY_SECONDS.labels(method=method, path=path).observe(time.perf_counter() - start)
        raise

    _REQUEST_COUNT.labels(method=method, path=path).inc()
    if response.status_code >= 400:
        _ERROR_COUNT.labels(method=method, path=path, status_code=str(response.status_code)).inc()
    _REQUEST_LATENCY_SECONDS.labels(method=method, path=path).observe(time.perf_counter() - start)
    return response


@app.post("/detect", response_model=DetectResponse)
def detect(req: DetectRequest) -> DetectResponse:
    assert _classifier is not None
    enabled = _settings_dict(req.settings)
    detected, diagnostics = _classifier.detect_topics_with_diagnostics(prompt=req.prompt, enabled=enabled)
    assert _db_conn is not None
    db.insert_log(_db_conn, route="detect", prompt=req.prompt, result=detected, metadata=diagnostics)
    return DetectResponse(detected_topics=detected)


@app.post("/protect", response_model=DetectResponse)
def protect(req: DetectRequest) -> DetectResponse:
    assert _classifier is not None
    enabled = _settings_dict(req.settings)
    detected, diagnostics = _classifier.protect_one_topic_with_diagnostics(prompt=req.prompt, enabled=enabled)
    assert _db_conn is not None
    db.insert_log(_db_conn, route="protect", prompt=req.prompt, result=detected, metadata=diagnostics)
    return DetectResponse(detected_topics=detected)


@app.get("/logs", response_model=LogsResponse)
def logs(limit: int = 200) -> LogsResponse:
    assert _db_conn is not None
    out = []
    for ts, route, prompt, result, metadata in db.fetch_logs(_db_conn, limit=limit):
        out.append(LogRow(time=ts, route=route, prompt=prompt, result=result, metadata=metadata))
    return LogsResponse(logs=out)


@app.get("/metrics")
def metrics() -> Response:
    return Response(content=generate_latest(), media_type=CONTENT_TYPE_LATEST)

