# Next steps: logging storage

This service currently persists an audit log of requests (time, route, prompt, detected topics) using a local SQLite database file (default: `python/logs.sqlite3` via `AIM_LOG_DB_PATH`).

## Tradeoffs
### Language choice (pros/cons)
- **Pros (Python for this assignment)**: fast iteration, minimal boilerplate, and strong AI/LLM ecosystem support.
- **Cons / when another language may be better**:
  - **TypeScript/Node**: full-stack/web-product teams, shared frontend/backend stack.
  - **Java/Kotlin/C#**: enterprise/backend teams that care about strict architecture and type-heavy patterns.
  - **Go/Rust**: infra/platform/performance-focused roles.

## SQLite (current choice)

### Pros
- **Zero-ops**: no separate service to run; a single file on disk.
- **Fast to iterate**: easy local development and debugging (you can query the file directly).
- **Queryable**: simple “latest N logs” and basic filtering/sorting are straightforward.
- **Durable enough for a single instance**: survives restarts as long as the file persists.
- **Good dependency footprint**: uses the Python standard library (`sqlite3`).

### Cons
- **Not a great fit for multi-instance deployments**: each replica will have its own local file; shared volumes + concurrent writers are fragile.
- **Write contention**: SQLite allows many readers but effectively a single writer; committing on every request can become a bottleneck at higher throughput.
- **Parallel request bottleneck (in this app)**: the API handlers are synchronous and do blocking work (LLM call + SQLite insert/commit). Under load, concurrency is limited by the server threadpool and SQLite’s single-writer behavior; you may see increased tail latency and occasional `database is locked` errors.
- **Retention/rotation is manual**: you’ll eventually want TTLs, size limits, archiving, or deletion jobs.
- **Harder operational visibility**: no built-in dashboards, alerting, correlation, or cross-service search.
- **Sensitive data risk**: prompts can contain PII/secrets; storing raw prompts requires a clear redaction and access policy.


### Signals it’s time to upgrade
- You run multiple replicas or scale horizontally.
- You need centralized logs, dashboards, or alerting.
- You need retention guarantees, redaction, or access controls.
- You care about correlation (request IDs) across services.

## Next step option: Elastic / OpenSearch (centralized log search)

Elastic/OpenSearch is a good next step when you want **centralized, searchable, retained logs** with dashboards and alerting. Instead of writing to SQLite, you emit **structured JSON logs** and ship them to Elasticsearch/OpenSearch for indexing.

### High-level approach
- **Emit JSON logs** from the app (to stdout and/or a file).
- **Ship logs** using an agent:
  - Elastic: Filebeat / Elastic Agent → Elasticsearch.
  - OpenSearch: Fluent Bit / Vector / OpenSearch Data Prepper → OpenSearch.
- **Index mapping** for key fields: `ts`, `route`, `topics`, `prompt_len`, `request_id`, and (optionally) a **redacted** `prompt`.
- **Dashboards** (Kibana / OpenSearch Dashboards): latency (if logged), volume by route/topic, error rates, etc.
- **Retention** via ILM/ISM (delete/rollover indices after N days).

### What to log (recommended fields)
- **`@timestamp`**: an ISO timestamp.
- **`service`**: e.g. `"aim-detection"`, plus `env`.
- **`route`**: `"detect"` / `"protect"` (or full path).
- **`detected_topics`**: array of strings.
- **`prompt_len`**: integer length (useful even if you don’t store raw prompts).
- **`request_id`**: UUID per request (add middleware to attach one).
- **`prompt`**: optional; strongly consider **redaction** or dropping it in production.

### Minimal implementation sketch for this repo
1. **Replace (or augment) SQLite writes** with structured logging:
   - Log one JSON record per request on `/detect` and `/protect`.
   - Keep `/logs` for local use, but consider making it optional in production.
2. **Add a log shipper** (Docker/K8s sidecar or host agent) that forwards logs to Elastic/OpenSearch.
3. **Create an index template**:
   - Map `route` as `keyword`, `detected_topics` as `keyword[]`, `prompt_len` as `integer`, and `@timestamp` as `date`.
4. **Set retention**:
   - Elastic ILM / OpenSearch ISM to rollover daily and delete after (e.g.) 7–30 days.
5. **Dashboards + saved searches**:
   - “Latest requests”, “Topics over time”, “Protect vs Detect volume”, “Top prompts by length”.

### Why this is more robust than SQLite
- Centralized across replicas/services
- Better search and aggregation
- Built-in retention tooling
- Operational integrations (alerts, dashboards)

### Tradeoffs / costs
- More infrastructure (cluster + shipper + index management)
- More operational tuning (mappings, shard sizing, retention policies)
- You must be deliberate about **privacy/security** (especially if indexing prompt text)

## API next steps (short term)

- Add `GET /logs` filtering:
  - Support query params like `route`, `topic`, `from_ts`, and `to_ts`.
  - Apply filters in SQL with indexes on `ts` and `route`.
- Add `GET /logs` pagination:
  - Add `limit` (with sane max) and `offset` query params.
  - Return pagination metadata (for example: `count`, `limit`, `offset`, `has_more`).
- Reliability + Safety
   Add request/classifier timeouts and bounded retries for upstream LLM failures.
   Introduce lightweight rate limiting/concurrency guards to prevent overload.
   Add configurable prompt storage policies:
   store_full
   store_redacted
   store_none
   Default to redacted/no prompt storage outside development.
   Add request IDs and avoid leaking sensitive data in error responses.
- API Contract Improvements
   Standardize success/error response formats across endpoints.
   Add typed error responses (validation, timeout, upstream failure, rate limit).
   Introduce API versioning (/v1).
   Tighten request validation in models.py (prompt size, settings validation).


## Testing + CI next steps (architecture-wise)

### 1) Improve testability boundaries first
- Move to an app factory pattern (for example, `create_app(...)`) so tests can instantiate the API with test-specific dependencies.
- Inject classifier and DB connection via FastAPI dependencies (instead of relying on module-level globals), so tests can provide fakes/mocks without monkeypatching internals.
- Remove hardcoded credentials and load API keys from environment/secret management only.

### 2) Build a practical test pyramid
- **Unit tests (many, fast)**:
  - `llm.py`: JSON extraction, schema fallback handling, retry behavior, and allowed-topic filtering.
  - `db.py`: serialization/deserialization edge cases and malformed JSON safety.
- **Integration tests (medium)**:
  - API routes with FastAPI `TestClient` + temporary SQLite DB + fake classifier.
  - Cover `/detect`, `/protect`, `/logs` happy paths and validation failures.
- **External smoke tests (few)**:
  - Optional real proxy/provider checks behind an explicit env flag, not part of default CI.

### 3) Keep tests deterministic by default
- No real network calls in unit/integration test jobs.
- Use temp SQLite paths per test run (`AIM_LOG_DB_PATH`) for isolation.
- Mock/fake LLM outputs to avoid flaky, non-deterministic assertions.

### 4) Add CI gate (CircleCI or GitHub Actions)
- Trigger on PRs and pushes to `main`.
- Run, in order:
  - install dependencies
  - lint (for example `ruff`)
  - tests (`pytest`)
  - coverage report (with an initial modest threshold)
- Require passing checks before merge.

### 5) Add a separate external validation workflow
- Add a manual or nightly CI job for real provider/proxy smoke tests.
- Keep this job non-blocking initially; make blocking only after stability is proven.

