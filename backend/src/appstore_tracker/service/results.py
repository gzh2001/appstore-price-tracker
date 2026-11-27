"""比价结果的读取装配：把固定的比价版本还原成纯计算的输入。

接口、换算与重新归并都从这里读。这里不做归并，也不碰 Apple：商品与未匹配清单来自版本里
固定的比价条目，地区状态来自任务自己的地区记录。所以读出来的结论与落库时一致，后来的
映射变化不影响旧版本。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from appstore_tracker.domain import MatchMethod, PriceParseStatus, RegionStatus
from appstore_tracker.exchange import RateBatch
from appstore_tracker.matching import Candidate, MatchedItem, Product, UnmatchedItem, normalize_name
from appstore_tracker.models import ComparisonVersion, CrawlResult, CrawlTask
from appstore_tracker.pricing import Price
from appstore_tracker.service.comparison import ProductComparison, RegionSnapshot, compare_product
from appstore_tracker.storage.repositories import Repositories, origin_id

SnapshotKey = tuple[str, str, str]
"""一条价格快照在归并里的位置：(地区, 原始价格文本, 标准化名称)。"""


class ResultNotReady(Exception):
    """任务还没有固定的比价版本（没有拿到可比的价格，或者还没结束）。"""


class ResultVersionNotFound(LookupError):
    """指定的比价版本不存在，或者不属于这个任务。"""


@dataclass(frozen=True)
class ComparisonBundle:
    """一个比价版本连同它的任务，已经还原成纯计算的输入。"""

    task: CrawlTask
    version: ComparisonVersion
    results: tuple[CrawlResult, ...]
    products: tuple[Product, ...]
    unmatched: tuple[UnmatchedItem, ...]
    regions: Mapping[str, RegionSnapshot]
    rates: RateBatch
    snapshot_for: Mapping[SnapshotKey, str]

    def compare(self, product: Product, **options: object) -> ProductComparison:
        """一个商品在全部请求地区的比价；筛选、排序、分页的规则都在纯计算里。"""
        return compare_product(product, self.unmatched, self.regions, self.rates, **options)

    def compare_all(self, **options: object) -> list[ProductComparison]:
        return [self.compare(product, **options) for product in self.products]


async def load_latest(
    repo: Repositories, task: CrawlTask, version_id: str | None = None
) -> ComparisonBundle:
    """读一个任务最新的比价版本；给了 ``version_id`` 就读那一个。"""
    if version_id is None:
        versions = await repo.comparisons.list_for_task(task.id)
        if not versions:
            raise ResultNotReady(f"任务 {task.id} 还没有比价结果")
        return await load_bundle(repo, task, versions[0])
    version = await repo.comparisons.get(version_id)
    if version is None or version.task_id != task.id:
        raise ResultVersionNotFound(f"比价版本 {version_id} 不存在")
    return await load_bundle(repo, task, version)


async def load_bundle(
    repo: Repositories, task: CrawlTask, version: ComparisonVersion
) -> ComparisonBundle:
    """把版本里的比价条目、价格快照与任务的地区记录还原成归并结果。"""
    results = tuple(await repo.results.list_for_task(task.id))
    items = await repo.comparisons.items(version.id)
    snapshots = await repo.snapshots.by_ids([item.snapshot_id for item in items])
    known = {product.id: product for product in await repo.products.list_for_app(task.app_id)}
    by_name = {product.canonical_name: product for product in known.values()}
    region_of = {origin_id(result): result.country_code for result in results}

    entries: dict[str, list[tuple[MatchedItem, MatchMethod, int]]] = {}
    unmatched: list[UnmatchedItem] = []
    snapshot_for: dict[SnapshotKey, str] = {}
    for item in items:
        snapshot = snapshots.get(item.snapshot_id)
        if snapshot is None:
            continue  # 快照只会追加，不会删除；这里只是防御
        region = region_of[snapshot.crawl_result_id]
        price = Price(
            snapshot.raw_price,
            snapshot.amount,
            snapshot.currency,
            PriceParseStatus(snapshot.parse_status),
        )
        entry = MatchedItem(
            region,
            snapshot.local_name,
            normalize_name(snapshot.local_name),
            price,
            snapshot.apple_product_id,
            snapshot.repeat_count,
        )
        snapshot_for.setdefault((region, price.raw_text, entry.normalized_name), snapshot.id)
        if item.product_id is None:
            hints = tuple(item.notes)
            # 候选在条目里只留了展示名，按展示名回查标准商品；相似度读不出来，记为未知
            candidates = tuple(
                Candidate(by_name[name].product_key, name, None)
                for name in hints[1:]
                if name in by_name
            )
            unmatched.append(UnmatchedItem(entry, hints[0] if hints else "", candidates))
        else:
            entries.setdefault(item.product_id, []).append(
                (entry, MatchMethod(item.match_method), snapshot.position)
            )

    products = []
    for product_id, members in entries.items():
        product = known.get(product_id)
        if product is None:
            continue
        # 同一地区可能有不止一个成员，按页面上的先后排定，与落库时取的是同一个
        members.sort(key=lambda member: (member[0].region, member[2]))
        products.append(
            Product(
                product_key=product.product_key,
                display_name=product.canonical_name,
                method=members[0][1],
                items=tuple(member for member, _, _ in members),
            )
        )
    products.sort(key=lambda product: product.product_key)

    rates = (
        await repo.fx.load(version.fx_batch_id)
        if version.fx_batch_id is not None
        else RateBatch("", version.target_currency, version.created_at)
    )
    return ComparisonBundle(
        task=task,
        version=version,
        results=results,
        products=tuple(products),
        unmatched=tuple(unmatched),
        regions={
            result.country_code: RegionSnapshot(
                result.country_code,
                RegionStatus(result.status),
                result.source_url,
                result.fetched_at,
            )
            for result in results
        },
        rates=rates,
        snapshot_for=snapshot_for,
    )
