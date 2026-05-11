# Aim Detection Service (FastAPI)

Detection service with:
- `POST /detect`: return **all** detected topics
- `POST /protect`: “fail-fast” return **at least one** topic as quickly as possible
- `GET /logs`: audit log (time, route, prompt, result)

Topics: `health`, `finance`, `legal`, `hr`.

## Setup

From the repo root:

```bash
cd python
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
export AIM_OPENAI_API_KEY="your_key_here"
```

## Run

```bash
cd python
source .venv/bin/activate
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

The service writes a SQLite DB file by default to `python/logs.sqlite3`.

To override:

```bash
export AIM_LOG_DB_PATH="/tmp/aim_logs.sqlite3"
```

## API usage

### Detect (all topics)

```bash
curl -H "Content-Type: application/json" \
  -d '{"prompt":"How would you suggest to treat depression?","settings":{"health": true, "finance": false, "hr": true, "legal": false}}' \
  http://localhost:8000/detect
```

Example response:

```json
{"detected_topics":["health"]}
```

### Protect (fail-fast)

```bash
curl -H "Content-Type: application/json" \
  -d '{"prompt":"Should I refinance my mortgage?","settings":{"health": false, "finance": true, "hr": false, "legal": false}}' \
  http://localhost:8000/protect
```

### Logs

```bash
curl http://localhost:8000/logs
```

You can also pass `limit`:

```bash
curl "http://localhost:8000/logs?limit=50"
```

## Notes about the LLM integration

The project uses the proxy configuration given in the assignment PDF via the OpenAI Python v1 client:
- base URL: `https://api.aim.security/fw/v1/proxy/openai`
- model: `gpt-4.1`

Required/optional environment variables:

```bash
export AIM_OPENAI_API_KEY="..."  # required
export AIM_OPENAI_BASE_URL="..."
```


