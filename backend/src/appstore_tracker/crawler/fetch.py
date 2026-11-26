"""单地区抓取：构造请求地址，手工跟随跳转并逐跳校验，限制跳转次数、响应体大小与超时。

客户端不自动跟随重定向。每一次跳转都重新经过闸门并校验目标，只跟随同一地区、同一应用的
规范地址。User-Agent 带工具名，不伪装成浏览器；这些限制都是系统初始值，不是 Apple 官方配额。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from http import HTTPStatus
from urllib.parse import urljoin

import httpx

from appstore_tracker.app_identity import AppInputError, build_storefront_url, parse_app_input
from appstore_tracker.config import CrawlerSettings
from appstore_tracker.crawler.limiter import AppleGate

TOOL_USER_AGENT = "appstore-price-tracker/0.1 (+App Store price comparison; low frequency)"
LOOKUP_URL = "https://itunes.apple.com/lookup"
DEFAULT_LANGUAGE = "en"
REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class FetchKind(StrEnum):
    """抓取失败的原因。"""

    TIMEOUT = "TIMEOUT"
    NETWORK = "NETWORK"
    TOO_LARGE = "RESPONSE_TOO_LARGE"
    TOO_MANY_REDIRECTS = "TOO_MANY_REDIRECTS"
    UNSAFE_REDIRECT = "UNSAFE_REDIRECT"
    MISMATCH = "REDIRECT_TARGET_MISMATCH"


@dataclass(frozen=True)
class FetchLimits:
    """单次抓取的预算。"""

    max_redirects: int = 5
    max_response_bytes: int = 10 * 1024 * 1024
    timeout_seconds: float = 20.0

    @classmethod
    def from_settings(cls, settings: CrawlerSettings) -> FetchLimits:
        return cls(
            max_redirects=settings.max_redirects,
            max_response_bytes=settings.max_response_bytes,
            timeout_seconds=settings.timeout_seconds,
        )


@dataclass(frozen=True)
class FetchResult:
    """取得了一个 HTTP 响应，状态码原样保留，由可用性判定去解释。"""

    status: int
    url: str
    final_url: str
    html: str
    redirects: int
    headers: Mapping[str, str]


@dataclass(frozen=True)
class FetchFailure:
    """没有取得可判定的响应。"""

    kind: FetchKind
    url: str
    final_url: str | None
    redirects: int
    detail: str = ""


FetchOutcome = FetchResult | FetchFailure


class ResponseTooLarge(Exception):
    pass


def build_client(
    gate: AppleGate, limits: FetchLimits, *, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """所有任务共用的客户端：不自动跟随跳转，连接池上限等于全局在途上限。"""
    return httpx.AsyncClient(
        transport=transport,
        follow_redirects=False,
        headers={"User-Agent": TOOL_USER_AGENT, "Accept": "text/html,application/json"},
        timeout=httpx.Timeout(limits.timeout_seconds),
        limits=httpx.Limits(
            max_connections=gate.global_concurrency,
            max_keepalive_connections=gate.global_concurrency,
        ),
    )


async def fetch_storefront(
    client: httpx.AsyncClient,
    gate: AppleGate,
    task_id: str,
    app_id: str,
    country_code: str,
    *,
    language: str | None = DEFAULT_LANGUAGE,
    limits: FetchLimits | None = None,
    retry: bool = False,
) -> FetchOutcome:
    """抓取一个地区的应用页面。每次重定向都是一次新的请求，重新经过闸门与校验。"""
    limits = limits or FetchLimits()
    url = build_storefront_url(app_id, country_code, language)
    for redirects in range(limits.max_redirects + 1):
        try:
            async with gate.request(task_id, retry=retry):
                status, headers, html = await _read(client, url, limits)
        except httpx.TimeoutException:
            return FetchFailure(FetchKind.TIMEOUT, url, None, redirects)
        except ResponseTooLarge:
            return FetchFailure(FetchKind.TOO_LARGE, url, None, redirects)
        except httpx.HTTPError as exc:
            return FetchFailure(FetchKind.NETWORK, url, None, redirects, type(exc).__name__)

        if status not in REDIRECT_STATUSES:
            return FetchResult(status, url, url, html, redirects, dict(headers))
        target = urljoin(url, headers.get("location", ""))
        if redirects == limits.max_redirects:
            return FetchFailure(FetchKind.TOO_MANY_REDIRECTS, url, target, redirects)
        unsafe = check_redirect(target, app_id, country_code)
        if unsafe is not None:
            return FetchFailure(unsafe, url, target, redirects)
        url = target
    return FetchFailure(FetchKind.TOO_MANY_REDIRECTS, url, None, limits.max_redirects)


def check_redirect(target: str, app_id: str, country_code: str) -> FetchKind | None:
    """跳转目标只有在同一地区、同一应用时才允许跟随；返回不允许的原因。"""
    try:
        ref = parse_app_input(target)
    except AppInputError:
        return FetchKind.UNSAFE_REDIRECT
    if ref.country_code != country_code or ref.app_id != app_id:
        return FetchKind.MISMATCH
    return None


async def _read(
    client: httpx.AsyncClient, url: str, limits: FetchLimits
) -> tuple[int, httpx.Headers, str]:
    """流式读取响应体，超过上限立即停止，不把截断的内容当成完整页面。"""
    async with client.stream("GET", url) as response:
        if response.status_code in REDIRECT_STATUSES:
            return response.status_code, response.headers, ""
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > limits.max_response_bytes:
                raise ResponseTooLarge
            chunks.append(chunk)
        html = b"".join(chunks).decode(response.encoding or "utf-8", errors="replace")
        return response.status_code, response.headers, html


async def lookup_count(
    client: httpx.AsyncClient, gate: AppleGate, task_id: str, app_id: str, country_code: str
) -> int | None:
    """iTunes Lookup 返回的结果条数；请求失败或返回体无法识别时为 ``None``。

    它是 Apple 公开的接口，robots.txt 只禁止带地区段的路径；这里同样经过闸门。
    """
    try:
        async with gate.request(task_id):
            response = await client.get(LOOKUP_URL, params={"id": app_id, "country": country_code})
    except httpx.HTTPError:
        return None
    if response.status_code != HTTPStatus.OK:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    count = payload.get("resultCount") if isinstance(payload, dict) else None
    return count if isinstance(count, int) and not isinstance(count, bool) else None
