"""Google Gemini access via the google-genai SDK.

Provides:
- generate_text(): a blocking single-shot call (used by the complexity classifier and
  the entity-equivalence verifier), returning text + token usage.
- stream_with_tools(): a generator implementing a manual ReAct / function-calling loop
  that streams the final answer's tokens. This mirrors the LangChain4j tool-using
  TokenStream: the model may call `search_documentation`, we run it, feed the result
  back, and repeat until the model produces its final text answer.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Iterator

from google import genai
from google.genai import types

log = logging.getLogger(__name__)


class GeminiClient:
    def __init__(self, api_key: str):
        self.client = genai.Client(api_key=api_key)

    # ------------------------------------------------------------------ #
    def generate_text(self, model: str, prompt: str) -> tuple[str, int, int]:
        """Blocking generate. Returns (text, input_tokens, output_tokens)."""
        resp = self.client.models.generate_content(model=model, contents=prompt)
        try:
            text = resp.text or ""
        except Exception:  # no text part
            text = ""
        um = resp.usage_metadata
        inp = (um.prompt_token_count or 0) if um else 0
        out = (um.candidates_token_count or 0) if um else 0
        return text, inp, out

    # ------------------------------------------------------------------ #
    def stream_with_tools(
        self,
        model: str,
        system_prompt: str,
        user_query: str,
        tool_decl: types.FunctionDeclaration,
        tool_executor: Callable[[str, dict[str, Any]], str],
        out: dict[str, Any],
        max_iters: int = 5,
    ) -> Iterator[str]:
        """Yield text tokens of the final answer. After exhaustion, `out` holds
        full_text, input_tokens, output_tokens and captured_prompt."""
        contents: list[types.Content] = [
            types.Content(role="user", parts=[types.Part.from_text(text=user_query)])
        ]
        cfg = types.GenerateContentConfig(
            system_instruction=system_prompt,
            tools=[types.Tool(function_declarations=[tool_decl])],
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
        )

        full_text: list[str] = []
        last_usage = None

        for _ in range(max_iters):
            fc = None
            fc_part = None
            stream = self.client.models.generate_content_stream(
                model=model, contents=contents, config=cfg
            )
            for chunk in stream:
                if getattr(chunk, "usage_metadata", None):
                    last_usage = chunk.usage_metadata
                for cand in (chunk.candidates or []):
                    content = getattr(cand, "content", None)
                    if content is None or not content.parts:
                        continue
                    for part in content.parts:
                        if getattr(part, "function_call", None):
                            fc = part.function_call
                            fc_part = part
                        elif getattr(part, "text", None):
                            full_text.append(part.text)
                            yield part.text

            if fc is None:
                break

            # Feed the tool result back and loop (ReAct step).
            contents.append(types.Content(role="model", parts=[fc_part]))
            args = dict(fc.args) if fc.args else {}
            log.info("Model requested tool '%s' args=%s", fc.name, args)
            result = tool_executor(fc.name, args)
            contents.append(
                types.Content(
                    role="user",
                    parts=[types.Part.from_function_response(name=fc.name, response={"result": result})],
                )
            )

        out["full_text"] = "".join(full_text)
        out["input_tokens"] = (last_usage.prompt_token_count or 0) if last_usage else 0
        out["output_tokens"] = (last_usage.candidates_token_count or 0) if last_usage else 0
        out["captured_prompt"] = self._format_prompt(system_prompt, contents)

    # ------------------------------------------------------------------ #
    @staticmethod
    def _format_prompt(system_prompt: str, contents: list[types.Content]) -> str:
        """Render the conversation like the Java ChatModelAuditListener: [TYPE]: text."""
        lines = [f"[SYSTEM]: {system_prompt}"]
        for c in contents:
            for part in (c.parts or []):
                if getattr(part, "text", None):
                    lines.append(f"[{c.role.upper()}]: {part.text}")
                elif getattr(part, "function_call", None):
                    fc = part.function_call
                    lines.append(f"[{c.role.upper()}]: <tool_call {fc.name}({dict(fc.args) if fc.args else {}})>")
                elif getattr(part, "function_response", None):
                    fr = part.function_response
                    lines.append(f"[{c.role.upper()}]: <tool_result {fr.name}>")
        return "\n\n".join(lines)
