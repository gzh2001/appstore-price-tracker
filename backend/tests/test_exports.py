"""导出的纯函数：CSV 的公式注入防护。"""

import pytest

from appstore_tracker.service.exports import guard


@pytest.mark.parametrize(
    "text",
    ["=1+1", "+1", "-1", "@SUM(A1)", " =1+1", "\t=1+1", "\r\n=1+1", "  \t @cmd"],
)
def test_guard_prefixes_formula_like_text_with_a_quote(text: str) -> None:
    assert guard(text) == f"'{text}"


@pytest.mark.parametrize("text", ["Remove Ads", "1.99", "a-b", "1 + 1", ">", "'", " "])
def test_guard_leaves_ordinary_text_alone(text: str) -> None:
    assert guard(text) == text


def test_guard_passes_none_through() -> None:
    assert guard(None) is None
