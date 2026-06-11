"""Application configuration.

Structured agent settings (thresholds, model tiers, pricing) come from config.yaml,
mirroring the Java application.yml. Secrets and connection details come from the
environment (GOOGLE_API_KEY, DB_*), matching the Java ${GOOGLE_API_KEY} placeholder.
"""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

# python/app/config.py -> python/ -> repo root
PACKAGE_DIR = Path(__file__).resolve().parent
PYTHON_DIR = PACKAGE_DIR.parent
REPO_ROOT = PYTHON_DIR.parent
CONFIG_YAML = PYTHON_DIR / "config.yaml"


class Config:
    """Flat accessor over config.yaml + environment overrides."""

    def __init__(self, data: dict[str, Any]):
        self._data = data
        routing = data["agent"]["routing"]
        cache = data["agent"]["cache"]
        ingest = data["agent"]["ingest"]

        # --- secrets / connection (env) ---
        self.google_api_key: str = os.environ.get("GOOGLE_API_KEY", "")
        self.db_host: str = os.environ.get("DB_HOST", "localhost")
        self.db_port: int = int(os.environ.get("DB_PORT", "5432"))
        self.db_name: str = os.environ.get("DB_NAME", "ddb_agent")
        self.db_user: str = os.environ.get("DB_USER", "user")
        self.db_password: str = os.environ.get("DB_PASSWORD", "password")

        # --- server ---
        self.server_port: int = int(os.environ.get("SERVER_PORT", data.get("server", {}).get("port", 8090)))

        # --- routing / model tiers ---
        self.simple_threshold: int = int(routing["simple-threshold"])
        self.medium_threshold: int = int(routing["medium-threshold"])
        self.classifier_model: str = routing["classifier-model"]
        self.simple_tier_model: str = routing["simple-tier-model"]
        self.medium_tier_model: str = routing["medium-tier-model"]
        self.complex_tier_model: str = routing["complex-tier-model"]

        # --- cache ---
        self.cache_threshold: float = float(cache["semantic-threshold"])

        # --- ingest ---
        self.docs_path: str = os.environ.get("INGEST_DOCS_PATH", ingest["docs-path"])
        self.chunking_strategy: str = os.environ.get(
            "INGEST_CHUNKING_STRATEGY", ingest.get("chunking-strategy", "recursive-1000-200")
        )

        # --- pricing: {sanitized-model-name: {"input": float, "output": float}} ---
        self.pricing: dict[str, dict[str, float]] = {
            name: {
                "input": float(p["input-price-per-1m"]),
                "output": float(p["output-price-per-1m"]),
            }
            for name, p in (data["agent"].get("pricing") or {}).items()
        }

    @property
    def db_conninfo(self) -> str:
        return (
            f"host={self.db_host} port={self.db_port} dbname={self.db_name} "
            f"user={self.db_user} password={self.db_password}"
        )

    def resolve_docs_path(self, path: str | None = None) -> Path:
        """Resolve a docs path; relative paths are anchored at the repo root."""
        p = Path(path or self.docs_path)
        return p if p.is_absolute() else (REPO_ROOT / p)


@lru_cache(maxsize=1)
def get_config() -> Config:
    with open(CONFIG_YAML, "r") as f:
        data = yaml.safe_load(f)
    return Config(data)
