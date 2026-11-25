"""页面内嵌的结构化数据：按结构定位内购区块，并读出页面事实。"""

from __future__ import annotations

import json
from dataclasses import dataclass

from bs4 import BeautifulSoup

EMBEDDED_SCRIPT_ID = "serialized-server-data"

Pair = tuple[str | None, str | None]


@dataclass(frozen=True)
class EmbeddedData:
    """内嵌数据里与解析有关的页面事实。

    ``pairs`` 在找到内购区块时是它的全部“名称与价格文本”对（可能有不完整的），
    没找到区块时为 ``None``。``has_in_app_purchases`` 在标志缺失时为 ``None``。
    """

    app_name: str | None
    canonical_url: str | None
    has_in_app_purchases: bool | None
    section_title: str | None
    pairs: tuple[Pair, ...] | None


def read_embedded_data(soup: BeautifulSoup) -> EmbeddedData | None:
    """内嵌数据缺失、无法解析或结构不可识别时返回 ``None``。"""
    script = soup.find("script", id=EMBEDDED_SCRIPT_ID, attrs={"type": "application/json"})
    if script is None:
        return None
    try:
        data = json.loads(script.string or "")
    except ValueError:
        return None
    try:
        page = data["data"][0]["data"]
        items = page["shelfMapping"]["information"]["items"]
    except (KeyError, IndexError, TypeError):
        return None
    if not isinstance(page, dict) or not isinstance(items, list):
        return None

    section = _find_section(items)
    properties = page.get("titleOfferDisplayProperties")
    flag = properties.get("hasInAppPurchases") if isinstance(properties, dict) else None
    return EmbeddedData(
        app_name=_text(page.get("title")),
        canonical_url=_text(page.get("canonicalURL")),
        has_in_app_purchases=flag if isinstance(flag, bool) else None,
        section_title=section[0] if section else None,
        pairs=section[1] if section else None,
    )


def _find_section(items: list) -> tuple[str | None, tuple[Pair, ...]] | None:
    """Information 区块里含有 textPair 子项的那一项就是内购区块，不看标题文字。"""
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("items"), list):
            continue
        pairs = [
            (_text(child.get("leadingText")), _text(child.get("trailingText")))
            for child in item["items"]
            if isinstance(child, dict) and child.get("$kind") == "textPair"
        ]
        if pairs:
            return _text(item.get("title")), tuple(pairs)
    return None


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None
