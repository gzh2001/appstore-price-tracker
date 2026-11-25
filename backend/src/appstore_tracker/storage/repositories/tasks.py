"""任务、地区采集记录与价格快照的仓储。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from appstore_tracker.domain import REGION_PAGE_STATUSES, MatchStatus, RegionStatus
from appstore_tracker.matching import MatchedItem
from appstore_tracker.models import CrawlResult, CrawlTask, PriceSnapshot
from appstore_tracker.parser import PARSER_VERSION
from appstore_tracker.storage.database import Database
from appstore_tracker.storage.repositories.base import new_id, utcnow

PAGE_STATUSES = [status.value for status in REGION_PAGE_STATUSES]


class TaskRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def create(
        self,
        app_id: str,
        *,
        requested_regions: Sequence[str],
        target_currency: str,
        idempotency_key: str | None = None,
        parent_task_id: str | None = None,
        force_refresh: bool = False,
        created_at: datetime | None = None,
    ) -> CrawlTask:
        """创建一个排队中的任务。同一个幂等键再次提交时返回已有的任务。"""
        task = CrawlTask(
            id=new_id("task"),
            app_id=app_id,
            parent_task_id=parent_task_id,
            requested_regions=list(requested_regions),
            target_currency=target_currency,
            status="QUEUED",
            idempotency_key=idempotency_key,
            force_refresh=force_refresh,
            created_at=created_at or utcnow(),
        )
        try:
            async with self._database.transaction() as session:
                session.add(task)
                await session.flush()
            return task
        except IntegrityError:
            if idempotency_key is None:
                raise
            existing = await self.find_by_idempotency_key(idempotency_key)
            if existing is None:  # 不是幂等键冲突，是别的约束
                raise
            return existing

    async def get(self, task_id: str) -> CrawlTask | None:
        async with self._database.session() as session:
            return await session.get(CrawlTask, task_id)

    async def find_by_idempotency_key(self, key: str) -> CrawlTask | None:
        async with self._database.session() as session:
            return await session.scalar(select(CrawlTask).where(CrawlTask.idempotency_key == key))

    async def update(self, task_id: str, **changes: Any) -> CrawlTask | None:
        """更新任务的进度字段，例如 ``status``、``stage``、``started_at``。"""
        async with self._database.transaction() as session:
            task = await session.get(CrawlTask, task_id)
            if task is None:
                return None
            for field, value in changes.items():
                setattr(task, field, value)
            await session.flush()
            return task

    async def list(
        self,
        *,
        app_id: str | None = None,
        status: str | None = None,
        limit: int = 20,
        offset: int = 0,
    ) -> list[CrawlTask]:
        """按创建时间从新到旧列出任务。"""
        async with self._database.session() as session:
            statement = select(CrawlTask).order_by(CrawlTask.created_at.desc(), CrawlTask.id)
            if app_id is not None:
                statement = statement.where(CrawlTask.app_id == app_id)
            if status is not None:
                statement = statement.where(CrawlTask.status == status)
            statement = statement.offset(offset).limit(limit)
            return list((await session.scalars(statement)).all())


class ResultRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def add(self, task_id: str, country_code: str, **fields: Any) -> CrawlResult:
        """为一个任务登记一个地区，默认是等待调度。同一地区重复登记会被拒绝。"""
        result = CrawlResult(
            id=new_id("crawl"),
            task_id=task_id,
            country_code=country_code,
            **{"status": RegionStatus.PENDING.value, **fields},
        )
        async with self._database.transaction() as session:
            session.add(result)
            await session.flush()
            return result

    async def get(self, result_id: str) -> CrawlResult | None:
        async with self._database.session() as session:
            return await session.get(CrawlResult, result_id)

    async def update(self, result_id: str, **changes: Any) -> CrawlResult | None:
        """更新地区的进度。进入终态后事实字段不可改，数据库会拒绝。"""
        async with self._database.transaction() as session:
            result = await session.get(CrawlResult, result_id)
            if result is None:
                return None
            for field, value in changes.items():
                setattr(result, field, value)
            await session.flush()
            return result

    async def list_for_task(self, task_id: str) -> list[CrawlResult]:
        async with self._database.session() as session:
            statement = (
                select(CrawlResult)
                .where(CrawlResult.task_id == task_id)
                .order_by(CrawlResult.country_code)
            )
            return list((await session.scalars(statement)).all())

    async def reuse_cache(
        self,
        task_id: str,
        country_code: str,
        source: CrawlResult,
        *,
        cache_expires_at: datetime | None = None,
    ) -> CrawlResult:
        """缓存命中：新任务的地区记录引用旧的采集记录，不复制它的价格快照。"""
        copy = CrawlResult(
            id=new_id("crawl"),
            task_id=task_id,
            country_code=country_code,
            status=source.status,
            source_url=source.source_url,
            final_url=source.final_url,
            http_status=source.http_status,
            fetched_at=source.fetched_at,  # 展示实际采集时间，不写成现在
            cache_source_id=source.id,
            language=source.language,
            parser_version=source.parser_version,
            cache_expires_at=cache_expires_at,
        )
        async with self._database.transaction() as session:
            session.add(copy)
            await session.flush()
            return copy

    async def find_cached(
        self,
        app_id: str,
        country_code: str,
        *,
        language: str | None,
        parser_version: str,
        not_before: datetime,
    ) -> CrawlResult | None:
        """找这个应用在这个地区最近一次可复用的真实采集（时间不早于 ``not_before``）。

        语言策略与解析器版本是缓存键的一部分；两者都为 ``None`` 时只匹配同样为空的记录。
        """
        async with self._database.session() as session:
            language_condition = (
                CrawlResult.language.is_(None)
                if language is None
                else CrawlResult.language == language
            )
            statement = (
                select(CrawlResult)
                .join(CrawlTask, CrawlTask.id == CrawlResult.task_id)
                .where(
                    CrawlTask.app_id == app_id,
                    CrawlResult.country_code == country_code,
                    CrawlResult.status.in_(PAGE_STATUSES),
                    CrawlResult.cache_source_id.is_(None),
                    CrawlResult.parser_version == parser_version,
                    language_condition,
                    CrawlResult.fetched_at >= not_before,
                )
                .order_by(CrawlResult.fetched_at.desc(), CrawlResult.id)
                .limit(1)
            )
            return await session.scalar(statement)

    async def find_unavailable(
        self, app_id: str, country_code: str, *, now: datetime
    ) -> CrawlResult | None:
        """负缓存：最近一次已确认不可用且还没过期的采集记录。"""
        async with self._database.session() as session:
            statement = (
                select(CrawlResult)
                .join(CrawlTask, CrawlTask.id == CrawlResult.task_id)
                .where(
                    CrawlTask.app_id == app_id,
                    CrawlResult.country_code == country_code,
                    CrawlResult.status == RegionStatus.UNAVAILABLE.value,
                    CrawlResult.cache_expires_at > now,
                )
                .order_by(CrawlResult.fetched_at.desc(), CrawlResult.id)
                .limit(1)
            )
            return await session.scalar(statement)


def origin_id(result: CrawlResult) -> str:
    """采集记录的原始来源：缓存副本沿 ``cache_source_id`` 找到最初的那条。"""
    return result.cache_source_id or result.id


@dataclass(frozen=True)
class SnapshotData:
    """一条待写入的价格快照。"""

    position: int
    local_name: str
    raw_price: str
    parse_status: str
    parser_version: str
    collected_at: datetime
    amount: Decimal | None = None
    currency: str | None = None
    repeat_count: int = 1
    product_id: str | None = None
    apple_product_id: str | None = None
    match_status: str = MatchStatus.UNMATCHED.value
    unmatched_reason: str | None = None

    @classmethod
    def from_item(
        cls,
        item: MatchedItem,
        *,
        position: int,
        collected_at: datetime,
        product_id: str | None = None,
        unmatched_reason: str | None = None,
    ) -> SnapshotData:
        """由归并后的条目生成快照；``match_status`` 记的是采集当时的匹配结论。"""
        return cls(
            position=position,
            local_name=item.name,
            raw_price=item.price.raw_text,
            parse_status=item.price.status.value,
            parser_version=PARSER_VERSION,
            collected_at=collected_at,
            amount=item.price.amount,
            currency=item.price.currency,
            repeat_count=item.repeat_count,
            product_id=product_id,
            apple_product_id=item.product_id,
            match_status=MatchStatus.MATCHED.value if product_id else MatchStatus.UNMATCHED.value,
            unmatched_reason=unmatched_reason,
        )


def snapshot_rows(entries: Sequence[SnapshotData], crawl_result_id: str) -> list[PriceSnapshot]:
    return [
        PriceSnapshot(id=new_id("snap"), crawl_result_id=crawl_result_id, **vars(entry))
        for entry in entries
    ]


class SnapshotRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def add(
        self, crawl_result_id: str, entries: Sequence[SnapshotData]
    ) -> list[PriceSnapshot]:
        """写入一批价格快照。快照写入后不可修改。没有价格的地区不写快照。"""
        rows = snapshot_rows(entries, crawl_result_id)
        async with self._database.transaction() as session:
            session.add_all(rows)
            await session.flush()
            return rows

    async def for_result(self, result_id: str) -> list[PriceSnapshot]:
        async with self._database.session() as session:
            statement = (
                select(PriceSnapshot)
                .where(PriceSnapshot.crawl_result_id == result_id)
                .order_by(PriceSnapshot.position)
            )
            return list((await session.scalars(statement)).all())

    async def for_results(self, result_ids: Sequence[str]) -> dict[str, list[PriceSnapshot]]:
        """多个采集记录各自的快照，键是采集记录的标识。"""
        if not result_ids:
            return {}
        async with self._database.session() as session:
            statement = (
                select(PriceSnapshot)
                .where(PriceSnapshot.crawl_result_id.in_(result_ids))
                .order_by(PriceSnapshot.position)
            )
            grouped: dict[str, list[PriceSnapshot]] = {}
            for snapshot in (await session.scalars(statement)).all():
                grouped.setdefault(snapshot.crawl_result_id, []).append(snapshot)
            return grouped

    async def count(self) -> int:
        async with self._database.session() as session:
            return len((await session.scalars(select(PriceSnapshot.id))).all())

    async def get(self, snapshot_id: str) -> PriceSnapshot | None:
        async with self._database.session() as session:
            return await session.get(PriceSnapshot, snapshot_id)

    async def history(
        self,
        app_id: str,
        *,
        product_id: str | None = None,
        country_code: str | None = None,
        since: datetime | None = None,
        until: datetime | None = None,
        limit: int = 500,
    ) -> list[PriceSnapshot]:
        """某个应用的历史价格快照，按采集时间从新到旧。"""
        async with self._database.session() as session:
            statement = (
                select(PriceSnapshot)
                .join(CrawlResult, CrawlResult.id == PriceSnapshot.crawl_result_id)
                .join(CrawlTask, CrawlTask.id == CrawlResult.task_id)
                .where(CrawlTask.app_id == app_id)
            )
            if product_id is not None:
                statement = statement.where(PriceSnapshot.product_id == product_id)
            if country_code is not None:
                statement = statement.where(CrawlResult.country_code == country_code)
            if since is not None:
                statement = statement.where(PriceSnapshot.collected_at >= since)
            if until is not None:
                statement = statement.where(PriceSnapshot.collected_at <= until)
            statement = statement.order_by(PriceSnapshot.collected_at.desc()).limit(limit)
            return list((await session.scalars(statement)).all())
