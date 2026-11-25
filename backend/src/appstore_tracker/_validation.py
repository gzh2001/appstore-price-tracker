"""Pydantic 校验错误的中文描述。配置、地区清单等启动期校验共用。"""

from __future__ import annotations

from typing import Any


def describe_error(
    error: dict[str, Any],
    *,
    unknown_label: str = "未知的配置键",
    section_label: str = "必须是一个配置段",
) -> str:
    """把一条校验错误翻译成“路径：原因”。"""
    where = ".".join(str(part) for part in error["loc"])
    kind = error["type"]
    ctx = error.get("ctx") or {}
    if kind == "extra_forbidden":
        return f"{where}：{unknown_label}"
    if kind in {"int_parsing", "int_type", "int_from_float"}:
        return f"{where}：必须是整数"
    if kind in {"float_parsing", "float_type"}:
        return f"{where}：必须是数字"
    if kind == "bool_parsing":
        return f"{where}：必须是布尔值"
    if kind == "string_type":
        return f"{where}：必须是字符串"
    if kind == "string_pattern_mismatch":
        return f"{where}：格式不正确"
    if kind == "literal_error":
        return f"{where}：取值必须是以下之一：{ctx.get('expected', '')}"
    if kind in {"model_type", "model_attributes_type"}:
        return f"{where}：{section_label}"
    if kind in {"too_short", "string_too_short"}:
        return f"{where}：不能为空"
    if kind == "date_from_datetime_inexact" or kind == "date_parsing":
        return f"{where}：必须是 YYYY-MM-DD 形式的日期"
    if kind == "list_type":
        return f"{where}：必须是一个列表"
    if kind in {"dict_type", "mapping_type"}:
        return f"{where}：必须是一个映射"
    bounds = {
        "greater_than_equal": ("ge", "必须大于或等于"),
        "greater_than": ("gt", "必须大于"),
        "less_than_equal": ("le", "必须小于或等于"),
        "less_than": ("lt", "必须小于"),
    }
    if kind in bounds:
        key, phrase = bounds[kind]
        return f"{where}：{phrase} {ctx.get(key)}"
    value_error = ctx.get("error")
    if value_error is not None:
        return f"{where}：{value_error}"
    return f"{where}：{error['msg']}"


def describe_all(
    errors: list[dict[str, Any]],
    *,
    unknown_label: str = "未知的配置键",
    section_label: str = "必须是一个配置段",
) -> list[str]:
    return [
        describe_error(error, unknown_label=unknown_label, section_label=section_label)
        for error in errors
    ]
