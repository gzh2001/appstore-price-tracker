"""比价版本的建立与保存：任务收尾、换算、重新归并共用这一条落库路径。

一个版本把三样东西固定下来：用到的汇率批次、当时的归并结论、每个地区每条价格快照的
衍生结果。价格快照在版本第一次建立时回填一次首次匹配的结论，之后不再改动。
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace

from appstore_tracker.domain import PriceParseStatus, PriceStatus, RegionStatus, TaskStage
from appstore_tracker.exchange import ExchangeService, RateBatch
from appstore_tracker.matching import GroupSet, LocalItem, MatchResult, match_items
from appstore_tracker.models import ComparisonVersion, CrawlResult, CrawlTask
from appstore_tracker.pricing import Price
from appstore_tracker.service.comparison import (
    ProductComparison,
    RegionSnapshot,
    compare_product,
)
from appstore_tracker.service.results import SnapshotKey, load_latest
from appstore_tracker.storage.repositories import ItemData, Repositories, origin_id

StageHook = Callable[[str], Awaitable[None]]
"""版本建立过程中报告任务的阶段，例如改成“换算中”。"""

Published = tuple[ComparisonVersion | None, list[ProductComparison]]
"""保存好的版本（没有可比的价格时为 ``None``），以及保存时算出的比价结果。

比价结果是全部请求地区的条目，没有筛选也没有分页。
"""

_WITH_ENTRIES = frozenset({RegionStatus.SUCCESS, RegionStatus.PARTIAL_PARSE})


@dataclass
class Collected:
    """从一批采集记录的价格快照里收集到的待归并条目。"""

    items: list[LocalItem] = field(default_factory=list)
    snapshot_for: dict[SnapshotKey, str] = field(default_factory=dict)


async def collect(repo: Repositories, results: Sequence[CrawlResult]) -> Collected:
    """收集这些采集记录的价格快照。缓存命中的沿引用找到最初的那一条。"""
    region_of = {
        origin_id(result): result.country_code
        for result in results
        if RegionStatus(result.status) in _WITH_ENTRIES
    }
    collected = Collected()
    for origin, snapshots in (await repo.snapshots.for_results(list(region_of))).items():
        for snapshot in snapshots:
            price = Price(
                snapshot.raw_price,
                snapshot.amount,
                snapshot.currency,
                PriceParseStatus(snapshot.parse_status),
            )
            entry = LocalItem(
                region_of[origin], snapshot.local_name, price, snapshot.apple_product_id
            )
            collected.items.append(entry)
            key = (entry.region, price.raw_text, entry.normalized_name)
            collected.snapshot_for.setdefault(key, snapshot.id)
    return collected


def regions_of(results: Sequence[CrawlResult]) -> dict[str, RegionSnapshot]:
    """每个请求地区的状态与溯源信息。"""
    return {
        result.country_code: RegionSnapshot(
            result.country_code,
            RegionStatus(result.status),
            result.source_url,
            result.fetched_at,
        )
        for result in results
    }


async def publish(
    repo: Repositories,
    exchange: ExchangeService,
    *,
    app_id: str,
    task_id: str,
    results: Sequence[CrawlResult],
    groups: GroupSet,
    target_currency: str,
    on_stage: StageHook | None = None,
) -> Published:
    """任务收尾：用这批采集记录归并、比价并保存成一个新的版本。

    没有可比的价格时什么都不保存，版本号为 ``None``。
    """
    collected = await collect(repo, results)
    if not collected.items:
        return None, []
    match = match_items(collected.items, groups)
    currencies = {item.price.currency for item in collected.items if item.price.currency}
    rates = await exchange.get_rates(target_currency, currencies)
    published = await persist(
        repo,
        app_id=app_id,
        task_id=task_id,
        match=match,
        regions=regions_of(results),
        snapshot_for=collected.snapshot_for,
        rates=rates,
        mapping_version=groups.version,
        target_currency=target_currency,
        on_stage=on_stage,
    )
    return published


async def convert(
    repo: Repositories,
    exchange: ExchangeService,
    *,
    task: CrawlTask,
    target_currency: str,
    refresh_rates: bool = False,
) -> Published:
    """换算：沿用原版本的归并结论，只换成新的目标货币与汇率批次。

    不访问 Apple，也不重新归并；汇率是否重新获取由 ``refresh_rates`` 决定。
    """
    bundle = await load_latest(repo, task)
    currencies = {item.price.currency for product in bundle.products for item in product.items} - {
        None
    }
    rates = await exchange.get_rates(target_currency, currencies, refresh=refresh_rates)
    return await persist(
        repo,
        app_id=task.app_id,
        task_id=task.id,
        match=MatchResult(bundle.products, bundle.unmatched, bundle.version.mapping_version),
        regions=bundle.regions,
        snapshot_for=bundle.snapshot_for,
        rates=rates,
        mapping_version=bundle.version.mapping_version,
        target_currency=rates.base_currency,
        first_match=False,
    )


async def recompare(repo: Repositories, *, task: CrawlTask) -> Published:
    """重新归并：用任务已有的价格与当前的人工分组再归并一次，建立新的版本。

    不访问 Apple；目标货币不变，汇率批次也沿用原版本的。
    """
    bundle = await load_latest(repo, task)
    groups = await repo.products.load_group_set(task.app_id)
    items = [item for product in bundle.products for item in product.items]
    items.extend(entry.item for entry in bundle.unmatched)
    return await persist(
        repo,
        app_id=task.app_id,
        task_id=task.id,
        match=match_items(items, groups),
        regions=bundle.regions,
        snapshot_for=bundle.snapshot_for,
        rates=bundle.rates,
        mapping_version=groups.version,
        target_currency=bundle.version.target_currency,
        first_match=False,
        fx_batch_id=bundle.version.fx_batch_id,
    )


async def persist(
    repo: Repositories,
    *,
    app_id: str,
    task_id: str,
    match: MatchResult,
    regions: Mapping[str, RegionSnapshot],
    snapshot_for: Mapping[SnapshotKey, str],
    rates: RateBatch,
    mapping_version: int,
    target_currency: str,
    on_stage: StageHook | None = None,
    first_match: bool = True,
    fx_batch_id: str | None = None,
) -> Published:
    """保存一个比价版本：登记标准商品、按需回填首次匹配、保存汇率批次与比价条目。

    ``first_match`` 为真时把归并结论回填到还没有匹配结论的价格快照上。换算与重新归并
    调用时它为假：那些快照早在第一个版本建立时就回填过了。给了 ``fx_batch_id`` 就沿用
    那个已经保存的汇率批次，不再另存一份。
    """
    conclusions: dict[str, tuple[str | None, str | None]] = {}
    item_snapshot: dict[tuple[str, str], str] = {}
    product_ids: dict[str, str] = {}
    for product in match.products:
        key = product.product_key
        apple_id = key[len("apple:") :] if key.startswith("apple:") else None
        row = await repo.products.upsert(
            app_id, key, canonical_name=product.display_name, apple_product_id=apple_id
        )
        product_ids[key] = row.id
        for item in product.items:
            snapshot_id = snapshot_for.get((item.region, item.price.raw_text, item.normalized_name))
            if snapshot_id is not None:
                conclusions[snapshot_id] = (row.id, None)
                item_snapshot.setdefault((key, item.region), snapshot_id)
    unmatched_rows: list[tuple[str, str, tuple[str, ...]]] = []
    for entry in match.unmatched:
        leftover = entry.item
        snapshot_id = snapshot_for.get(
            (leftover.region, leftover.price.raw_text, leftover.normalized_name)
        )
        if snapshot_id is not None:
            conclusions[snapshot_id] = (None, entry.reason)
            hints = tuple(candidate.display_name for candidate in entry.candidates)
            unmatched_rows.append((snapshot_id, entry.reason, hints))
    if first_match:
        await repo.snapshots.record_first_match(conclusions)

    if on_stage is not None:
        await on_stage(TaskStage.CONVERTING.value)
    compared = [
        compare_product(product, match.unmatched, regions, rates) for product in match.products
    ]
    data: list[ItemData] = []
    for product, comparison in zip(match.products, compared, strict=True):
        for entry in comparison.entries:
            snapshot_id = item_snapshot.get((product.product_key, entry.region))
            if snapshot_id is not None:
                item = ItemData.from_entry(snapshot_id, entry)
                data.append(replace(item, product_id=product_ids[product.product_key]))
    for snapshot_id, reason, hints in unmatched_rows:
        data.append(ItemData(snapshot_id, PriceStatus.UNMATCHED.value, notes=(reason, *hints)))
    version = await repo.comparisons.save(
        task_id,
        data,
        fx_batch_id=fx_batch_id if fx_batch_id is not None else await repo.fx.save(rates),
        mapping_version=mapping_version,
        target_currency=target_currency,
    )
    return version, compared
