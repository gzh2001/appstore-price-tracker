"""应用、地区快照、标准商品与人工分组的仓储。"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from appstore_tracker.matching import GroupError, GroupSet, ManualGroup, MemberKey
from appstore_tracker.models import App, IapProduct, ProductAlias, Storefront
from appstore_tracker.storage.database import Database
from appstore_tracker.storage.repositories.base import new_id, utcnow
from appstore_tracker.storefronts import StorefrontCatalog


async def _write(session: Any, row: Any, values: Mapping[str, Any]) -> None:
    """只覆盖调用方给出的字段。"""
    for field, value in values.items():
        if value is not None:
            setattr(row, field, value)
    await session.flush()


class AppRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def upsert(
        self,
        app_id: str,
        *,
        name: str | None = None,
        bundle_id: str | None = None,
        developer: str | None = None,
        icon_url: str | None = None,
        updated_at: datetime | None = None,
    ) -> App:
        """登记一个应用；已有的应用只更新给出的字段。"""
        async with self._database.transaction() as session:
            app = await session.get(App, app_id)
            if app is None:
                app = App(app_id=app_id, updated_at=updated_at or utcnow())
                session.add(app)
            await _write(
                session,
                app,
                {
                    "name": name,
                    "bundle_id": bundle_id,
                    "developer": developer,
                    "icon_url": icon_url,
                    "updated_at": updated_at,
                },
            )
            return app

    async def get(self, app_id: str) -> App | None:
        async with self._database.session() as session:
            return await session.get(App, app_id)


class StorefrontRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def sync(self, catalog: StorefrontCatalog) -> int:
        """把地区清单同步到表里。新增的插入，已有的更新，表里多出来的地区不删。

        返回同步的地区数。
        """
        async with self._database.transaction() as session:
            for storefront in catalog.storefronts:
                row = await session.get(Storefront, storefront.country_code)
                if row is None:
                    row = Storefront(country_code=storefront.country_code)
                    session.add(row)
                await _write(
                    session,
                    row,
                    {
                        "name_zh": storefront.name_zh,
                        "name_en": storefront.name_en,
                        "default_currency": storefront.default_currency,
                        "locale": storefront.locale,
                        "enabled": storefront.enabled,
                        "verified_at": storefront.verified_at,
                    },
                )
            return len(catalog.storefronts)

    async def list(self) -> list[Storefront]:
        async with self._database.session() as session:
            return list((await session.scalars(select(Storefront))).all())


class ProductRepository:
    def __init__(self, database: Database) -> None:
        self._database = database

    async def upsert(
        self,
        app_id: str,
        product_key: str,
        *,
        canonical_name: str,
        apple_product_id: str | None = None,
        product_type: str | None = None,
        subscription_period: str | None = None,
        created_at: datetime | None = None,
    ) -> IapProduct:
        """按 ``(app_id, product_key)`` 登记一个标准商品。

        同一应用里两个商品带同一个稳定商品 ID 时，数据库会拒绝写入。
        """
        async with self._database.transaction() as session:
            product = await session.scalar(
                select(IapProduct).where(
                    IapProduct.app_id == app_id, IapProduct.product_key == product_key
                )
            )
            if product is None:
                product = IapProduct(
                    id=new_id("prod"),
                    app_id=app_id,
                    product_key=product_key,
                    canonical_name=canonical_name,
                    created_at=created_at or utcnow(),
                )
                session.add(product)
            await _write(
                session,
                product,
                {
                    "canonical_name": canonical_name,
                    "apple_product_id": apple_product_id,
                    "product_type": product_type,
                    "subscription_period": subscription_period,
                },
            )
            return product

    async def get_by_key(self, app_id: str, product_key: str) -> IapProduct | None:
        async with self._database.session() as session:
            return await session.scalar(
                select(IapProduct).where(
                    IapProduct.app_id == app_id, IapProduct.product_key == product_key
                )
            )

    async def list_for_app(self, app_id: str) -> list[IapProduct]:
        async with self._database.session() as session:
            statement = (
                select(IapProduct).where(IapProduct.app_id == app_id).order_by("product_key")
            )
            return list((await session.scalars(statement)).all())

    async def load_group_set(self, app_id: str) -> GroupSet:
        """读回一个应用的人工分组。``product_aliases`` 是唯一事实来源。"""
        async with self._database.session() as session:
            statement = (
                select(ProductAlias, IapProduct.product_key, IapProduct.canonical_name)
                .join(IapProduct, ProductAlias.product_id == IapProduct.id)
                .where(ProductAlias.app_id == app_id)
                .order_by(ProductAlias.group_key)
            )
            rows = (await session.execute(statement)).all()
        members: dict[str, list[ProductAlias]] = {}
        products: dict[str, tuple[str, str]] = {}
        for alias, product_key, canonical_name in rows:
            members.setdefault(alias.group_key, []).append(alias)
            products[alias.group_key] = (product_key, canonical_name)
        groups = []
        for group_key, aliases in members.items():
            product_key, canonical_name = products[group_key]
            keys = tuple(sorted(MemberKey(a.country_code, a.alias) for a in aliases))
            # 新建的分组把标签存在商品的展示名里；并入已有商品的分组没有标签
            label = canonical_name if product_key == group_key else None
            if label == keys[0].name:
                label = None
            groups.append(
                ManualGroup(
                    group_id=group_key,
                    members=keys,
                    label=label,
                    target=None if product_key == group_key else product_key,
                )
            )
        version = max((alias.mapping_version for alias, _, _ in rows), default=0)
        return GroupSet(version=version, groups=tuple(groups))

    async def save_group_set(self, app_id: str, groups: GroupSet) -> None:
        """整体替换一个应用的人工分组，在一个事务里完成。

        已有的标准商品不删除，历史快照还引用它们。分组里有条目重复归属时保存被拒绝。
        """
        try:
            async with self._database.transaction() as session:
                products = {
                    product.product_key: product
                    for product in (
                        await session.scalars(select(IapProduct).where(IapProduct.app_id == app_id))
                    ).all()
                }
                await session.execute(delete(ProductAlias).where(ProductAlias.app_id == app_id))
                for group in groups.groups:
                    product = products.get(group.product_key)
                    if product is None:
                        product = IapProduct(
                            id=new_id("prod"),
                            app_id=app_id,
                            product_key=group.product_key,
                            canonical_name=group.label or group.members[0].name,
                            created_at=utcnow(),
                        )
                        session.add(product)
                        await session.flush()
                        products[group.product_key] = product
                    elif group.label is not None:
                        product.canonical_name = group.label
                    for key in group.members:
                        session.add(
                            ProductAlias(
                                id=new_id("alias"),
                                product_id=product.id,
                                app_id=app_id,
                                group_key=group.group_id,
                                country_code=key.region,
                                language=None,
                                alias=key.name,
                                mapping_version=groups.version,
                            )
                        )
                await session.flush()
        except IntegrityError as exc:
            raise GroupError("分组里有条目重复归属，或引用了不存在的地区与应用") from exc
