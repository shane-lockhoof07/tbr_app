"""Which model handles a task, whether the user may spend on it, and the bill.

Configuration precedence, per route and tier: database (set in the admin UI)
> environment (ANTHROPIC_API_KEY / ANTHROPIC_MODEL, i.e. how the app was
configured before AI settings moved to the UI) > built-in defaults. A fresh deploy with only an env key
keeps working; anything set in the UI wins.

Every call is recorded in `ai_calls` with its estimated cost, successful or
not. Spend limits are checked against that table before the call.

No database transaction is held open across a model call (see app/db.py):
config is read and committed, then the call happens, then the result is
recorded in a fresh short transaction.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import crypto, netguard
from app.config import settings
from app.db import SessionLocal
from app.models.ai import AICall, AIProvider, AIRoute, AppSetting, Policy, ProviderKind, Tier, UserLimit
from app.services.ai import pricing
from app.services.ai.base import ProviderError, VisionRequest, VisionResult

log = logging.getLogger("tbr.ai")

# Swappable in tests.
sessionmaker = SessionLocal

DEFAULT_MONTHLY_USD = 5.0
DEFAULT_LIMIT_KEY = "default_monthly_usd"


@dataclass(frozen=True)
class RouteDefaults:
    policy: Policy
    fast_model: str
    fast_effort: str | None
    strong_model: str
    strong_effort: str | None
    description: str


ROUTES: dict[str, RouteDefaults] = {
    "extract_books": RouteDefaults(
        policy=Policy.fast_then_refine,
        fast_model="claude-haiku-5-5",
        fast_effort="low",
        strong_model="claude-sonnet-5-5",
        strong_effort="high",
        description="Read book titles and authors from a screenshot (vision).",
    ),
}


@dataclass
class ResolvedTier:
    tier: Tier
    provider_kind: str
    provider_id: int | None
    provider_name: str
    base_url: str | None
    api_key: str | None
    model: str
    effort: str | None
    source: str  # "database" | "environment" | "default"
    fallback: str | None = None  # "default" | "off" | model id
    # model-hub's queue priority: "interactive" | "bulk". Others ignore it.
    priority: str = "bulk"

    def __repr__(self) -> str:  # never print the key
        return (
            f"ResolvedTier({self.tier.value}, {self.provider_kind}, {self.model}, "
            f"source={self.source})"
        )


@dataclass
class ResolvedRoute:
    route: str
    policy: Policy
    fast: ResolvedTier | None
    strong: ResolvedTier | None

    def tier(self, tier: Tier) -> ResolvedTier | None:
        return self.fast if tier is Tier.fast else self.strong


def immediate_tier(policy: Policy) -> Tier:
    """The tier that runs as soon as work arrives."""
    return Tier.strong if policy is Policy.strong_only else Tier.fast


async def route_policy(route: str) -> Policy:
    async with sessionmaker() as session:
        row = await session.get(AIRoute, route)
        await session.commit()
    return Policy(row.policy) if row else ROUTES[route].policy


async def first_tier(route: str) -> Tier:
    return immediate_tier(await route_policy(route))


async def _provider_tier(
    session: AsyncSession,
    tier: Tier,
    provider_id: int,
    model: str,
    effort: str | None,
    fallback: str | None = None,
) -> ResolvedTier | None:
    provider = await session.get(AIProvider, provider_id)
    if provider is None:
        return None
    key = None
    if provider.api_key_ciphertext:
        key = crypto.decrypt(provider.api_key_ciphertext, context=provider.key_context())
    return ResolvedTier(
        tier=tier,
        provider_kind=provider.kind,
        provider_id=provider.id,
        provider_name=provider.name,
        base_url=provider.base_url,
        api_key=key,
        model=model,
        effort=effort,
        source="database",
        fallback=fallback,
    )


def _demo_route(route: str) -> ResolvedRoute:
    from app import demo

    def tier(t: Tier, model: str) -> ResolvedTier:
        return ResolvedTier(t, "demo", None, "Demo (canned answers)", None, None, model, None, "demo")

    return ResolvedRoute(
        route=route,
        policy=ROUTES[route].policy,
        fast=tier(Tier.fast, demo.DEMO_FAST_MODEL),
        strong=tier(Tier.strong, demo.DEMO_STRONG_MODEL),
    )


async def resolve(session: AsyncSession, route: str) -> ResolvedRoute:
    if settings.demo:
        # The demo never reaches a real model, whatever is configured.
        return _demo_route(route)
    defaults = ROUTES[route]
    row = await session.get(AIRoute, route)
    policy = Policy(row.policy) if row else defaults.policy

    tiers: dict[Tier, ResolvedTier | None] = {}
    for tier in Tier:
        default_model = defaults.fast_model if tier is Tier.fast else defaults.strong_model
        default_effort = defaults.fast_effort if tier is Tier.fast else defaults.strong_effort
        provider_id = getattr(row, f"{tier.value}_provider_id", None) if row else None
        model = (getattr(row, f"{tier.value}_model", None) if row else None) or default_model
        effort = (getattr(row, f"{tier.value}_effort", None) if row else None) or default_effort
        fallback = (getattr(row, f"{tier.value}_fallback", None) if row else None) or "default"

        resolved = None
        if provider_id is not None:
            resolved = await _provider_tier(session, tier, provider_id, model, effort, fallback)
        elif settings.anthropic_api_key:
            # Legacy configuration: one env key, and ANTHROPIC_MODEL was the
            # single model, which is the strong tier's job now.
            env_model = settings.anthropic_model if tier is Tier.strong else None
            resolved = ResolvedTier(
                tier=tier,
                provider_kind=ProviderKind.anthropic.value,
                provider_id=None,
                provider_name="environment",
                base_url=None,
                api_key=settings.anthropic_api_key,
                model=(getattr(row, f"{tier.value}_model", None) if row else None)
                or env_model
                or default_model,
                effort=effort,
                source="environment",
                fallback=fallback,
            )
        tiers[tier] = resolved
    return ResolvedRoute(route=route, policy=policy, fast=tiers[Tier.fast], strong=tiers[Tier.strong])


def month_start(now: datetime | None = None) -> datetime:
    now = now or datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def month_spend(session: AsyncSession, user_id: uuid.UUID) -> float:
    total = (
        await session.execute(
            select(func.coalesce(func.sum(AICall.est_cost_usd), 0.0)).where(
                AICall.user_id == user_id, AICall.at >= month_start()
            )
        )
    ).scalar_one()
    return float(total)


async def default_limit(session: AsyncSession) -> float:
    row = await session.get(AppSetting, DEFAULT_LIMIT_KEY)
    return float(row.value["usd"]) if row else DEFAULT_MONTHLY_USD


async def limit_for(session: AsyncSession, user_id: uuid.UUID) -> float:
    row = await session.get(UserLimit, user_id)
    return row.monthly_usd if row else await default_limit(session)


def make_provider(tier: ResolvedTier):
    from app.services.ai.anthropic_provider import AnthropicProvider
    from app.services.ai.model_hub import DEFAULT_URL, ModelHubProvider
    from app.services.ai.openai_compat import OpenAICompatibleProvider

    if settings.demo or tier.provider_kind == "demo":
        from app.demo import DemoProvider

        return DemoProvider()
    if tier.provider_kind == ProviderKind.anthropic.value:
        return AnthropicProvider(tier.api_key or "", tier.base_url)
    if tier.provider_kind == ProviderKind.openai_compatible.value:
        return OpenAICompatibleProvider(tier.base_url or "", tier.api_key)
    if tier.provider_kind == ProviderKind.model_hub.value:
        return ModelHubProvider(tier.base_url or DEFAULT_URL, tier.api_key, priority=tier.priority)
    raise ProviderError("not_configured", f"unknown provider kind {tier.provider_kind}")


# Swappable in tests.
provider_factory = make_provider


async def run_vision(
    route: str,
    tier: Tier,
    request: VisionRequest,
    *,
    user_id: uuid.UUID,
    job_id: int | None = None,
) -> VisionResult:
    async with sessionmaker() as session:
        resolved = await resolve(session, route)
        spent = await month_spend(session, user_id)
        limit = await limit_for(session, user_id)
        await session.commit()

    target = resolved.tier(tier)
    if target is None:
        raise ProviderError("not_configured", f"no {tier.value} model is configured for {route}")
    # The limit is on money; the home's own GPU costs none.
    if spent >= limit and target.provider_kind != ProviderKind.model_hub.value:
        raise ProviderError("spend_limit", f"monthly AI limit of ${limit:.2f} reached")

    if target.base_url:
        try:
            await asyncio.to_thread(netguard.check, target.base_url)
        except netguard.BlockedURL as exc:
            raise ProviderError("blocked_url", str(exc)) from exc

    request.effort = request.effort or target.effort
    request.fallback = request.fallback or target.fallback
    # Work that just arrived goes ahead of the overnight jobs.
    target.priority = "bulk" if job_id is not None else "interactive"
    started = time.monotonic()
    result: VisionResult | None = None
    error: ProviderError | None = None
    try:
        result = await provider_factory(target).extract(target.model, request)
        return result
    except ProviderError as exc:
        error = exc
        raise
    finally:
        usage = result.usage if result else None
        call = AICall(
            user_id=user_id,
            route=route,
            tier=tier.value,
            provider_id=target.provider_id,
            provider_kind=target.provider_kind,
            model=(result.model if result and result.model else target.model),
            job_id=job_id,
            ok=error is None and result is not None,
            error_class=error.error_class if error else (None if result else "unexpected"),
            input_tokens=usage.input_tokens if usage else 0,
            output_tokens=usage.output_tokens if usage else 0,
            latency_ms=int((time.monotonic() - started) * 1000),
        )
        # Priced by the model that actually answered: a refusal fallback can
        # hand the request to a different one.
        call.est_cost_usd = pricing.estimate(
            target.provider_kind, call.model, call.input_tokens, call.output_tokens
        )
        async with sessionmaker() as session:
            session.add(call)
            await session.commit()
        log.info(
            "ai call route=%s tier=%s model=%s ok=%s cost=$%.5f",
            route, tier.value, call.model, call.ok, call.est_cost_usd,
        )
