"""数据库运行参数、金额类型、完整性约束、不可变约束与缓存引用。"""

import asyncio
import sqlite3
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from appstore_tracker.config import Settings
from appstore_tracker.domain import REGION_TERMINAL_STATUSES
from appstore_tracker.exchange import Rate, RateBatch
from appstore_tracker.models import ExchangeRate, FxBatch
from appstore_tracker.storage import decimal_text, sorted_by_amount
from appstore_tracker.storage.amount import Amount
from appstore_tracker.storage.database import Database, resolve_url
from appstore_tracker.storage.repositories import ItemData, Repositories, SnapshotData
from db_factory import APP, NOW, PARSER_VERSION, TODAY, URL, catalog, go, seed


def sample_batch(**changes: object) -> RateBatch:
    quotes = {"JPY": Rate("JPY", Decimal("20"), TODAY)}
    return RateBatch("test", "CNY", NOW, rates=quotes, **changes)  # type: ignore[arg-type]


def snapshot(**fields: object) -> SnapshotData:
    base = {
        "position": 0,
        "local_name": "Remove Ads",
        "raw_price": "$1.99",
        "parse_status": "OK",
        "parser_version": PARSER_VERSION,
        "collected_at": NOW,
        "amount": Decimal("1.99"),
        "currency": "USD",
    }
    return SnapshotData(**{**base, **fields})  # type: ignore[arg-type]


class TestPragmas:
    def test_connection_settings_are_applied(self, tmp_path) -> None:
        async def scenario(db) -> None:
            assert await db.scalar("PRAGMA foreign_keys") == 1
            assert await db.scalar("PRAGMA journal_mode") == "wal"
            assert await db.scalar("PRAGMA busy_timeout") == 5000

        go(tmp_path, scenario)

    def test_busy_timeout_is_configurable(self, tmp_path) -> None:
        async def scenario(db) -> None:
            assert await db.scalar("PRAGMA busy_timeout") == 1234

        go(tmp_path, scenario, busy_timeout_ms=1234)


def test_writes_take_the_lock_when_the_transaction_begins(tmp_path) -> None:
    async def scenario(db) -> None:
        async with db.transaction() as session:
            await session.execute(text("SELECT COUNT(*) FROM apps"))  # 事务已经开始，持有写锁
            outsider = sqlite3.connect(tmp_path / "test.db", timeout=0.2)
            try:
                with pytest.raises(sqlite3.OperationalError, match="locked"):
                    outsider.execute("BEGIN IMMEDIATE")
            finally:
                outsider.close()

    go(tmp_path, scenario)


def test_read_only_queries_do_not_take_the_write_lock(tmp_path) -> None:
    async def scenario(db) -> None:
        async with db.session() as session:
            await session.execute(text("SELECT COUNT(*) FROM apps"))  # 只读，不挡着别人写
            outsider = sqlite3.connect(tmp_path / "test.db", timeout=0.2)
            try:
                outsider.execute("BEGIN IMMEDIATE")
                outsider.rollback()
            finally:
                outsider.close()

    go(tmp_path, scenario)


def test_write_transactions_queue_in_the_order_they_arrive(tmp_path) -> None:
    async def scenario(db) -> None:
        order: list[int] = []

        async def write(index: int) -> None:
            async with db.transaction() as session:
                order.append(index)
                await session.execute(text("SELECT 1"))

        await asyncio.gather(*(write(index) for index in range(12)))

        assert order == list(range(12))

    go(tmp_path, scenario)


class TestDatabaseAddress:
    """配置里的数据库地址可以是文件路径，也可以是 sqlite 的地址。"""

    def test_a_relative_path_is_resolved_against_the_working_directory(self, tmp_path) -> None:
        url = resolve_url("data/appstore.db", cwd=tmp_path)

        assert url == f"sqlite+aiosqlite:///{(tmp_path / 'data' / 'appstore.db').as_posix()}"

    def test_an_absolute_path_is_kept(self, tmp_path) -> None:
        url = resolve_url(str(tmp_path / "appstore.db"))

        assert url.startswith("sqlite+aiosqlite:///") and url.endswith("/appstore.db")

    def test_sqlite_addresses_are_normalised(self, tmp_path) -> None:
        prefix = "sqlite+aiosqlite:///"

        assert resolve_url("sqlite:///data/x.db", cwd=tmp_path) == (
            f"{prefix}{(tmp_path / 'data' / 'x.db').as_posix()}"
        )
        assert resolve_url("sqlite+aiosqlite:///data/x.db", cwd=tmp_path) == (
            f"{prefix}{(tmp_path / 'data' / 'x.db').as_posix()}"
        )
        windows = resolve_url(f"sqlite:///{tmp_path.as_posix()}/x.db")
        assert windows == f"{prefix}{(tmp_path / 'x.db').as_posix()}"
        # 容器里的绝对路径原样保留，不按当前系统解析
        assert resolve_url("sqlite:////app/data/appstore.db") == (
            "sqlite+aiosqlite:////app/data/appstore.db"
        )

    def test_other_schemes_are_rejected(self) -> None:
        with pytest.raises(ValueError, match="只支持 SQLite"):
            resolve_url("postgresql://localhost/app")

    def test_settings_build_a_database_from_a_plain_path(self, tmp_path) -> None:
        database = Database.from_settings(Settings(storage={"database": str(tmp_path / "p.db")}))

        assert database.url == f"sqlite+aiosqlite:///{(tmp_path / 'p.db').as_posix()}"


class TestAmount:
    @pytest.mark.parametrize(
        "value",
        ["19.90", "0.15", "1499.99", "14000", "0.000001", "12345678901234567890.12", "-3.5"],
    )
    def test_round_trip_is_lossless(self, tmp_path, value: str) -> None:
        amount = Decimal(value)
        batch = RateBatch("test", "CNY", NOW, rates={"JPY": Rate("JPY", amount, TODAY)})

        async def scenario(db) -> None:
            repo = Repositories(db)
            loaded = await repo.fx.load(await repo.fx.save(batch))

            assert loaded.rates["JPY"].rate == amount
            assert str(loaded.rates["JPY"].rate) == value  # 位数也不变

        go(tmp_path, scenario)

    def test_stored_as_plain_decimal_text(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            batch_id = await repo.fx.save(sample_batch())
            stored = await db.scalar(
                "SELECT rate FROM exchange_rates WHERE batch_id = :id", {"id": batch_id}
            )

            assert stored == "20"
            assert decimal_text(Decimal("1E+2")) == "100"
            assert decimal_text(Decimal("2.5E-3")) == "0.0025"

        go(tmp_path, scenario)

    def test_float_and_non_finite_values_are_rejected(self) -> None:
        with pytest.raises(TypeError):
            Amount().process_bind_param(0.1, None)  # type: ignore[arg-type]
        for bad in ("NaN", "Infinity", "-Infinity"):
            with pytest.raises(ValueError):
                decimal_text(Decimal(bad))

    def test_sorting_uses_numeric_order(self) -> None:
        amounts = [Decimal("100"), Decimal("99.5"), Decimal("9.25")]

        assert sorted(str(a) for a in amounts) == ["100", "9.25", "99.5"]  # 文本字典序
        assert sorted_by_amount(amounts) == [Decimal("9.25"), Decimal("99.5"), Decimal(100)]

    def test_datetimes_keep_the_utc_zone(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            loaded = await repo.fx.load(await repo.fx.save(sample_batch()))

            assert loaded.fetched_at == NOW
            assert loaded.fetched_at.tzinfo is not None

        go(tmp_path, scenario)


class TestConstraints:
    def test_foreign_keys_are_enforced(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            await repo.storefronts.sync(catalog())
            with pytest.raises(IntegrityError):  # 任务不存在
                await repo.results.add("task_missing", "us")
            with pytest.raises(IntegrityError):  # 地区不在清单里
                await repo.results.add("task_missing", "zz")

        go(tmp_path, scenario)

    def test_one_result_per_region(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            task, _ = await seed(repo)
            await repo.results.add(task.id, "jp")
            with pytest.raises(IntegrityError):
                await repo.results.add(task.id, "jp")

        go(tmp_path, scenario)

    def test_one_rate_per_currency(self, tmp_path) -> None:
        async def scenario(db) -> None:
            async with db.transaction() as session:
                session.add(
                    FxBatch(
                        id="fx_1",
                        provider="t",
                        base_currency="CNY",
                        fetched_at=NOW,
                        stale=False,
                        missing={},
                    )
                )
                await session.flush()
                session.add(
                    ExchangeRate(
                        id="r1",
                        batch_id="fx_1",
                        quote_currency="JPY",
                        rate=Decimal(20),
                        rate_date=TODAY,
                        stale=False,
                    )
                )
            with pytest.raises(IntegrityError):
                async with db.transaction() as session:
                    session.add(
                        ExchangeRate(
                            id="r2",
                            batch_id="fx_1",
                            quote_currency="JPY",
                            rate=Decimal(21),
                            rate_date=TODAY,
                            stale=False,
                        )
                    )

        go(tmp_path, scenario)

    def test_apple_product_id_is_unique_only_when_present(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            await seed(repo)
            await repo.products.upsert(
                APP, "apple:coin", canonical_name="Coin", apple_product_id="coin"
            )
            with pytest.raises(IntegrityError):
                await repo.products.upsert(
                    APP, "name:coin", canonical_name="Coin", apple_product_id="coin"
                )
            # 都没有商品 ID 的商品不受限制
            await repo.products.upsert(APP, "name:first", canonical_name="First")
            await repo.products.upsert(APP, "name:second", canonical_name="Second")

            assert len(await repo.products.list_for_app(APP)) == 3

        go(tmp_path, scenario)


class TestImmutable:
    @pytest.mark.parametrize(
        ("sql", "setup"),
        [
            ("UPDATE price_snapshots SET local_name = 'x'", "snapshot"),
            ("UPDATE price_snapshots SET amount = '0'", "snapshot"),
            ("UPDATE exchange_rates SET rate = '1'", "fx"),
            ("UPDATE fx_batches SET provider = 'x'", "fx"),
            ("UPDATE comparison_versions SET provisional = 1", "comparison"),
            ("UPDATE comparison_items SET converted_price = '1'", "comparison"),
        ],
    )
    def test_stored_facts_cannot_be_changed(self, tmp_path, sql: str, setup: str) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            task, result = await seed(repo)
            if setup == "snapshot":
                await repo.snapshots.add(result.id, [snapshot()])
            if setup in ("fx", "comparison"):
                batch_id = await repo.fx.save(sample_batch())
            if setup == "comparison":
                kept = (await repo.snapshots.add(result.id, [snapshot()]))[0]
                await repo.comparisons.save(
                    task.id,
                    [ItemData(snapshot_id=kept.id, price_status="VALID")],
                    fx_batch_id=batch_id,
                    mapping_version=1,
                    target_currency="CNY",
                )
            with pytest.raises(IntegrityError):
                await db.execute(sql)

        go(tmp_path, scenario)

    def test_result_progress_can_be_updated_before_the_terminal_state(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            task, _ = await seed(repo)
            result = await repo.results.add(task.id, "jp")

            updated = await repo.results.update(result.id, status="FETCHING", attempts=1)

            assert (updated.status, updated.attempts) == ("FETCHING", 1)  # type: ignore[union-attr]

        go(tmp_path, scenario)

    @pytest.mark.parametrize(
        "change",
        [
            {"status": "FAILED"},
            {"source_url": "https://example.com/"},
            {"fetched_at": NOW + timedelta(hours=1)},
            {"error_code": "X"},
            {"cache_source_id": "crawl_other"},
        ],
    )
    def test_terminal_result_facts_are_frozen(self, tmp_path, change: dict) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            _, result = await seed(repo)  # 美区记录一写入就是终态 SUCCESS
            with pytest.raises(IntegrityError):
                await repo.results.update(result.id, **change)

        go(tmp_path, scenario)

    def test_operational_fields_stay_maintainable(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            _, result = await seed(repo)
            later = NOW + timedelta(hours=6)

            updated = await repo.results.update(
                result.id, next_retry_at=later, cache_expires_at=later, retryable=True
            )

            assert updated.cache_expires_at == later  # type: ignore[union-attr]
            assert updated.status == "SUCCESS"

        go(tmp_path, scenario)

    @pytest.mark.parametrize("status", sorted(REGION_TERMINAL_STATUSES))
    def test_every_terminal_status_freezes_the_facts(self, tmp_path, status) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            task, _ = await seed(repo)
            result = await repo.results.add(task.id, "jp", status=status.value)
            with pytest.raises(IntegrityError):
                await repo.results.update(result.id, status="SUCCESS", source_url=URL.format("jp"))

        go(tmp_path, scenario)


class TestCacheReference:
    def test_cache_hit_references_the_old_result_without_new_snapshots(self, tmp_path) -> None:
        from appstore_tracker.storage.repositories import origin_id

        async def scenario(db) -> None:
            repo = Repositories(db)
            first, source = await seed(repo)
            await repo.snapshots.add(source.id, [snapshot()])
            second = await repo.tasks.create(APP, requested_regions=["us"], target_currency="CNY")

            copy = await repo.results.reuse_cache(second.id, "us", source, cache_expires_at=NOW)

            assert copy.cache_source_id == source.id
            assert copy.fetched_at == source.fetched_at  # 展示实际采集时间
            assert copy.status == source.status
            assert await repo.snapshots.count() == 1  # 没有制造新的历史价格点
            assert origin_id(copy) == source.id
            assert len(await repo.snapshots.for_result(origin_id(copy))) == 1
            assert await repo.snapshots.for_result(copy.id) == []

        go(tmp_path, scenario)


class TestFirstMatch:
    def test_first_match_is_filled_once(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            _, result = await seed(repo)
            product = await repo.products.upsert(
                APP, "name:remove ads", canonical_name="Remove Ads"
            )
            kept = (await repo.snapshots.add(result.id, [snapshot()]))[0]
            assert kept.match_status == "PENDING"  # 刚写入时还没有匹配

            first = await repo.snapshots.record_first_match(
                {kept.id: (product.id, None), "snap_missing": ("prod_x", None)}
            )

            assert first == 1
            filled = await repo.snapshots.get(kept.id)
            assert (filled.match_status, filled.product_id) == ("MATCHED", product.id)
            # 第二次回填不生效，快照保持第一次匹配的结论
            assert await repo.snapshots.record_first_match({kept.id: (None, "同名不同价")}) == 0
            assert (await repo.snapshots.get(kept.id)).match_status == "MATCHED"

        go(tmp_path, scenario)

    def test_unmatched_conclusion_keeps_the_reason(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            _, result = await seed(repo)
            kept = (await repo.snapshots.add(result.id, [snapshot()]))[0]

            await repo.snapshots.record_first_match({kept.id: (None, "同名不同价")})

            filled = await repo.snapshots.get(kept.id)
            assert (filled.match_status, filled.unmatched_reason) == ("UNMATCHED", "同名不同价")

        go(tmp_path, scenario)

    def test_facts_cannot_change_while_filling(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            _, result = await seed(repo)
            kept = (await repo.snapshots.add(result.id, [snapshot()]))[0]
            with sqlite3.connect(tmp_path / "test.db") as conn:
                with pytest.raises(sqlite3.IntegrityError, match="只允许回填一次"):
                    conn.execute(
                        "UPDATE price_snapshots SET match_status = 'MATCHED', "
                        "amount = '9' WHERE id = ?",
                        (kept.id,),
                    )
            assert (await repo.snapshots.get(kept.id)).amount == Decimal("1.99")

        go(tmp_path, scenario)
