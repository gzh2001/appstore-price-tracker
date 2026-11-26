"""可用性判定（FR-18）：把一次抓取的结果判成地区状态与证据。

“应用在该地区不可用”只由证据判定：404 或 410 先挂起，等同一任务的其他地区结束，或者等
iTunes Lookup 给出佐证。403、429、5xx、超时都是错误状态，不是不可用的证据。
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime

from appstore_tracker.crawler.fetch import FetchFailure, FetchKind, FetchOutcome
from appstore_tracker.crawler.limiter import parse_retry_after
from appstore_tracker.domain import REGION_STATUS_FOR_PAGE, RegionStatus
from appstore_tracker.parser import PageParseResult, parse_page

EVIDENCE_OTHER_REGION_OK = "OTHER_REGION_OK"
"""同一应用在同一任务的其他地区返回了 200。"""

EVIDENCE_ITUNES_LOOKUP = "ITUNES_LOOKUP"
"""iTunes Lookup 显示该应用在别的地区存在、在目标地区为 0。"""

NOT_FOUND_STATUSES = frozenset({404, 410})
RETRYABLE_KINDS = frozenset({FetchKind.TIMEOUT, FetchKind.NETWORK})
_FAILURE_STATUS = {
    FetchKind.TIMEOUT: RegionStatus.NETWORK_ERROR,
    FetchKind.NETWORK: RegionStatus.NETWORK_ERROR,
    FetchKind.TOO_LARGE: RegionStatus.NETWORK_ERROR,
    FetchKind.TOO_MANY_REDIRECTS: RegionStatus.NETWORK_ERROR,
    FetchKind.UNSAFE_REDIRECT: RegionStatus.REGION_MISMATCH,
    FetchKind.MISMATCH: RegionStatus.REGION_MISMATCH,
}
OTHER_REGION_OK_REASON = "同一应用在本任务的其他地区返回 200"
LOOKUP_REASON = "iTunes Lookup 显示该应用在别的地区存在、在目标地区为 0"
NO_EVIDENCE_REASON = "返回 404 空壳页，没有任何可用性佐证"


@dataclass(frozen=True)
class RegionOutcome:
    """一个地区在一次尝试之后的结论。可重试的情况带 ``retryable``，由执行器决定是否重试。"""

    status: RegionStatus
    http_status: int | None = None
    source_url: str | None = None
    final_url: str | None = None
    error_code: str | None = None
    availability_reason: str | None = None
    evidence_type: str | None = None
    retry_after: float | None = None
    retryable: bool = False
    pending: bool = False
    """404 或 410：还没有结论，等佐证。"""
    page: PageParseResult | None = None


def classify(
    outcome: FetchOutcome, source_url: str, *, now: datetime | None = None
) -> RegionOutcome:
    """判一次抓取的结果。``now`` 只用来换算 HTTP 日期形式的 `Retry-After`。"""
    if isinstance(outcome, FetchFailure):
        code = (
            outcome.kind.value
            if outcome.kind is not FetchKind.NETWORK
            else outcome.detail or "NETWORK"
        )
        return RegionOutcome(
            _FAILURE_STATUS[outcome.kind],
            source_url=source_url,
            final_url=outcome.final_url,
            error_code=code,
            retryable=outcome.kind in RETRYABLE_KINDS,
        )
    if outcome.status == 200:
        page = parse_page(outcome.html)
        return RegionOutcome(
            REGION_STATUS_FOR_PAGE[page.status],
            http_status=200,
            source_url=source_url,
            final_url=outcome.final_url,
            page=page,
        )
    if outcome.status in NOT_FOUND_STATUSES:
        return RegionOutcome(
            RegionStatus.PENDING,
            http_status=outcome.status,
            source_url=source_url,
            final_url=outcome.final_url,
            pending=True,
        )
    if outcome.status == 429:
        return RegionOutcome(
            RegionStatus.RATE_LIMITED,
            http_status=429,
            source_url=source_url,
            final_url=outcome.final_url,
            error_code="HTTP_429",
            retry_after=parse_retry_after(outcome.headers.get("retry-after"), now=now),
            retryable=True,
        )
    if 500 <= outcome.status < 600:
        return RegionOutcome(
            RegionStatus.NETWORK_ERROR,
            http_status=outcome.status,
            source_url=source_url,
            final_url=outcome.final_url,
            error_code=f"HTTP_{outcome.status}",
            retryable=True,
        )
    # 其余 4xx 是上游的策略性拒绝，不重试，也不是不可用的证据
    return RegionOutcome(
        RegionStatus.ACCESS_DENIED,
        http_status=outcome.status,
        source_url=source_url,
        final_url=outcome.final_url,
        error_code=f"HTTP_{outcome.status}",
    )


def resolve_not_found(
    outcome: RegionOutcome, *, other_region_ok: bool, lookup: tuple[int | None, int | None] | None
) -> RegionOutcome:
    """给挂起的 404 或 410 一个最终结论。

    ``lookup`` 是（目标地区的 Lookup 条数，参照地区的 Lookup 条数）；没有做过 Lookup 时为 ``None``。
    """
    if not outcome.pending:
        return outcome
    if other_region_ok:
        evidence = (EVIDENCE_OTHER_REGION_OK, OTHER_REGION_OK_REASON)
    elif lookup is not None and lookup[0] == 0 and (lookup[1] or 0) >= 1:
        evidence = (EVIDENCE_ITUNES_LOOKUP, LOOKUP_REASON)
    else:
        return replace(
            outcome,
            status=RegionStatus.AVAILABILITY_UNKNOWN,
            pending=False,
            availability_reason=NO_EVIDENCE_REASON,
        )
    return replace(
        outcome,
        status=RegionStatus.UNAVAILABLE,
        pending=False,
        evidence_type=evidence[0],
        availability_reason=evidence[1],
    )
