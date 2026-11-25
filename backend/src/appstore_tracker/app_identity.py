"""应用识别（FR-01）：从用户输入里认出应用，并由服务端构造请求地址。

用户输入只会被解析，永远不会被当作请求目标；请求地址一律由识别出的 App ID
和指定的地区代码重新拼出来，不带 slug。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urlencode, urlsplit

STOREFRONT_ORIGIN = "https://apps.apple.com"

_ID = re.compile(r"^[0-9]+$")
_PATH = re.compile(r"^/([A-Za-z]{2})/app/(?:([^/]+)/)?id([0-9]+)$")
_COUNTRY_CODE = re.compile(r"^[A-Za-z]{2}$")
_LANGUAGE = re.compile(r"^[A-Za-z]{2,3}(?:-[A-Za-z]{4})?(?:-(?:[A-Za-z]{2}|[0-9]{3}))?$")


class AppInputError(ValueError):
    """输入不是可识别的 App Store 链接或数字 App ID。"""


class StorefrontUrlError(ValueError):
    """构造请求地址的参数不合法。"""


@dataclass(frozen=True)
class AppRef:
    """从输入里识别出的应用。链接形式的输入带地区代码，slug 有则提取。"""

    app_id: str
    country_code: str | None = None
    slug: str | None = None


def parse_app_input(text: str) -> AppRef:
    """解析用户输入：纯数字 App ID，或 ``https://apps.apple.com`` 下的应用链接。"""
    value = text.strip()
    if not value:
        raise AppInputError("没有输入：请提供 App Store 链接或数字 App ID")
    if _ID.fullmatch(value):
        return AppRef(app_id=value)

    if "://" not in value:
        raise AppInputError("只接受 App Store 链接或数字 App ID")
    try:
        parts = urlsplit(value)
        host = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise AppInputError(f"链接无法解析：{exc}") from exc

    if parts.scheme.lower() == "http" and host == "apps.apple.com":
        raise AppInputError("只接受 https 开头的 App Store 链接")
    if parts.scheme.lower() != "https" or host != "apps.apple.com":
        raise AppInputError("只接受 App Store 链接或数字 App ID")
    if parts.username is not None or parts.password is not None or port is not None:
        raise AppInputError("链接不能带用户信息或端口")

    match = _PATH.fullmatch(parts.path)
    if match is None:
        raise AppInputError("链接路径不是应用页面的形式：/{地区}/app/[slug/]id{AppID}")
    country, slug, app_id = match.groups()
    return AppRef(app_id=app_id, country_code=country.lower(), slug=slug if slug else None)


def build_storefront_url(app_id: str, country_code: str, language: str | None = None) -> str:
    """构造请求地址：``https://apps.apple.com/{地区}/app/id{AppID}``，不带 slug。"""
    if not _ID.fullmatch(app_id):
        raise StorefrontUrlError("App ID 必须是数字")
    if not _COUNTRY_CODE.fullmatch(country_code):
        raise StorefrontUrlError(f"地区代码必须是两位字母：{country_code!r}")
    url = f"{STOREFRONT_ORIGIN}/{country_code.lower()}/app/id{app_id}"
    if language is not None:
        if not _LANGUAGE.fullmatch(language):
            raise StorefrontUrlError(f"语言参数不合法：{language!r}")
        url += "?" + urlencode({"l": language})
    return url
