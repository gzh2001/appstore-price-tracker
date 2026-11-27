"""地区、货币、汇率、存活与就绪、运行指标。"""

from __future__ import annotations

from fastapi import APIRouter

from appstore_tracker.api import inputs
from appstore_tracker.api.dependencies import RuntimeDep
from appstore_tracker.api.errors import ApiError, ErrorCode
from appstore_tracker.api.schemas import (
    CurrencyList,
    ExchangeRatesView,
    Health,
    Metrics,
    Readiness,
    StorefrontList,
)
from appstore_tracker.api.views import day, money, when
from appstore_tracker.storefronts import Storefront

router = APIRouter(tags=["基础信息"])
health = APIRouter(tags=["健康检查"])


def storefront_view(storefront: Storefront) -> dict:
    return {
        "country_code": storefront.country_code,
        "name_zh": storefront.name_zh,
        "name_en": storefront.name_en,
        "default_currency": storefront.default_currency,
        "currency_codes": list(storefront.currency_codes),
        "locale": storefront.locale,
        "enabled": storefront.enabled,
        "group": storefront.group,
        "verified_at": day(storefront.verified_at),
    }


@router.get("/api/v1/storefronts", response_model=StorefrontList)
async def storefronts(runtime: RuntimeDep) -> dict:
    """已配置的地区及其启用状态。地区清单以 ``config/storefronts.yaml`` 为事实来源。"""
    items = [storefront_view(storefront) for storefront in runtime.catalog.storefronts]
    return {"items": items, "enabled_count": sum(1 for item in items if item["enabled"])}


@router.get("/api/v1/currencies", response_model=CurrencyList)
async def currencies(runtime: RuntimeDep) -> dict:
    """可以作为目标货币的货币清单，来自汇率提供方；标出默认的目标货币。"""
    supported = await runtime.exchange.supported_currencies()
    if supported is None:
        raise ApiError(
            503,
            ErrorCode.EXCHANGE_UNAVAILABLE,
            "汇率提供方暂不可用，取不到支持的目标货币清单，请稍后重试",
            retry_after=30,
        )
    default = runtime.settings.exchange.target_currency
    return {"default": default, "currencies": sorted({default, *supported})}


@router.get("/api/v1/exchange-rates", response_model=ExchangeRatesView)
async def exchange_rates(
    runtime: RuntimeDep,
    base: str = "",
    currencies: str | None = None,
) -> dict:
    """汇率与汇率日期。方向是 1 ``base`` 等于多少该货币；没有可用汇率的货币带出原因。"""
    wanted = inputs.currency_codes(currencies) or {
        storefront.default_currency for storefront in runtime.catalog.all_enabled()
    }
    batch = await runtime.exchange.get_rates(
        inputs.currency_code(base, "base") if base else runtime.settings.exchange.target_currency,
        wanted,
    )
    rates = [
        {
            "currency": code,
            "rate": money(rate.rate),
            "rate_date": day(rate.as_of),
            "stale": rate.stale,
        }
        for code, rate in sorted(batch.rates.items())
    ]
    rates.extend(
        {"currency": code, "missing_reason": reason}
        for code, reason in sorted(batch.missing.items())
    )
    return {
        "provider": batch.provider,
        "base": batch.base_currency,
        "fetched_at": when(batch.fetched_at),
        "stale": any(rate.stale for rate in batch.rates.values()),
        "mixed_rate_dates": batch.mixed_dates,
        "error": batch.error,
        "rates": rates,
    }


@health.get("/healthz", response_model=Health)
async def alive() -> dict:
    """存活检查：进程还在响应请求。"""
    return {"status": "ok"}


@health.get("/readyz", response_model=Readiness)
async def ready(runtime: RuntimeDep) -> dict:
    """就绪检查：迁移完成、遗留任务处理完、后台调度在跑。"""
    if not runtime.ready:
        raise ApiError(503, ErrorCode.NOT_READY, "服务还在启动，暂时不能接受任务", retry_after=2)
    return {"ready": True}


@router.get("/api/v1/metrics", response_model=Metrics)
async def metrics(runtime: RuntimeDep) -> dict:
    """运行指标：只有聚合计数，不含地址、标识或调试细节。"""
    current = runtime.executor.metrics()
    hits, misses = current["cache_hits"], current["cache_misses"]
    looked_up = hits + misses
    return {
        **current,
        "request_rate": round(float(current["request_rate"]), 4),
        "cooldown_remaining": round(float(current["cooldown_remaining"]), 3),
        "cache_hit_rate": round(hits / looked_up, 4) if looked_up else None,
    }
