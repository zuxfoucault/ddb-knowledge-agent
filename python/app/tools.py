"""The `search_documentation` ReAct tool. Ports DocumentationTool: runs hybrid search,
joins the chunk texts, and records the execution into the per-request AuditContext.
"""
from __future__ import annotations

import logging
from typing import Any

from google.genai import types

from .services.audit import AuditContext
from .services.hybrid_search import HybridSearchService

log = logging.getLogger(__name__)

SEARCH_TOOL_DECL = types.FunctionDeclaration(
    name="search_documentation",
    description=(
        "Search the official Amazon DynamoDB documentation. Use this to look up specific "
        "APIs, configurations, best practices, and internal workings of DynamoDB."
    ),
    parameters=types.Schema(
        type=types.Type.OBJECT,
        properties={
            "query": types.Schema(
                type=types.Type.STRING,
                description="The natural-language search query for the documentation.",
            )
        },
        required=["query"],
    ),
)


class DocumentationTool:
    def __init__(self, hybrid_search: HybridSearchService):
        self.hybrid_search = hybrid_search

    def search_documentation(self, query: str, audit_ctx: AuditContext | None) -> str:
        log.info("TOOL_START: searchDocumentation for query '%s'", query)
        matches = self.hybrid_search.search(query, 5)
        log.info("TOOL_END: Found %d matches for query '%s'", len(matches), query)

        if not matches:
            result = "No relevant documentation found for the query."
        else:
            result = "\n\n".join(m.text for m in matches)

        if audit_ctx is not None:
            audit_ctx.add_tool_execution("searchDocumentation", query, result)
        return result

    def make_executor(self, audit_ctx: AuditContext | None):
        """Return a callable(name, args) -> str for gemini.stream_with_tools."""

        def executor(name: str, args: dict[str, Any]) -> str:
            if name == "search_documentation":
                return self.search_documentation(args.get("query", ""), audit_ctx)
            return f"Unknown tool: {name}"

        return executor
