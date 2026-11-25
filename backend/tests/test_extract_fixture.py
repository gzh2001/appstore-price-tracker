"""裁剪样例脚本的纯函数：最小 JSON 的提取与 Information 条目的拆分。"""

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "poc" / "extract_fixture.py"
_spec = importlib.util.spec_from_file_location("extract_fixture", SCRIPT)
assert _spec is not None and _spec.loader is not None
extract_fixture = importlib.util.module_from_spec(_spec)
sys.modules["extract_fixture"] = extract_fixture
_spec.loader.exec_module(extract_fixture)

SOURCE_URL = "https://apps.apple.com/us/app/example/id1"
FETCHED_AT = "2026-11-24T00:00:00+00:00"

PAGE = """<!doctype html><html><body>
<section><dl class="info">
<div><dt class="svelte-z7zy89">Seller</dt><dd>Example, Inc.</dd></div>
<div><dt class="svelte-z7zy89">Size</dt><dd>12.3 MB</dd></div>
<div><dt class="svelte-z7zy89">In-App Purchases</dt><dd>
<details><summary>Yes <svg viewBox="0 0 1 1"><path d="M0 0"/></svg></summary>
<ul>
<li><div class="text-pair"><span>Small Pack</span> <span>$0.99</span> </div></li>
</ul></details></dd></div>
<div><dt class="svelte-z7zy89">Copyright</dt><dd>© 2026 Example, Inc.</dd></div>
</dl></section>
<script type="application/json" id="serialized-server-data">__JSON__</script>
</body></html>"""

SMALL_PACK = {"$kind": "textPair", "leadingText": "Small Pack", "trailingText": "$0.99"}

SOURCE_DATA = {
    "data": [
        {
            "data": {
                "title": "Example App",
                "canonicalURL": SOURCE_URL,
                "unrelated": {"reviews": [1, 2, 3]},
                "titleOfferDisplayProperties": {
                    "hasInAppPurchases": True,
                    "offerType": "app",
                    "isFree": False,
                    "priceFormatted": "$1.99",
                    "contentRating": 100,
                },
                "shelfMapping": {
                    "information": {
                        "items": [
                            {"$kind": "Annotation", "title": "Seller", "items": []},
                            {
                                "$kind": "Annotation",
                                "title": "In-App Purchases",
                                "items": [SMALL_PACK],
                            },
                        ]
                    },
                    "similarItems": [{"id": "dropped"}],
                },
            }
        }
    ],
    "userTokenHash": "not-needed-for-tests",
}


def build(keep: list[str]) -> str:
    page = PAGE.replace("__JSON__", json.dumps(SOURCE_DATA, ensure_ascii=False))
    return extract_fixture.build_fixture(page, SOURCE_URL, FETCHED_AT, keep)


def embedded_of(fixture: str) -> Any:
    match = extract_fixture.EMBEDDED_JSON.search(fixture)
    assert match is not None
    return json.loads(match.group(1))


class TestMinimalJson:
    def test_keeps_title_flags_and_information_items(self) -> None:
        page = embedded_of(build(["Seller"]))["data"][0]["data"]

        assert page["title"] == "Example App"
        assert page["canonicalURL"] == SOURCE_URL
        assert page["titleOfferDisplayProperties"] == {
            "hasInAppPurchases": True,
            "offerType": "app",
            "isFree": False,
            "priceFormatted": "$1.99",
        }
        assert page["shelfMapping"]["information"]["items"][1]["items"] == [SMALL_PACK]

    def test_drops_everything_unrelated(self) -> None:
        data = embedded_of(build(["Seller"]))
        page = data["data"][0]["data"]

        assert set(data) == {"data"}
        assert set(page) == {"title", "canonicalURL", "titleOfferDisplayProperties", "shelfMapping"}
        assert set(page["shelfMapping"]) == {"information"}


class TestDomExcerpt:
    def test_keeps_only_requested_entries_and_strips_svg(self) -> None:
        fixture = build(["Seller", "In-App Purchases", "Copyright"])

        assert fixture.count("<dt") == 3
        assert "Size" not in fixture
        assert "<svg" not in fixture
        assert '<span>Small Pack</span><span>$0.99</span>' in fixture

    def test_entry_without_rendered_dom_is_simply_absent(self) -> None:
        fixture = build(["Seller"])

        assert "Small Pack" not in fixture.split("<script")[0]
        assert fixture.count("<dt") == 1

    def test_header_records_source_and_fetch_time(self) -> None:
        fixture = build(["Seller"])

        assert SOURCE_URL in fixture
        assert FETCHED_AT in fixture

    def test_page_without_embedded_json_is_rejected(self) -> None:
        with pytest.raises(SystemExit):
            extract_fixture.build_fixture(
                "<html><body>shell</body></html>", SOURCE_URL, FETCHED_AT, ["Seller"]
            )

    def test_page_without_requested_entries_is_rejected(self) -> None:
        with pytest.raises(SystemExit):
            build(["No Such Entry"])

    def test_entries_split_respects_nesting(self) -> None:
        entries = extract_fixture.information_entries(
            '<div><dt>A</dt><dd><div><div>x</div></div></dd></div><div><dt>B</dt><dd>y</dd></div>'
        )

        assert [title for title, _ in entries] == ["A", "B"]


class TestStructuralIapLookup:
    def localized(self, title: str) -> str:
        """DOM 与内嵌 JSON 里的内购区块标题都换成给定标题的页面。"""
        data = json.loads(json.dumps(SOURCE_DATA))
        data["data"][0]["data"]["shelfMapping"]["information"]["items"][1]["title"] = title
        dom = PAGE.replace("In-App Purchases", title)
        return dom.replace("__JSON__", json.dumps(data, ensure_ascii=False))

    @pytest.mark.parametrize(
        "title", ["Встроенные покупки", "アプリ内購入", "App內購買", "앱 내 구입"]
    )
    def test_finds_the_section_whatever_language_it_is_in(self, title: str) -> None:
        page = self.localized(title)
        data = json.loads(extract_fixture.EMBEDDED_JSON.search(page).group(1))

        assert extract_fixture.iap_section_title(data) == title
        fixture = extract_fixture.build_fixture(page, SOURCE_URL, FETCHED_AT, [], include_iap=True)

        assert f"<dt class=\"svelte-z7zy89\">{title}</dt>" in fixture
        assert '<span>Small Pack</span><span>$0.99</span>' in fixture

    def test_page_without_in_app_purchases_has_no_section(self) -> None:
        data = json.loads(json.dumps(SOURCE_DATA))
        data["data"][0]["data"]["shelfMapping"]["information"]["items"] = [
            {"$kind": "Annotation", "title": "Seller", "items": []}
        ]

        assert extract_fixture.iap_section_title(data) is None

    def test_malformed_data_has_no_section(self) -> None:
        assert extract_fixture.iap_section_title(None) is None  # type: ignore[arg-type]
        assert extract_fixture.iap_section_title({"data": []}) is None

    def test_include_iap_is_rejected_when_the_page_has_no_in_app_section(self) -> None:
        data = json.loads(json.dumps(SOURCE_DATA))
        data["data"][0]["data"]["shelfMapping"]["information"]["items"] = [
            {"$kind": "Annotation", "title": "Seller", "items": []}
        ]
        page = PAGE.replace("__JSON__", json.dumps(data, ensure_ascii=False))

        with pytest.raises(SystemExit):
            extract_fixture.build_fixture(page, SOURCE_URL, FETCHED_AT, [], include_iap=True)
