"""Local models through model-hub, the home's GPU queue.

model-hub runs every local model call one at a time on the GPU machine,
waking it when needed, and logs each call as a job on its dashboard. Its
`/v1/chat/completions` speaks the OpenAI dialect, queues the call and answers
once it has run, so this is the OpenAI-compatible provider plus:

- the queue priority (`interactive` for a screenshot that just arrived,
  `bulk` for the overnight pass) and the job kind, as headers;
- thinking control: the tier's effort becomes `reasoning_effort`, and `low`
  turns thinking off;
- waits that fit the queue. If one runs out, or model-hub is away, the error
  is `queue_busy`: the caller tries again later instead of failing the
  screenshot. model-hub withdraws a request that hasn't started when the
  client hangs up;
- a provider test that lists the served models instead of running one, so it
  never wakes the GPU machine.

Contract: model-hub's docs/INTEGRATION.md ("The GPU queue").
"""

from __future__ import annotations

import httpx

from app.services.ai.base import ProviderError, VisionRequest, VisionResult
from app.services.ai.openai_compat import OpenAICompatibleProvider

# model-hub inside the cluster: used when a provider is saved without a URL.
DEFAULT_URL = "http://api.model-hub.svc.cluster.local:8080"
JOB_KIND = "read_books"

INTERACTIVE = "interactive"
BULK = "bulk"
TIMEOUTS = {
    # Covers waking the machine and a cold load (~3 min together). The Immich
    # poller waits on this, so it is kept short and the poller comes back.
    INTERACTIVE: httpx.Timeout(300.0, connect=10.0),
    # A big model may think for many minutes, behind other apps' work. Under
    # the hour after which model-hub itself gives up on the call.
    BULK: httpx.Timeout(50 * 60.0, connect=10.0),
}
TEST_TIMEOUT = httpx.Timeout(15.0, connect=10.0)

# effort -> reasoning_effort. "low" is the fast tier's default: no thinking.
REASONING = {"low": "none", "medium": "medium", "high": "high", "xhigh": "high", "max": "high"}
# Thinking counts against max_tokens; leave room for it and the answer.
THINKING_MAX_TOKENS = 16384


class ModelHubProvider(OpenAICompatibleProvider):
    kind = "model_hub"

    def __init__(
        self,
        base_url: str,
        api_key: str | None,
        *,
        priority: str = BULK,
        http_client: httpx.AsyncClient | None = None,
    ):
        super().__init__(
            base_url.rstrip("/").removesuffix("/v1") + "/v1", api_key, http_client=http_client
        )
        self.timeout = TIMEOUTS[priority]
        self._headers = {
            **self._headers,
            "X-Model-Hub-Priority": priority,
            "X-Model-Hub-Kind": JOB_KIND,
        }

    @staticmethod
    def _status_class(status: int) -> str:
        # 503: model-hub is starting up, or its queue is off. 504: it gave up
        # on the call after an hour in the queue.
        if status in (503, 504):
            return "queue_busy"
        return OpenAICompatibleProvider._status_class(status)

    def _body(self, model: str, request: VisionRequest) -> dict:
        body = super()._body(model, request)
        effort = REASONING.get(request.effort or "")
        if effort:
            body["reasoning_effort"] = effort
        if effort != "none":  # thinking models think unless told not to
            body["max_tokens"] = max(request.max_tokens, THINKING_MAX_TOKENS)
        return body

    async def extract(self, model: str, request: VisionRequest) -> VisionResult:
        try:
            return await super().extract(model, request)
        except ProviderError as exc:
            if exc.error_class in ("timeout", "network"):
                raise ProviderError("queue_busy", "the local AI queue did not answer in time") from exc
            raise

    async def test(self, model: str) -> None:
        self.timeout = TEST_TIMEOUT
        payload = await self._send("GET", "/models")
        try:
            served = {m["id"] for m in payload.get("data") or []}
        except (AttributeError, TypeError, KeyError) as exc:
            raise ProviderError("malformed_response") from exc
        if model not in served and f"{model}:latest" not in served:
            raise ProviderError("model_not_found")
