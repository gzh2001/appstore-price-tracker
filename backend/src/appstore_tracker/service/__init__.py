"""比价服务：把页面、汇率与人工分组变成比价结果。

本变更里的链路全部离线：不抓取、不落库，页面取自样例或调用方给定的 HTML。
"""

from appstore_tracker.service.comparison import (
    BASELINE_UNAVAILABLE,
    RATE_DIRECTION,
    ComparisonFilter,
    ProductComparison,
    RegionPrice,
    RegionSnapshot,
    SortOrder,
    compare_app,
    compare_product,
)
from appstore_tracker.service.pipeline import (
    REGION_STATUS_FOR_PAGE,
    ComparisonRun,
    RegionPage,
    run_offline,
)

__all__ = [
    "BASELINE_UNAVAILABLE",
    "RATE_DIRECTION",
    "REGION_STATUS_FOR_PAGE",
    "ComparisonFilter",
    "ComparisonRun",
    "ProductComparison",
    "RegionPage",
    "RegionPrice",
    "RegionSnapshot",
    "SortOrder",
    "compare_app",
    "compare_product",
    "run_offline",
]
