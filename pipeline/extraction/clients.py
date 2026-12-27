"""Local Ollama and hosted compatible chat adapters with actual usage counters."""
from __future__ import annotations

import json
import os
import re
import time

import requests

from shared.schemas import LLMResponse
from pipeline.extraction.prompt import FIELDS


def extraction_schema(user: str, max_candidates_per_field: int | None = None, fields: tuple[str, ...] = FIELDS) -> dict:
    """Constrain complete source IDs; never repair shorthand IDs after generation.

    Ollama accepts a JSON Schema in format (official structured-outputs docs).
    Evidence wording still needs host verification; schema compliance is not truth.
    """
    ids = sorted(set(re.findall(r"^\[([^\]\n]+)\]\s*$", user, re.M)))
    if not ids:
        raise ValueError("extraction context has no source IDs")
    tuple_schema = {"type": "object", "properties": {
        k: {"type": "string"} for k in ("subject", "dataset", "metric", "value")}}
    tuple_schema["properties"]["setting"] = {"type": ["string", "null"]}
    tuple_schema.update(required=["subject", "dataset", "metric", "value", "setting"], additionalProperties=False)
    candidate = {"type": "object", "properties": {"value": {"type": "string"},
        "evidence_span": {"type": "string", "description": "Verbatim source text, never an ID or citation"},
        "chunk_id": {"type": "string", "enum": ids}, "scientific_tuple": tuple_schema},
        "required": ["value", "evidence_span", "chunk_id"], "additionalProperties": False}
    if max_candidates_per_field is not None and max_candidates_per_field < 1:
        raise ValueError("candidate budget must be positive")
    arrays = {f: {"type": "array", "items": candidate} for f in fields}
    if max_candidates_per_field is not None:
        for field in arrays.values():
            field["maxItems"] = max_candidates_per_field
    return {"type": "object", "properties": arrays,
            "required": list(fields), "additionalProperties": False}


def parse_object(text: str) -> dict:
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()
    result = json.loads(text)
    if not isinstance(result, dict):
        raise ValueError("model output is not a JSON object")
    return result


def complete_fields(text: str) -> tuple[dict, list[str]]:
    """The fields a cut-off JSON answer finished, and their names in order.

    The answer is one object of field arrays ({"a": [...], "b": [...], ...}).
    Only arrays that were closed before the cut are kept; the field being
    written when the output stopped, and every later one, are dropped whole.
    Raises ValueError when no field was finished."""
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
    depth, in_string, escaped, cut = 0, False, False, None
    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
        elif ch in "{[":
            depth += 1
        elif ch in "}]":
            depth -= 1
            if depth == 1 and ch == "]":
                cut = i + 1          # a top-level field array just closed
            elif depth == 0:
                break
    if cut is None:
        raise ValueError("cut-off model output finished no field")
    result = json.loads(text[:cut] + "}")
    if not isinstance(result, dict):
        raise ValueError("model output is not a JSON object")
    return result, list(result)


class OllamaClient:
    def __init__(self, model: str = "qwen2.5:7b", base_url: str = "http://localhost:11434",
                 num_ctx: int = 8192, output_tokens: int = 768, timeout: float = 120, observer=None,
                 max_candidates_per_field: int | None = None, schema_factory=None,
                 keep_complete_fields: bool = False, transport=None):
        self.model, self.base_url, self.num_ctx = model, base_url.rstrip("/"), num_ctx
        self.output_tokens, self.timeout = output_tokens, timeout
        self.observer = observer
        self.max_candidates_per_field = max_candidates_per_field
        self.schema_factory = schema_factory or extraction_schema
        self.fields = FIELDS  # the pipeline sets this for non-baseline field sets
        # Opt-in: when the output hits the token limit, keep the fields that were
        # finished instead of failing (the baseline rejects any cut-off output).
        self.keep_complete_fields = keep_complete_fields
        # Optional callable(payload) -> Ollama response JSON, used instead of
        # the HTTP call (see pipeline.extraction.remote for the Kaggle runner).
        self.transport = transport

    def complete(self, system: str, user: str) -> LLMResponse:
        started = time.perf_counter()
        if self.max_candidates_per_field is not None and self.schema_factory is extraction_schema:
            system += f"\nReturn at most {self.max_candidates_per_field} concise source quotation(s) per field. Prefer the shortest complete supporting sentence."
        payload = {"model": self.model, "stream": False,
            "format": (extraction_schema(user, self.max_candidates_per_field, fields=self.fields)
                       if self.schema_factory is extraction_schema
                       else self.schema_factory(user, self.max_candidates_per_field)), "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0, "seed": 42, "num_ctx": self.num_ctx, "num_predict": self.output_tokens}}
        if self.observer:
            self.observer("request", payload)
        if self.transport is not None:
            data = self.transport(payload)
        else:
            r = requests.post(self.base_url + "/api/chat", json=payload, timeout=self.timeout)
            r.raise_for_status()
            data = r.json()
        if self.observer:
            self.observer("response", data)
        cut_off = data.get("done") and data.get("done_reason") == "length"
        if not data.get("done") or (cut_off and not self.keep_complete_fields):
            raise ValueError("incomplete model output")
        extra = {}
        if cut_off:
            content, finished = complete_fields(data["message"]["content"])
            extra = {"output_cut_off": True, "finished_fields": finished}
        else:
            content = parse_object(data["message"]["content"])
        return LLMResponse(content=content, provider="ollama", model=self.model,
            prompt_tokens=data.get("prompt_eval_count"), completion_tokens=data.get("eval_count"),
            finish_reason=data.get("done_reason"), latency_ms=(time.perf_counter() - started) * 1000, **extra)


class HostedClient:
    def __init__(self, model: str, base_url: str, key_env: str = "LLM_API_KEY", output_tokens: int = 768):
        self.model, self.base_url, self.key_env, self.output_tokens = model, base_url.rstrip("/"), key_env, output_tokens

    def complete(self, system: str, user: str) -> LLMResponse:
        key = os.environ.get(self.key_env)
        if not key:
            raise RuntimeError(f"missing hosted credential environment variable {self.key_env}")
        started = time.perf_counter()
        r = requests.post(self.base_url + "/chat/completions", headers={"Authorization": f"Bearer {key}"},
            json={"model": self.model, "temperature": 0, "max_tokens": self.output_tokens,
                  "response_format": {"type": "json_object"},
                  "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}, timeout=120)
        r.raise_for_status()
        data = r.json()
        choice = data["choices"][0]
        if choice.get("finish_reason") != "stop":
            raise ValueError("incomplete hosted model output")
        return LLMResponse(content=parse_object(choice["message"]["content"]), provider="hosted", model=self.model,
            prompt_tokens=data.get("usage", {}).get("prompt_tokens"), completion_tokens=data.get("usage", {}).get("completion_tokens"),
            finish_reason=choice.get("finish_reason"), latency_ms=(time.perf_counter() - started) * 1000)
