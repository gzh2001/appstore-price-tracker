"""错误信封与请求标识：所有错误走同一个出口，响应里带上本次请求的标识。

信封固定为 ``{"error": {"code", "message", "request_id", "retryable"}}``。上游某地区失败
不算接口错误，那种情况通过地区状态与任务状态表达，不会走到这里。
"""

from __future__ import annotations

import logging
import time
from enum import StrEnum
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("appstore_tracker.api")

HEADER = "X-Request-Id"


class ErrorCode(StrEnum):
    """接口错误码。稳定不变，客户端按它分支，不要按文字分支。"""

    INVALID_ARGUMENT = "INVALID_ARGUMENT"
    INVALID_APP = "INVALID_APP"
    INVALID_REGION = "INVALID_REGION"
    INVALID_CURRENCY = "INVALID_CURRENCY"
    INVALID_SORT = "INVALID_SORT"
    NOT_FOUND = "NOT_FOUND"
    METHOD_NOT_ALLOWED = "METHOD_NOT_ALLOWED"
    TASK_NOT_FOUND = "TASK_NOT_FOUND"
    APP_NOT_FOUND = "APP_NOT_FOUND"
    PRODUCT_NOT_FOUND = "PRODUCT_NOT_FOUND"
    RESULT_VERSION_NOT_FOUND = "RESULT_VERSION_NOT_FOUND"
    RESULT_NOT_FOUND = "RESULT_NOT_FOUND"
    RESULT_NOT_READY = "RESULT_NOT_READY"
    QUEUE_FULL = "QUEUE_FULL"
    REGION_CAPACITY_EXCEEDED = "REGION_CAPACITY_EXCEEDED"
    REGION_LIMIT_EXCEEDED = "REGION_LIMIT_EXCEEDED"
    IDEMPOTENCY_KEY_CONFLICT = "IDEMPOTENCY_KEY_CONFLICT"
    TASK_NOT_CANCELLABLE = "TASK_NOT_CANCELLABLE"
    TASK_NOT_FINISHED = "TASK_NOT_FINISHED"
    NOTHING_TO_RETRY = "NOTHING_TO_RETRY"
    NOTHING_TO_RECHECK = "NOTHING_TO_RECHECK"
    MAPPING_INVALID = "MAPPING_INVALID"
    EXCHANGE_UNAVAILABLE = "EXCHANGE_UNAVAILABLE"
    NOT_READY = "NOT_READY"
    INTERNAL_ERROR = "INTERNAL_ERROR"


# 这些错误码表示“等一会儿再来”，其余的换了参数再来
RETRYABLE_CODES = frozenset(
    {
        ErrorCode.QUEUE_FULL,
        ErrorCode.REGION_CAPACITY_EXCEEDED,
        ErrorCode.EXCHANGE_UNAVAILABLE,
        ErrorCode.NOT_READY,
        ErrorCode.INTERNAL_ERROR,
    }
)


class ApiError(Exception):
    """一个接口错误：HTTP 状态、错误码、给用户看的说明，以及可选的 ``Retry-After`` 秒数。"""

    def __init__(
        self,
        status: int,
        code: ErrorCode | str,
        message: str,
        *,
        retry_after: int | None = None,
    ) -> None:
        self.status = status
        self.code = ErrorCode(code)
        self.message = message
        self.retry_after = retry_after
        super().__init__(message)

    def body(self, request_id: str) -> dict:
        return {
            "error": {
                "code": self.code.value,
                "message": self.message,
                "request_id": request_id,
                "retryable": self.code in RETRYABLE_CODES,
            }
        }


def not_found(code: ErrorCode, message: str) -> ApiError:
    return ApiError(404, code, message)


def install(app: FastAPI) -> None:
    """装上统一的错误出口。"""

    async def api_error(request: Request, exc: ApiError) -> JSONResponse:
        headers = {"Retry-After": str(exc.retry_after)} if exc.retry_after is not None else None
        return JSONResponse(
            exc.body(request_id_of(request)), status_code=exc.status, headers=headers
        )

    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        return _envelope(request, 422, ErrorCode.INVALID_ARGUMENT, _describe(exc.errors()))

    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        # 框架自己抛出的 404（路径不存在）与 405 也收进信封
        code = {404: ErrorCode.NOT_FOUND, 405: ErrorCode.METHOD_NOT_ALLOWED}.get(
            exc.status_code, ErrorCode.INVALID_ARGUMENT
        )
        detail = str(exc.detail) if exc.detail else code.value
        return _envelope(request, exc.status_code, code, detail, headers=exc.headers)

    async def unhandled(request: Request, exc: Exception) -> JSONResponse:
        # 意外的错误不把细节透给调用方；有请求标识可以对照日志
        request_id = request_id_of(request)
        logger.error(
            "接口出错 req=%s %s %s", request_id, request.method, request.url.path, exc_info=exc
        )
        # 这条响应由最外层的错误处理直接发出，不经过请求标识中间件，所以在这里自己带上响应头
        return JSONResponse(
            ApiError(500, ErrorCode.INTERNAL_ERROR, "服务内部错误，请稍后重试").body(request_id),
            status_code=500,
            headers={HEADER: request_id},
        )

    app.add_exception_handler(ApiError, api_error)
    app.add_exception_handler(RequestValidationError, invalid)
    app.add_exception_handler(StarletteHTTPException, http_error)
    app.add_exception_handler(Exception, unhandled)


def _envelope(
    request: Request, status: int, code: ErrorCode, message: str, *, headers: dict | None = None
) -> JSONResponse:
    return JSONResponse(
        ApiError(status, code, message).body(request_id_of(request)),
        status_code=status,
        headers=headers,
    )


def _describe(errors: list[dict]) -> str:
    """把参数校验的错误说清楚：哪个参数、什么问题。"""
    parts = []
    for error in errors:
        location = ".".join(str(piece) for piece in error.get("loc", ()) if piece != "body")
        parts.append(
            f"参数 {location}：{error.get('msg', '无效')}" if location else str(error.get("msg"))
        )
    return "；".join(parts) or "请求参数无效"


def request_id_of(request: Request) -> str:
    """本次请求的标识。中间件没能登记时（极早出的错）补一个新的。"""
    return getattr(request.state, "request_id", None) or new_request_id()


def new_request_id() -> str:
    return "req_" + uuid4().hex[:12]


class RequestIdMiddleware:
    """纯 ASGI 的中间件：给每个请求分配（或沿用客户端给的）请求标识，回写响应头并记访问日志。"""

    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        given = headers.get(HEADER.lower().encode("latin-1"), b"").decode("latin-1")
        request_id = given if _acceptable(given) else new_request_id()
        scope.setdefault("state", {})["request_id"] = request_id
        started = time.perf_counter()
        status = {"code": 0}

        async def send_with_id(message) -> None:
            if message["type"] == "http.response.start":
                status["code"] = message["status"]
                message["headers"] = [
                    *message.get("headers", []),
                    (HEADER.lower().encode("latin-1"), request_id.encode("latin-1")),
                ]
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            elapsed_ms = (time.perf_counter() - started) * 1000
            logger.info(
                "req=%s %s %s %s %.1fms",
                request_id,
                scope["method"],
                scope["path"],
                status["code"] or 500,
                elapsed_ms,
            )


def _acceptable(value: str) -> bool:
    return 8 <= len(value) <= 64 and all(char.isalnum() or char in "-_" for char in value)
