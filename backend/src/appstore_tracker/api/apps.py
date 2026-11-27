"""应用信息与人工分组（商品映射）的读取与更新。

人工分组以 ``product_aliases`` 表为唯一事实来源。更新是整体替换：提交什么分组，应用就只有
什么分组。历史快照与比价版本不因此改动，要让已有的结果按新分组重算，用重新归并。
"""

from __future__ import annotations

from dataclasses import replace

from fastapi import APIRouter

from appstore_tracker.api import inputs
from appstore_tracker.api.dependencies import RuntimeDep
from appstore_tracker.api.errors import ApiError, ErrorCode, not_found
from appstore_tracker.api.schemas import AppView, MappingsRequest, MappingsView
from appstore_tracker.format import when
from appstore_tracker.matching import (
    EMPTY_GROUPS,
    GroupSet,
    ManualGroup,
    attach_to_product,
    create_group,
    member,
)
from appstore_tracker.models import App
from appstore_tracker.storage.repositories import Repositories

router = APIRouter(prefix="/api/v1", tags=["应用与人工分组"])

PAGE_LIKE_STATUSES = ("SUCCESS", "PARTIAL_PARSE", "NO_IAP", "NOT_LISTED")
"""拿到过应用页面的地区状态：有价格，或者页面明确说了没有内购、没有展示内购。"""


async def _app(repo: Repositories, app_id: str) -> App:
    app = await repo.apps.get(app_id)
    if app is None:
        raise not_found(ErrorCode.APP_NOT_FOUND, f"应用 {app_id} 还没有被查询过")
    return app


def _group_view(group: ManualGroup) -> dict:
    return {
        "group_id": group.group_id,
        "label": group.label,
        "target": group.target,
        "product_key": group.product_key,
        "members": [{"region": key.region, "name": key.name} for key in group.members],
    }


def _mappings_view(app_id: str, groups: GroupSet) -> dict:
    return {
        "app_id": app_id,
        "version": groups.version,
        "groups": [_group_view(group) for group in groups.groups],
    }


@router.get("/apps/{app_id}", response_model=AppView)
async def app_info(runtime: RuntimeDep, app_id: str) -> dict:
    """应用信息。应用是从任务里认识到的，从没被查询过的应用返回 404。"""
    app_id = inputs.app_id(app_id)
    app = await _app(runtime.repo, app_id)
    regions = await runtime.repo.results.regions_with_pages(app_id, statuses=PAGE_LIKE_STATUSES)
    latest = await runtime.repo.tasks.list(app_id=app_id, limit=1)
    products = await runtime.repo.products.list_for_app(app_id)
    return {
        "app_id": app_id,
        "name": app.name,
        "bundle_id": app.bundle_id,
        "icon_url": app.icon_url,
        "last_queried_at": when(latest[0].created_at) if latest else None,
        "regions_with_pages": sorted(regions),  # 仓储给的是“最近在前”，展示要稳定
        "product_count": len(products),
    }


@router.get("/apps/{app_id}/mappings", response_model=MappingsView)
async def mappings(runtime: RuntimeDep, app_id: str) -> dict:
    """当前的人工分组与映射版本。"""
    app_id = inputs.app_id(app_id)
    await _app(runtime.repo, app_id)
    return _mappings_view(app_id, await runtime.repo.products.load_group_set(app_id))


@router.put("/apps/{app_id}/mappings", response_model=MappingsView)
async def replace_mappings(runtime: RuntimeDep, app_id: str, body: MappingsRequest) -> dict:
    """整体替换人工分组，返回新的映射版本。

    每个分组要么新建一个标准商品（不给 ``target``），要么并入一个已经存在的商品。
    同一条目出现在两个分组里、地区或目标商品不存在，都会被拒绝，映射保持不变。
    """
    app_id = inputs.app_id(app_id)
    await _app(runtime.repo, app_id)
    current = await runtime.repo.products.load_group_set(app_id)
    known = {product.product_key for product in await runtime.repo.products.list_for_app(app_id)}
    groups = EMPTY_GROUPS
    try:
        for spec in body.groups:
            members = [member(entry.region, entry.name) for entry in spec.members]
            if spec.target is None:
                groups, _ = create_group(groups, members, label=spec.label)
                continue
            if spec.target not in known:
                raise ValueError(f"要并入的商品不存在：{spec.target}")
            groups, _ = attach_to_product(groups, members, spec.target)
        await runtime.repo.products.save_group_set(
            app_id, replace(groups, version=current.version + 1)
        )
    except ValueError as exc:  # 分组规则与数据库约束拒绝的都是这一种
        raise ApiError(422, ErrorCode.MAPPING_INVALID, str(exc)) from exc
    return _mappings_view(app_id, await runtime.repo.products.load_group_set(app_id))
