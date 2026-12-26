"""Run the model call of a paper somewhere else (a Kaggle GPU notebook).

A paper runs locally up to its model call. Instead of calling Ollama, the
client raises ``RemoteModelPending`` with the exact Ollama request, which the
job queue saves. Once the answer comes back from Kaggle, the paper runs again
locally and the saved answer replaces the HTTP call, but only if the request
it builds is byte-for-byte the one that was answered. Everything around the
model call (retrieval, verification) is the same code as a local run.
"""
from __future__ import annotations

import hashlib
import json


def request_digest(payload: dict) -> str:
    """SHA-256 of an Ollama /api/chat request in canonical JSON."""
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class RemoteModelPending(BaseException):
    """The model call must run elsewhere; carries the request to send.

    A BaseException on purpose: the pipeline and re-ask turn every Exception
    into a failed result, but this is a pause, not a failure, so it has to
    pass through them to the job queue."""

    def __init__(self, request: dict):
        super().__init__("model call waiting for a remote runner")
        self.request = request
        self.request_sha256 = request_digest(request)


class RemoteRequestChanged(ValueError):
    """The request rebuilt locally is not the one the remote runner answered."""


def deferred_transport(payload: dict) -> dict:
    raise RemoteModelPending(payload)


def replay_transport(request_sha256: str, response: dict):
    """A transport that returns a saved Ollama response for exactly one request."""
    def transport(payload: dict) -> dict:
        if request_digest(payload) != request_sha256:
            raise RemoteRequestChanged("rebuilt model request differs from the answered one")
        return response
    return transport
