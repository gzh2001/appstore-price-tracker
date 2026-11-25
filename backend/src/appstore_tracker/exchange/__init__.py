"""汇率（FR-05）：批量获取、缓存、合并与限流、缺失与过期。``exchange`` 是本包里唯一做 I/O 的地方。

提供方可替换：实现 ``ExchangeProvider`` 即可，默认实现是 Frankfurter V2。
"""

from appstore_tracker.exchange.frankfurter import DEFAULT_BASE_URL, FrankfurterProvider
from appstore_tracker.exchange.models import (
    ExchangeProvider,
    ProviderError,
    Quote,
    Rate,
    RateBatch,
)
from appstore_tracker.exchange.service import (
    DEFAULT_CACHE_TTL,
    DEFAULT_MAX_AGE,
    DEFAULT_STALE_AFTER,
    ExchangeService,
    utc_now,
)

__all__ = [
    "DEFAULT_BASE_URL",
    "DEFAULT_CACHE_TTL",
    "DEFAULT_MAX_AGE",
    "DEFAULT_STALE_AFTER",
    "ExchangeProvider",
    "ExchangeService",
    "FrankfurterProvider",
    "ProviderError",
    "Quote",
    "Rate",
    "RateBatch",
    "utc_now",
]
