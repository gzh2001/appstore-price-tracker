"""价格标准化（FR-04）：页面上的价格文本变成精确的十进制金额与 ISO 4217 货币代码。

金额全程用 ``Decimal``，不经过二进制浮点数。解析不了的价格保持未解析，金额不填零；
货币未定而金额可知时金额保留。货币由页面写法和地区可用货币共同决定。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Collection
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal
from enum import StrEnum

from appstore_tracker.domain import PriceParseStatus


class PriceNote(StrEnum):
    """价格解析时记录的异常。"""

    CURRENCY_MISMATCH = "CURRENCY_MISMATCH"
    UNUSUAL_FORMAT = "UNUSUAL_FORMAT"


NOTE_LABELS = {
    PriceNote.CURRENCY_MISMATCH: "页面货币与地区默认货币不一致",
    PriceNote.UNUSUAL_FORMAT: "价格格式异常：分隔符后的位数既不等于货币小数位也不等于 3 位",
}


@dataclass(frozen=True)
class Price:
    """一条价格文本的标准化结果。``raw_text`` 始终保留页面原文。"""

    raw_text: str
    amount: Decimal | None
    currency: str | None
    status: PriceParseStatus
    notes: tuple[PriceNote, ...] = ()

    @property
    def amount_text(self) -> str | None:
        """对外输出的金额：十进制字符串，保留页面写出的位数（``19.90`` 不变成 ``19.9``）。"""
        return format(self.amount, "f") if self.amount is not None else None

    @property
    def ranked(self) -> bool:
        """只有金额与货币都确定的价格才参与排名。"""
        return self.status is PriceParseStatus.OK


ZERO_DECIMAL_CURRENCIES = frozenset(
    {
        "BIF",
        "CLP",
        "DJF",
        "GNF",
        "ISK",
        "JPY",
        "KMF",
        "KRW",
        "PYG",
        "RWF",
        "UGX",
        "VND",
        "VUV",
        "XAF",
        "XOF",
        "XPF",
    }
)
THREE_DECIMAL_CURRENCIES = frozenset({"BHD", "IQD", "JOD", "KWD", "LYD", "OMR", "TND"})
DEFAULT_DECIMALS = 2

KNOWN_CURRENCY_CODES = frozenset(
    """
AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP
BYN BZD CAD CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP
GEL GHS GIP GMD GNF GTQ GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR
KMF KPW KRW KWD KYD KZT LAK LBP LKR LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK
MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR
SBD SCR SDG SEK SGD SHP SLE SOS SRD SSP STN SVC SYP SZL THB TJS TMT TND TOP TRY TTD TWD TZS
UAH UGX USD UYU UZS VES VND VUV WST XAF XCD XOF XPF YER ZAR ZMW ZWG
""".split()
)

# 符号表：归一化之后的写法 → 可能的货币。集合里多于一个货币的符号是有歧义的，
# 要和地区可用货币求交集才能定下来。新增符号只需改这张表并补一个样例。
DOLLARS = frozenset(
    {
        "USD",
        "AUD",
        "TWD",
        "HKD",
        "CAD",
        "NZD",
        "SGD",
        "MXN",
        "ARS",
        "CLP",
        "COP",
        "FJD",
        "XCD",
        "BSD",
        "BBD",
        "BMD",
        "BZD",
        "GYD",
        "JMD",
        "LRD",
        "NAD",
        "SBD",
        "SRD",
        "TTD",
    }
)
SYMBOLS: tuple[tuple[str, frozenset[str]], ...] = (
    ("US$", frozenset({"USD"})),
    ("NT$", frozenset({"TWD"})),
    ("HK$", frozenset({"HKD"})),
    ("CA$", frozenset({"CAD"})),
    ("AU$", frozenset({"AUD"})),
    ("NZ$", frozenset({"NZD"})),
    ("S$", frozenset({"SGD"})),
    ("MX$", frozenset({"MXN"})),
    ("R$", frozenset({"BRL"})),
    ("C$", frozenset({"NIO"})),
    ("CN¥", frozenset({"CNY"})),
    ("$", DOLLARS),
    ("¥", frozenset({"JPY", "CNY"})),
    ("₩", frozenset({"KRW"})),
    ("₹", frozenset({"INR"})),
    ("Rp", frozenset({"IDR"})),
    ("₫", frozenset({"VND"})),
    ("đ", frozenset({"VND"})),
    ("₱", frozenset({"PHP"})),
    ("RM", frozenset({"MYR"})),
    ("฿", frozenset({"THB"})),
    ("Rs", frozenset({"INR", "PKR", "LKR", "NPR", "MUR"})),
    ("£", frozenset({"GBP"})),
    ("€", frozenset({"EUR"})),
    ("₺", frozenset({"TRY"})),
    ("₽", frozenset({"RUB"})),
    ("₴", frozenset({"UAH"})),
    ("₦", frozenset({"NGN"})),
    ("₲", frozenset({"PYG"})),
    ("₡", frozenset({"CRC"})),
    ("₭", frozenset({"LAK"})),
    ("؋", frozenset({"AFN"})),
    ("₼", frozenset({"AZN"})),
    ("₾", frozenset({"GEL"})),
    ("₸", frozenset({"KZT"})),
    ("₮", frozenset({"MNT"})),
    ("zł", frozenset({"PLN"})),
    ("Kč", frozenset({"CZK"})),
    ("Ft", frozenset({"HUF"})),
    ("kr", frozenset({"SEK", "NOK", "DKK", "ISK"})),
    ("S/", frozenset({"PEN"})),
    ("Bs", frozenset({"BOB"})),
    ("Fr", frozenset({"CHF"})),
    ("лв", frozenset({"BGN"})),
    ("руб", frozenset({"RUB"})),
    ("円", frozenset({"JPY"})),
    ("元", frozenset({"CNY"})),
)

# 长的写法排在前面，US$ 才不会被当成 S$；字母写的符号不能夹在单词里面
_SYMBOL_PATTERN = re.compile(
    "(?<![A-Za-z])(?:"
    + "|".join(re.escape(literal) for literal, _ in sorted(SYMBOLS, key=lambda s: -len(s[0])))
    + ")(?![A-Za-z])",
    re.IGNORECASE,
)
_CODE_PATTERN = re.compile(r"(?<![A-Za-z0-9])([A-Z]{3})(?![A-Za-z0-9])")
_COMPACT_PATTERN = re.compile(r"(\d[\d.,]*)\s*(?:ribu|rb)", re.IGNORECASE)
_THIN_SEPARATORS = frozenset({" ", "'", "\u2019"})
_THOUSANDS = 3
_CANDIDATES = {literal.upper(): candidates for literal, candidates in SYMBOLS}


def parse_price(
    text: str,
    *,
    currencies: Collection[str] = (),
    default_currency: str | None = None,
) -> Price:
    """把一条价格文本标准化。

    ``currencies`` 是该地区可用的货币，``default_currency`` 是地区默认货币；
    两者都由调用方从地区清单里取。
    """
    normalized = _normalize(text)
    currency = _find_currency(normalized, currencies)
    notes: list[PriceNote] = []
    if (
        currency is not None
        and default_currency is not None
        and currency != default_currency.strip().upper()
    ):
        notes.append(PriceNote.CURRENCY_MISMATCH)

    amount, unusual = _parse_amount(normalized, currency)
    if unusual:
        notes.append(PriceNote.UNUSUAL_FORMAT)
    if amount is None:
        status = PriceParseStatus.AMOUNT_UNPARSED
    elif currency is None:
        status = PriceParseStatus.CURRENCY_UNRESOLVED
    else:
        status = PriceParseStatus.OK
    return Price(
        raw_text=text,
        amount=amount,
        currency=currency,
        status=status,
        notes=tuple(notes),
    )


def currency_decimals(currency: str | None) -> int:
    """货币的小数位。只有零小数与三位小数的货币是例外，其余默认两位。"""
    if currency in ZERO_DECIMAL_CURRENCIES:
        return 0
    if currency in THREE_DECIMAL_CURRENCIES:
        return 3
    return DEFAULT_DECIMALS


def round_amount(amount: Decimal, currency: str) -> Decimal:
    """按货币的小数位四舍五入。只在展示时用，计算用原值。"""
    return amount.quantize(Decimal(1).scaleb(-currency_decimals(currency)), rounding=ROUND_HALF_UP)


def format_amount(amount: Decimal, currency: str) -> str:
    """展示用的金额字符串，按货币的小数位四舍五入。"""
    return format(round_amount(amount, currency), "f")


def _normalize(text: str) -> str:
    """Unicode 兼容归一：全角字符、各种空白、非 ASCII 数字都变成普通写法。"""
    chars: list[str] = []
    for char in unicodedata.normalize("NFKC", text):
        if char == "\u066b":
            chars.append(".")
        elif char == "\u066c":
            chars.append(",")
        elif char.isspace():
            chars.append(" ")
        elif unicodedata.category(char) == "Nd":
            chars.append(str(unicodedata.decimal(char)))
        else:
            chars.append(char)
    return " ".join("".join(chars).split())


def _find_currency(normalized: str, currencies: Collection[str]) -> str | None:
    """页面的货币写法与地区可用货币共同决定货币；定不下来返回 ``None``。"""
    for match in _CODE_PATTERN.finditer(normalized):
        if match.group(1) in KNOWN_CURRENCY_CODES:
            return match.group(1)
    available = {code.strip().upper() for code in currencies if code and code.strip()}
    for match in _SYMBOL_PATTERN.finditer(normalized):
        candidates = _CANDIDATES[match.group(0).upper()]
        if len(candidates) == 1:
            return next(iter(candidates))
        shared = candidates & available
        if len(shared) == 1:
            return next(iter(shared))
    return None


def _parse_amount(normalized: str, currency: str | None) -> tuple[Decimal | None, bool]:
    """去掉货币写法后解析金额，返回（金额, 是否格式异常）。"""
    bare = _CODE_PATTERN.sub(" ", _SYMBOL_PATTERN.sub(" ", normalized)).strip()
    compact = _COMPACT_PATTERN.fullmatch(bare)
    # 印尼的 ribu（千）写在数字后面，它前面的小数分隔符一定就是小数
    force_decimal = compact is not None
    if compact is not None:
        bare = compact.group(1)
    try:
        groups, separators = _split_number(bare)
    except ValueError:
        return None, False
    decimals = None if force_decimal or currency is None else currency_decimals(currency)
    amount, unusual = _assemble(groups, separators, decimals)
    if compact is not None:
        amount = _drop_zero_fraction(amount * 1000)
    return amount, unusual


def _split_number(text: str) -> tuple[list[str], list[str]]:
    if not text or not text[0].isdigit():
        raise ValueError("不是以数字开头的金额")
    groups: list[str] = []
    separators: list[str] = []
    current = ""
    for char in text:
        if char.isdigit():
            current += char
        elif char in _THIN_SEPARATORS or char in ",.":
            if not current:
                raise ValueError("分隔符出现在开头或连续出现")
            groups.append(current)
            separators.append(char)
            current = ""
        else:
            raise ValueError("含有非数字字符")
    if not current:
        raise ValueError("以分隔符结尾")
    groups.append(current)
    return groups, separators


def _assemble(
    groups: list[str], separators: list[str], decimals: int | None
) -> tuple[Decimal, bool]:
    """按货币的小数位判断每个分隔符是千位还是小数，返回（金额, 是否格式异常）。"""
    if len(groups) == 1:
        return Decimal(groups[0]), False
    last = len(groups[-1])
    first = separators[0]

    if all(separator == first for separator in separators):
        if first in _THIN_SEPARATORS:
            return _thousands(groups)
        if decimals is None:
            # 不知道货币就没有小数位可比，按“最后出现的分隔符是小数分隔符”处理
            return _decimal(groups, 0), False
        if len(separators) == 1 and last == decimals:
            return _decimal(groups, 0), False
        if last == _THOUSANDS:
            return _thousands(groups)
        return _decimal(groups, 0), True

    # 多种分隔符同时出现：后出现的那个是小数分隔符，空白类的分隔符不算小数
    thick = [i for i, separator in enumerate(separators) if separator not in _THIN_SEPARATORS]
    if not thick:
        return _thousands(groups)
    cut = thick[-1]
    fraction = groups[cut + 1]
    unusual = decimals is not None and len(fraction) != decimals
    return _decimal(groups, cut), unusual


def _thousands(groups: list[str]) -> tuple[Decimal, bool]:
    ok = all(len(group) == _THOUSANDS for group in groups[1:])
    return Decimal("".join(groups)), not ok


def _decimal(groups: list[str], cut: int) -> Decimal:
    return Decimal("".join(groups[: cut + 1]) + "." + "".join(groups[cut + 1 :]))


def _drop_zero_fraction(amount: Decimal) -> Decimal:
    if amount == amount.to_integral_value():
        return amount.to_integral_value()
    return amount
