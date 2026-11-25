"""页面解析（FR-03 的解析器部分）：应用页面的 HTML 进，公开显示的内购条目出。

先读内嵌的结构化数据，不可用时回退到 DOM。两层都按结构定位：不看随页面语言
变化的区块标题，也不看构建工具生成的样式类名。解析失败不等于没有内购，
“明确无内购”只认页面自己的内购标志。
"""

from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup

from appstore_tracker.domain import PUBLIC_PAGE, DataSource, PageParseStatus

from . import _dom, _embedded

PARSER_VERSION = "1"

_Pairs = tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class IapEntry:
    """页面上公开展示的一条内购，只有名称与价格文本。"""

    name: str
    price_text: str
    source: DataSource
    product_id: str | None = None  # 页面不提供稳定的商品标识，也不从名称、顺序或链接推断


@dataclass(frozen=True)
class PageParseResult:
    """一次页面解析的结果。条目数量只代表公开页面展示的内容。"""

    status: PageParseStatus
    entries: tuple[IapEntry, ...]
    source: DataSource = DataSource.NONE
    has_in_app_purchases: bool | None = None
    dropped_count: int = 0
    app_name: str | None = None
    canonical_url: str | None = None
    page_language: str | None = None
    data_scope: str = PUBLIC_PAGE
    parser_version: str = PARSER_VERSION


def parse_page(html: str) -> PageParseResult:
    """解析一个应用页面的 HTML。任何输入都返回一个结果，不抛异常。"""
    try:
        soup = BeautifulSoup(html, "lxml")
    except Exception:
        # 连 DOM 都读不出来：既没有内嵌数据也没有列表
        return PageParseResult(PageParseStatus.STRUCTURE_CHANGED, ())

    embedded = _embedded.read_embedded_data(soup)
    entries, dropped = _complete(embedded.pairs if embedded is not None else None)
    if entries:
        return _result(entries, dropped, DataSource.EMBEDDED_JSON, embedded, soup)

    # 内嵌数据没有给出条目（缺失、无法解析、没有区块或条目都不完整）时再看 DOM。
    # DOM 里真有列表，就不能判成“明确无内购”或“内购未展示”。
    dom_list = _dom.find_iap_list(soup)
    if dom_list is not None and dom_list.entries:
        return _result(dom_list.entries, dom_list.dropped_count, DataSource.DOM, embedded, soup)

    dropped += dom_list.dropped_count if dom_list is not None else 0
    return _result((), dropped, DataSource.NONE, embedded, soup)


def _complete(pairs: tuple[tuple[str | None, str | None], ...] | None) -> tuple[_Pairs, int]:
    """保留名称与价格文本都齐全的条目，返回（保留的条目, 丢弃的条数）。"""
    if pairs is None:
        return (), 0
    kept = tuple((name, price) for name, price in pairs if name and price)
    return kept, len(pairs) - len(kept)


def _result(
    entries: _Pairs,
    dropped: int,
    source: DataSource,
    embedded: _embedded.EmbeddedData | None,
    soup: BeautifulSoup,
) -> PageParseResult:
    if entries:
        status = PageParseStatus.PARTIAL_PARSE if dropped else PageParseStatus.OK
    elif dropped:
        status = PageParseStatus.PARTIAL_PARSE
    elif embedded is None:
        status = PageParseStatus.STRUCTURE_CHANGED
    elif embedded.has_in_app_purchases is False:
        status = PageParseStatus.NO_IAP
    else:
        status = PageParseStatus.NOT_LISTED
    language, canonical = _dom.read_facts(soup)
    return PageParseResult(
        status=status,
        entries=tuple(IapEntry(name, price, source) for name, price in entries),
        source=source if entries else DataSource.NONE,
        has_in_app_purchases=embedded.has_in_app_purchases if embedded is not None else None,
        dropped_count=dropped,
        app_name=embedded.app_name if embedded is not None else None,
        canonical_url=embedded.canonical_url if embedded is not None else canonical,
        page_language=language,
    )
