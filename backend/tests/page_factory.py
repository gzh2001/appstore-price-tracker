"""测试用的页面工厂：从真实样例出发改出需要的页面。"""

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

FIXTURES = Path(__file__).parent / "fixtures" / "poc"
SCRIPT = re.compile(
    r'(<script type="application/json" id="serialized-server-data">)(.*?)(</script>)', re.S
)
CLASS = re.compile(r'\sclass="[^"]*"')


def fixture(name: str) -> str:
    return (FIXTURES / f"{name}.html").read_text(encoding="utf-8")


def embedded(html: str) -> dict[str, Any]:
    return json.loads(SCRIPT.search(html).group(2))


def with_embedded(html: str, mutate: Callable[[dict[str, Any]], None]) -> str:
    """替换页面里的内嵌数据，其余部分不变。"""
    data = embedded(html)
    mutate(data)
    text = json.dumps(data, ensure_ascii=False)
    return SCRIPT.sub(lambda m: m.group(1) + text + m.group(3), html)


def without_embedded(html: str) -> str:
    """去掉内嵌数据，页面只剩渲染出的 DOM。"""
    return SCRIPT.sub("", html)


def without_list(html: str) -> str:
    """去掉 Information 列表，页面只剩内嵌数据。"""
    head, rest = html.split("<body>", 1)
    return head + "<body>" + rest[rest.index("<script") :]


def iap_item(data: dict[str, Any]) -> dict[str, Any]:
    """内嵌数据里的内购区块。"""
    items = data["data"][0]["data"]["shelfMapping"]["information"]["items"]
    return next(item for item in items if any(c.get("$kind") == "textPair" for c in item["items"]))


def text_pairs(data: dict[str, Any]) -> list[dict[str, Any]]:
    return [child for child in iap_item(data)["items"] if child["$kind"] == "textPair"]


def with_prices(html: str, prices: dict[str, str | None]) -> str:
    """按名称改写内购条目的价格文本；值为 ``None`` 时删掉这个条目。"""

    def mutate(data: dict[str, Any]) -> None:
        item = iap_item(data)
        kept = []
        for child in item["items"]:
            if child["$kind"] != "textPair":
                kept.append(child)
                continue
            price = prices.get(child["leadingText"], child.get("trailingText"))
            if price is not None:
                kept.append(child | {"trailingText": price})
        item["items"] = kept

    return with_embedded(html, mutate)


def with_names(html: str, names: dict[str, str]) -> str:
    """按原名称改写内购条目的名称。"""

    def mutate(data: dict[str, Any]) -> None:
        for child in text_pairs(data):
            if child["leadingText"] in names:
                child["leadingText"] = names[child["leadingText"]]

    return with_embedded(html, mutate)
