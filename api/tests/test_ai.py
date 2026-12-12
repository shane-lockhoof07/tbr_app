"""Encrypted keys, outbound URL checks, providers, routing, limits, settings API."""

import base64
import ipaddress
import json
import logging
import os

import httpx
import httpx2
import pytest
from sqlalchemy import select

from app import crypto, logscrub, netguard
from app.models.ai import AICall, AIProvider
from app.models.user import AuditEvent
from app.services.ai import pricing, router
from app.services.ai.anthropic_provider import AnthropicProvider
from app.services.ai.base import ProviderError, Refused, Usage, VisionRequest, VisionResult
from app.services.ai.model_hub import DEFAULT_URL, ModelHubProvider
from app.services.ai.openai_compat import OpenAICompatibleProvider

KEY = "sk-ant-api03-THIS-IS-A-FAKE-TEST-KEY-abcd"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 32


def request(**kw):
    return VisionRequest(
        system="sys", image=PNG, media_type="image/png", prompt="go",
        tool_name="record_books", tool_description="d",
        schema={"type": "object", "properties": {}}, **kw,
    )


# ------------------------------------------------------------------ crypto --
class TestCrypto:
    def test_roundtrip_and_format(self):
        token = crypto.encrypt("secret-value", context="x:1")
        assert token.startswith("v1.") and "secret-value" not in token
        assert crypto.decrypt(token, context="x:1") == "secret-value"

    def test_ciphertext_is_bound_to_its_row(self):
        token = crypto.encrypt("secret-value", context="ai_provider:1:api_key")
        with pytest.raises(crypto.DecryptionFailed):
            crypto.decrypt(token, context="ai_provider:2:api_key")

    def test_tampering_is_detected(self):
        token = crypto.encrypt("secret-value", context="c")
        blob = bytearray(base64.b64decode(token.split(".", 1)[1]))
        blob[-1] ^= 1
        with pytest.raises(crypto.DecryptionFailed):
            crypto.decrypt("v1." + base64.b64encode(bytes(blob)).decode(), context="c")

    def test_rotation(self, monkeypatch):
        old = os.environ["TBR_MASTER_KEYS"]
        token = crypto.encrypt("secret-value", context="c")
        monkeypatch.setenv("TBR_MASTER_KEYS", f"{old},2:{crypto.new_key_b64()}")
        crypto.reset_cache()
        try:
            assert crypto.decrypt(token, context="c") == "secret-value"  # old still reads
            assert crypto.encrypt("x", context="c").startswith("v2.")  # new writes
        finally:
            monkeypatch.setenv("TBR_MASTER_KEYS", old)
            crypto.reset_cache()

    def test_without_a_master_key(self, monkeypatch):
        monkeypatch.setenv("TBR_MASTER_KEYS", "")
        crypto.reset_cache()
        try:
            assert not crypto.available()
            with pytest.raises(crypto.CryptoUnavailable):
                crypto.encrypt("x", context="c")
        finally:
            monkeypatch.undo()
            crypto.reset_cache()

    def test_last4(self):
        assert crypto.last4(KEY) == "abcd"
        assert crypto.last4("short") == ""


# --------------------------------------------------------------- netguard --
def resolver(*ips):
    return lambda host, port: [ipaddress.ip_address(i) for i in ips]


class TestNetguard:
    def test_public_https_is_fine(self):
        assert netguard.check("https://api.example.com/", resolve=resolver("93.184.216.34")) == "https://api.example.com"

    @pytest.mark.parametrize("ip", ["127.0.0.1", "10.43.0.1", "192.168.1.20", "100.101.102.103", "::1"])
    def test_private_addresses_need_the_allowlist(self, ip):
        with pytest.raises(netguard.BlockedURL):
            netguard.check("https://sneaky.example.com", resolve=resolver(ip))

    def test_allowlisted_host_may_be_private_and_http(self, monkeypatch):
        monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "ollama.tailnet")
        assert netguard.check("http://ollama.tailnet:11434/v1", resolve=resolver("100.64.0.5"))

    def test_metadata_service_is_never_allowed(self, monkeypatch):
        monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "meta.example")
        with pytest.raises(netguard.BlockedURL):
            netguard.check("http://meta.example", resolve=resolver("169.254.169.254"))

    @pytest.mark.parametrize("url", [
        "http://api.example.com",          # plain http, not allowlisted
        "https://user:pw@api.example.com",  # credentials
        "file:///etc/passwd",
        "https://api.example.com/?x=1",
        "gopher://api.example.com",
    ])
    def test_shapes_rejected(self, url):
        with pytest.raises(netguard.BlockedURL):
            netguard.check(url, resolve=resolver("93.184.216.34"))


# --------------------------------------------------------------- logscrub --
class TestLogScrub:
    def test_scrubs_known_shapes(self):
        assert "abcdefgh1234" not in logscrub.scrub("token mh_abcdefgh1234 rejected")
        line = f"key={KEY} Authorization: Bearer abcdef123456789 x-api-key: 'immich-secret-99'"
        out = logscrub.scrub(line)
        assert KEY not in out and "abcdef123456789" not in out and "immich-secret-99" not in out

    def test_filter_applies_to_records(self, caplog):
        handler = logging.StreamHandler()
        handler.addFilter(logscrub.SecretScrubber())
        record = logging.LogRecord("t", logging.ERROR, __file__, 1, "failed with %s", (KEY,), None)
        handler.filter(record)
        assert KEY not in record.getMessage()


# --------------------------------------------------------------- providers --
def anthropic_reply(content, stop="tool_use", model="claude-haiku-5-5"):
    return {
        "id": "msg_1", "type": "message", "role": "assistant", "model": model,
        "content": content, "stop_reason": stop, "stop_sequence": None,
        "usage": {"input_tokens": 1200, "output_tokens": 300},
    }


class Capture:
    def __init__(self, status=200, body=None):
        self.requests = []
        self.status, self.body = status, body

    def __call__(self, req):
        self.requests.append(req)
        lib = httpx2 if type(req).__module__.startswith("httpx2") else httpx
        return lib.Response(self.status, json=self.body)


class TestAnthropicProvider:
    async def test_request_shape_and_parse(self):
        cap = Capture(body=anthropic_reply([
            {"type": "tool_use", "id": "t1", "name": "record_books", "input": {"books": []}}
        ]))
        p = AnthropicProvider(KEY, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(cap)))
        out = await p.extract("claude-haiku-5-5", request(effort="low"))
        sent = cap.requests[0]
        body = json.loads(sent.content)
        # SDK 2.x authenticates with a bearer header.
        assert sent.headers.get("x-api-key") == KEY or sent.headers["authorization"] == f"Bearer {KEY}"
        assert body["tool_choice"] == {"type": "auto"}
        assert body["output_config"] == {"effort": "low"}
        assert body["messages"][0]["content"][0]["source"]["media_type"] == "image/png"
        assert "fallbacks" not in body  # Haiku has no server-side fallback
        assert out.data == {"books": []}
        assert (out.usage.input_tokens, out.usage.output_tokens) == (1200, 300)

    async def test_sonnet_5_5_opts_into_refusal_fallbacks(self):
        cap = Capture(body=anthropic_reply([
            {"type": "tool_use", "id": "t1", "name": "record_books", "input": {}}
        ], model="claude-sonnet-5-5"))
        p = AnthropicProvider(KEY, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(cap)))
        await p.extract("claude-sonnet-5-5", request())
        sent = cap.requests[0]
        assert json.loads(sent.content)["fallbacks"] == "default"
        assert "server-side-fallback-2026-07-01" in sent.headers["anthropic-beta"]

    async def test_refusal(self):
        cap = Capture(body=anthropic_reply([], stop="refusal"))
        p = AnthropicProvider(KEY, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(cap)))
        with pytest.raises(Refused):
            await p.extract("claude-haiku-5-5", request())

    async def test_prose_answer_is_not_an_error(self):
        cap = Capture(body=anthropic_reply([{"type": "text", "text": "No books here."}], stop="end_turn"))
        p = AnthropicProvider(KEY, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(cap)))
        out = await p.extract("claude-haiku-5-5", request())
        assert out.data is None and out.text == "No books here."

    async def test_auth_error_is_categorized_without_detail(self):
        cap = Capture(401, {"type": "error", "error": {"type": "authentication_error", "message": f"bad key {KEY}"}})
        p = AnthropicProvider(KEY, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(cap)))
        with pytest.raises(ProviderError) as e:
            await p.extract("claude-haiku-5-5", request())
        assert e.value.error_class == "auth"
        assert KEY not in str(e.value)


class TestOpenAICompatible:
    async def test_request_shape_and_parse(self):
        cap = Capture(body={
            "model": "qwen2.5vl:7b",
            "choices": [{"message": {"content": json.dumps({"books": [1]})}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 900, "completion_tokens": 50},
        })
        p = OpenAICompatibleProvider("http://ollama:11434/v1", http_client=httpx.AsyncClient(transport=httpx.MockTransport(cap)))
        out = await p.extract("qwen2.5vl:7b", request())
        body = json.loads(cap.requests[0].content)
        assert str(cap.requests[0].url) == "http://ollama:11434/v1/chat/completions"
        assert body["response_format"]["type"] == "json_schema"
        assert body["messages"][1]["content"][0]["image_url"]["url"].startswith("data:image/png;base64,")
        assert "authorization" not in cap.requests[0].headers
        assert out.data == {"books": [1]} and out.usage.input_tokens == 900


class TestModelHub:
    REPLY = {
        "model": "gemma4:26b",
        "choices": [{"message": {"content": "{\"books\": []}"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 5},
    }

    def provider(self, handler, **kw):
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        return ModelHubProvider("http://hub:8080", "mh_test", http_client=client, **kw)

    @pytest.mark.parametrize("effort, reasoning, max_tokens", [
        ("low", "none", 2048), ("high", "high", 16384), ("max", "high", 16384), (None, None, 16384),
    ])
    async def test_call_shape(self, effort, reasoning, max_tokens):
        sent = []

        def handler(req):
            sent.append(req)
            return httpx.Response(200, json=self.REPLY)

        out = await self.provider(handler, priority="interactive").extract("gemma4:26b", request(effort=effort))
        body = json.loads(sent[0].content)
        assert str(sent[0].url) == "http://hub:8080/v1/chat/completions"
        assert sent[0].headers["authorization"] == "Bearer mh_test"
        assert sent[0].headers["x-model-hub-priority"] == "interactive"
        assert sent[0].headers["x-model-hub-kind"] == "read_books"
        assert (body.get("reasoning_effort"), body["max_tokens"]) == (reasoning, max_tokens)
        assert out.data == {"books": []}

    @pytest.mark.parametrize("failure, error_class", [
        (httpx.ReadTimeout("slow"), "queue_busy"), (httpx.ConnectError("down"), "queue_busy"),
        (503, "queue_busy"), (504, "queue_busy"),
        (401, "auth"), (404, "model_not_found"), (502, "server_error"),
    ])
    async def test_errors(self, failure, error_class):
        def handler(req):
            if isinstance(failure, Exception):
                raise failure
            return httpx.Response(failure)

        with pytest.raises(ProviderError) as e:
            await self.provider(handler).extract("gemma4:26b", request())
        assert e.value.error_class == error_class

    async def test_connection_test_only_lists_models(self):
        sent = []

        def handler(req):
            sent.append((req.method, req.url.path))
            return httpx.Response(200, json={"data": [{"id": "gemma4:26b"}, {"id": "embed:latest"}]})

        await self.provider(handler).test("gemma4:26b")
        await self.provider(handler).test("embed")
        with pytest.raises(ProviderError) as e:
            await self.provider(handler).test("claude-haiku-5-5")
        assert e.value.error_class == "model_not_found"
        assert set(sent) == {("GET", "/v1/models")}


# ------------------------------------------------------------------ pricing --
class TestPricing:
    def test_known_and_unknown(self):
        assert pricing.estimate("anthropic", "claude-haiku-5-5", 100_000, 0) == 0.01
        assert pricing.estimate("anthropic", "claude-sonnet-5-5", 0, 1_000_000) == 10.0
        # Unknown models are priced at the most expensive rate: limits only get stricter.
        assert pricing.estimate("anthropic", "claude-typo", 1_000_000, 0) == 10.0
        assert pricing.estimate("openai_compatible", "anything", 10**7, 10**7) == 0.0

    def test_haiku_long_context_rate(self):
        assert pricing.estimate("anthropic", "claude-haiku-5-5", 200_000, 0) == 0.10


# ------------------------------------------------------------------- router --
class FakeProvider:
    def __init__(self, result=None, error=None):
        self.calls = []
        self.result, self.error = result, error

    async def extract(self, model, req):
        self.calls.append((model, req.effort))
        if self.error:
            raise self.error
        return self.result or VisionResult(data={}, usage=Usage(1000, 1000), model=model)

    async def test(self, model):
        if self.error:
            raise self.error


@pytest.fixture
def fake(monkeypatch):
    provider = FakeProvider()
    seen = []

    def factory(tier):
        seen.append(tier)
        return provider

    monkeypatch.setattr(router, "provider_factory", factory)
    provider.seen = seen
    return provider


class TestRouter:
    async def test_env_key_and_defaults(self, fake, users, monkeypatch):
        from app.config import settings

        monkeypatch.setattr(settings, "anthropic_api_key", KEY)
        monkeypatch.setattr(settings, "anthropic_model", "claude-sonnet-5")
        await router.run_vision("extract_books", router.Tier.fast, request(), user_id=users["alice"].id)
        await router.run_vision("extract_books", router.Tier.strong, request(), user_id=users["alice"].id)
        assert fake.calls == [("claude-haiku-5-5", "low"), ("claude-sonnet-5", "high")]
        assert all(t.source == "environment" for t in fake.seen)

    async def test_nothing_configured(self, fake, users, monkeypatch):
        from app.config import settings

        monkeypatch.setattr(settings, "anthropic_api_key", "")
        with pytest.raises(ProviderError) as e:
            await router.run_vision("extract_books", router.Tier.fast, request(), user_id=users["alice"].id)
        assert e.value.error_class == "not_configured"

    async def test_calls_are_recorded_with_cost(self, fake, users, monkeypatch, session_factory):
        from app.config import settings

        monkeypatch.setattr(settings, "anthropic_api_key", KEY)
        await router.run_vision("extract_books", router.Tier.fast, request(), user_id=users["alice"].id)
        fake.error = ProviderError("rate_limited")
        with pytest.raises(ProviderError):
            await router.run_vision("extract_books", router.Tier.fast, request(), user_id=users["alice"].id)
        async with session_factory() as s:
            calls = (await s.execute(select(AICall).order_by(AICall.id))).scalars().all()
        assert [(c.ok, c.error_class) for c in calls] == [(True, None), (False, "rate_limited")]
        assert calls[0].est_cost_usd == pytest.approx((1000 * 0.10 + 1000 * 0.50) / 1e6)

    async def test_spend_limit_blocks_before_calling(self, fake, users, monkeypatch, session_factory):
        from app.config import settings
        from app.models.ai import UserLimit

        monkeypatch.setattr(settings, "anthropic_api_key", KEY)
        async with session_factory() as s:
            s.add(UserLimit(user_id=users["alice"].id, monthly_usd=0.001))
            s.add(AICall(user_id=users["alice"].id, route="extract_books", tier="fast",
                         provider_kind="anthropic", model="m", ok=True, est_cost_usd=0.002))
            await s.commit()
        with pytest.raises(ProviderError) as e:
            await router.run_vision("extract_books", router.Tier.fast, request(), user_id=users["alice"].id)
        assert e.value.error_class == "spend_limit"
        assert fake.calls == []
        # Bob has his own budget.
        await router.run_vision("extract_books", router.Tier.fast, request(), user_id=users["bob"].id)
        assert len(fake.calls) == 1


    async def test_model_hub_priority_and_no_spend_limit(
        self, admin_client, fake, users, monkeypatch, session_factory
    ):
        from app.models.ai import UserLimit

        monkeypatch.setenv(netguard.ENV_VAR, "api.model-hub.svc.cluster.local")
        monkeypatch.setattr(netguard, "_resolve", resolver("10.43.77.1"))
        hub = {"name": "hub", "kind": "model_hub"}
        assert (await admin_client.post("/api/admin/ai/providers", json=hub)).status_code == 422  # no token
        r = await admin_client.post("/api/admin/ai/providers", json={**hub, "api_key": "mh_fake_token_1234"})
        assert r.status_code == 201 and r.json()["base_url"] == DEFAULT_URL
        pid = r.json()["id"]
        r = await admin_client.put("/api/admin/ai/routes/extract_books", json={
            "policy": "fast_then_refine",
            "fast_provider_id": pid, "fast_model": "gemma4:26b",
            "strong_provider_id": pid, "strong_model": "qwen3.5:35b",
        })
        assert r.status_code == 200
        async with session_factory() as s:
            s.add(UserLimit(user_id=users["alice"].id, monthly_usd=0))
            await s.commit()
        await router.run_vision("extract_books", router.Tier.fast, request(), user_id=users["alice"].id)
        await router.run_vision("extract_books", router.Tier.strong, request(), user_id=users["alice"].id, job_id=7)
        assert [t.priority for t in fake.seen] == ["interactive", "bulk"]
        assert isinstance(router.make_provider(fake.seen[0]), ModelHubProvider)


# ------------------------------------------------------------- settings API --
class TestAdminAI:
    async def create(self, admin_client, **kw):
        body = {"name": "claude", "kind": "anthropic", "api_key": KEY, **kw}
        return await admin_client.post("/api/admin/ai/providers", json=body)

    async def test_keys_are_write_only_and_encrypted(self, admin_client, session_factory, caplog):
        caplog.set_level(logging.DEBUG)
        r = await self.create(admin_client)
        assert r.status_code == 201
        assert r.json()["key_last4"] == "abcd" and r.json()["has_key"] is True
        pages = [
            r.text,
            (await admin_client.get("/api/admin/ai/providers")).text,
            (await admin_client.get("/api/admin/ai/routes")).text,
            (await admin_client.get("/api/admin/audit")).text,
        ]
        for page in pages:
            assert KEY not in page
        async with session_factory() as s:
            row = (await s.execute(select(AIProvider))).scalar_one()
            audits = (await s.execute(select(AuditEvent))).scalars().all()
        assert KEY not in row.api_key_ciphertext
        assert crypto.decrypt(row.api_key_ciphertext, context=row.key_context()) == KEY
        assert all(KEY not in json.dumps(a.detail or {}) for a in audits)
        assert KEY not in caplog.text

    async def test_replace_and_clear_key(self, admin_client):
        pid = (await self.create(admin_client)).json()["id"]
        r = await admin_client.patch(f"/api/admin/ai/providers/{pid}", json={"api_key": KEY[:-4] + "wxyz"})
        assert r.json()["key_last4"] == "wxyz"
        r = await admin_client.patch(f"/api/admin/ai/providers/{pid}", json={"clear_key": True})
        assert r.json()["has_key"] is False

    async def test_base_url_is_checked(self, admin_client, monkeypatch):
        monkeypatch.setattr(netguard, "_resolve", resolver("10.43.0.1"))
        r = await admin_client.post(
            "/api/admin/ai/providers",
            json={"name": "ollama", "kind": "openai_compatible", "base_url": "https://ollama.internal/v1"},
        )
        assert r.status_code == 422

    async def test_connection_test_reports_category_only(self, admin_client, fake):
        pid = (await self.create(admin_client)).json()["id"]
        r = await admin_client.post(f"/api/admin/ai/providers/{pid}/test", json={"model": "claude-haiku-5-5"})
        assert r.json() == {"ok": True, "error_class": None, "priced": True}
        fake.error = ProviderError("auth", f"server said: {KEY}")
        r = await admin_client.post(f"/api/admin/ai/providers/{pid}/test", json={"model": "claude-haiku-5-5"})
        assert r.json()["error_class"] == "auth" and KEY not in r.text

    async def test_route_config_wins_over_env(self, admin_client, fake, users, monkeypatch):
        from app.config import settings

        monkeypatch.setattr(settings, "anthropic_api_key", "sk-ant-env-key-000000000")
        pid = (await self.create(admin_client)).json()["id"]
        r = await admin_client.put("/api/admin/ai/routes/extract_books", json={
            "policy": "strong_only",
            "strong_provider_id": pid, "strong_model": "claude-opus-5-5", "strong_effort": "medium",
        })
        assert r.status_code == 200
        body = r.json()
        assert body["policy"] == "strong_only"
        assert body["strong"] == {"provider_id": pid, "provider_name": "claude",
                                  "model": "claude-opus-5-5", "effort": "medium", "source": "database",
                                  "fallback": "default", "supports_fallback": True}
        assert body["fast"]["source"] == "environment"  # not set in the UI: env still applies
        tier = await router.first_tier("extract_books")
        await router.run_vision("extract_books", tier, request(), user_id=users["admin"].id)
        assert fake.seen[-1].api_key == KEY and fake.calls[-1] == ("claude-opus-5-5", "medium")

    async def test_bad_route_input(self, admin_client):
        assert (await admin_client.put("/api/admin/ai/routes/nope", json={"policy": "fast_only"})).status_code == 404
        r = await admin_client.put("/api/admin/ai/routes/extract_books", json={"policy": "fast_only", "fast_effort": "turbo"})
        assert r.status_code == 422
        r = await admin_client.put("/api/admin/ai/routes/extract_books", json={"policy": "fast_only", "fast_provider_id": 999})
        assert r.status_code == 422

    async def test_limits_and_usage(self, admin_client, client, users, session_factory):
        await admin_client.put("/api/admin/ai/limits/default", json={"usd": 3})
        await admin_client.put(f"/api/admin/ai/limits/{users['alice'].id}", json={"usd": 1.5})
        async with session_factory() as s:
            s.add(AICall(user_id=users["alice"].id, route="extract_books", tier="fast",
                         provider_kind="anthropic", model="claude-haiku-5-5", ok=True, est_cost_usd=0.25))
            await s.commit()
        usage = (await admin_client.get("/api/admin/ai/usage")).json()
        alice = next(u for u in usage["users"] if u["username"] == "alice")
        bob = next(u for u in usage["users"] if u["username"] == "bob")
        assert (alice["cost_usd"], alice["limit_usd"], alice["limit_is_override"]) == (0.25, 1.5, True)
        assert (bob["limit_usd"], bob["limit_is_override"]) == (3, False)
        mine = (await client.get("/api/me/ai-usage")).json()
        assert (mine["spent_usd"], mine["limit_usd"]) == (0.25, 1.5)


class TestMyImmich:
    async def test_save_is_write_only_and_checked(self, client, monkeypatch, session_factory):
        monkeypatch.setattr(netguard, "_resolve", resolver("192.168.1.20"))
        body = {"base_url": "http://immich.lan:2283", "api_key": "immich-key-1234567890", "album_names": ["TBR Inbox"]}  # gitleaks:allow (fake test key)
        assert (await client.put("/api/me/immich", json=body)).status_code == 422  # not allowlisted
        monkeypatch.setenv("OUTBOUND_ALLOW_HOSTS", "immich.lan")
        r = await client.put("/api/me/immich", json=body)
        assert r.status_code == 200, r.text
        assert r.json()["key_last4"] == "7890" and "immich-key" not in r.text
        # Change albums without resending the key.
        r = await client.put("/api/me/immich", json={**body, "api_key": None, "album_names": ["TBR", "TBR Inbox"]})
        assert r.json()["album_names"] == ["TBR", "TBR Inbox"] and r.json()["key_last4"] == "7890"

    async def test_first_save_needs_a_key(self, client, monkeypatch):
        monkeypatch.setattr(netguard, "_resolve", resolver("93.184.216.34"))
        r = await client.put("/api/me/immich", json={"base_url": "https://photos.example.com"})
        assert r.status_code == 422


class TestFallbacks:
    async def send(self, model, fallback):
        cap = Capture(body=anthropic_reply([
            {"type": "tool_use", "id": "t1", "name": "record_books", "input": {}}
        ], model=model))
        p = AnthropicProvider(KEY, http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(cap)))
        await p.extract(model, request(fallback=fallback))
        return cap.requests[0]

    async def test_named_fallback_uses_the_array_form(self):
        sent = await self.send("claude-opus-5-5", "claude-opus-4-8")
        assert json.loads(sent.content)["fallbacks"] == [{"model": "claude-opus-4-8"}]

    async def test_off_sends_no_fallback(self):
        sent = await self.send("claude-sonnet-5-5", "off")
        assert "fallbacks" not in json.loads(sent.content)
        assert "server-side-fallback" not in sent.headers.get("anthropic-beta", "")

    def test_rules(self):
        from app.services.ai.anthropic_provider import fallback_problem

        assert fallback_problem("claude-sonnet-5-5", "claude-sonnet-5") is None
        assert "only fall back to claude-sonnet-5" in fallback_problem("claude-sonnet-5-5", "claude-opus-5-5")
        assert "no refusal fallback" in fallback_problem("claude-haiku-5-5", "claude-haiku-4-5")
        assert fallback_problem("claude-haiku-5-5", "off") is None

    async def test_route_setting_reaches_the_provider(self, admin_client, fake, users, monkeypatch):
        from app.config import settings

        monkeypatch.setattr(settings, "anthropic_api_key", KEY)
        bad = await admin_client.put("/api/admin/ai/routes/extract_books", json={
            "policy": "strong_only", "strong_fallback": "claude-opus-5-5"})  # Sonnet 5.5 default
        assert bad.status_code == 422
        r = await admin_client.put("/api/admin/ai/routes/extract_books", json={
            "policy": "strong_only", "strong_model": "claude-opus-5-5", "strong_fallback": "claude-opus-4-8"})
        assert r.json()["strong"]["fallback"] == "claude-opus-4-8"
        seen = []

        async def capture(model, req):
            seen.append(req.fallback)
            return VisionResult(data={}, model=model)

        monkeypatch.setattr(fake, "extract", capture)
        await router.run_vision("extract_books", router.Tier.strong, request(), user_id=users["admin"].id)
        assert seen == ["claude-opus-4-8"]


class TestSchedule:
    async def test_set_validate_and_use(self, admin_client, session_factory, users):
        from app.services import jobs

        for bad in ({"window": "1am-6am", "timezone": "America/Denver"},
                    {"window": "01:00-06:00", "timezone": "Mountain/Nowhere"},
                    {"window": "02:00-02:00", "timezone": "UTC"}):
            assert (await admin_client.put("/api/admin/jobs/schedule", json=bad)).status_code == 422
        r = await admin_client.put("/api/admin/jobs/schedule", json={"window": "01:00-06:00", "timezone": "America/Denver"})
        assert r.status_code == 200
        listing = (await admin_client.get("/api/admin/jobs")).json()
        assert (listing["window"], listing["timezone"]) == ("01:00-06:00", "America/Denver")

        # Tomorrow 09:30 UTC is 02:30-03:30 in Denver: inside the window there,
        # outside it in UTC, and before the job's 48 h deadline, so only the
        # Denver window can be why it runs.
        from datetime import timedelta

        t = (jobs.utcnow() + timedelta(days=1)).replace(hour=9, minute=30, second=0, microsecond=0)
        assert not jobs.in_window(t, "01:00-06:00", "UTC")
        async with session_factory() as s:
            jobs.enqueue(s, "noop", {}, user_id=users["alice"].id)
            await s.commit()
        ran = []

        async def noop(job):
            ran.append(job.id)

        jobs.HANDLERS["noop"] = noop
        try:
            assert await jobs.run_one(t)
        finally:
            del jobs.HANDLERS["noop"]
        assert ran
