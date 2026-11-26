"""抓取测试：请求构造、逐跳校验、限制跳转次数与响应体大小、iTunes Lookup。"""

import asyncio

import httpx
import pytest

from appstore_tracker.app_identity import build_storefront_url
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.crawler.fetch import (
    TOOL_USER_AGENT,
    FetchFailure,
    FetchKind,
    FetchLimits,
    FetchResult,
    build_client,
    check_redirect,
    fetch_storefront,
    lookup_count,
)
from appstore_tracker.crawler.limiter import AppleGate, VirtualTime
from appstore_tracker.parser import parse_page
from page_factory import fixture

APP = "6475594930"
PAGE = fixture("juno_de")
SMALL = FetchLimits(max_redirects=2, max_response_bytes=10 * 1024 * 1024, timeout_seconds=5)


def setup(
    handler, *, limits: FetchLimits = SMALL, gate: AppleGate | None = None
) -> tuple[httpx.AsyncClient, AppleGate]:
    gate = gate or AppleGate(time=VirtualTime())
    return build_client(gate, limits, transport=httpx.MockTransport(handler)), gate


def run(client, gate, *, country="us", language="en", retry=False, limits=SMALL, app_id=APP):
    return asyncio.run(
        fetch_storefront(
            client, gate, "task_1", app_id, country, language=language, limits=limits, retry=retry
        )
    )


class TestRequestConstruction:
    def test_address_is_built_without_slug_and_with_language(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, text=PAGE)

        client, gate = setup(handler)

        result = run(client, gate, country="tr")

        assert [str(r.url) for r in seen] == ["https://apps.apple.com/tr/app/id6475594930?l=en"]
        assert isinstance(result, FetchResult) and result.status == 200

    def test_identifiable_user_agent(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, text=PAGE)

        client, gate = setup(handler)

        run(client, gate)

        assert seen[0].headers["user-agent"] == TOOL_USER_AGENT
        assert "Mozilla" not in seen[0].headers["user-agent"]

    def test_limits_come_from_settings(self) -> None:
        limits = FetchLimits.from_settings(CrawlerSettings(max_redirects=3, timeout_seconds=7))

        assert (limits.max_redirects, limits.timeout_seconds) == (3, 7)
        assert FetchLimits.from_settings(CrawlerSettings()).max_response_bytes == 10485760

    def test_client_does_not_follow_redirects_and_caps_the_pool(self) -> None:
        gate = AppleGate(global_concurrency=4, time=VirtualTime())

        client = build_client(gate, SMALL)

        assert client.follow_redirects is False
        assert client._transport._pool._max_connections == 4  # type: ignore[union-attr]


class TestRedirects:
    def test_canonical_redirect_without_language_is_followed(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if "l=en" in str(request.url):
                return httpx.Response(
                    301, headers={"Location": "https://apps.apple.com/de/app/id6475594930"}
                )
            return httpx.Response(
                200, text=fixture("juno_de").replace("<html>", '<html lang="de-DE">')
            )

        client, gate = setup(handler)

        result = run(client, gate, country="de")

        assert isinstance(result, FetchResult)
        assert (result.status, result.redirects, result.final_url) == (
            200,
            1,
            "https://apps.apple.com/de/app/id6475594930",
        )
        assert parse_page(result.html).page_language == "de-DE"  # 记录的是页面实际语言

    @pytest.mark.parametrize(
        ("target", "kind"),
        [
            ("https://apps.apple.com/gb/app/juno-new-origins/id6475594930", FetchKind.MISMATCH),
            ("https://apps.apple.com/us/app/id1094591345", FetchKind.MISMATCH),
            ("https://example.com/us/app/id6475594930", FetchKind.UNSAFE_REDIRECT),
            ("http://apps.apple.com/us/app/id6475594930", FetchKind.UNSAFE_REDIRECT),
            ("https://user:pass@apps.apple.com/us/app/id6475594930", FetchKind.UNSAFE_REDIRECT),
            ("https://apps.apple.com:8443/us/app/id6475594930", FetchKind.UNSAFE_REDIRECT),
            ("https://apps.apple.com/us/iphone/story/id1436214772", FetchKind.UNSAFE_REDIRECT),
        ],
    )
    def test_unsafe_or_mismatched_redirects_are_not_followed(
        self, target: str, kind: FetchKind
    ) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(302, headers={"Location": target})

        client, gate = setup(handler)

        result = run(client, gate)

        assert isinstance(result, FetchFailure)
        assert (result.kind, result.redirects) == (kind, 0)
        assert len(seen) == 1  # 没有请求那个目标

    def test_too_many_redirects(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            hops = len(seen)
            return httpx.Response(
                301, headers={"Location": f"https://apps.apple.com/us/app/hop{hops}/id6475594930"}
            )

        client, gate = setup(handler)

        result = run(client, gate)

        assert isinstance(result, FetchFailure)
        assert result.kind is FetchKind.TOO_MANY_REDIRECTS
        assert result.redirects == SMALL.max_redirects
        assert len(seen) == SMALL.max_redirects + 1

    def test_check_redirect_accepts_query_strings_and_fragments(self) -> None:
        ok = "https://apps.apple.com/us/app/juno-new-origins/id6475594930?l=en-US#see-all"

        assert check_redirect(ok, APP, "us") is None
        assert check_redirect(build_storefront_url(APP, "us", "en"), APP, "US") is not None


class TestLimits:
    def test_response_too_large(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(200, content=b"x" * 5000)

        limits = FetchLimits(max_response_bytes=1000)
        client, gate = setup(handler, limits=limits)

        result = run(client, gate, limits=limits)

        assert isinstance(result, FetchFailure)
        assert result.kind is FetchKind.TOO_LARGE

    def test_body_exactly_at_the_limit_is_accepted(self) -> None:
        limits = FetchLimits(max_response_bytes=4)

        client, gate = setup(lambda request: httpx.Response(200, content=b"abcd"), limits=limits)

        result = run(client, gate, limits=limits)

        assert isinstance(result, FetchResult) and result.html == "abcd"

    @pytest.mark.parametrize(
        ("error", "kind"),
        [
            (httpx.ReadTimeout("slow"), FetchKind.TIMEOUT),
            (httpx.ConnectError("refused"), FetchKind.NETWORK),
            (httpx.RemoteProtocolError("reset"), FetchKind.NETWORK),
        ],
    )
    def test_transport_errors(self, error: Exception, kind: FetchKind) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise error

        client, gate = setup(handler)

        result = run(client, gate)

        assert isinstance(result, FetchFailure)
        assert (result.kind, result.url) == (
            kind,
            "https://apps.apple.com/us/app/id6475594930?l=en",
        )


class TestGate:
    def test_every_hop_goes_through_the_gate(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            if len(seen) < 3:
                location = f"https://apps.apple.com/us/app/hop{len(seen)}/id6475594930"
                return httpx.Response(301, headers={"Location": location})
            return httpx.Response(200, text=PAGE)

        client, gate = setup(handler)

        result = run(client, gate)

        assert isinstance(result, FetchResult) and result.redirects == 2
        assert gate.started == 3  # 首次请求加两次跳转，每次都计入速率
        assert gate.in_flight == 0

    def test_permits_are_released_on_error(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        client, gate = setup(handler)

        run(client, gate)

        assert (gate.in_flight, gate.started, gate.retries) == (0, 1, 0)

    def test_retries_are_counted(self) -> None:
        client, gate = setup(lambda request: httpx.Response(200, text=PAGE))

        run(client, gate, retry=True)

        assert (gate.started, gate.retries) == (1, 1)

    def test_error_status_is_returned_as_is(self) -> None:
        client, gate = setup(lambda request: httpx.Response(404, text=fixture("juno_404_shell")))

        result = run(client, gate)

        assert isinstance(result, FetchResult)
        assert (result.status, result.redirects) == (404, 0)


class TestLookup:
    def test_request_shape_and_result_count(self) -> None:
        seen: list[httpx.Request] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(request)
            return httpx.Response(200, json={"resultCount": 1, "results": [{"trackName": "Juno"}]})

        client, gate = setup(handler)

        count = asyncio.run(lookup_count(client, gate, "task_1", APP, "cn"))

        assert count == 1
        assert seen[0].url.host == "itunes.apple.com"
        assert seen[0].url.path == "/lookup"
        assert (seen[0].url.params["id"], seen[0].url.params["country"]) == (APP, "cn")
        assert gate.started == 1  # 同样经过闸门

    @pytest.mark.parametrize(
        "response",
        [
            httpx.Response(403),
            httpx.Response(200, text="not json"),
            httpx.Response(200, json={"resultCount": "1"}),
            httpx.Response(200, json=[1, 2]),
        ],
    )
    def test_unusable_responses(self, response: httpx.Response) -> None:
        client, gate = setup(lambda request: response)

        assert asyncio.run(lookup_count(client, gate, "task_1", APP, "cn")) is None

    def test_zero_means_not_available_and_transport_errors_mean_unknown(self) -> None:
        client, gate = setup(lambda request: httpx.Response(200, json={"resultCount": 0}))

        assert asyncio.run(lookup_count(client, gate, "task_1", APP, "cn")) == 0

        def handler(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused")

        client, gate = setup(handler)
        assert asyncio.run(lookup_count(client, gate, "task_1", APP, "cn")) is None
