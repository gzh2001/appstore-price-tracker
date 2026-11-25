"""仓储层共用的小工具。"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4


def new_id(prefix: str) -> str:
    """应用生成的文本主键，例如 ``task_1a2b3c4d5e6f7a8b``。"""
    return f"{prefix}_{uuid4().hex[:16]}"


def utcnow() -> datetime:
    return datetime.now(UTC)
