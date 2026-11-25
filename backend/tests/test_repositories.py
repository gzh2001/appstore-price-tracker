"""仓储层：应用与地区快照、任务与幂等键、采集记录与价格快照、商品与人工分组、汇率与比价版本。"""

from dataclasses import replace
from datetime import timedelta
from decimal import Decimal

import pytest
from sqlalchemy.exc import IntegrityError

from appstore_tracker.domain import MatchMethod, PriceParseStatus, PriceStatus, RegionStatus
from appstore_tracker.exchange import Rate, RateBatch
from appstore_tracker.matching import (
    EMPTY_GROUPS,
    GroupError,
    GroupSet,
    ManualGroup,
    MatchedItem,
    add_members,
    attach_to_product,
    create_group,
    member,
)
from appstore_tracker.pricing import Price
from appstore_tracker.service import RegionPrice
from appstore_tracker.storage.repositories import ItemData, Repositories, SnapshotData, origin_id
from appstore_tracker.storefronts import Storefront
from db_factory import APP, NOW, PARSER_VERSION, TODAY, catalog, go, seed

NAME = MatchMethod.NORMALIZED_NAME
LATER = NOW + timedelta(hours=1)
OTHER_APP = "1094591345"


def snapshot(
    position: int,
    name: str,
    raw_price: str,
    amount: str | None,
    currency: str | None,
    **fields: object,
) -> SnapshotData:
    """一条价格快照；``amount`` 为 ``None`` 表示价格解析不出来。"""
    base: dict[str, object] = {
        "position": position,
        "local_name": name,
        "raw_price": raw_price,
        "parse_status": "OK" if amount is not None else "AMOUNT_UNPARSED",
        "parser_version": PARSER_VERSION,
        "collected_at": NOW,
        "amount": Decimal(amount) if amount is not None else None,
        "currency": currency,
    }
    return SnapshotData(**{**base, **fields})


def batch(rates: dict[str, str], **changes: object) -> RateBatch:
    quotes = {code: Rate(code, Decimal(rate), TODAY) for code, rate in rates.items()}
    return RateBatch("test", "CNY", NOW, rates=quotes, **changes)  # type: ignore[arg-type]


class TestAppsAndStorefronts:
    def test_app_upsert_get_and_partial_update(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)

            first = await repo.apps.upsert(APP, name="Juno: New Origins", developer="Jundroo")
            await repo.apps.upsert(APP, icon_url="https://example.com/icon.png")
            app = await repo.apps.get(APP)

            assert first.name == "Juno: New Origins"
            assert (app.name, app.developer, app.icon_url) == (
                "Juno: New Origins",
                "Jundroo",
                "https://example.com/icon.png",
            )
            assert app.updated_at.tzinfo is not None
            assert await repo.apps.get("0000000000") is None

        go(tmp_path, scenario)

    def test_storefronts_sync_from_the_catalog(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)

            synced = await repo.storefronts.sync(catalog())
            rows = {row.country_code: row for row in await repo.storefronts.list()}

            assert synced == len(catalog().storefronts) == len(rows)
            assert rows["us"].default_currency == "USD"
            assert rows["ua"].default_currency == "USD"
            assert rows["tw"].enabled is True

        go(tmp_path, scenario)

    def test_sync_updates_changes_and_keeps_regions_removed_from_the_file(self, tmp_path) -> None:
        original = catalog()
        us = next(s for s in original.storefronts if s.country_code == "us")
        singapore = Storefront(
            country_code="sg",
            name_zh="新加坡",
            name_en="Singapore",
            default_currency="SGD",
            locale="en_SG",
            enabled=True,
            group="asia_pacific",
            verified_at=us.verified_at,
        )
        changed = replace(
            original,
            storefronts=(
                *[s for s in original.storefronts if s.country_code not in ("us", "pk")],
                replace(us, name_zh="美国（改）"),
                singapore,
            ),
        )

        async def scenario(db) -> None:
            repo = Repositories(db)
            await repo.storefronts.sync(original)

            await repo.storefronts.sync(changed)
            rows = {row.country_code: row for row in await repo.storefronts.list()}

            assert rows["us"].name_zh == "美国（改）"
            assert rows["sg"].default_currency == "SGD"
            assert "pk" in rows  # 历史记录还可能引用它，不删
            unchanged = next(s for s in original.storefronts if s.country_code == "jp")
            assert rows["jp"].name_zh == unchanged.name_zh

        go(tmp_path, scenario)


class TestTasks:
    def test_create_get_and_update_progress(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            await seed(repo)
            task = await repo.tasks.create(
                APP, requested_regions=["us", "jp"], target_currency="CNY", created_at=NOW
            )

            assert task.status == "QUEUED"
            assert task.id.startswith("task_")
            assert (await repo.tasks.get(task.id)).requested_regions == ["us", "jp"]

            running = await repo.tasks.update(
                task.id, status="RUNNING", stage="FETCHING", started_at=LATER
            )

            assert (running.status, running.stage, running.started_at) == (  # type: ignore[union-attr]
                "RUNNING",
                "FETCHING",
                LATER,
            )
            assert await repo.tasks.update("task_missing", status="RUNNING") is None

        go(tmp_path, scenario)

    def test_same_idempotency_key_returns_the_same_task(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            await repo.apps.upsert(APP)

            first = await repo.tasks.create(
                APP, requested_regions=["us"], target_currency="CNY", idempotency_key="key-1"
            )
            second = await repo.tasks.create(
                APP, requested_regions=["jp"], target_currency="CNY", idempotency_key="key-1"
            )

            assert second.id == first.id  # 幂等提交拿到已有任务，不新建
            assert second.requested_regions == ["us"]
            assert len(await repo.tasks.list()) == 1

        go(tmp_path, scenario)

    def test_without_a_key_each_submission_creates_a_task(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            await repo.apps.upsert(APP)

            first = await repo.tasks.create(APP, requested_regions=["us"], target_currency="CNY")
            second = await repo.tasks.create(APP, requested_regions=["us"], target_currency="CNY")

            assert first.id != second.id
            assert len(await repo.tasks.list()) == 2

        go(tmp_path, scenario)

    def test_unrelated_integrity_errors_are_not_mistaken_for_idempotency(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            with pytest.raises(IntegrityError):  # 应用不存在，不是幂等键冲突
                await repo.tasks.create(
                    "0000000000",
                    requested_regions=["us"],
                    target_currency="CNY",
                    idempotency_key="k",
                )

        go(tmp_path, scenario)

    def test_list_filters_and_orders_newest_first(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            await repo.apps.upsert(APP)
            await repo.apps.upsert(OTHER_APP)
            for index, (app, status) in enumerate(
                [(APP, "SUCCEEDED"), (OTHER_APP, "FAILED"), (APP, "FAILED")]
            ):
                task = await repo.tasks.create(
                    app,
                    requested_regions=["us"],
                    target_currency="CNY",
                    created_at=NOW + timedelta(minutes=index),
                )
                await repo.tasks.update(task.id, status=status)

            everything = await repo.tasks.list()
            only_failed = await repo.tasks.list(status="FAILED")
            only_juno = await repo.tasks.list(app_id=APP, limit=1)

            assert [t.created_at for t in everything] == sorted(
                (t.created_at for t in everything), reverse=True
            )
            assert {t.status for t in only_failed} == {"FAILED"}
            assert len(only_juno) == 1 and only_juno[0].app_id == APP

        go(tmp_path, scenario)


class TestResultsAndSnapshots:
    def test_snapshots_keep_page_order_and_amounts(self, tmp_path) -> None:
        entries = [
            snapshot(0, "Engineer Bundle", "$0.99", "0.99", "USD"),
            snapshot(1, "Remove Ads", "Free", None, None),
            snapshot(2, "Career Bundle", "$4.99", "4.99", "USD", repeat_count=3),
        ]

        async def scenario(db) -> None:
            repo = Repositories(db)
            _, result = await seed(repo)

            await repo.snapshots.add(result.id, entries)
            rows = await repo.snapshots.for_result(result.id)

            assert [row.position for row in rows] == [0, 1, 2]
            assert [(r.local_name, r.raw_price, str(r.amount), r.currency) for r in rows] == [
                ("Engineer Bundle", "$0.99", "0.99", "USD"),
                ("Remove Ads", "Free", "None", None),
                ("Career Bundle", "$4.99", "4.99", "USD"),
            ]
            assert rows[2].repeat_count == 3
            assert rows[1].parse_status == "AMOUNT_UNPARSED"
            assert await repo.snapshots.count() == 3
            assert (await repo.snapshots.get(rows[0].id)).id == rows[0].id

        go(tmp_path, scenario)

    def test_snapshot_from_a_matched_item(self) -> None:
        price = Price("₺49,99", Decimal("49.99"), "TRY", PriceParseStatus.OK)
        item = MatchedItem("tr", "Engineer Bundle", "engineer bundle", price, None, repeat_count=2)

        data = SnapshotData.from_item(item, position=4, collected_at=NOW, product_id="prod_1")

        assert (data.position, data.raw_price, data.parse_status) == (4, "₺49,99", "OK")
        assert (data.amount, data.currency, data.repeat_count) == (Decimal("49.99"), "TRY", 2)
        assert (data.match_status, data.product_id) == ("MATCHED", "prod_1")
        unmatched = SnapshotData.from_item(
            item, position=0, collected_at=NOW, unmatched_reason="同名不同价"
        )
        assert (unmatched.match_status, unmatched.unmatched_reason) == ("UNMATCHED", "同名不同价")

    def test_for_results_groups_snapshots_by_result(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            task, us = await seed(repo)
            jp = await repo.results.add(task.id, "jp", status="SUCCESS", fetched_at=NOW)
            await repo.snapshots.add(us.id, [snapshot(0, "Remove Ads", "$1.99", "1.99", "USD")])
            await repo.snapshots.add(jp.id, [snapshot(0, "Remove Ads", "¥300", "300", "JPY")])

            grouped = await repo.snapshots.for_results([us.id, jp.id, "crawl_none"])

            assert set(grouped) == {us.id, jp.id}
            assert grouped[jp.id][0].currency == "JPY"
            assert await repo.snapshots.for_results([]) == {}

        go(tmp_path, scenario)

    def test_history_filters_by_product_region_and_time(self, tmp_path) -> None:
        older = NOW - timedelta(days=2)

        async def scenario(db) -> None:
            repo = Repositories(db)
            task, us = await seed(repo)
            product = await repo.products.upsert(
                APP, "name:remove ads", canonical_name="Remove Ads"
            )
            await repo.snapshots.add(
                us.id, [snapshot(0, "Remove Ads", "$1.99", "1.99", "USD", product_id=product.id)]
            )
            jp = await repo.results.add(task.id, "jp", status="SUCCESS", fetched_at=older)
            await repo.snapshots.add(
                jp.id,
                [
                    snapshot(
                        0,
                        "Remove Ads",
                        "¥300",
                        "300",
                        "JPY",
                        product_id=product.id,
                        collected_at=older,
                    )
                ],
            )

            everything = await repo.snapshots.history(APP)
            by_product = await repo.snapshots.history(APP, product_id=product.id)
            by_region = await repo.snapshots.history(APP, country_code="jp")
            recent = await repo.snapshots.history(APP, since=NOW - timedelta(hours=1))

            assert [s.currency for s in everything] == ["USD", "JPY"]  # 从新到旧
            assert len(by_product) == 2
            assert [s.currency for s in by_region] == ["JPY"]
            assert [s.currency for s in recent] == ["USD"]

        go(tmp_path, scenario)

    def test_find_cached_respects_time_parser_language_and_origin(self, tmp_path) -> None:
        hour = timedelta(hours=1)

        async def scenario(db) -> None:
            repo = Repositories(db)
            task, source = await seed(repo)  # 美区，SUCCESS，解析器版本 1，没有语言参数
            second = await repo.tasks.create(APP, requested_regions=["us"], target_currency="CNY")
            await repo.results.reuse_cache(second.id, "us", source)

            def find(app=APP, language=None, version=PARSER_VERSION, not_before=NOW - hour):
                return repo.results.find_cached(
                    app, "us", language=language, parser_version=version, not_before=not_before
                )

            found = await find()

            assert found.id == source.id  # 缓存副本不会被当成可复用的来源
            assert origin_id(found) == source.id  # type: ignore[arg-type]
            assert await find(app=OTHER_APP) is None  # 别的应用看不到
            assert await find(not_before=LATER) is None  # 过了有效期
            assert await find(version="999") is None  # 解析器版本不同
            assert await find(language="en") is None  # 语言策略不同

        go(tmp_path, scenario)

    def test_negative_cache_for_unavailable_regions(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            task, _ = await seed(repo)
            await repo.results.add(
                task.id,
                "cn",
                status=RegionStatus.UNAVAILABLE.value,
                fetched_at=NOW,
                cache_expires_at=NOW + timedelta(hours=6),
                evidence_type="ITUNES_LOOKUP",
            )

            found = await repo.results.find_unavailable(APP, "cn", now=NOW + timedelta(hours=1))

            assert found is not None and found.evidence_type == "ITUNES_LOOKUP"
            assert (
                await repo.results.find_unavailable(APP, "cn", now=NOW + timedelta(hours=7)) is None
            )
            assert await repo.results.find_unavailable(OTHER_APP, "cn", now=NOW) is None

        go(tmp_path, scenario)


class TestProductsAndGroups:
    async def prepare(self, db) -> Repositories:
        repo = Repositories(db)
        await repo.apps.upsert(APP)
        await repo.storefronts.sync(catalog())
        return repo

    def test_upsert_and_list_products(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = await self.prepare(db)

            await repo.products.upsert(APP, "name:remove ads", canonical_name="Remove Ads")
            await repo.products.upsert(
                APP, "apple:coin", canonical_name="Coin", apple_product_id="coin"
            )
            renamed = await repo.products.upsert(
                APP, "name:remove ads", canonical_name="Remove the ads"
            )

            assert renamed.canonical_name == "Remove the ads"
            assert [p.product_key for p in await repo.products.list_for_app(APP)] == [
                "apple:coin",
                "name:remove ads",
            ]
            coin = await repo.products.get_by_key(APP, "apple:coin")
            assert coin.apple_product_id == "coin"  # type: ignore[union-attr]

        go(tmp_path, scenario)

    def test_group_set_round_trip(self, tmp_path) -> None:
        groups, _ = create_group(
            EMPTY_GROUPS,
            [member("jp", "100 ポケコイン"), member("kr", "100 포켓코인")],
            label="100 coins",
            new_id=lambda: "group:coins",
        )
        groups, _ = attach_to_product(
            groups, [member("jp", "広告削除")], "name:remove ads", new_id=lambda: "group:ads"
        )
        groups = add_members(groups, "group:ads", [member("de", "Werbung entfernen")])

        async def scenario(db) -> None:
            repo = await self.prepare(db)

            await repo.products.save_group_set(APP, groups)
            loaded = await repo.products.load_group_set(APP)

            assert loaded == groups  # 成员、标签、指向的商品与版本号都一致
            assert (loaded.version, len(loaded.groups)) == (3, 2)
            assert loaded.owner(member("jp", "広告削除")).target == "name:remove ads"  # type: ignore[union-attr]

        go(tmp_path, scenario)

    def test_overlapping_memberships_are_rejected_and_nothing_is_saved(self, tmp_path) -> None:
        shared = member("us", "Remove Ads")
        overlapping = GroupSet(
            version=2,
            groups=(
                ManualGroup("group:a", (shared,), target="name:remove ads"),
                ManualGroup("group:b", (shared, member("jp", "広告削除"))),
            ),
        )

        async def scenario(db) -> None:
            repo = await self.prepare(db)
            valid, _ = create_group(EMPTY_GROUPS, [shared], new_id=lambda: "group:valid")
            await repo.products.save_group_set(APP, valid)

            with pytest.raises(GroupError):
                await repo.products.save_group_set(APP, overlapping)

            assert await repo.products.load_group_set(APP) == valid  # 原来的分组原样保留

        go(tmp_path, scenario)

    def test_empty_group_set_and_products_created_for_new_groups(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = await self.prepare(db)

            assert await repo.products.load_group_set(APP) == GroupSet()

            members = [member("us", "Remove Ads"), member("jp", "広告削除")]
            groups, group = create_group(EMPTY_GROUPS, members, label="去广告")
            await repo.products.save_group_set(APP, groups)
            products = {p.product_key: p for p in await repo.products.list_for_app(APP)}

            assert list(products) == [group.group_id]
            assert products[group.group_id].canonical_name == "去广告"

        go(tmp_path, scenario)

    def test_resaving_replaces_the_previous_groups(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = await self.prepare(db)
            groups, _ = create_group(
                EMPTY_GROUPS, [member("us", "Remove Ads")], new_id=lambda: "group:old"
            )
            await repo.products.save_group_set(APP, groups)
            replacement, _ = create_group(
                GroupSet(), [member("jp", "広告削除")], new_id=lambda: "group:new"
            )

            await repo.products.save_group_set(APP, replacement)

            loaded = await repo.products.load_group_set(APP)
            assert [g.group_id for g in loaded.groups] == ["group:new"]


class TestFxAndComparisons:
    def test_fx_batch_round_trip(self, tmp_path) -> None:
        original = RateBatch(
            "frankfurter",
            "CNY",
            NOW,
            rates={
                "JPY": Rate("JPY", Decimal("20"), TODAY),
                "UAH": Rate("UAH", Decimal("5.5"), TODAY - timedelta(days=1)),
                "USD": Rate("USD", Decimal("0.15"), TODAY - timedelta(days=5), stale=True),
            },
            missing={"TRY": "提供方没有返回该货币的汇率"},
        )

        async def scenario(db) -> None:
            repo = Repositories(db)

            loaded = await repo.fx.load(await repo.fx.save(original))

            assert loaded == original  # 方向、日期、过期标记与缺失原因都在
            assert loaded.mixed_dates  # type: ignore[union-attr]
            assert await repo.fx.load("fx_missing") is None

        go(tmp_path, scenario)

    def test_failed_batch_and_latest_successful_batch(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            failure = RateBatch(
                "frankfurter",
                "CNY",
                LATER,
                rates={},
                missing={"USD": "汇率提供方返回 HTTP 500"},
                error="汇率提供方返回 HTTP 500",
            )
            await repo.fx.save(failure)
            await repo.fx.save(batch({"USD": "0.14"}))
            await repo.fx.save(
                RateBatch("other", "CNY", LATER, rates={"USD": Rate("USD", Decimal("0.2"), TODAY)})
            )

            loaded = await repo.fx.load(await repo.fx.save(failure))

            assert (loaded.error, loaded.missing) == (
                "汇率提供方返回 HTTP 500",
                {"USD": "汇率提供方返回 HTTP 500"},
            )
            assert (
                await repo.fx.latest("CNY", provider="test")
            ).fetched_at == NOW  # 失败的批次不算
            assert (
                await repo.fx.latest("CNY")
            ).provider == "other"  # 不指定提供方时取最新的成功批次
            assert await repo.fx.latest("USD") is None

        go(tmp_path, scenario)

    def test_comparison_round_trip(self, tmp_path) -> None:
        async def scenario(db) -> None:
            repo = Repositories(db)
            task, result = await seed(repo)
            kept = (
                await repo.snapshots.add(
                    result.id, [snapshot(0, "Remove Ads", "$1.99", "1.99", "USD")]
                )
            )[0]
            fx_id = await repo.fx.save(batch({"USD": "0.14"}))
            product = await repo.products.upsert(
                APP, "name:remove ads", canonical_name="Remove Ads"
            )
            items = [
                ItemData(
                    kept.id,
                    "VALID",
                    product_id=product.id,
                    converted_price=Decimal("14.21"),
                    match_method=NAME.value,
                    fx_status="AVAILABLE",
                    notes=("提示",),
                )
            ]

            version = await repo.comparisons.save(
                task.id,
                items,
                fx_batch_id=fx_id,
                mapping_version=3,
                target_currency="CNY",
                created_at=LATER,
            )
            stored = await repo.comparisons.items(version.id)

            loaded = await repo.comparisons.get(version.id)
            assert (loaded.task_id, loaded.fx_batch_id, loaded.mapping_version) == (  # type: ignore[union-attr]
                task.id,
                fx_id,
                3,
            )
            assert (loaded.target_currency, loaded.provisional) == ("CNY", False)  # type: ignore[union-attr]
            assert [v.id for v in await repo.comparisons.list_for_task(task.id)] == [version.id]
            assert [
                (i.snapshot_id, i.price_status, i.converted_price, i.notes) for i in stored
            ] == [(kept.id, "VALID", Decimal("14.21"), ["提示"])]

        go(tmp_path, scenario)

    def test_item_from_a_region_entry(self) -> None:
        valid = RegionPrice(
            "us",
            PriceStatus.VALID,
            "CNY",
            local_currency="USD",
            converted=Decimal("14.21"),
            method=NAME,
        )
        missing = RegionPrice("jp", PriceStatus.FX_UNAVAILABLE, "CNY", local_currency="JPY")
        same = RegionPrice(
            "cn", PriceStatus.VALID, "CNY", local_currency="CNY", converted=Decimal("6.5")
        )

        assert ItemData.from_entry("s1", valid) == ItemData(
            "s1",
            "VALID",
            converted_price=Decimal("14.21"),
            match_method="NORMALIZED_NAME",
            fx_status="AVAILABLE",
        )
        assert ItemData.from_entry("s2", missing).fx_status == "FX_UNAVAILABLE"
        assert ItemData.from_entry("s3", same).fx_status is None  # 同币种不需要汇率
