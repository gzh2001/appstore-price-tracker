"""应用配置：程序默认值、配置文件、环境变量三层覆盖，并统一校验。

优先级从低到高：模型默认值 < 配置文件 < 环境变量。三层合并后只校验一次，
所有问题汇总成一个配置错误抛出，避免带病启动。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)

from appstore_tracker._strict_yaml import YamlDocumentError, load_yaml_mapping
from appstore_tracker._validation import describe_all

ENV_CONFIG_PATH = "APP_CONFIG"
ENV_DATABASE_URL = "DATABASE_URL"
ENV_PREFIX = "APPSTORE_"
ENV_NESTED_DELIMITER = "__"
DEFAULT_CONFIG_PATH = Path("config") / "settings.yaml"


class ConfigurationError(Exception):
    """配置无法加载或校验失败。``problems`` 给出每个出错配置的路径与原因。"""

    def __init__(self, problems: list[str]) -> None:
        self.problems = problems
        super().__init__("配置错误：\n- " + "\n- ".join(problems))


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CrawlerSettings(_Section):
    """抓取限制与缓存参数。默认值是系统初始值，不是 Apple 官方配额。"""

    global_concurrency: int = Field(default=5, ge=1)
    per_task_concurrency: int = Field(default=3, ge=1)
    requests_per_second: float = Field(default=2, gt=0)
    max_active_tasks: int = Field(default=3, ge=1)
    max_queued_tasks: int = Field(default=30, ge=0)
    max_regions_per_task: int = Field(default=200, ge=1)
    max_pending_regions: int = Field(default=1000, ge=1)
    max_redirects: int = Field(default=5, ge=0)
    retry_max_delay_seconds: float = Field(default=120, gt=0)
    task_timeout_seconds: float = Field(default=900, gt=0)
    timeout_seconds: float = Field(default=20, gt=0)
    max_retries: int = Field(default=3, ge=0)
    retry_backoff_seconds: float = Field(default=2, gt=0)
    cache_ttl_seconds: int = Field(default=3600, ge=0)
    unavailable_cache_ttl_seconds: int = Field(default=21600, ge=0)
    unknown_cache_ttl_seconds: int = Field(default=0, ge=0)
    max_response_bytes: int = Field(default=10485760, ge=1)
    playwright_enabled: bool = False


class ExchangeSettings(_Section):
    """汇率提供方与缓存参数。"""

    provider: Literal["frankfurter"] = "frankfurter"
    target_currency: str = Field(default="CNY", pattern=r"^[A-Z]{3}$")
    cache_ttl_seconds: int = Field(default=21600, ge=1)
    base_url: str = Field(
        default="https://api.frankfurter.dev/v2",
        pattern=r"^https://[^\s/?#]+(/[^\s?#]*)?$",
    )
    stale_after_days: int = Field(default=3, ge=0)
    max_rate_age_days: int = Field(default=7, ge=1)
    max_concurrency: int = Field(default=2, ge=1)
    timeout_seconds: float = Field(default=20, gt=0)

    @model_validator(mode="after")
    def _stale_threshold_precedes_max_age(self) -> ExchangeSettings:
        if self.stale_after_days >= self.max_rate_age_days:
            raise ValueError("stale_after_days 必须小于 max_rate_age_days")
        return self


class StorageSettings(_Section):
    """数据库配置。"""

    type: Literal["sqlite"] = "sqlite"
    database: str = Field(default="data/appstore.db", min_length=1)

    @field_validator("database")
    @classmethod
    def _database_matches_type(cls, value: str, info: ValidationInfo) -> str:
        kind = info.data.get("type")
        if kind is not None and "://" in value and not value.startswith(kind):
            raise ValueError(f"type 为 {kind} 时，database 必须是文件路径或 {kind}:/// 形式的 URL")
        return value


class ApiSettings(_Section):
    """HTTP 服务的监听地址。默认只绑定本机；公网部署的要求见需求文档 NFR-11。"""

    host: str = Field(default="127.0.0.1", min_length=1)
    port: int = Field(default=8000, ge=1, le=65535)


class Settings(_Section):
    """应用配置的根模型。"""

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"
    storefronts_path: str = Field(default="config/storefronts.yaml", min_length=1)
    crawler: CrawlerSettings = Field(default_factory=CrawlerSettings)
    exchange: ExchangeSettings = Field(default_factory=ExchangeSettings)
    storage: StorageSettings = Field(default_factory=StorageSettings)
    api: ApiSettings = Field(default_factory=ApiSettings)


def load_settings(environ: Mapping[str, str] | None = None, *, cwd: Path | None = None) -> Settings:
    """按三层优先级加载并校验配置。

    相对路径（包括 ``APP_CONFIG`` 本身）都相对于 ``cwd`` 解析，默认为当前工作目录。
    """
    environ = os.environ if environ is None else environ
    cwd = Path.cwd() if cwd is None else cwd

    problems: list[str] = []
    document = _read_config_file(environ, cwd, problems)
    overrides = _env_overrides(environ, problems)

    merged = _deep_merge(Settings().model_dump(), document)
    merged = _deep_merge(merged, overrides)
    try:
        settings = Settings.model_validate(merged)
    except ValidationError as exc:
        problems.extend(describe_all(exc.errors()))
    if problems:
        raise ConfigurationError(problems)
    return settings


def _read_config_file(environ: Mapping[str, str], cwd: Path, problems: list[str]) -> dict[str, Any]:
    explicit = environ.get(ENV_CONFIG_PATH)
    if explicit:
        path = cwd / explicit
        if not path.is_file():
            problems.append(f"{ENV_CONFIG_PATH}：配置文件不存在或不是普通文件：{path}")
            return {}
        source = str(path)
    else:
        path = cwd / DEFAULT_CONFIG_PATH
        if not path.exists():
            return {}
        if not path.is_file():
            problems.append(f"配置文件不是普通文件：{path}")
            return {}
        source = str(DEFAULT_CONFIG_PATH)
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        problems.append(f"配置文件无法读取：{path}（{exc}）")
        return {}
    try:
        return load_yaml_mapping(text)
    except YamlDocumentError as exc:
        problems.append(f"配置文件 {source}：{exc}")
        return {}


def _env_overrides(environ: Mapping[str, str], problems: list[str]) -> dict[str, Any]:
    """把带应用前缀的环境变量整理成嵌套字典；对应不到已知配置项的变量记为问题。"""
    overrides: dict[str, Any] = {}
    for name, value in environ.items():
        if name == ENV_DATABASE_URL:
            path: tuple[str, ...] = ("storage", "database")
        elif name.startswith(ENV_PREFIX):
            path = tuple(
                part.lower() for part in name[len(ENV_PREFIX) :].split(ENV_NESTED_DELIMITER)
            )
        else:
            continue
        if not _is_scalar_path(path):
            problems.append(f"未知的环境变量配置项：{name}")
            continue
        node: dict[str, Any] = overrides
        for part in path[:-1]:
            node = node.setdefault(part, {})
        node[path[-1]] = value
    return overrides


def _is_scalar_path(path: tuple[str, ...]) -> bool:
    """判断路径是否指向一个具体配置项（而不是配置段或不存在的键）。"""
    model: type[BaseModel] = Settings
    for part in path[:-1]:
        field = model.model_fields.get(part)
        annotation = field.annotation if field else None
        if not (isinstance(annotation, type) and issubclass(annotation, BaseModel)):
            return False
        model = annotation
    field = model.model_fields.get(path[-1])
    if field is None:
        return False
    return not (isinstance(field.annotation, type) and issubclass(field.annotation, BaseModel))


def _deep_merge(base: dict[str, Any], overlay: Mapping[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in overlay.items():
        if isinstance(value, Mapping) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged
