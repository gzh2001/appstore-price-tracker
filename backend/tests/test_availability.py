"""可用性判定测试：按页面内容判定、404 需要佐证、错误不是不可用的证据。"""

from dataclasses import FrozenInstanceError

import pytest

from appstore_tracker.crawler.availability import (
    EVIDENCE_ITUNES_LOOKUP,
    EVIDENCE_OTHER_REGION_OK,
    LOOKUP_REASON,
    NO_EVIDENCE_REASON,
    OTHER_REGION_OK_REASON,
    RegionOutcome,
    classify,
    resolve_not_found,
)
from appstore_tracker.crawler.fetch import FetchFailure, FetchKind, FetchResult
from appstore_tracker.domain import PageParseStatus, RegionStatus
from page_factory import fixture

URL = "https://apps.apple.com/cn/app/id6475594930?l=en"
OK = RegionStatus.SUCCESS


def fetched(status: int, html: str = "", **headers: str) -> FetchResult:
    return FetchResult(status, URL, URL, html, 0, headers)


class TestPageContent:
    @pytest.mark.parametrize(
        ("name", "status"),
        [
            ("juno_us", RegionStatus.SUCCESS),
            ("broken_structure", RegionStatus.PARSE_ERROR),
            ("wikipedia_us", RegionStatus.NO_IAP),
        ],
    )
    def test_pages_are_judged_by_their_content(self, name: str, status: RegionStatus) -> None:
        outcome = classify(fetched(200, fixture(name)), URL)

        assert outcome.status is status
        assert (outcome.http_status, outcome.retryable, outcome.pending) == (200, False, False)
        assert outcome.page is not None

    def test_a_changed_structure_is_not_mistaken_for_no_in_app_purchases(self) -> None:
        outcome = classify(fetched(200, fixture("juno_404_shell")), URL)

        assert outcome.status is RegionStatus.PARSE_ERROR
        assert outcome.status is not RegionStatus.NO_IAP

    def test_partial_parse(self) -> None:
        outcome = classify(fetched(200, fixture("juno_us")), URL)

        assert outcome.page is not None
        assert outcome.page.status is PageParseStatus.OK
        assert outcome.status is OK


class TestNotFound:
    @pytest.mark.parametrize("status", [404, 410])
    def test_not_found_is_left_pending(self, status: int) -> None:
        outcome = classify(fetched(status, fixture("juno_404_shell")), URL)

        assert outcome.pending is True
        assert outcome.status is RegionStatus.PENDING
        assert outcome.evidence_type is None  # 单独的 404 不是证据

    def test_other_region_ok_is_evidence(self) -> None:
        resolved = resolve_not_found(classify(fetched(404), URL), other_region_ok=True, lookup=None)

        assert resolved.status is RegionStatus.UNAVAILABLE
        assert (resolved.evidence_type, resolved.availability_reason) == (
            EVIDENCE_OTHER_REGION_OK,
            OTHER_REGION_OK_REASON,
        )
        assert (resolved.http_status, resolved.source_url, resolved.pending) == (404, URL, False)

    def test_lookup_is_evidence(self) -> None:
        resolved = resolve_not_found(
            classify(fetched(404), URL), other_region_ok=False, lookup=(0, 1)
        )

        assert resolved.status is RegionStatus.UNAVAILABLE
        assert (resolved.evidence_type, resolved.availability_reason) == (
            EVIDENCE_ITUNES_LOOKUP,
            LOOKUP_REASON,
        )

    @pytest.mark.parametrize("lookup", [None, (0, 0), (1, 1), (None, 1), (0, None)])
    def test_without_evidence_it_stays_unknown(self, lookup: tuple | None) -> None:
        resolved = resolve_not_found(
            classify(fetched(404), URL), other_region_ok=False, lookup=lookup
        )

        assert resolved.status is RegionStatus.AVAILABILITY_UNKNOWN
        assert (resolved.evidence_type, resolved.availability_reason) == (None, NO_EVIDENCE_REASON)

    def test_other_regions_take_precedence_over_lookup(self) -> None:
        resolved = resolve_not_found(
            classify(fetched(410), URL), other_region_ok=True, lookup=(0, 0)
        )

        assert resolved.evidence_type == EVIDENCE_OTHER_REGION_OK

    def test_outcomes_that_are_not_pending_are_returned_as_is(self) -> None:
        outcome = classify(fetched(403), URL)

        assert resolve_not_found(outcome, other_region_ok=True, lookup=(0, 1)) == outcome


class TestErrorsAreNotEvidence:
    @pytest.mark.parametrize(
        ("response", "status", "retryable", "code"),
        [
            (fetched(403), RegionStatus.ACCESS_DENIED, False, "HTTP_403"),
            (fetched(429), RegionStatus.RATE_LIMITED, True, "HTTP_429"),
            (fetched(500), RegionStatus.NETWORK_ERROR, True, "HTTP_500"),
            (fetched(503, retry_after="7"), RegionStatus.NETWORK_ERROR, True, "HTTP_503"),
            (fetched(400), RegionStatus.ACCESS_DENIED, False, "HTTP_400"),
        ],
    )
    def test_http_errors(
        self, response: FetchResult, status: RegionStatus, retryable: bool, code: str
    ) -> None:
        outcome = classify(response, URL)

        assert (outcome.status, outcome.retryable, outcome.error_code) == (status, retryable, code)
        assert outcome.evidence_type is None  # 错误不是不可用的证据
        assert outcome.pending is False

    @pytest.mark.parametrize(
        ("kind", "status", "retryable"),
        [
            (FetchKind.TIMEOUT, RegionStatus.NETWORK_ERROR, True),
            (FetchKind.NETWORK, RegionStatus.NETWORK_ERROR, True),
            (FetchKind.TOO_LARGE, RegionStatus.NETWORK_ERROR, False),
            (FetchKind.TOO_MANY_REDIRECTS, RegionStatus.NETWORK_ERROR, False),
            (FetchKind.UNSAFE_REDIRECT, RegionStatus.REGION_MISMATCH, False),
            (FetchKind.MISMATCH, RegionStatus.REGION_MISMATCH, False),
        ],
    )
    def test_fetch_failures(self, kind: FetchKind, status: RegionStatus, retryable: bool) -> None:
        outcome = classify(FetchFailure(kind, URL, "https://example.com/x", 2, "ConnectError"), URL)

        assert (outcome.status, outcome.retryable, outcome.error_code) == (
            status,
            retryable,
            kind.value if kind is not FetchKind.NETWORK else "ConnectError",
        )
        assert outcome.final_url == "https://example.com/x"

    def test_retry_after_is_parsed(self) -> None:
        assert classify(fetched(429, **{"retry-after": "30"}), URL).retry_after == 30.0
        assert classify(fetched(429), URL).retry_after is None


def test_outcome_is_immutable() -> None:
    outcome = RegionOutcome(OK)

    with pytest.raises(FrozenInstanceError):
        outcome.status = RegionStatus.NO_IAP  # type: ignore[misc]
