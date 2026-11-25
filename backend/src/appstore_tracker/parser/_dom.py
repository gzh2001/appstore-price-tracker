"""DOM 回退：内嵌数据不可用时，从渲染出的列表里提取成对的名称与价格文本。"""

from __future__ import annotations

from dataclasses import dataclass

from bs4 import BeautifulSoup
from bs4.element import Tag


@dataclass(frozen=True)
class DomList:
    """DOM 中找到的内购列表。``dropped_count`` 是缺少名称或价格文本的列表项数。"""

    entries: tuple[tuple[str, str], ...]
    dropped_count: int


def find_iap_list(soup: BeautifulSoup) -> DomList | None:
    """返回第一个含可识别列表项的 ``<dd>``；DOM 中没有可识别的列表时返回 ``None``。"""
    for container in soup.find_all("dd"):
        found = _list_in(container)
        if found is not None:
            return found
    return None


def read_facts(soup: BeautifulSoup) -> tuple[str | None, str | None]:
    """从 DOM 读页面实际语言与规范地址；缺失时为 ``None``。"""
    language = soup.html.get("lang") if soup.html else None
    canonical = soup.find("link", rel="canonical")
    href = canonical.get("href") if isinstance(canonical, Tag) else None
    return _text(language), _text(href)


def _list_in(container: Tag) -> DomList | None:
    entries: list[tuple[str, str]] = []
    dropped = 0
    for item in container.find_all("li"):
        # 只看以本列表项为最近祖先的 span，嵌套的子列表不算进来
        spans = [s for s in item.find_all("span") if s.find_parent("li") is item]
        if len(spans) != 2:
            continue
        name, price = (_text(s.get_text()) for s in spans)
        if name and price:
            entries.append((name, price))
        else:
            dropped += 1
    if not entries and not dropped:
        return None
    return DomList(tuple(entries), dropped)


def _text(value: object) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None
