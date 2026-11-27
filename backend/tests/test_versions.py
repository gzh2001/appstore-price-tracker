"""比价版本的建立：换算与重新归并都不访问 Apple，也不改动已有的快照与版本。"""

from decimal import Decimal

import pytest

from appstore_tracker.domain import MatchMethod, PriceStatus
from appstore_tracker.matching import EMPTY_GROUPS, SINGLETON_REASON, attach_to_product, member
from appstore_tracker.service.results import ResultNotReady, load_latest
from appstore_tracker.service.versions import convert, publish, recompare
from db_factory import APP
from executor_factory import Harness, scenario
from page_factory import fixture, with_names
from test_acceptance import REMOVE_ADS, entry_of
from test_results import product_with_key


def go(tmp_path, body, **options) -> None:
    scenario(tmp_path, body, **options)


class TestConvert:
    def test_a_new_currency_gives_an_independent_version(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)
            original = await load_latest(h.repo, stored)
            requests = h.apple.total()

            version, _ = await convert(h.repo, h.exchange, task=stored, target_currency="USD")

            assert h.apple.total() == requests  # 没有重新访问 Apple
            assert h.provider.calls[-1] == ("USD", ("GBP", "JPY"))  # 与基准货币相同的 USD 不请求
            assert (version.target_currency, version.id != original.version.id) == ("USD", True)
            assert version.fx_batch_id != original.version.fx_batch_id
            assert version.mapping_version == original.version.mapping_version
            assert (await h.repo.fx.load(version.fx_batch_id)).base_currency == "USD"

        go(tmp_path, body)

    def test_the_new_version_converts_and_the_old_one_stays_as_it_was(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)
            original = await load_latest(h.repo, stored)

            await convert(h.repo, h.exchange, task=stored, target_currency="USD")

            latest = await load_latest(h.repo, stored)  # 默认读到最新的版本
            assert latest.version.target_currency == "USD"
            comparison = latest.compare(product_with_key(latest, REMOVE_ADS))
            gb = entry_of(comparison, "gb")
            assert (gb.status, gb.rate, gb.rate_direction) == (
                PriceStatus.VALID,
                Decimal(10),
                "LOCAL_PER_TARGET",
            )
            assert gb.converted == gb.local_amount / 10
            assert entry_of(comparison, "gb").target_currency == "USD"
            old = await load_latest(h.repo, stored, original.version.id)
            assert old.compare_all() == original.compare_all()

        go(tmp_path, body)

    def test_rates_are_fetched_again_only_when_asked(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)
            calls = len(h.provider.calls)

            await convert(h.repo, h.exchange, task=stored, target_currency="USD")
            assert len(h.provider.calls) == calls + 1
            await convert(h.repo, h.exchange, task=stored, target_currency="USD")
            assert len(h.provider.calls) == calls + 1  # 汇率还在缓存里
            await convert(
                h.repo, h.exchange, task=stored, target_currency="USD", refresh_rates=True
            )
            assert len(h.provider.calls) == calls + 2

        go(tmp_path, body)

    def test_unmatched_items_are_kept_with_their_reasons(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)

            await convert(h.repo, h.exchange, task=stored, target_currency="USD")

            latest = await load_latest(h.repo, stored)
            (leftover, *_) = [entry for entry in latest.unmatched if entry.item.region == "jp"]
            assert (leftover.item.name, leftover.reason) == ("広告削除", SINGLETON_REASON)
            rows = await h.repo.comparisons.items(latest.version.id)
            unmatched_rows = [row for row in rows if row.product_id is None]
            assert [row.notes[0] for row in unmatched_rows] == [SINGLETON_REASON]

        go(tmp_path, body)

    def test_a_task_without_comparable_prices_cannot_be_converted(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.lookups[(APP, "au")] = 1
            task = await h.submit(["cn"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)

            with pytest.raises(ResultNotReady):
                await convert(h.repo, h.exchange, task=stored, target_currency="USD")

        go(tmp_path, body)


class TestRecompare:
    def test_current_groups_are_applied_without_touching_apple_or_rates(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)
            original = await load_latest(h.repo, stored)
            assert "jp" not in product_with_key(original, REMOVE_ADS).regions
            groups, _ = attach_to_product(EMPTY_GROUPS, [member("jp", "広告削除")], REMOVE_ADS)
            await h.repo.products.save_group_set(APP, groups)
            (requests, calls) = (h.apple.total(), len(h.provider.calls))

            version, _ = await recompare(h.repo, task=stored)

            assert (h.apple.total(), len(h.provider.calls)) == (requests, calls)
            assert version.mapping_version == 1
            assert version.fx_batch_id == original.version.fx_batch_id  # 汇率批次沿用
            assert version.id != original.version.id

        go(tmp_path, body)

    def test_the_new_version_matches_the_regrouped_item_and_the_old_one_is_unchanged(
        self, tmp_path
    ) -> None:
        async def body(h: Harness) -> None:
            h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)
            original = await load_latest(h.repo, stored)
            groups, _ = attach_to_product(EMPTY_GROUPS, [member("jp", "広告削除")], REMOVE_ADS)
            await h.repo.products.save_group_set(APP, groups)

            await recompare(h.repo, task=stored)

            latest = await load_latest(h.repo, stored)
            remove_ads = product_with_key(latest, REMOVE_ADS)
            assert remove_ads.method is MatchMethod.MANUAL_GROUP
            assert entry_of(latest.compare(remove_ads), "jp").status is PriceStatus.VALID
            old = await load_latest(h.repo, stored, original.version.id)
            assert old.compare_all() == original.compare_all()
            assert old.unmatched == original.unmatched

        go(tmp_path, body)

    def test_the_first_match_conclusion_on_the_snapshot_is_not_rewritten(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)
            groups, _ = attach_to_product(EMPTY_GROUPS, [member("jp", "広告削除")], REMOVE_ADS)
            await h.repo.products.save_group_set(APP, groups)

            await recompare(h.repo, task=stored)

            snapshots = await h.repo.snapshots.history(APP, country_code="jp")
            renamed = next(row for row in snapshots if row.local_name == "広告削除")
            assert (renamed.match_status, renamed.unmatched_reason) == (
                "UNMATCHED",
                SINGLETON_REASON,
            )

        go(tmp_path, body)

    def test_a_task_without_comparable_prices_cannot_be_recompared(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.lookups[(APP, "au")] = 1
            task = await h.submit(["cn"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)

            with pytest.raises(ResultNotReady):
                await recompare(h.repo, task=stored)

        go(tmp_path, body)


def test_publishing_without_comparable_prices_saves_nothing(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.lookups[(APP, "au")] = 1
        task = await h.submit(["cn"])
        await h.executor.run()
        stored = await h.repo.tasks.get(task.id)

        version, products = await publish(
            h.repo,
            h.exchange,
            app_id=APP,
            task_id=stored.id,
            results=await h.repo.results.list_for_task(stored.id),
            groups=EMPTY_GROUPS,
            target_currency="CNY",
        )

        assert (version, products) == (None, [])
        assert await h.repo.comparisons.list_for_task(stored.id) == []
        assert h.provider.calls == []

    go(tmp_path, body)
