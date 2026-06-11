"""FastAPI application — Python port of the DDB Knowledge Agent web layer.

Reproduces the Java HTTP/SSE contract consumed by static/index.html:
  GET    /ask-stream?question=   Server-Sent Events: metadata, token, complete, error
  POST   /ingest                 trigger ingestion of the docs directory
  DELETE /docs                   clear the knowledge base
  DELETE /cache                  clear the semantic cache
  GET    /                       the static UI
"""
from __future__ import annotations

import logging
import socket
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, PlainTextResponse, StreamingResponse

from .config import get_config
from .deps import get_container

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s %(levelname)-5s [%(name)s] %(message)s"
)
log = logging.getLogger("ddb-knowledge-agent")

STATIC_DIR = Path(__file__).resolve().parent.parent / "static"


def _lan_ip() -> str:
    """First non-loopback IPv4, mirroring the Java startup banner."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except Exception:
        return "127.0.0.1"


@asynccontextmanager
async def lifespan(app: FastAPI):
    container = get_container()
    container.startup()
    cfg = get_config()
    log.info(
        "\n----------------------------------------------------------\n"
        "🚀 DDB Knowledge Agent (Python) is ready!\n"
        "Local UI:   http://localhost:%d\n"
        "LAN UI IP:  http://%s:%d\n"
        "----------------------------------------------------------",
        cfg.server_port, _lan_ip(), cfg.server_port,
    )
    try:
        yield
    finally:
        container.shutdown()


app = FastAPI(title="DDB Knowledge Agent (Python)", lifespan=lifespan)


def _sse(event: str, data: str) -> str:
    return f"event: {event}\ndata: {data}\n\n"


@app.get("/ask-stream")
def ask_stream(question: str):
    container = get_container()

    def generate():
        # Initial event to bypass browser buffering and confirm connection.
        yield _sse("metadata", "Connected... evaluating query complexity.")
        try:
            for token in container.query_routing.ask_stream(question):
                yield _sse("token", token.replace("\n", "%0A"))
            yield _sse("complete", "")
        except Exception as e:  # noqa: BLE001
            log.exception("Error during ask-stream")
            yield _sse("error", str(e))

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "Connection": "keep-alive", "X-Accel-Buffering": "no"},
    )


@app.post("/ingest")
def ingest():
    log.info("Manual ingestion triggered via API")
    container = get_container()
    cfg = container.config
    try:
        n = container.ingestion.ingest(cfg.docs_path, cfg.chunking_strategy)
        return PlainTextResponse(f"Ingestion completed successfully ({n} chunks)")
    except Exception as e:  # noqa: BLE001
        log.exception("Manual ingestion failed")
        return PlainTextResponse(f"Ingestion failed: {e}")


@app.delete("/docs")
def clear_docs():
    log.info("Clear documents triggered via API")
    container = get_container()
    try:
        container.ingestion.remove_all()
        return PlainTextResponse("Knowledge base cleared successfully")
    except Exception as e:  # noqa: BLE001
        log.exception("Clear documents failed")
        return PlainTextResponse(f"Clear documents failed: {e}")


@app.delete("/cache")
def clear_cache():
    log.info("Clear cache triggered via API")
    container = get_container()
    try:
        container.query_routing.clear_cache()
        return PlainTextResponse("Semantic cache cleared successfully")
    except Exception as e:  # noqa: BLE001
        log.exception("Clear cache failed")
        return PlainTextResponse(f"Clear cache failed: {e}")


@app.get("/")
def index():
    return FileResponse(STATIC_DIR / "index.html")
