"""storefront-catalog 规格：字段、格式校验、未验证不得启用、全部地区口径、按代码查询、货币例外。"""

import dataclasses
from datetime import date
from pathlib import Path

import pytest

from appstore_tracker.storefronts import (
    DisabledStorefrontError,
    StorefrontCatalog,
    StorefrontConfigError,
    UnknownStorefrontError,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def entry(**overrides: object) -> dict[str, object]:
    """一个合法、已验证、已启用的地区条目；值为省略号的键会被去掉。"""
    base: dict[str, object] = {
        "name_zh": "美国",
        "name_en": "United States",
        "default_currency": "USD",
        "locale": "en_US",
        "group": "americas",
        "enabled": True,
        "verified_at": "2026-11-24",
    }
    base.update(overrides)
    return {key: value for key, value in base.items() if value is not ...}


def yaml_entry(values: dict[str, object], indent: int = 4) -> str:
    """把条目字典渲染成嵌套在地区代码下的 YAML 片段，末尾带换行。"""
    pad = " " * indent
    lines = []
    for key, value in values.items():
        if isinstance(value, list):
            rendered = "[" + ", ".join(str(item) for item in value) + "]"
        elif isinstance(value, bool):
            rendered = "true" if value else "false"
        elif value is None:
            rendered = "null"
        else:
            rendered = str(value)
        lines.append(f"{pad}{key}: {rendered}")
    return "\n".join(lines) + "\n"


def document(*regions: tuple[str, dict[str, object]]) -> str:
    return "storefronts:\n" + "".join(
        f"  {code}:\n{yaml_entry(values)}" for code, values in regions
    )


def load_yaml(tmp_path: Path, text: str) -> StorefrontCatalog:
    path = tmp_path / "storefronts.yaml"
    path.write_text(text, encoding="utf-8")
    return StorefrontCatalog.load(path)


def problems(excinfo: pytest.ExceptionInfo[StorefrontConfigError]) -> str:
    return "\n".join(excinfo.value.problems)


class TestLoading:
    def test_loads_every_field(self, tmp_path: Path) -> None:
        catalog = load_yaml(
            tmp_path,
            document(
                (
                    "tw",
                    entry(
                        name_zh="中国台湾",
                        name_en="Taiwan",
                        default_currency="TWD",
                        locale="zh_Hant_TW",
                        group="asia_pacific",
                        languages=["zh-Hant", "en"],
                        currencies=["USD"],
                    ),
                )
            ),
        )
        region = catalog.get("tw")

        assert region.country_code == "tw"
        assert region.name_zh == "中国台湾"
        assert region.name_en == "Taiwan"
        assert region.default_currency == "TWD"
        assert region.locale == "zh_Hant_TW"
        assert region.enabled is True
        assert region.group == "asia_pacific"
        assert region.verified_at == date(2026, 11, 24)
        assert region.languages == ("zh-Hant", "en")
        assert region.currencies == ("USD",)

    def test_unverified_region_may_be_listed_as_disabled(self, tmp_path: Path) -> None:
        catalog = load_yaml(
            tmp_path, document(("cn", entry(enabled=False, verified_at=None)))
        )

        assert catalog.storefronts[0].verified_at is None
        assert catalog.all_enabled() == ()

    def test_missing_file(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            StorefrontCatalog.load(tmp_path / "nope.yaml")

        assert "地区清单无法读取" in problems(excinfo)


class TestValidation:
    def test_currency_code_must_be_uppercase_iso(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("us", entry(default_currency="usd"))))

        text = problems(excinfo)
        assert "storefronts.us.default_currency" in text
        assert "ISO 4217" in text

    def test_duplicate_country_code(self, tmp_path: Path) -> None:
        body = yaml_entry(entry())
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, f"storefronts:\n  us:\n{body}  us:\n{body}")

        assert "重复的键 'us'" in problems(excinfo)

    def test_locale_uses_underscores(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("us", entry(locale="en-US"))))

        assert "storefronts.us.locale" in problems(excinfo)

    @pytest.mark.parametrize(
        "locale", ["zh_Hans_CN", "zh_Hant_HK", "en_US", "ja_JP", "tr_TR", "pt_BR"]
    )
    def test_accepted_locale_forms(self, tmp_path: Path, locale: str) -> None:
        catalog = load_yaml(tmp_path, document(("us", entry(locale=locale))))

        assert catalog.get("us").locale == locale

    @pytest.mark.parametrize("locale", ["en", "zh-Hans-CN", "enus", "en_US_POSIX"])
    def test_rejected_locale_forms(self, tmp_path: Path, locale: str) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("us", entry(locale=locale))))

        assert "storefronts.us.locale" in problems(excinfo)

    def test_missing_required_field(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("us", entry(name_zh=...))))

        assert "storefronts.us.name_zh" in problems(excinfo)

    def test_blank_string_is_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(
                tmp_path,
                document(("us", entry(name_en='"   "'))),  # YAML 里裸的空白值是 null，要加引号
            )

        assert "storefronts.us.name_en：不能为空" in problems(excinfo)

    def test_surrounding_whitespace_is_stripped(self, tmp_path: Path) -> None:
        catalog = load_yaml(tmp_path, document(("us", entry(name_en='"  United States "'))))

        assert catalog.get("us").name_en == "United States"

    def test_country_code_key_must_be_two_lowercase_letters(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("US", entry())))

        assert "storefronts.US" in problems(excinfo)

    def test_unknown_field(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("us", entry(colour="blue"))))

        assert "storefronts.us.colour：未知的字段" in problems(excinfo)

    def test_unknown_top_level_key(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, "extra: 1\n" + document(("us", entry())))

        assert "extra：未知的字段" in problems(excinfo)

    def test_region_entry_must_be_a_mapping(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, "storefronts:\n  us: hello\n")

        assert "storefronts.us：必须是一个地区条目" in problems(excinfo)

    def test_storefronts_must_be_a_mapping(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, "storefronts:\n  - us\n")

        assert "storefronts：必须是一个映射" in problems(excinfo)

    def test_empty_catalog_is_allowed(self, tmp_path: Path) -> None:
        assert load_yaml(tmp_path, "storefronts: {}\n").all_enabled() == ()

    def test_problems_are_reported_together(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(
                tmp_path,
                document(("us", entry(default_currency="usd")), ("jp", entry(locale="ja-JP"))),
            )

        assert len(excinfo.value.problems) == 2


class TestEnabledRequiresVerification:
    def test_enabled_without_verified_at(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("us", entry(verified_at=None))))

        text = problems(excinfo)
        assert "storefronts.us" in text
        assert "未验证的地区不得启用" in text

    def test_enabled_with_verified_at(self, tmp_path: Path) -> None:
        catalog = load_yaml(tmp_path, document(("us", entry())))

        assert catalog.get("us").enabled is True


class TestAllEnabled:
    def test_only_enabled_regions_in_code_order(self, tmp_path: Path) -> None:
        codes = [f"{chr(ord('a') + i // 26)}{chr(ord('a') + i % 26)}" for i in range(20)]
        disabled = {"ad", "ar"}
        text = "storefronts:\n" + "".join(
            f"  {code}:\n{yaml_entry(entry(enabled=code not in disabled))}"
            for code in reversed(codes)
        )
        catalog = load_yaml(tmp_path, text)

        enabled = catalog.all_enabled()

        assert len(catalog.storefronts) == 20
        assert [region.country_code for region in enabled] == [
            code for code in codes if code not in disabled
        ]


class TestLookup:
    def test_lookup_ignores_case_and_whitespace(self, tmp_path: Path) -> None:
        catalog = load_yaml(tmp_path, document(("us", entry())))

        assert catalog.get(" US ").country_code == "us"

    def test_unknown_region(self, tmp_path: Path) -> None:
        catalog = load_yaml(tmp_path, document(("us", entry())))

        with pytest.raises(UnknownStorefrontError) as excinfo:
            catalog.get("xx")

        assert "地区未配置" in str(excinfo.value)
        assert excinfo.value.country_code == "xx"

    def test_disabled_region(self, tmp_path: Path) -> None:
        catalog = load_yaml(
            tmp_path,
            document(("us", entry()), ("cn", entry(enabled=False, verified_at=None))),
        )

        with pytest.raises(DisabledStorefrontError) as excinfo:
            catalog.get("CN")

        assert "地区未启用" in str(excinfo.value)
        assert excinfo.value.country_code == "cn"


class TestCurrencyExceptions:
    def test_default_currency_plus_exceptions(self, tmp_path: Path) -> None:
        catalog = load_yaml(
            tmp_path,
            document(
                ("tw", entry(default_currency="CNY", currencies=["TWD", "CNY"])),
                ("us", entry()),
            ),
        )

        assert catalog.get("tw").currency_codes == ("CNY", "TWD")
        assert catalog.get("us").currency_codes == ("USD",)

    def test_currency_exception_must_be_iso(self, tmp_path: Path) -> None:
        with pytest.raises(StorefrontConfigError) as excinfo:
            load_yaml(tmp_path, document(("tw", entry(currencies=["tw dollar"]))))

        assert "storefronts.tw.currencies.0" in problems(excinfo)


class TestRepoCatalog:
    def test_every_candidate_is_verified_and_enabled(self) -> None:
        catalog = StorefrontCatalog.load(REPO_ROOT / "config" / "storefronts.yaml")
        enabled = catalog.all_enabled()

        # 20 个候选地区均已核实（docs/poc/m0-report.md“地区与货币清单”）
        assert [region.country_code for region in enabled] == sorted(
            "cn hk tw jp kr in id vn ph my th pk au us br gb de tr ru ua".split()
        )
        assert all(region.verified_at == date(2026, 11, 24) for region in enabled)

    def test_ukraine_storefront_prices_in_us_dollars(self) -> None:
        catalog = StorefrontCatalog.load(REPO_ROOT / "config" / "storefronts.yaml")

        # 页面显示 “0,99 USD”，Lookup 也返回 USD：地区与货币不是一一对应
        assert catalog.get("ua").default_currency == "USD"

    def test_dollar_sign_regions_have_distinct_currencies(self) -> None:
        catalog = StorefrontCatalog.load(REPO_ROOT / "config" / "storefronts.yaml")

        assert {
            code: catalog.get(code).default_currency for code in ("us", "au", "tw", "hk")
        } == {"us": "USD", "au": "AUD", "tw": "TWD", "hk": "HKD"}

    def test_regions_are_immutable(self) -> None:
        catalog = StorefrontCatalog.load(REPO_ROOT / "config" / "storefronts.yaml")

        with pytest.raises(dataclasses.FrozenInstanceError):
            catalog.get("us").enabled = False  # type: ignore[misc]
