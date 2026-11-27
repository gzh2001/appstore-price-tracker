"""汇率批次与比价版本的仓储。"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from sqlalchemy import func, select

from appstore_tracker.domain import PriceStatus
from appstore_tracker.exchange import Rate, RateBatch
from appstore_tracker.models import ComparisonItem, ComparisonVersion, ExchangeRate, FxBatch
from appstore_tracker.service import RegionPrice
from appstore_tracker.storage.database import Database
from appstore_tracker.storage.repositories.base import new_id, utcnow


class FxRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def save(self, batch: RateBatch) -> str:
        """保存一个汇率批次及其明细，返回批次的标识。汇率写入后不可修改。"""
        batch_id = new_id("fx")
        rows = [
            ExchangeRate(
                id=new_id("rate"),
                batch_id=batch_id,
                quote_currency=code,
                rate=quote.rate,
                rate_date=quote.as_of,
                stale=quote.stale,
            )
            for code, quote in sorted(batch.rates.items())
        ]
        async with self._database.transaction() as session:
            session.add(
                FxBatch(
                    id=batch_id,
                    provider=batch.provider,
                    base_currency=batch.base_currency,
                    fetched_at=batch.fetched_at,
                    stale=any(quote.stale for quote in batch.rates.values()),
                    error=batch.error,
                    missing=dict(batch.missing),
                )
            )
            # 先把批次写进去，明细的外键才有着落
            await session.flush()
            session.add_all(rows)
            await session.flush()
            return batch_id

    async def load(self, batch_id: str) -> RateBatch | None:
        """读回一个汇率批次；方向、日期、过期标记与缺失原因都在。"""
        async with self._database.session() as session:
            row = await session.get(FxBatch, batch_id)
            if row is None:
                return None
            rates = (
                await session.scalars(select(ExchangeRate).where(ExchangeRate.batch_id == batch_id))
            ).all()
        return RateBatch(
            provider=row.provider,
            base_currency=row.base_currency,
            fetched_at=row.fetched_at,
            rates={
                rate.quote_currency: Rate(
                    rate.quote_currency, rate.rate, rate.rate_date, rate.stale
                )
                for rate in rates
            },
            missing=dict(row.missing or {}),
            error=row.error,
        )

    async def latest(self, base_currency: str, provider: str | None = None) -> RateBatch | None:
        """某种基准货币最近一次成功取得的汇率批次。"""
        async with self._database.session() as session:
            statement = (
                select(FxBatch.id)
                .where(FxBatch.base_currency == base_currency, FxBatch.error.is_(None))
                .order_by(FxBatch.fetched_at.desc(), FxBatch.id)
                .limit(1)
            )
            if provider is not None:
                statement = statement.where(FxBatch.provider == provider)
            batch_id = await session.scalar(statement)
        return await self.load(batch_id) if batch_id is not None else None


@dataclass(frozen=True)
class ItemData:
    """一条比价衍生结果：某条价格快照在某次比价里的结论。"""

    snapshot_id: str
    price_status: str
    product_id: str | None = None
    converted_price: Decimal | None = None
    match_method: str | None = None
    fx_status: str | None = None
    notes: tuple[str, ...] = ()

    @classmethod
    def from_entry(cls, snapshot_id: str, entry: RegionPrice) -> ItemData:
        """由比价结果里的地区条目生成；``product_id`` 由调用方按商品补上。"""
        if entry.status is PriceStatus.FX_UNAVAILABLE:
            fx_status: str | None = "FX_UNAVAILABLE"
        elif entry.converted is not None and entry.local_currency != entry.target_currency:
            fx_status = "AVAILABLE"
        else:
            fx_status = None
        method = entry.method.value if entry.method is not None else None
        return cls(
            snapshot_id=snapshot_id,
            price_status=entry.status.value,
            converted_price=entry.converted,
            match_method=method,
            fx_status=fx_status,
            notes=entry.notes,
        )


class ComparisonRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def save(
        self,
        task_id: str,
        items: Sequence[ItemData],
        *,
        fx_batch_id: str | None = None,
        mapping_version: int,
        target_currency: str,
        created_at: datetime | None = None,
        provisional: bool = False,
    ) -> ComparisonVersion:
        """保存一个固定的比价版本及其全部条目。写入后不可修改。"""
        version = ComparisonVersion(
            id=new_id("cmp"),
            task_id=task_id,
            fx_batch_id=fx_batch_id,
            mapping_version=mapping_version,
            target_currency=target_currency,
            created_at=created_at or utcnow(),
            provisional=provisional,
        )
        async with self._database.transaction() as session:
            session.add(version)
            await session.flush()
            for item in items:
                session.add(ComparisonItem(id=new_id("item"), version_id=version.id, **vars(item)))
            await session.flush()
            return version

    async def get(self, version_id: str) -> ComparisonVersion | None:
        async with self._database.session() as session:
            return await session.get(ComparisonVersion, version_id)

    async def list_for_task(self, task_id: str) -> list[ComparisonVersion]:
        """一个任务的比价版本，按创建时间从新到旧。"""
        async with self._database.session() as session:
            statement = (
                select(ComparisonVersion)
                .where(ComparisonVersion.task_id == task_id)
                .order_by(ComparisonVersion.created_at.desc(), ComparisonVersion.id)
            )
            return list((await session.scalars(statement)).all())

    async def count_by_task(self, task_ids: Sequence[str]) -> dict[str, int]:
        """一组任务各自的比价版本数：任务标识 → 个数。没有版本的任务不出现在结果里。"""
        counted: dict[str, int] = {}
        wanted = list(dict.fromkeys(task_ids))
        for start in range(0, len(wanted), 500):
            async with self._database.session() as session:
                rows = (
                    await session.execute(
                        select(ComparisonVersion.task_id, func.count())
                        .where(ComparisonVersion.task_id.in_(wanted[start : start + 500]))
                        .group_by(ComparisonVersion.task_id)
                    )
                ).all()
            counted.update((task_id, count) for task_id, count in rows)
        return counted

    async def items(self, version_id: str) -> list[ComparisonItem]:
        """一个版本的比价条目。``product_id`` 为空的是未匹配清单。"""
        async with self._database.session() as session:
            statement = (
                select(ComparisonItem)
                .where(ComparisonItem.version_id == version_id)
                .order_by(ComparisonItem.id)
            )
            return list((await session.scalars(statement)).all())
