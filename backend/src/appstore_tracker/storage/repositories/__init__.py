"""仓储层：为各表提供数据访问接口。

每个仓储方法自带一个短事务。``Repositories`` 把它们聚在一起，方便调用方持有一份。
"""

from appstore_tracker.storage.database import Database
from appstore_tracker.storage.repositories.catalog import (
    AppRepository,
    ProductRepository,
    StorefrontRepository,
)
from appstore_tracker.storage.repositories.history import (
    ComparisonRepository,
    FxRepository,
    ItemData,
)
from appstore_tracker.storage.repositories.tasks import (
    ResultRepository,
    SnapshotData,
    SnapshotRepository,
    TaskRepository,
    origin_id,
)

__all__ = [
    "AppRepository",
    "ComparisonRepository",
    "FxRepository",
    "ItemData",
    "ProductRepository",
    "Repositories",
    "ResultRepository",
    "SnapshotData",
    "SnapshotRepository",
    "StorefrontRepository",
    "TaskRepository",
    "origin_id",
]


class Repositories:
    """一个数据库对应的一组仓储。"""

    def __init__(self, database: Database) -> None:
        self.database = database
        self.apps = AppRepository(database)
        self.storefronts = StorefrontRepository(database)
        self.products = ProductRepository(database)
        self.tasks = TaskRepository(database)
        self.results = ResultRepository(database)
        self.snapshots = SnapshotRepository(database)
        self.fx = FxRepository(database)
        self.comparisons = ComparisonRepository(database)
