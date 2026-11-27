"""FastAPI 应用工厂与生命周期。"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from appstore_tracker import __version__
from appstore_tracker.api import apps, errors, meta, tasks
from appstore_tracker.api.errors import RequestIdMiddleware
from appstore_tracker.api.runtime import Runtime

DESCRIPTION = """\
查询 App Store 内购在各地区的价格并比较。

约定：App ID、商品 ID、任务 ID、结果版本 ID、金额与汇率都是字符串；缺失或不可计算的值是 `null`，\
不会用 0 代替；时间是 ISO 8601 的 UTC。

出错时统一返回一个错误信封，里面有 `code`、`message`、`request_id` 与 `retryable` 四个字段。
"""


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    runtime: Runtime = app.state.runtime
    await runtime.start()
    try:
        yield
    finally:
        await runtime.stop()


def create_app(runtime: Runtime) -> FastAPI:
    """用一个运行时建出 HTTP 应用。运行时的启动与关闭挂在应用的生命周期上。"""
    app = FastAPI(
        title="App Store 内购价格查询与比价平台",
        version=__version__,
        description=DESCRIPTION,
        lifespan=_lifespan,
        openapi_url="/api/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.runtime = runtime
    errors.install(app)
    app.add_middleware(RequestIdMiddleware)
    app.include_router(meta.health)
    app.include_router(meta.router)
    app.include_router(tasks.router)
    app.include_router(apps.router)
    return app
