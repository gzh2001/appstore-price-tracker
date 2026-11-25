"""商店地区清单：从可版本化的 YAML 加载、校验，并提供查询入口。

清单是候选名单：每个地区带验证日期，未验证的地区不得启用。
“全部地区”指清单中所有已启用的地区，不代表 Apple 的全部商店。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Annotated, Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from appstore_tracker._strict_yaml import YamlDocumentError, load_yaml_mapping
from appstore_tracker._validation import describe_error

COUNTRY_CODE = Annotated[str, Field(pattern=r"^[a-z]{2}$")]
CURRENCY_CODE = Annotated[str, Field(pattern=r"^[A-Z]{3}$")]
LOCALE = Annotated[str, Field(pattern=r"^[a-z]{2,3}(_[A-Z][a-z]{3,4})?(_[A-Z]{2}|_\d{3})$")]
NON_EMPTY = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
_FORMAT_HINTS = {
    "default_currency": "，应为三位大写 ISO 4217 代码",
    "locale": "，应为“语言_文字体系_地区”，文字体系可省略，以下划线分隔",
}


class StorefrontConfigError(Exception):
    """地区清单无法读取或校验失败。``problems`` 给出每个出错的位置与原因。"""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("地区清单错误：\n- " + "\n- ".join(problems))


class UnknownStorefrontError(LookupError):
    """查询的地区代码不在清单中。"""

    def __init__(self, country_code: str) -> None:
        self.country_code = country_code
        super().__init__(f"地区未配置：{country_code}")


class DisabledStorefrontError(LookupError):
    """查询的地区在清单中但未启用。"""

    def __init__(self, country_code: str) -> None:
        self.country_code = country_code
        super().__init__(f"地区未启用：{country_code}")


@dataclass(frozen=True)
class Storefront:
    """一个商店地区。"""

    country_code: str
    name_zh: str
    name_en: str
    default_currency: str
    locale: str
    enabled: bool
    group: str
    verified_at: date | None
    languages: tuple[str, ...] = ()
    currencies: tuple[str, ...] = ()

    @property
    def currency_codes(self) -> tuple[str, ...]:
        """可用货币：默认货币在前，其后是货币例外，去重并保持顺序。"""
        return tuple(dict.fromkeys((self.default_currency, *self.currencies)))


class _Entry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    name_zh: NON_EMPTY
    name_en: NON_EMPTY
    default_currency: CURRENCY_CODE
    locale: LOCALE
    enabled: bool
    group: NON_EMPTY
    verified_at: date | None = None
    languages: list[NON_EMPTY] = Field(default_factory=list)
    currencies: list[CURRENCY_CODE] = Field(default_factory=list)

    @model_validator(mode="after")
    def _enabled_requires_verification(self) -> _Entry:
        if self.enabled and self.verified_at is None:
            raise ValueError("启用状态为 true，但验证日期为空：未验证的地区不得启用")
        return self


class _Document(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    storefronts: dict[COUNTRY_CODE, _Entry]


@dataclass(frozen=True)
class StorefrontCatalog:
    """已加载的地区清单，按地区代码升序保存全部地区（含未启用）。"""

    storefronts: tuple[Storefront, ...]

    @classmethod
    def from_mapping(cls, document: Mapping[str, Any]) -> StorefrontCatalog:
        try:
            parsed = _Document.model_validate(document)
        except ValidationError as exc:
            raise StorefrontConfigError(_describe(exc.errors())) from exc
        return cls(
            tuple(
                Storefront(
                    country_code=code,
                    name_zh=entry.name_zh,
                    name_en=entry.name_en,
                    default_currency=entry.default_currency,
                    locale=entry.locale,
                    enabled=entry.enabled,
                    group=entry.group,
                    verified_at=entry.verified_at,
                    languages=tuple(entry.languages),
                    currencies=tuple(entry.currencies),
                )
                for code, entry in sorted(parsed.storefronts.items())
            )
        )

    @classmethod
    def load(cls, path: Path) -> StorefrontCatalog:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StorefrontConfigError([f"地区清单无法读取：{path}（{exc}）"]) from exc
        try:
            document = load_yaml_mapping(text)
        except YamlDocumentError as exc:
            raise StorefrontConfigError([f"地区清单 {path}：{exc}"]) from exc
        return cls.from_mapping(document)

    def all_enabled(self) -> tuple[Storefront, ...]:
        """“全部地区”：清单中所有已启用的地区，按地区代码升序。"""
        return tuple(item for item in self.storefronts if item.enabled)

    def get(self, country_code: str) -> Storefront:
        """按地区代码查询，忽略大小写和首尾空白；未配置或未启用时抛出明确错误。"""
        code = country_code.strip().lower()
        for item in self.storefronts:
            if item.country_code == code:
                if not item.enabled:
                    raise DisabledStorefrontError(code)
                return item
        raise UnknownStorefrontError(code)


def _describe(errors: list[dict[str, Any]]) -> list[str]:
    described = []
    for error in errors:
        text = describe_error(
            error, unknown_label="未知的字段", section_label="必须是一个地区条目"
        )
        if error["type"] == "string_pattern_mismatch" and error["loc"]:
            text += _FORMAT_HINTS.get(str(error["loc"][-1]), "")
        described.append(text)
    return described
