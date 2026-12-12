"""AI configuration: providers, per-route models and policy, usage and limits.

Admin only. API keys are write-only: they go in encrypted and never come back
out; responses carry at most their last four characters.
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import audit, crypto, netguard
from app.auth.deps import require_admin
from app.db import get_session
from app.models.ai import AICall, AIProvider, AIRoute, AppSetting, Policy, ProviderKind, UserLimit
from app.models.user import User
from app.services.ai import pricing, router as ai_router
from app.services.ai.base import ProviderError
from app.services.ai.model_hub import DEFAULT_URL as MODEL_HUB_URL

router = APIRouter(prefix="/api/admin/ai", tags=["admin-ai"])

Effort = Literal["low", "medium", "high", "xhigh", "max"]


# ---------------------------------------------------------------- schemas --
class ProviderOut(BaseModel):
    id: int
    name: str
    kind: ProviderKind
    base_url: str | None
    has_key: bool
    key_last4: str | None
    updated_at: datetime


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    kind: ProviderKind
    base_url: str | None = Field(default=None, max_length=512)
    api_key: str | None = Field(default=None, max_length=512)


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    base_url: str | None = Field(default=None, max_length=512)
    # Set to replace the key. Omit to keep it. `clear_key` removes it.
    api_key: str | None = Field(default=None, max_length=512)
    clear_key: bool = False


class TestRequest(BaseModel):
    model: str = Field(min_length=1, max_length=128)


class TierOut(BaseModel):
    provider_id: int | None
    provider_name: str | None
    model: str | None
    effort: str | None
    source: str | None  # database | environment | default; None = not configured
    fallback: str | None = None
    # Whether this provider/model can use a refusal fallback at all.
    supports_fallback: bool = False


class RouteOut(BaseModel):
    route: str
    description: str
    policy: Policy
    fast: TierOut
    strong: TierOut
    # For the UI to react to unsaved choices: what an empty model field means,
    # and which Anthropic models can retry on a fallback model.
    default_fast_model: str = ""
    default_strong_model: str = ""
    fallback_capable_models: list[str] = []


class RouteUpdate(BaseModel):
    policy: Policy
    fast_provider_id: int | None = None
    fast_model: str | None = Field(default=None, max_length=128)
    fast_effort: Effort | None = None
    strong_provider_id: int | None = None
    strong_model: str | None = Field(default=None, max_length=128)
    strong_effort: Effort | None = None
    # "default" (automatic), "off", or a fallback model id.
    fast_fallback: str | None = Field(default=None, max_length=128)
    strong_fallback: str | None = Field(default=None, max_length=128)


class LimitUpdate(BaseModel):
    # None removes a per-user override (back to the default).
    usd: float | None = Field(default=None, ge=0, le=10_000)


# ---------------------------------------------------------------- helpers --
def _out(p: AIProvider) -> ProviderOut:
    return ProviderOut(
        id=p.id,
        name=p.name,
        kind=ProviderKind(p.kind),
        base_url=p.base_url,
        has_key=bool(p.api_key_ciphertext),
        key_last4=p.key_last4,
        updated_at=p.updated_at,
    )


async def _checked_url(url: str | None, kind: ProviderKind) -> str | None:
    if not url:
        if kind is ProviderKind.openai_compatible:
            raise HTTPException(422, detail="An OpenAI-compatible provider needs a base URL")
        if kind is not ProviderKind.model_hub:
            return None
        url = MODEL_HUB_URL
    try:
        return await asyncio.to_thread(netguard.check, url)
    except netguard.BlockedURL as exc:
        raise HTTPException(422, detail=f"Base URL not allowed: {exc}") from exc


def _set_key(p: AIProvider, key: str) -> None:
    try:
        p.api_key_ciphertext = crypto.encrypt(key.strip(), context=p.key_context())
    except crypto.CryptoUnavailable as exc:
        raise HTTPException(503, detail=str(exc)) from exc
    p.key_last4 = crypto.last4(key.strip())


async def _get_provider(session: AsyncSession, provider_id: int) -> AIProvider:
    p = await session.get(AIProvider, provider_id)
    if p is None:
        raise HTTPException(404, detail="Provider not found")
    return p


# -------------------------------------------------------------- providers --
@router.get("/providers", response_model=list[ProviderOut])
async def list_providers(
    admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)
):
    rows = await session.execute(select(AIProvider).order_by(AIProvider.name))
    return [_out(p) for p in rows.scalars()]


@router.post("/providers", response_model=ProviderOut, status_code=201)
async def create_provider(
    body: ProviderCreate,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    base_url = await _checked_url(body.base_url, body.kind)
    if body.kind is ProviderKind.anthropic and not body.api_key:
        raise HTTPException(422, detail="An Anthropic provider needs an API key")
    if body.kind is ProviderKind.model_hub and not body.api_key:
        raise HTTPException(422, detail="A model-hub provider needs its app token")
    taken = (await session.execute(select(AIProvider.id).where(AIProvider.name == body.name))).first()
    if taken:
        raise HTTPException(409, detail="A provider with that name exists")

    p = AIProvider(name=body.name, kind=body.kind.value, base_url=base_url, created_by=admin.id)
    session.add(p)
    await session.flush()  # the id is part of the key's encryption context
    if body.api_key:
        _set_key(p, body.api_key)
    audit.record(
        session, "ai.provider_created", request=request, actor_id=admin.id,
        target_type="ai_provider", target_id=p.id,
        detail={"name": p.name, "kind": p.kind, "base_url": p.base_url, "has_key": bool(body.api_key)},
    )
    await session.commit()
    return _out(p)


@router.patch("/providers/{provider_id}", response_model=ProviderOut)
async def update_provider(
    provider_id: int,
    body: ProviderUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    p = await _get_provider(session, provider_id)
    changed: list[str] = []
    if body.name is not None and body.name != p.name:
        p.name = body.name
        changed.append("name")
    if "base_url" in body.model_fields_set:
        p.base_url = await _checked_url(body.base_url, ProviderKind(p.kind))
        changed.append("base_url")
    if body.api_key:
        _set_key(p, body.api_key)
        changed.append("api_key")
    elif body.clear_key:
        p.api_key_ciphertext = None
        p.key_last4 = None
        changed.append("api_key_cleared")
    audit.record(
        session, "ai.provider_updated", request=request, actor_id=admin.id,
        target_type="ai_provider", target_id=p.id, detail={"changed": changed},
    )
    await session.commit()
    return _out(p)


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(
    provider_id: int,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    p = await _get_provider(session, provider_id)
    audit.record(
        session, "ai.provider_deleted", request=request, actor_id=admin.id,
        target_type="ai_provider", target_id=p.id, detail={"name": p.name},
    )
    await session.delete(p)
    await session.commit()


@router.post("/providers/{provider_id}/test")
async def test_provider(
    provider_id: int,
    body: TestRequest,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    """A real, minimal call with the stored key. Reports only a category on
    failure: raw provider errors can echo request details."""
    p = await _get_provider(session, provider_id)
    try:
        tier = await ai_router._provider_tier(session, ai_router.Tier.fast, p.id, body.model, None)
    except (crypto.CryptoUnavailable, crypto.DecryptionFailed) as exc:
        await session.rollback()
        return {"ok": False, "error_class": "key_unreadable", "message": str(exc)}
    await session.commit()  # no transaction across the network call
    result: dict = {"ok": True, "error_class": None}
    try:
        if tier.base_url:
            await asyncio.to_thread(netguard.check, tier.base_url)
        await ai_router.provider_factory(tier).test(body.model)
    except netguard.BlockedURL:
        result = {"ok": False, "error_class": "blocked_url"}
    except ProviderError as exc:
        result = {"ok": False, "error_class": exc.error_class}
    if p.kind == ProviderKind.anthropic.value:
        _, known = pricing.anthropic_price(body.model)
        result["priced"] = known
    audit.record(
        session, "ai.provider_tested", request=request, actor_id=admin.id,
        target_type="ai_provider", target_id=provider_id,
        detail={"model": body.model, **{k: v for k, v in result.items() if k != "message"}},
        success=result["ok"],
    )
    await session.commit()
    return result


# ----------------------------------------------------------------- routes --
def _tier_out(t: ai_router.ResolvedTier | None) -> TierOut:
    from app.services.ai.anthropic_provider import FALLBACK_MODELS

    if t is None:
        return TierOut(provider_id=None, provider_name=None, model=None, effort=None, source=None)
    return TierOut(
        provider_id=t.provider_id,
        provider_name=t.provider_name,
        model=t.model,
        effort=t.effort,
        source=t.source,
        fallback=t.fallback,
        supports_fallback=t.provider_kind == ProviderKind.anthropic.value and t.model in FALLBACK_MODELS,
    )


def _route_out(name, policy, fast, strong) -> RouteOut:
    from app.services.ai.anthropic_provider import FALLBACK_MODELS

    defaults = ai_router.ROUTES[name]
    return RouteOut(
        route=name,
        description=defaults.description,
        policy=policy,
        fast=_tier_out(fast),
        strong=_tier_out(strong),
        default_fast_model=defaults.fast_model,
        default_strong_model=defaults.strong_model,
        fallback_capable_models=sorted(FALLBACK_MODELS),
    )


@router.get("/routes", response_model=list[RouteOut])
async def list_routes(
    admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)
):
    out = []
    for name, defaults in ai_router.ROUTES.items():
        try:
            r = await ai_router.resolve(session, name)
            fast, strong, policy = r.fast, r.strong, r.policy
        except (crypto.CryptoUnavailable, crypto.DecryptionFailed):
            fast = strong = None
            policy = defaults.policy
        out.append(_route_out(name, policy, fast, strong))
    return out


@router.put("/routes/{route}", response_model=RouteOut)
async def update_route(
    route: str,
    body: RouteUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if route not in ai_router.ROUTES:
        raise HTTPException(404, detail="Unknown route")
    for pid in (body.fast_provider_id, body.strong_provider_id):
        if pid is not None and await session.get(AIProvider, pid) is None:
            raise HTTPException(422, detail=f"Provider {pid} does not exist")

    from app.services.ai.anthropic_provider import fallback_problem

    defaults = ai_router.ROUTES[route]
    for tier, model, fallback in (
        ("fast", body.fast_model or defaults.fast_model, body.fast_fallback),
        ("strong", body.strong_model or defaults.strong_model, body.strong_fallback),
    ):
        problem = fallback_problem(model, fallback)
        if problem:
            raise HTTPException(422, detail=f"{tier.title()} fallback: {problem}")

    row = await session.get(AIRoute, route) or AIRoute(route=route, policy=body.policy.value)
    session.add(row)
    for field, value in body.model_dump().items():
        setattr(row, field, value.value if isinstance(value, Policy) else value)
    row.updated_by = admin.id
    audit.record(
        session, "ai.route_updated", request=request, actor_id=admin.id,
        target_type="ai_route", target_id=route,
        detail={k: (v.value if isinstance(v, Policy) else v) for k, v in body.model_dump().items()},
    )
    await session.commit()
    resolved = await ai_router.resolve(session, route)
    return _route_out(route, resolved.policy, resolved.fast, resolved.strong)


# ------------------------------------------------------------ usage/limits --
@router.get("/usage")
async def usage(
    admin: User = Depends(require_admin), session: AsyncSession = Depends(get_session)
):
    """This month, per user and per model. Estimated from list prices."""
    since = ai_router.month_start()
    per_user = (
        await session.execute(
            select(
                User.id,
                User.username,
                User.display_name,
                func.count(AICall.id),
                func.coalesce(func.sum(AICall.est_cost_usd), 0.0),
                UserLimit.monthly_usd,
            )
            .outerjoin(AICall, (AICall.user_id == User.id) & (AICall.at >= since))
            .outerjoin(UserLimit, UserLimit.user_id == User.id)
            .group_by(User.id)
            .order_by(User.username)
        )
    ).all()
    per_model = (
        await session.execute(
            select(
                AICall.route,
                AICall.tier,
                AICall.model,
                func.count(),
                func.sum(AICall.input_tokens),
                func.sum(AICall.output_tokens),
                func.sum(AICall.est_cost_usd),
                func.sum(func.iif(AICall.ok, 0, 1)),
            )
            .where(AICall.at >= since)
            .group_by(AICall.route, AICall.tier, AICall.model)
        )
    ).all()
    default = await ai_router.default_limit(session)
    return {
        "since": since,
        "prices_as_of": pricing.PRICES_AS_OF,
        "default_limit_usd": default,
        "users": [
            {
                "user_id": uid,
                "username": uname,
                "display_name": dname,
                "calls": calls,
                "cost_usd": round(float(cost), 4),
                "limit_usd": override if override is not None else default,
                "limit_is_override": override is not None,
            }
            for uid, uname, dname, calls, cost, override in per_user
        ],
        "models": [
            {
                "route": route, "tier": tier, "model": model, "calls": calls,
                "input_tokens": int(tin or 0), "output_tokens": int(tout or 0),
                "cost_usd": round(float(cost or 0), 4), "failed": int(failed or 0),
            }
            for route, tier, model, calls, tin, tout, cost, failed in per_model
        ],
    }


@router.put("/limits/default")
async def set_default_limit(
    body: LimitUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if body.usd is None:
        raise HTTPException(422, detail="A default limit is required")
    row = await session.get(AppSetting, ai_router.DEFAULT_LIMIT_KEY)
    if row is None:
        row = AppSetting(key=ai_router.DEFAULT_LIMIT_KEY, value={})
        session.add(row)
    row.value = {"usd": body.usd}
    audit.record(
        session, "ai.limit_default_set", request=request, actor_id=admin.id,
        detail={"usd": body.usd},
    )
    await session.commit()
    return {"usd": body.usd}


@router.put("/limits/{user_id}")
async def set_user_limit(
    user_id: uuid.UUID,
    body: LimitUpdate,
    request: Request,
    admin: User = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
):
    if await session.get(User, user_id) is None:
        raise HTTPException(404, detail="User not found")
    row = await session.get(UserLimit, user_id)
    if body.usd is None:
        if row is not None:
            await session.delete(row)
    elif row is None:
        session.add(UserLimit(user_id=user_id, monthly_usd=body.usd))
    else:
        row.monthly_usd = body.usd
    audit.record(
        session, "ai.limit_user_set", request=request, actor_id=admin.id,
        target_type="user", target_id=user_id, detail={"usd": body.usd},
    )
    await session.commit()
    return {"user_id": user_id, "usd": body.usd}


__all__ = ["router"]
