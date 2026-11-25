"""从原始页面裁出最小测试样例，供解析器测试使用。

只保留两样东西：内嵌 JSON 中与应用标题、内购标志和 Information 区块有关的节点，
以及 Information 列表（``<dl>``）中指定标题条目的 DOM 片段。完整原始页面不入库。

用法（读取下载内容的进程用隔离模式）：

    python -I backend/scripts/poc/extract_fixture.py <raw_dir> <key> <out_html> --iap
    python -I backend/scripts/poc/extract_fixture.py <raw_dir> <key> <out_html> \
        --keep 标题 [标题 ...]

区块标题随页面语言变化，命令行参数传非 ASCII 标题也不可靠，优先用 ``--iap`` 按结构定位。
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

EMBEDDED_JSON = re.compile(
    r'<script type="application/json" id="serialized-server-data">(.*?)</script>', re.S
)
TAG = re.compile(r"<(div|/div|dt)\b[^>]*>?")
SVG = re.compile(r"<svg\b.*?</svg>", re.S)
COMMENT = re.compile(r"<!--.*?-->", re.S)
OFFER_FLAGS = ("hasInAppPurchases", "hasExternalPurchases", "isFree", "offerType", "priceFormatted")


def minimal_json(data: Any) -> dict[str, Any]:
    page = data["data"][0]["data"]
    flags = page.get("titleOfferDisplayProperties") or {}
    information = page["shelfMapping"]["information"]["items"]
    return {
        "data": [
            {
                "data": {
                    "title": page.get("title"),
                    "canonicalURL": page.get("canonicalURL"),
                    "titleOfferDisplayProperties": {
                        key: flags[key] for key in OFFER_FLAGS if key in flags
                    },
                    "shelfMapping": {
                        "information": {
                            "items": [
                                {key: value for key, value in item.items() if key != "items"}
                                | {"items": item.get("items", [])}
                                for item in information
                            ]
                        }
                    },
                }
            }
        ]
    }


def information_entries(segment: str) -> list[tuple[str, str]]:
    """把 <dl> 片段拆成顶层的 (dt 文本, 整个条目 HTML)。"""
    entries: list[tuple[str, str]] = []
    depth = 0
    start = 0
    for match in TAG.finditer(segment):
        if match.group(1) == "div":
            if depth == 0:
                start = match.start()
            depth += 1
        elif match.group(1) == "/div":
            depth -= 1
            if depth == 0:
                html = segment[start : match.end()]
                dt = re.search(r"<dt\b[^>]*>(.*?)</dt>", html, re.S)
                if dt:
                    entries.append((re.sub(r"<[^>]+>", "", dt.group(1)).strip(), html))
    return entries


def clean(html: str) -> str:
    html = SVG.sub("", html)
    html = COMMENT.sub("", html)
    html = re.sub(r"\s+", " ", html)
    return re.sub(r">\s+<", "><", html).strip()


def iap_section_title(data: Any) -> str | None:
    """按结构找出内购区块的标题：Information 区块里含有 textPair 子项的那一条。"""
    try:
        items = data["data"][0]["data"]["shelfMapping"]["information"]["items"]
    except (KeyError, IndexError, TypeError):
        return None
    for item in items:
        if any(child.get("$kind") == "textPair" for child in item.get("items", [])):
            return item.get("title")
    return None


def build_fixture(
    raw_html: str, source_url: str, fetched_at: str, keep: list[str], *, include_iap: bool = False
) -> str:
    match = EMBEDDED_JSON.search(raw_html)
    if not match:
        raise SystemExit("原始页面中没有内嵌 JSON")
    data = json.loads(match.group(1))
    minimal = json.dumps(minimal_json(data), ensure_ascii=False)
    if include_iap:
        title = iap_section_title(data)
        if title is None:
            raise SystemExit("页面里没有内购区块")
        keep = [*keep, title]

    dts = [
        (found.start(), re.sub(r"<[^>]+>", "", found.group(1)).strip())
        for found in re.finditer(r"<dt\b[^>]*>(.*?)</dt>", raw_html, re.S)
        if re.sub(r"<[^>]+>", "", found.group(1)).strip() in keep
    ]
    if not dts:
        raise SystemExit("没有找到任何要保留的条目")
    dl_start = raw_html.rfind("<dl", 0, dts[0][0])
    dl_end = raw_html.find("</dl>", dts[-1][0])
    found = information_entries(raw_html[dl_start:dl_end])
    entries = [html for title, html in found if title in keep]

    header = (
        f"<!-- 最小测试样例：截取自 {source_url}，抓取于 {fetched_at}。\n"
        "     只保留内嵌 JSON 的相关节点与 Information 列表的 DOM 片段，类名等未做改动。 -->\n"
    )
    body = "\n".join(clean(entry) for entry in entries)
    script = f'<script type="application/json" id="serialized-server-data">{minimal}</script>'
    title = json.loads(minimal)["data"][0]["data"]["title"]
    return (
        f"<!doctype html>\n{header}<html>\n<head><meta charset=\"utf-8\">"
        f"<title>{title} App - App Store</title></head>\n"
        f"<body>\n{body}\n{script}\n</body>\n</html>\n"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从原始页面裁出最小测试样例")
    parser.add_argument("raw_dir")
    parser.add_argument("key")
    parser.add_argument("out_html")
    parser.add_argument("--keep", nargs="*", default=[], help="要保留的 Information 条目标题")
    parser.add_argument("--iap", action="store_true", help="按结构自动找出并保留内购区块")
    args = parser.parse_args(argv)
    if not args.keep and not args.iap:
        parser.error("至少指定 --keep 或 --iap")

    raw_dir = Path(args.raw_dir)
    meta_path = raw_dir / f"{args.key}.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    raw_html = (raw_dir / f"{args.key}.html").read_text(encoding="utf-8", errors="replace")
    fixture = build_fixture(
        raw_html,
        meta["final_url"],
        meta["hops"][0]["started_at"],
        args.keep,
        include_iap=args.iap,
    )
    out = Path(args.out_html)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(fixture, encoding="utf-8")
    print(f"{out.name}: {len(fixture.encode('utf-8'))} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
