"""严格模式的 YAML 读取：键重复即报错。

默认加载器会静默保留后一个重复键，配置和地区清单里的重复键几乎总是笔误，
所以这里统一用报错代替静默覆盖。
"""

from __future__ import annotations

from collections.abc import Hashable
from typing import Any

import yaml


class YamlDocumentError(ValueError):
    """YAML 文档无法读取、顶层不是映射，或含有重复键。"""


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_mapping(
    loader: yaml.SafeLoader, node: yaml.MappingNode
) -> dict[Hashable, Any]:
    mapping: dict[Hashable, Any] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=True)
        try:
            duplicated = key in mapping
        except TypeError as exc:  # 不可哈希的键
            raise YamlDocumentError(
                f"第 {key_node.start_mark.line + 1} 行：键必须是标量"
            ) from exc
        if duplicated:
            raise YamlDocumentError(
                f"第 {key_node.start_mark.line + 1} 行：重复的键 {key!r}"
            )
        mapping[key] = loader.construct_object(value_node, deep=True)
    return mapping


_UniqueKeyLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


def load_yaml_mapping(text: str) -> dict[str, Any]:
    """读取顶层为映射的 YAML 文档；文档为空时返回空映射。"""
    try:
        data = yaml.load(text, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise YamlDocumentError(str(exc).splitlines()[0] or "无法解析") from exc
    if data is None:
        return {}
    if not isinstance(data, dict):
        raise YamlDocumentError("顶层必须是映射")
    return data
