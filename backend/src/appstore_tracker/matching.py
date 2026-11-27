"""商品匹配（FR-06）：把各地区页面上名称各异的内购条目归并为标准商品。

归并是保守的，按“已验证的商品 ID → 人工分组 → 无冲突的标准化名称”三级进行；
归并不了的一律明确标为未匹配并给出原因，不靠猜测。相似名称只作候选提示。
人工分组与归并结果都是不可变对象，所以重新归并不会覆盖此前的结果。
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from uuid import uuid4

from appstore_tracker.domain import MatchMethod
from appstore_tracker.parser import PageParseResult
from appstore_tracker.pricing import Price, parse_price

CONFLICT_REASON = "同名不同价"
RESERVED_REASON = "与已有商品同名"
SINGLETON_REASON = "没有其他地区的同名条目"
CANDIDATE_SIMILARITY = 0.5
CANDIDATE_LIMIT = 3

_WORD = re.compile(r"[^\W_]+")
_REGION = re.compile(r"^[a-z]{2}$")


def normalize_name(name: str) -> str:
    """名称标准化：只做兼容归一、大小写折叠和空白归一，不删除任何内容。"""
    return " ".join(unicodedata.normalize("NFKC", name).casefold().split())


@dataclass(frozen=True)
class LocalItem:
    """某个地区页面上的一条内购，已经过价格标准化。"""

    region: str
    name: str
    price: Price
    product_id: str | None = None

    @property
    def normalized_name(self) -> str:
        return normalize_name(self.name)

    @property
    def key(self) -> MemberKey:
        return MemberKey(self.region.strip().lower(), self.normalized_name)


def items_from_page(
    page: PageParseResult, region: str, *, currencies: Sequence[str], default_currency: str | None
) -> list[LocalItem]:
    """把一个地区的解析结果变成待归并的条目，保持页面顺序。"""
    return [
        LocalItem(
            region=region,
            name=entry.name,
            price=parse_price(
                entry.price_text, currencies=currencies, default_currency=default_currency
            ),
            product_id=entry.product_id,
        )
        for entry in page.entries
    ]


# ---- 人工分组 ----


@dataclass(frozen=True, order=True)
class MemberKey:
    """人工分组的成员：地区加标准化名称。与名称归并使用同一套标准化。"""

    region: str
    name: str

    def __str__(self) -> str:
        return f"{self.region}/{self.name}"


def member(region: str, name: str) -> MemberKey:
    code = region.strip().lower()
    if not _REGION.fullmatch(code):
        raise ValueError(f"地区代码必须是两位字母：{region!r}")
    normalized = normalize_name(name)
    if not normalized:
        raise ValueError("成员名称不能为空")
    return MemberKey(code, normalized)


@dataclass(frozen=True)
class ManualGroup:
    """一组被用户认定是同一商品的条目。``target`` 非空表示并入已有的商品。"""

    group_id: str
    members: tuple[MemberKey, ...]
    label: str | None = None
    target: str | None = None

    @property
    def product_key(self) -> str:
        """这组条目归入的标准商品标识。"""
        return self.target if self.target is not None else self.group_id


@dataclass(frozen=True)
class GroupSet:
    """同一应用的人工分组集合。不可变，每次操作返回版本号加一的新集合。

    分组按标识升序排列，所以保存后重新读取的集合与保存前相等。
    """

    version: int = 0
    groups: tuple[ManualGroup, ...] = ()

    def owner(self, key: MemberKey) -> ManualGroup | None:
        """成员所属的分组；不属于任何分组时为 ``None``。"""
        return next((group for group in self.groups if key in group.members), None)


EMPTY_GROUPS = GroupSet()


class GroupError(ValueError):
    """人工分组操作被拒绝。"""


def _new_group_id() -> str:
    return "group:" + uuid4().hex[:12]


def create_group(
    groups: GroupSet,
    members: Iterable[MemberKey],
    *,
    label: str | None = None,
    new_id: Callable[[], str] = _new_group_id,
) -> tuple[GroupSet, ManualGroup]:
    """把若干条目归为一个新分组。"""
    keys = _dedupe(members)
    _ensure_free(groups, keys)
    group_id = _fresh_id(groups, new_id)
    group = ManualGroup(group_id, keys, label=label or None)
    return _rebuilt(groups, (*groups.groups, group)), group


def attach_to_product(
    groups: GroupSet,
    members: Iterable[MemberKey],
    target: str,
    *,
    new_id: Callable[[], str] = _new_group_id,
) -> tuple[GroupSet, ManualGroup]:
    """把若干条目并入已有商品，商品的标识保持不变。"""
    if not target.strip():
        raise GroupError("必须指明要并入的商品")
    keys = _dedupe(members)
    _ensure_free(groups, keys)
    group = ManualGroup(_fresh_id(groups, new_id), keys, target=target)
    return _rebuilt(groups, (*groups.groups, group)), group


def add_members(groups: GroupSet, group_id: str, members: Iterable[MemberKey]) -> GroupSet:
    """往已有分组里加成员。"""
    group = _find(groups, group_id)
    keys = [key for key in _dedupe(members) if key not in group.members]
    _ensure_free(groups, keys)
    updated = replace(group, members=tuple(sorted((*group.members, *keys))))
    return replace(
        groups,
        version=groups.version + 1,
        groups=tuple(updated if g is group else g for g in groups.groups),
    )


def remove_group(groups: GroupSet, group_id: str) -> GroupSet:
    """删除一个分组，条目回到自动归并。"""
    _find(groups, group_id)
    return replace(
        groups,
        version=groups.version + 1,
        groups=tuple(group for group in groups.groups if group.group_id != group_id),
    )


def _rebuilt(groups: GroupSet, members: Iterable[ManualGroup]) -> GroupSet:
    """加入新分组后的集合：版本号加一，分组按标识升序。"""
    return replace(
        groups,
        version=groups.version + 1,
        groups=tuple(sorted(members, key=lambda group: group.group_id)),
    )


def _dedupe(members: Iterable[MemberKey]) -> tuple[MemberKey, ...]:
    keys = tuple(dict.fromkeys(members))
    if not keys:
        raise GroupError("分组至少要有一个成员")
    return tuple(sorted(keys))


def _ensure_free(groups: GroupSet, keys: Sequence[MemberKey]) -> None:
    """一个条目只能属于一个分组；有任何冲突就整个操作不做。"""
    for key in keys:
        owner = groups.owner(key)
        if owner is not None:
            raise GroupError(f"条目 {key} 已属于分组 {owner.group_id}")


def _find(groups: GroupSet, group_id: str) -> ManualGroup:
    for group in groups.groups:
        if group.group_id == group_id:
            return group
    raise GroupError(f"分组不存在：{group_id}")


def _fresh_id(groups: GroupSet, new_id: Callable[[], str]) -> str:
    taken = {group.group_id for group in groups.groups}
    group_id = new_id()
    while group_id in taken:
        group_id = new_id()
    return group_id


# ---- 归并 ----


@dataclass(frozen=True)
class MatchedItem:
    """归并时的一个条目。名称与价格完全相同的重复条目已合并，次数记在 ``repeat_count``。"""

    region: str
    name: str
    normalized_name: str
    price: Price
    product_id: str | None
    repeat_count: int = 1

    @property
    def key(self) -> MemberKey:
        return MemberKey(self.region.strip().lower(), self.normalized_name)


@dataclass(frozen=True)
class Product:
    """一个标准商品：标识、展示名称、归并方法与各地区的条目。"""

    product_key: str
    display_name: str
    method: MatchMethod
    items: tuple[MatchedItem, ...]

    @property
    def regions(self) -> tuple[str, ...]:
        return tuple(item.region for item in self.items)


@dataclass(frozen=True)
class Candidate:
    """给未匹配条目的提示：可能是同一个商品。只用于提示，不改变归并结果。"""

    product_key: str
    display_name: str
    similarity: float | None = None  # 从固定的比价条目里读回时不知道相似度


@dataclass(frozen=True)
class UnmatchedItem:
    item: MatchedItem
    reason: str
    candidates: tuple[Candidate, ...] = ()


@dataclass(frozen=True)
class MatchResult:
    """一次归并的结果。不可变，分组变化后重新归并得到的是新的结果。"""

    products: tuple[Product, ...]
    unmatched: tuple[UnmatchedItem, ...]
    group_version: int = 0

    def product(self, product_key: str) -> Product | None:
        return next((p for p in self.products if p.product_key == product_key), None)


@dataclass
class _Draft:
    product_key: str
    method: MatchMethod
    items: list[MatchedItem]
    label: str | None = None


def match_items(items: Sequence[LocalItem], groups: GroupSet | None = None) -> MatchResult:
    """把同一应用在若干地区的条目归并为标准商品与未匹配清单。"""
    group_set = groups if groups is not None else EMPTY_GROUPS
    kept: list[MatchedItem] = []
    unmatched: list[UnmatchedItem] = []
    regions: dict[str, list[LocalItem]] = {}
    for item in items:
        regions.setdefault(item.region, []).append(item)
    for region_items in regions.values():
        kept_in_region, conflicts = tidy_region(region_items)
        kept.extend(kept_in_region)
        unmatched.extend(conflicts)

    # 第 1 级：已验证的商品 ID
    drafts: dict[str, _Draft] = {}
    by_id: dict[str, list[MatchedItem]] = {}
    rest: list[MatchedItem] = []
    for item in kept:
        if item.product_id is not None:
            by_id.setdefault(item.product_id, []).append(item)
        else:
            rest.append(item)
    for product_id, members in by_id.items():
        product_key = f"apple:{product_id}"
        drafts[product_key] = _Draft(product_key, MatchMethod.APPLE_ID, list(members))

    # 第 2 级：人工分组
    grouped: dict[str, tuple[ManualGroup, list[MatchedItem]]] = {}
    ungrouped: list[MatchedItem] = []
    for item in rest:
        group = group_set.owner(item.key)
        if group is None:
            ungrouped.append(item)
        else:
            _, members = grouped.setdefault(group.product_key, (group, []))
            members.append(item)

    # 第 3 级：标准化名称。已有商品（ID 匹配或人工分组）的名称不让别的条目自动并入
    reserved = {item.normalized_name for draft in drafts.values() for item in draft.items}
    reserved |= {item.normalized_name for _, members in grouped.values() for item in members}
    by_name: dict[str, list[MatchedItem]] = {}
    for item in ungrouped:
        by_name.setdefault(item.normalized_name, []).append(item)
    for normalized_name, members in by_name.items():
        product_key = f"name:{normalized_name}"
        if normalized_name in reserved:
            unmatched.extend(UnmatchedItem(item, RESERVED_REASON) for item in members)
        elif len(members) >= 2 or product_key in grouped:
            drafts[product_key] = _Draft(product_key, MatchMethod.NORMALIZED_NAME, list(members))
        else:
            unmatched.append(UnmatchedItem(members[0], SINGLETON_REASON))
    position = {id(item): index for index, item in enumerate(kept)}  # 按首次出现的先后排商品

    # 人工分组的条目并入它指向的商品；商品从名称匹配升级为人工分组后标识不变
    for product_key, (group, members) in grouped.items():
        draft = drafts.get(product_key)
        if draft is None:
            drafts[product_key] = _Draft(
                product_key, MatchMethod.MANUAL_GROUP, list(members), label=group.label
            )
        else:
            draft.items.extend(members)
            draft.method = MatchMethod.MANUAL_GROUP
            draft.label = draft.label or group.label

    products = tuple(
        Product(
            product_key=draft.product_key,
            display_name=draft.label or draft.items[0].name,
            method=draft.method,
            items=tuple(draft.items),
        )
        for draft in sorted(
            drafts.values(), key=lambda draft: min(position[id(i)] for i in draft.items)
        )
    )
    return MatchResult(
        products=products,
        unmatched=tuple(_with_candidates(item, products) for item in unmatched),
        group_version=group_set.version,
    )


def tidy_region(
    items: Sequence[LocalItem],
) -> tuple[list[MatchedItem], list[UnmatchedItem]]:
    """地区内整理：完全相同的条目合并并记次数，同名不同价的整组判为冲突。

    返回（保留下来的条目, 冲突的条目）。商品 ID 不同的条目本来就是不同商品，不算冲突。
    """
    groups: dict[tuple[str | None, str], list[LocalItem]] = {}
    for item in items:
        groups.setdefault((item.product_id, item.normalized_name), []).append(item)
    kept: list[MatchedItem] = []
    conflicts: list[UnmatchedItem] = []
    for (product_id, normalized_name), members in groups.items():
        first = members[0]
        if all(_same_price(member, first) for member in members):
            kept.append(_matched(first, product_id, normalized_name, repeat_count=len(members)))
        else:
            conflicts.extend(
                UnmatchedItem(_matched(m, product_id, normalized_name), CONFLICT_REASON)
                for m in members
            )
    return kept, conflicts


def _matched(item: LocalItem, product_id: str | None, name: str, **extra: int) -> MatchedItem:
    return MatchedItem(item.region, item.name, name, item.price, product_id, **extra)


def _same_price(a: LocalItem, b: LocalItem) -> bool:
    return (a.price.amount, a.price.currency) == (b.price.amount, b.price.currency)


def _with_candidates(entry: UnmatchedItem, products: Sequence[Product]) -> UnmatchedItem:
    scored = []
    for product in products:
        similarity = _best_similarity(entry.item.normalized_name, product)
        if similarity is not None:
            scored.append(Candidate(product.product_key, product.display_name, similarity))
    best = sorted(scored, key=lambda c: (-c.similarity, c.product_key))[:CANDIDATE_LIMIT]
    return replace(entry, candidates=tuple(best))


def _best_similarity(name: str, product: Product) -> float | None:
    """条目与商品里任一名称的最高相似度；够不上候选时为 ``None``。"""
    best: float | None = None
    tokens = _tokens(name)
    numbers = {token for token in tokens if token.isdigit()}
    for item in product.items:
        other = _tokens(item.normalized_name)
        if not tokens or not other:
            continue
        similarity = len(tokens & other) / len(tokens | other)
        # 数字完全相同也算相似：同数量的硬币、票券翻译之后往往只剩数字还对得上
        same_numbers = bool(numbers) and numbers == {t for t in other if t.isdigit()}
        if similarity >= CANDIDATE_SIMILARITY or same_numbers:
            best = similarity if best is None else max(best, similarity)
    return best


def _tokens(name: str) -> frozenset[str]:
    return frozenset(_WORD.findall(name))
