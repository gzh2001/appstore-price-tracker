"""验证脚本中不依赖网络的纯函数：目标解析、请求间隔、内购条目提取。"""

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "poc" / "poc_probe.py"
_spec = importlib.util.spec_from_file_location("poc_probe", SCRIPT)
assert _spec is not None and _spec.loader is not None
poc_probe = importlib.util.module_from_spec(_spec)
sys.modules["poc_probe"] = poc_probe  # dataclass 解析注解时要从 sys.modules 找到本模块
_spec.loader.exec_module(poc_probe)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0
        self.slept: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def embedded(pairs: list[tuple[str, str]], title: str = "In-App Purchases") -> str:
    items = [
        {"$kind": "Annotation", "title": "Seller", "items": [{"$kind": "text", "text": "X"}]},
        {
            "$kind": "Annotation",
            "title": title,
            "summary": "Yes",
            "items": [
                {"$kind": "textPair", "leadingText": name, "trailingText": price}
                for name, price in pairs
            ]
            + [{"$kind": "button", "action": {"title": "Learn More"}}],
        },
    ]
    data = {"data": [{"data": {"title": "App", "shelfMapping": {"information": {"items": items}}}}]}
    return (
        "<html><head><title>App on the App Store</title></head><body>"
        '<script type="application/json" id="serialized-server-data">'
        + json.dumps(data, ensure_ascii=False)
        + "</script></body></html>"
    )


class TestTarget:
    def test_plain_target(self) -> None:
        target = poc_probe.parse_target("6475594930:us")

        assert target.url == "https://apps.apple.com/us/app/id6475594930"
        assert target.key == "6475594930_us"

    def test_target_with_query(self) -> None:
        target = poc_probe.parse_target(" 6475594930:tr:l=en ")

        assert target.url == "https://apps.apple.com/tr/app/id6475594930?l=en"
        assert target.key == "6475594930_tr_l-en"

    @pytest.mark.parametrize(
        "text",
        [
            "us:6475594930",
            "6475594930",
            "6475594930:usa",
            "6475594930:us:l=en&x=1;rm",
            "abc:us",
        ],
    )
    def test_invalid_target(self, text: str) -> None:
        with pytest.raises(ValueError):
            poc_probe.parse_target(text)


class TestPace:
    def test_first_request_starts_immediately(self) -> None:
        clock = FakeClock()

        assert poc_probe.pace(None, 1.0, clock.monotonic, clock.sleep) == clock.now
        assert clock.slept == []

    def test_next_request_waits_for_the_remaining_interval(self) -> None:
        clock = FakeClock()
        first = poc_probe.pace(None, 1.0, clock.monotonic, clock.sleep)
        clock.now += 0.4  # 上一次请求 0.4 秒前启动

        second = poc_probe.pace(first, 1.0, clock.monotonic, clock.sleep)

        assert clock.slept == [pytest.approx(0.6)]
        assert second - first >= 1.0

    def test_no_wait_when_enough_time_has_passed(self) -> None:
        clock = FakeClock()
        first = poc_probe.pace(None, 1.0, clock.monotonic, clock.sleep)
        clock.now += 3.0

        poc_probe.pace(first, 1.0, clock.monotonic, clock.sleep)

        assert clock.slept == []

    @pytest.mark.parametrize("delay", [0.2, 0.999, 0.0, -1.0])
    def test_interval_below_one_second_is_refused(self, delay: float) -> None:
        clock = FakeClock()

        with pytest.raises(ValueError):
            poc_probe.pace(None, delay, clock.monotonic, clock.sleep)


class TestExtraction:
    def test_extracts_pairs_and_skips_the_button(self) -> None:
        html = embedded([("Remove Ads", "$1.99"), ("Career Bundle", "$4.99")])
        data: Any = poc_probe.load_embedded_json(html)

        title, pairs = poc_probe.extract_iap(data)

        assert title == "In-App Purchases"
        assert pairs == [("Remove Ads", "$1.99"), ("Career Bundle", "$4.99")]

    def test_finds_section_whose_title_is_localized(self) -> None:
        html = embedded([("Reklamı Kaldır", "₺49,99")], title="Uygulama İçi Satın Almalar")
        data: Any = poc_probe.load_embedded_json(html)

        title, pairs = poc_probe.extract_iap(data)

        assert title == "Uygulama İçi Satın Almalar"
        assert pairs == [("Reklamı Kaldır", "₺49,99")]

    def test_page_without_in_app_purchases(self) -> None:
        html = '<html><script type="application/json" id="serialized-server-data">'
        html += json.dumps({"data": [{"data": {"shelfMapping": {"information": {"items": []}}}}]})
        html += "</script></html>"

        title, pairs = poc_probe.extract_iap(poc_probe.load_embedded_json(html))

        assert (title, pairs) == (None, [])

    def test_page_without_embedded_json(self) -> None:
        assert poc_probe.load_embedded_json("<html><body>oops</body></html>") is None
        assert poc_probe.extract_iap(None) == (None, [])

    def test_describe_page_reports_title(self) -> None:
        note = poc_probe.describe_page(embedded([], title="X"))

        assert note == "title=App on the App Store"
