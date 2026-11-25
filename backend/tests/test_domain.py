"""领域词汇：枚举取值与它们之间的划分。比价的范围统计依赖这些划分互斥且完整。"""

from appstore_tracker import domain
from appstore_tracker.domain import (
    MatchMethod,
    MatchStatus,
    PageParseStatus,
    PriceParseStatus,
    PriceStatus,
    RegionStatus,
)

DOCUMENTED_REGION_STATUSES = {
    "PENDING",
    "FETCHING",
    "RETRY_WAIT",
    "SUCCESS",
    "PARTIAL_PARSE",
    "NO_IAP",
    "NOT_LISTED",
    "UNAVAILABLE",
    "AVAILABILITY_UNKNOWN",
    "REGION_MISMATCH",
    "RATE_LIMITED",
    "ACCESS_DENIED",
    "PARSE_ERROR",
    "NETWORK_ERROR",
    "CANCELLED",
}


def test_region_statuses_match_the_requirements_document() -> None:
    assert {status.value for status in RegionStatus} == DOCUMENTED_REGION_STATUSES


def test_every_region_status_is_either_in_progress_or_terminal() -> None:
    in_progress = set(domain.REGION_IN_PROGRESS_STATUSES)
    terminal = set(domain.REGION_TERMINAL_STATUSES)

    assert in_progress.isdisjoint(terminal)
    assert in_progress | terminal == set(RegionStatus)
    assert in_progress == {"PENDING", "FETCHING", "RETRY_WAIT"}


def test_completed_statuses_exclude_only_cancellation() -> None:
    assert set(domain.REGION_TERMINAL_STATUSES) - set(domain.REGION_COMPLETED_STATUSES) == {
        RegionStatus.CANCELLED
    }


def test_page_statuses_are_the_subset_that_yielded_a_parsable_page() -> None:
    assert set(domain.REGION_PAGE_STATUSES) <= set(domain.REGION_COMPLETED_STATUSES)
    assert set(domain.REGION_PAGE_STATUSES) == {"SUCCESS", "PARTIAL_PARSE", "NO_IAP", "NOT_LISTED"}


def test_price_statuses_match_the_requirements_document() -> None:
    assert [status.value for status in PriceStatus] == [
        "VALID",
        "APP_UNAVAILABLE",
        "NO_IAP",
        "PRODUCT_UNAVAILABLE",
        "PRODUCT_NOT_LISTED",
        "UNKNOWN",
        "UNMATCHED",
        "PARSE_ERROR",
        "FX_UNAVAILABLE",
        "FETCH_FAILED",
        "PENDING",
        "CANCELLED",
    ]


def test_match_vocabulary_is_the_unified_naming() -> None:
    # 需求文档里 NAME_MATCH 与 NORMALIZED_NAME 两种写法并存，这里统一为三个归并方法加两种匹配状态
    assert [method.value for method in MatchMethod] == [
        "APPLE_ID",
        "MANUAL_GROUP",
        "NORMALIZED_NAME",
    ]
    assert [status.value for status in MatchStatus] == ["MATCHED", "UNMATCHED"]


def test_parser_and_price_vocabulary() -> None:
    assert [status.value for status in PageParseStatus] == [
        "OK",
        "PARTIAL_PARSE",
        "NO_IAP",
        "NOT_LISTED",
        "STRUCTURE_CHANGED",
    ]
    assert [status.value for status in PriceParseStatus] == [
        "OK",
        "CURRENCY_UNRESOLVED",
        "AMOUNT_UNPARSED",
    ]


def test_enums_compare_equal_to_their_string_values() -> None:
    assert RegionStatus.SUCCESS == "SUCCESS"
    assert PriceStatus.VALID == "VALID"
    assert domain.PUBLIC_PAGE == "public_page"
