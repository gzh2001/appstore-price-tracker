"""price-normalization 规格：十进制金额、常见写法、货币由页面与地区共同确定、未解析与小数位。"""

from decimal import Decimal
from pathlib import Path

import pytest

from appstore_tracker.domain import PriceParseStatus
from appstore_tracker.parser import parse_page
from appstore_tracker.pricing import (
    NOTE_LABELS,
    PriceNote,
    currency_decimals,
    format_amount,
    parse_price,
    round_amount,
)
from appstore_tracker.storefronts import StorefrontCatalog

REPO_ROOT = Path(__file__).resolve().parents[2]
FIXTURES = Path(__file__).parent / "fixtures" / "poc"
CATALOG = StorefrontCatalog.load(REPO_ROOT / "config" / "storefronts.yaml")

# 需求文档 §5.4 的 8 个样例
DOCUMENTED_SAMPLES = [
    ("us", "$0.99", "0.99", "USD"),
    ("tr", "₺49,99", "49.99", "TRY"),
    ("jp", "¥150", "150", "JPY"),
    ("de", "1,99 €", "1.99", "EUR"),
    ("br", "R$ 19,90", "19.90", "BRL"),
    ("vn", "99.000 ₫", "99000", "VND"),
    ("id", "Rp 59ribu", "59000", "IDR"),
    ("kr", "￦4,400", "4400", "KRW"),
]

# 实际页面上的写法（含页面里的不换行空格）
PAGE_SAMPLES = [
    ("tr", "₺1.499,99", "1499.99"),
    ("jp", "¥14,000", "14000"),
    ("id", "Rp\u00a059ribu", "59000"),
    ("kr", "￦4,400", "4400"),
    ("pk", "Rs\u00a01,300.00", "1300.00"),
    ("br", "R$\u00a019,90", "19.90"),
    ("de", "0,99\u00a0€", "0.99"),
    ("ru", "99,00\u00a0₽", "99.00"),
    ("vn", "29.000đ", "29000"),
    ("ua", "0,99\u00a0USD", "0.99"),
    ("in", "₹\u00a099", "99"),
    ("tw", "NT$90.00", "90.00"),
]


def in_region(region: str, text: str):
    storefront = CATALOG.get(region)
    return parse_price(
        text, currencies=storefront.currency_codes, default_currency=storefront.default_currency
    )


class TestAmount:
    def test_amount_is_decimal_and_never_passes_through_float(self) -> None:
        price = in_region("tr", "₺1.499,99")

        assert isinstance(price.amount, Decimal)
        assert price.amount == Decimal("1499.99")
        assert price.amount_text == "1499.99"
        assert "+" not in price.amount_text and "E" not in price.amount_text

    @pytest.mark.parametrize(("region", "text", "amount", "currency"), DOCUMENTED_SAMPLES)
    def test_documented_samples(self, region: str, text: str, amount: str, currency: str) -> None:
        price = in_region(region, text)

        assert (price.amount_text, price.currency) == (amount, currency)
        assert price.status is PriceParseStatus.OK

    @pytest.mark.parametrize(("region", "text", "amount"), PAGE_SAMPLES)
    def test_samples_from_real_pages(self, region: str, text: str, amount: str) -> None:
        price = in_region(region, text)

        assert price.amount_text == amount
        assert price.status is PriceParseStatus.OK

    def test_trailing_two_decimals_are_kept_as_written(self) -> None:
        assert in_region("br", "R$ 19,90").amount_text == "19.90"

    @pytest.mark.parametrize("space", ["\u00a0", "\u202f", "\u2009", "\u3000", " "])
    def test_any_unicode_space_between_symbol_and_digits(self, space: str) -> None:
        price = in_region("br", f"R${space}19,90")

        assert (price.amount_text, price.currency) == ("19.90", "BRL")

    @pytest.mark.parametrize(
        ("region", "text", "amount"),
        [
            ("us", "$1,499.99", "1499.99"),
            ("br", "R$ 1.499,90", "1499.90"),
            ("jp", "¥1,400", "1400"),
            ("tr", "₺1.499.999,99", "1499999.99"),
        ],
    )
    def test_thousands_separators(self, region: str, text: str, amount: str) -> None:
        assert in_region(region, text).amount_text == amount

    def test_apostrophe_and_space_as_thousands_separator(self) -> None:
        assert in_region("de", "1\u202f299,00 €").amount_text == "1299.00"
        assert parse_price("1'299.00 CHF").amount_text == "1299.00"

    def test_compact_thousands(self) -> None:
        assert in_region("id", "Rp 19ribu").amount_text == "19000"
        assert in_region("id", "Rp 1,5ribu").amount_text == "1500"

    def test_full_width_characters(self) -> None:
        price = parse_price("￥１５０", currencies=["JPY"])

        assert (price.amount_text, price.currency) == ("150", "JPY")

    @pytest.mark.parametrize("text", ["N/A", "Free", "--", "", "  ", "abc", "$", "5 USD 10"])
    def test_text_that_is_not_a_price(self, text: str) -> None:
        price = in_region("us", text)

        assert price.amount is None
        assert price.amount_text is None
        assert price.raw_text == text
        assert price.status is PriceParseStatus.AMOUNT_UNPARSED
        assert price.ranked is False

    @pytest.mark.parametrize("text", [".99", "5.", ",99", "5..99"])
    def test_misplaced_separators_are_not_prices(self, text: str) -> None:
        assert in_region("us", text).status is PriceParseStatus.AMOUNT_UNPARSED

    def test_text_without_a_price_has_no_currency_either(self) -> None:
        for text in ("N/A", "Free", "--"):
            assert in_region("us", text).currency is None

    @pytest.mark.parametrize("text", ["$0,9", "₺1,9", "¥1,40"])
    def test_separator_followed_by_neither_three_nor_the_currency_decimals(self, text: str) -> None:
        price = parse_price(text, currencies=[price_currency(text)])

        assert price.status is PriceParseStatus.OK
        assert price.amount_text == text[1:].replace(",", ".")
        assert price.notes == (PriceNote.UNUSUAL_FORMAT,)

    def test_three_decimal_currency(self) -> None:
        price = parse_price("1.234 KWD", currencies=["KWD"])

        assert price.amount_text == "1.234"
        assert currency_decimals("KWD") == 3


def price_currency(text: str) -> str:
    return {"$": "USD", "₺": "TRY", "¥": "JPY"}[text[0]]


class TestSeparatorsFollowTheCurrency:
    def test_comma_is_thousands_for_a_zero_decimal_currency(self) -> None:
        assert in_region("jp", "¥14,000").amount_text == "14000"

    def test_comma_is_decimal_for_a_two_decimal_currency(self) -> None:
        assert in_region("br", "R$ 19,90").amount_text == "19.90"

    def test_the_later_of_two_separators_is_the_decimal_one(self) -> None:
        assert in_region("tr", "₺1.499,99").amount_text == "1499.99"
        assert in_region("pk", "Rs 1,300.00").amount_text == "1300.00"

    def test_without_a_currency_the_last_separator_is_decimal(self) -> None:
        price = parse_price("Rs 1.300")

        assert price.amount_text == "1.300"
        assert price.currency is None
        assert price.status is PriceParseStatus.CURRENCY_UNRESOLVED


class TestCurrency:
    def test_dollar_sign_does_not_mean_us_dollars(self) -> None:
        assert in_region("tw", "$90.00").currency == "TWD"
        assert in_region("au", "$4.99").currency == "AUD"
        assert in_region("us", "$0.99").currency == "USD"
        assert in_region("hk", "$ 8.00").currency == "HKD"

    def test_one_yen_sign_two_currencies(self) -> None:
        assert in_region("jp", "¥150").currency == "JPY"
        assert in_region("cn", "¥1.00").currency == "CNY"

    def test_currency_code_on_the_page(self) -> None:
        price = in_region("ua", "0,99 USD")

        assert (price.amount_text, price.currency) == ("0.99", "USD")

    def test_prefixed_dollar_signs(self) -> None:
        cases = {"US$0.99": "USD", "NT$90.00": "TWD", "HK$ 8.00": "HKD"}

        for text, currency in cases.items():
            price = parse_price(text)

            assert price.currency == currency
            assert price.status is PriceParseStatus.OK

    def test_the_page_beats_the_region(self) -> None:
        price = in_region("tw", "US$0.99")

        assert price.currency == "USD"
        assert price.notes == (PriceNote.CURRENCY_MISMATCH,)

    def test_ambiguity_that_cannot_be_resolved(self) -> None:
        price = in_region("de", "Rs 300.00")

        assert price.currency is None
        assert price.amount_text == "300.00"
        assert price.status is PriceParseStatus.CURRENCY_UNRESOLVED
        assert price.ranked is False

    def test_ambiguity_with_no_usable_currency(self) -> None:
        assert parse_price("$5", currencies=["EUR"]).currency is None
        assert parse_price("$5").currency is None

    def test_ambiguity_with_two_usable_candidates(self) -> None:
        price = parse_price("$5", currencies=["TWD", "USD"], default_currency="TWD")

        assert price.currency is None
        assert price.amount_text == "5"

    def test_ambiguity_resolved_by_the_region(self) -> None:
        assert parse_price("Rs 300.00", currencies=["LKR"]).currency == "LKR"
        assert parse_price("5 kr", currencies=["NOK", "SEK"]).currency is None
        assert parse_price("5 kr", currencies=["SEK"]).currency == "SEK"

    def test_page_currency_differs_from_the_region_default(self) -> None:
        price = parse_price("£2.99", currencies=["USD"], default_currency="USD")

        assert price.currency == "GBP"
        assert price.notes == (PriceNote.CURRENCY_MISMATCH,)
        assert NOTE_LABELS[PriceNote.CURRENCY_MISMATCH] == "页面货币与地区默认货币不一致"

    def test_no_note_without_a_region_default(self) -> None:
        assert parse_price("£2.99", currencies=["USD"]).notes == ()
        assert in_region("gb", "£2.99").notes == ()

    def test_amount_known_but_currency_unknown(self) -> None:
        price = in_region("us", "300")

        assert price.amount_text == "300"
        assert price.currency is None
        assert price.status is PriceParseStatus.CURRENCY_UNRESOLVED

    def test_raw_text_is_kept(self) -> None:
        raw = "R$\u00a019,90"

        assert in_region("br", raw).raw_text == raw


class TestRounding:
    def test_rounding_follows_the_currency(self) -> None:
        assert format_amount(Decimal("150.4"), "JPY") == "150"
        assert format_amount(Decimal("0.999"), "USD") == "1.00"
        assert format_amount(Decimal("1.005"), "USD") == "1.01"
        assert format_amount(Decimal("1.23456"), "KWD") == "1.235"
        assert format_amount(Decimal("3"), "XXX") == "3.00"

    def test_calculation_keeps_the_unrounded_value(self) -> None:
        original = Decimal("150.5")

        assert round_amount(original, "JPY") == Decimal("151")
        assert original == Decimal("150.5")
        assert format_amount(original * 2, "JPY") == "301"


class TestRealPages:
    @pytest.mark.parametrize(
        "name",
        [
            *[f"juno_{region}" for region in "br de id in jp kr pk ru th tr tw ua us vn".split()],
            "juno_tw_l_en",
            "pokemon_us",
            "pokemon_jp",
            "pokemon_jp_l_en",
            "wechat_cn",
            "bilibili_cn",
        ],
    )
    def test_every_entry_on_every_page_normalizes(self, name: str) -> None:
        page = parse_page((FIXTURES / f"{name}.html").read_text(encoding="utf-8"))
        region = name.split("_")[1]
        storefront = CATALOG.get(region)

        prices = [
            parse_price(
                entry.price_text,
                currencies=storefront.currency_codes,
                default_currency=storefront.default_currency,
            )
            for entry in page.entries
        ]

        assert prices
        assert all(price.status is PriceParseStatus.OK for price in prices)
        assert all(price.currency == storefront.default_currency for price in prices)
        assert all(price.notes == () for price in prices)

    def test_page_language_changes_the_symbol_but_not_the_meaning(self) -> None:
        assert in_region("tw", "$90.00").amount == in_region("tw", "NT$90.00").amount
