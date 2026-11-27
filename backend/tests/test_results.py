"""比价结果的读取装配：从固定的比价条目还原出的结论必须与落库时一致。"""

import pytest

from appstore_tracker.domain import PriceStatus
from appstore_tracker.matching import (
    EMPTY_GROUPS,
    SINGLETON_REASON,
    Product,
    attach_to_product,
    member,
)
from appstore_tracker.service.results import (
    ComparisonBundle,
    ResultNotReady,
    ResultVersionNotFound,
    load_latest,
)
from db_factory import APP
from executor_factory import Harness, scenario
from page_factory import fixture, with_names
from test_acceptance import REMOVE_ADS, capture_comparisons, entry_of


def go(tmp_path, body, **options) -> None:
    scenario(tmp_path, body, **options)


def product_with_key(bundle: ComparisonBundle, product_key: str) -> Product:
    return next(product for product in bundle.products if product.product_key == product_key)


class TestFaithfulToWhatWasPersisted:
    def test_the_reader_rebuilds_exactly_what_the_executor_compared(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
            h.apple.serve(APP, ["us"], "bilibili_cn")  # 美区全是彼此独立的条目
            captured = capture_comparisons(h)

            task = await h.submit(["us", "gb", "jp", "kr", "cn"])
            await h.executor.run()

            bundle = await load_latest(h.repo, await h.repo.tasks.get(task.id))

            # 商品的先后取决于归并时的出现顺序；逐个商品比较，结论必须完全一致
            rebuilt = {product.product_key: product for product in bundle.compare_all()}
            original = {product.product_key: product for product in captured[task.id]}
            assert rebuilt == original
            assert (bundle.version.target_currency, bundle.version.mapping_version) == ("CNY", 0)
            keys = [product.product_key for product in bundle.products]
            assert keys == sorted(keys)
            assert SINGLETON_REASON in {entry.reason for entry in bundle.unmatched}
            assert {entry.item.region for entry in bundle.unmatched} == {"us", "jp"}

        go(tmp_path, body)

    def test_candidates_come_back_as_products(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.pages[(APP, "jp")] = with_names(
                fixture("juno_jp"), {"Remove Ads": "Remove Banner Ads"}
            )

            task = await h.submit(["us", "gb", "jp"])
            await h.executor.run()

            bundle = await load_latest(h.repo, await h.repo.tasks.get(task.id))

            (leftover, *_) = [entry for entry in bundle.unmatched if entry.item.region == "jp"]
            assert leftover.item.name == "Remove Banner Ads"
            assert [candidate.product_key for candidate in leftover.candidates] == [REMOVE_ADS]
            assert all(candidate.similarity is None for candidate in leftover.candidates)

        go(tmp_path, body)

    def test_regions_without_a_page_are_derived_from_their_records(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["cn", "gb", "jp"])
            await h.executor.run()

            bundle = await load_latest(h.repo, await h.repo.tasks.get(task.id))

            assert set(bundle.regions) == {"cn", "gb", "jp"}
            comparison = bundle.compare(product_with_key(bundle, REMOVE_ADS))
            assert entry_of(comparison, "cn").status is PriceStatus.APP_UNAVAILABLE
            assert entry_of(comparison, "cn").converted is None
            assert {
                entry.region for entry in comparison.entries if entry.converted is not None
            } == {
                "gb",
                "jp",
            }

        go(tmp_path, body)


class TestVersions:
    def test_latest_by_default_and_a_specific_version_on_request(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["gb", "jp"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)
            first = (await load_latest(h.repo, stored)).version

            await h.submit(["us", "gb"], target_currency="USD")
            await h.executor.run()  # 另一个任务，不影响上面那个任务的版本

            assert (await load_latest(h.repo, stored)).version.id == first.id
            assert (await load_latest(h.repo, stored, first.id)).version.id == first.id

        go(tmp_path, body)

    def test_a_version_of_another_task_is_not_found(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            first = await h.submit(["gb", "jp"])
            await h.executor.run()
            second = await h.submit(["us"])
            await h.executor.run()

            foreign = (await load_latest(h.repo, await h.repo.tasks.get(first.id))).version.id
            other = await h.repo.tasks.get(second.id)
            with pytest.raises(ResultVersionNotFound):
                await load_latest(h.repo, other, foreign)
            with pytest.raises(ResultVersionNotFound):
                await load_latest(h.repo, other, "cmp_missing")

        go(tmp_path, body)

    def test_a_task_without_comparable_prices_has_no_result_yet(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            h.apple.lookups[(APP, "au")] = 1  # 有佐证：国区确认不可用
            task = await h.submit(["cn"])
            await h.executor.run()
            stored = await h.repo.tasks.get(task.id)

            assert (stored.status, stored.result_status) == ("SUCCEEDED", "NO_COMPARABLE_PRICES")
            with pytest.raises(ResultNotReady):
                await load_latest(h.repo, stored)

        go(tmp_path, body)

    def test_a_queued_task_has_no_result_yet(self, tmp_path) -> None:
        async def body(h: Harness) -> None:
            task = await h.submit(["gb", "jp"])

            with pytest.raises(ResultNotReady):
                await load_latest(h.repo, await h.repo.tasks.get(task.id))

        go(tmp_path, body)


def test_later_mapping_changes_do_not_leak_into_an_old_version(tmp_path) -> None:
    async def body(h: Harness) -> None:
        h.apple.pages[(APP, "jp")] = with_names(fixture("juno_jp"), {"Remove Ads": "広告削除"})
        task = await h.submit(["gb", "jp"])
        await h.executor.run()
        stored = await h.repo.tasks.get(task.id)
        before = await load_latest(h.repo, stored)
        assert "jp" not in product_with_key(before, REMOVE_ADS).regions

        groups, _ = attach_to_product(EMPTY_GROUPS, [member("jp", "広告削除")], REMOVE_ADS)
        await h.repo.products.save_group_set(APP, groups)

        after = await load_latest(h.repo, stored)

        assert after.version.id == before.version.id
        assert after.version.mapping_version == 0  # 旧版本读出来不变
        assert after.compare_all() == before.compare_all()
