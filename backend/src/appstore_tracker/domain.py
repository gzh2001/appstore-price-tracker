"""跨模块共用的状态词汇。只放枚举和它们之间的划分，不放行为。

取值与需求文档 §5.3、§5.8 一致。地区状态由抓取变更产生，比价按它派生价格状态，
所以两边共用这一套词，不各建一套。
"""

from enum import StrEnum


class RegionStatus(StrEnum):
    """一个请求地区的执行状态（需求文档 §5.8）。"""

    PENDING = "PENDING"
    FETCHING = "FETCHING"
    RETRY_WAIT = "RETRY_WAIT"
    SUCCESS = "SUCCESS"
    PARTIAL_PARSE = "PARTIAL_PARSE"
    NO_IAP = "NO_IAP"
    NOT_LISTED = "NOT_LISTED"
    UNAVAILABLE = "UNAVAILABLE"
    AVAILABILITY_UNKNOWN = "AVAILABILITY_UNKNOWN"
    REGION_MISMATCH = "REGION_MISMATCH"
    RATE_LIMITED = "RATE_LIMITED"
    ACCESS_DENIED = "ACCESS_DENIED"
    PARSE_ERROR = "PARSE_ERROR"
    NETWORK_ERROR = "NETWORK_ERROR"
    CANCELLED = "CANCELLED"


REGION_IN_PROGRESS_STATUSES = frozenset(
    {RegionStatus.PENDING, RegionStatus.FETCHING, RegionStatus.RETRY_WAIT}
)
"""尚未进入终态的地区状态：等待调度、正在抓取、等待退避。"""

REGION_TERMINAL_STATUSES = frozenset(RegionStatus) - REGION_IN_PROGRESS_STATUSES
"""终态地区状态，含成功、各类业务结论、各类错误与取消。"""

REGION_COMPLETED_STATUSES = REGION_TERMINAL_STATUSES - {RegionStatus.CANCELLED}
"""计入“已完成”的终态：业务结论与错误都算，取消不算。"""

REGION_PAGE_STATUSES = frozenset(
    {RegionStatus.SUCCESS, RegionStatus.PARTIAL_PARSE, RegionStatus.NO_IAP, RegionStatus.NOT_LISTED}
)
"""取得了可解析页面的地区状态。"""


class PageParseStatus(StrEnum):
    """页面解析的结果状态。"""

    OK = "OK"
    PARTIAL_PARSE = "PARTIAL_PARSE"
    NO_IAP = "NO_IAP"
    NOT_LISTED = "NOT_LISTED"
    STRUCTURE_CHANGED = "STRUCTURE_CHANGED"


REGION_STATUS_FOR_PAGE = {
    PageParseStatus.OK: RegionStatus.SUCCESS,
    PageParseStatus.PARTIAL_PARSE: RegionStatus.PARTIAL_PARSE,
    PageParseStatus.NO_IAP: RegionStatus.NO_IAP,
    PageParseStatus.NOT_LISTED: RegionStatus.NOT_LISTED,
    PageParseStatus.STRUCTURE_CHANGED: RegionStatus.PARSE_ERROR,
}
"""页面解析结果对应的地区状态。抓取失败、可用性不明等状态由抓取方给出，不从页面推断。"""


class DataSource(StrEnum):
    """内购条目取自页面的哪一层。"""

    EMBEDDED_JSON = "EMBEDDED_JSON"
    DOM = "DOM"
    NONE = "NONE"


class PriceParseStatus(StrEnum):
    """价格文本的解析状态。金额与货币分开看，货币未定时金额仍可能可知。"""

    OK = "OK"
    CURRENCY_UNRESOLVED = "CURRENCY_UNRESOLVED"
    AMOUNT_UNPARSED = "AMOUNT_UNPARSED"


class MatchMethod(StrEnum):
    """条目归入某个标准商品的依据，从强到弱。"""

    APPLE_ID = "APPLE_ID"
    MANUAL_GROUP = "MANUAL_GROUP"
    NORMALIZED_NAME = "NORMALIZED_NAME"


class MatchStatus(StrEnum):
    MATCHED = "MATCHED"
    UNMATCHED = "UNMATCHED"


class PriceStatus(StrEnum):
    """单个标准商品在一个地区的价格状态（需求文档 §5.3）。"""

    VALID = "VALID"
    APP_UNAVAILABLE = "APP_UNAVAILABLE"
    NO_IAP = "NO_IAP"
    PRODUCT_UNAVAILABLE = "PRODUCT_UNAVAILABLE"
    PRODUCT_NOT_LISTED = "PRODUCT_NOT_LISTED"
    UNKNOWN = "UNKNOWN"
    UNMATCHED = "UNMATCHED"
    PARSE_ERROR = "PARSE_ERROR"
    FX_UNAVAILABLE = "FX_UNAVAILABLE"
    FETCH_FAILED = "FETCH_FAILED"
    PENDING = "PENDING"
    CANCELLED = "CANCELLED"


PUBLIC_PAGE = "public_page"
"""数据范围：公开页面展示的内购列表，不代表应用全部内购。"""


class TaskStatus(StrEnum):
    """查询任务的状态（需求文档 §5.8）。"""

    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    SUCCEEDED = "SUCCEEDED"
    PARTIAL_SUCCESS = "PARTIAL_SUCCESS"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"
    INTERRUPTED = "INTERRUPTED"


TASK_UNFINISHED_STATUSES = frozenset({TaskStatus.QUEUED, TaskStatus.RUNNING})
"""还没有结束的任务状态：排队中与运行中。可以取消，也还不能重试。"""

TASK_FAILED_STATUSES = frozenset({TaskStatus.FAILED, TaskStatus.CANCELLED, TaskStatus.INTERRUPTED})
"""没有拿到完整结果就结束的任务状态。"""


class TaskStage(StrEnum):
    """任务运行中的阶段。"""

    FETCHING = "FETCHING"
    MATCHING = "MATCHING"
    CONVERTING = "CONVERTING"
