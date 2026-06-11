# DDB Knowledge Agent — Python port

A functionally-equivalent Python reimplementation of the Java/Spring-Boot
`ddb-knowledge-agent`. Same HTTP/SSE contract and the same frontend
(`static/index.html`), so it is a drop-in replacement on port **8090**.

## Architecture (parity with the Java app)

| Concern | Java | Python |
|---|---|---|
| Web/SSE | Spring MVC `SseEmitter` | FastAPI `StreamingResponse` |
| LLM | LangChain4j + Gemini | `google-genai` (manual ReAct loop) |
| Embeddings | AllMiniLmL6V2 (ONNX, 384-d) | `fastembed` all-MiniLM-L6-v2 (ONNX, 384-d) |
| Vector store | LangChain4j PgVector | direct SQL on the same pgvector tables |
| Keyword search | `ts_rank`/`plainto_tsquery` | identical SQL |
| Fusion | RRF `1/(60+rank)` | identical |
| Routing | complexity classifier 1–10 | identical prompt |
| Cache + guardrail | regex entities + LLM verifier | identical |
| Audit/pricing | JdbcTemplate + `@Async` | psycopg + background thread |

Pipeline (`app/services/query_routing.py`): embed → semantic-cache check (cosine ≥ 0.92,
guardrail-validated) → complexity routing → ReAct streaming with `search_documentation`
→ stream tokens → async audit + cache upsert.

## Endpoints
- `GET /ask-stream?question=` — SSE events `metadata`, `token` (newlines as `%0A`), `complete`, `error`
- `POST /ingest` — ingest `*.md` from the docs dir
- `DELETE /docs` — clear the knowledge base
- `DELETE /cache` — clear the semantic cache
- `GET /` — the UI

## Setup & run
```bash
cd python
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 1. PostgreSQL must be up (shared with the Java app):
../apptainer/start-db.sh            # or PGWEB_PORT=8091 ../apptainer/start-db.sh

# 2. Start (the Java app must not be on 8090):
export GOOGLE_API_KEY=
./run.sh                            # uvicorn on :8090
```

Then ingest and ask:
```bash
curl -XPOST localhost:8090/ingest                  # INGEST_DOCS_PATH=test_docs for a fast subset
curl -N 'localhost:8090/ask-stream?question=What%20is%20a%20GSI%3F'
```

## Configuration
- `config.yaml` — thresholds, model tiers, pricing (mirrors `application.yml`).
- Env: `GOOGLE_API_KEY` (required); `DB_HOST/DB_PORT/DB_NAME/DB_USER/DB_PASSWORD`
  (default `localhost:5432 ddb_agent user/password`); `SERVER_PORT` (default 8090);
  `INGEST_DOCS_PATH` (default `local_test_docs`, resolved from repo root).

## Differences from the Java app (intentional)
- **Schema is created idempotently** (`CREATE TABLE IF NOT EXISTS`, no `DROP`), so a
  restart never wipes the shared DB. The Java app re-runs `schema.sql` (with `DROP`) on
  every boot. Use `src/main/resources/schema.sql` for a full reset.
- **Cosine score** uses `1 - (embedding <=> q)`; the `0.92` cache threshold is carried
  over and may need light tuning vs LangChain4j's internal score mapping.
- Model IDs are copied verbatim from `application.yml`; adjust there if Google rejects a name.
