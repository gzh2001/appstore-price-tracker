"""接口层的公共依赖：运行时与分页参数。"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Query, Request

from appstore_tracker.api.runtime import Runtime

DEFAULT_PAGE_SIZE = 20
MAX_PAGE_SIZE = 200


def get_runtime(request: Request) -> Runtime:
    return request.app.state.runtime


RuntimeDep = Annotated[Runtime, Depends(get_runtime)]

Page = Annotated[int, Query(ge=1, description="页码，从 1 开始")]
PageSize = Annotated[
    int, Query(ge=1, le=MAX_PAGE_SIZE, description=f"每页条数，最多 {MAX_PAGE_SIZE}")
]
