"""app-configuration 规格：配置优先级、文件定位、取值校验、未知键与环境变量覆盖。"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from appstore_tracker.config import (
    DEFAULT_CONFIG_PATH,
    ConfigurationError,
    Settings,
    load_settings,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def load(
    tmp_path: Path,
    yaml_text: str | None = None,
    env: dict[str, str] | None = None,
    *,
    app_config: str | None = None,
) -> Settings:
    environ = dict(env or {})
    if app_config is not None:
        environ["APP_CONFIG"] = app_config
    if yaml_text is not None:
        (tmp_path / "config").mkdir(exist_ok=True)
        (tmp_path / DEFAULT_CONFIG_PATH).write_text(yaml_text, encoding="utf-8")
    return load_settings(environ, cwd=tmp_path)


def problems(excinfo: pytest.ExceptionInfo[ConfigurationError]) -> str:
    return "\n".join(excinfo.value.problems)


class TestPrecedence:
    def test_environment_beats_file_and_defaults(self, tmp_path: Path) -> None:
        settings = load(
            tmp_path,
            "crawler:\n  global_concurrency: 8\n",
            {"APPSTORE_CRAWLER__GLOBAL_CONCURRENCY": "2"},
        )

        assert settings.crawler.global_concurrency == 2

    def test_file_beats_defaults(self, tmp_path: Path) -> None:
        settings = load(tmp_path, "crawler:\n  global_concurrency: 8\n")

        assert settings.crawler.global_concurrency == 8

    def test_untouched_items_keep_their_defaults(self, tmp_path: Path) -> None:
        settings = load(
            tmp_path,
            "crawler:\n  global_concurrency: 8\n",
            {"APPSTORE_EXCHANGE__TARGET_CURRENCY": "USD"},
        )

        assert settings.crawler.per_task_concurrency == 3
        assert settings.exchange.target_currency == "USD"
        assert settings.exchange.cache_ttl_seconds == 21600
        assert settings.storage.database == "data/appstore.db"

    def test_boolean_from_environment(self, tmp_path: Path) -> None:
        enabled = load(tmp_path, env={"APPSTORE_CRAWLER__PLAYWRIGHT_ENABLED": "true"})
        disabled = load(tmp_path, env={"APPSTORE_CRAWLER__PLAYWRIGHT_ENABLED": "false"})

        assert enabled.crawler.playwright_enabled is True
        assert disabled.crawler.playwright_enabled is False

    def test_database_url_alias(self, tmp_path: Path) -> None:
        settings = load(tmp_path, env={"DATABASE_URL": "sqlite:////app/data/appstore.db"})

        assert settings.storage.database == "sqlite:////app/data/appstore.db"

    def test_log_level_from_file(self, tmp_path: Path) -> None:
        settings = load(tmp_path, "log_level: DEBUG\n")

        assert settings.log_level == "DEBUG"

    def test_exchange_defaults(self) -> None:
        exchange = Settings().exchange

        assert exchange.base_url == "https://api.frankfurter.dev/v2"
        assert exchange.cache_ttl_seconds == 21600
        assert exchange.stale_after_days == 3
        assert exchange.max_rate_age_days == 7
        assert exchange.max_concurrency == 2
        assert exchange.timeout_seconds == 20


class TestExchangeRules:
    def test_stale_threshold_must_be_below_max_age(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "exchange:\n  stale_after_days: 7\n")

        text = problems(excinfo)
        assert "exchange" in text
        assert "stale_after_days 必须小于 max_rate_age_days" in text

    def test_base_url_must_be_https_without_query(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, 'exchange:\n  base_url: "http://example.com/v2"\n')

        assert "exchange.base_url：格式不正确" in problems(excinfo)

    def test_base_url_may_include_a_path(self, tmp_path: Path) -> None:
        settings = load(tmp_path, 'exchange:\n  base_url: "https://rates.internal/api/v2/"\n')

        assert settings.exchange.base_url == "https://rates.internal/api/v2/"


class TestFileLocation:
    def test_explicit_path_missing(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, app_config="missing/settings.yaml")

        text = problems(excinfo)
        assert "配置文件不存在" in text
        assert str(tmp_path / "missing" / "settings.yaml") in text  # 路径按 cwd 解析

    def test_explicit_path_is_a_directory(self, tmp_path: Path) -> None:
        (tmp_path / "conf").mkdir()
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, app_config="conf")

        assert "配置文件不存在或不是普通文件" in problems(excinfo)

    def test_explicit_path_is_not_yaml(self, tmp_path: Path) -> None:
        (tmp_path / "broken.yaml").write_text("crawler: [unclosed\n", encoding="utf-8")
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, app_config="broken.yaml")

        text = problems(excinfo)
        assert "配置文件" in text
        assert "broken.yaml" in text

    def test_explicit_path_top_level_is_not_a_mapping(self, tmp_path: Path) -> None:
        (tmp_path / "list.yaml").write_text("- a\n- b\n", encoding="utf-8")
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, app_config="list.yaml")

        assert "顶层必须是映射" in problems(excinfo)

    def test_duplicate_key_is_rejected(self, tmp_path: Path) -> None:
        (tmp_path / "dup.yaml").write_text("log_level: INFO\nlog_level: DEBUG\n", encoding="utf-8")
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, app_config="dup.yaml")

        text = problems(excinfo)
        assert "重复的键 'log_level'" in text
        assert "第 2 行" in text

    def test_default_path_absent_uses_defaults(self, tmp_path: Path) -> None:
        assert load(tmp_path) == Settings()

    def test_default_path_present_is_loaded(self, tmp_path: Path) -> None:
        settings = load(tmp_path, "exchange:\n  target_currency: JPY\n")

        assert settings.exchange.target_currency == "JPY"

    def test_default_path_invalid_fails_loudly(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "crawler:\n  global_concurrency: 0\n")

        assert "crawler.global_concurrency" in problems(excinfo)

    def test_repo_settings_file_loads_with_default_values(self) -> None:
        assert load_settings({}, cwd=REPO_ROOT) == Settings()


class TestValidation:
    @pytest.mark.parametrize("value", ["0", "-1"])
    def test_positive_integer_out_of_range(self, tmp_path: Path, value: str) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, f"crawler:\n  global_concurrency: {value}\n")

        text = problems(excinfo)
        assert "crawler.global_concurrency" in text
        assert "必须大于或等于 1" in text

    def test_type_error(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "crawler:\n  timeout_seconds: abc\n")

        text = problems(excinfo)
        assert "crawler.timeout_seconds" in text
        assert "必须是数字" in text

    def test_value_outside_enum(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "storage:\n  type: mysql\n")

        text = problems(excinfo)
        assert "storage.type" in text
        assert "sqlite" in text

    def test_currency_code_format(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "exchange:\n  target_currency: cny\n")

        text = problems(excinfo)
        assert "exchange.target_currency" in text
        assert "格式不正确" in text

    def test_section_must_be_a_mapping(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "crawler: 5\n")

        assert "crawler：必须是一个配置段" in problems(excinfo)

    def test_database_rejects_other_schemes(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "storage:\n  database: postgresql://db/appstore\n")

        assert "storage.database" in problems(excinfo)

    def test_empty_database_rejected(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, 'storage:\n  database: ""\n')

        assert "storage.database：不能为空" in problems(excinfo)

    def test_problems_are_reported_together(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(
                tmp_path,
                "crawler:\n  global_concurrency: 0\n  timeout_seconds: abc\n",
                {"APPSTORE_EXCHANGE__TARGET_CURRENCY": "euro"},
            )

        text = problems(excinfo)
        assert "crawler.global_concurrency" in text
        assert "crawler.timeout_seconds" in text
        assert "exchange.target_currency" in text


class TestUnknownKeys:
    def test_unknown_key_in_file(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "crawlerr:\n  global_concurrency: 8\n")

        assert "crawlerr：未知的配置键" in problems(excinfo)

    def test_unknown_nested_key_in_file(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, "crawler:\n  global_concurency: 8\n")

        assert "crawler.global_concurency：未知的配置键" in problems(excinfo)

    def test_unknown_environment_key(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, env={"APPSTORE_CRAWLER__NOPE": "1"})

        assert "未知的环境变量配置项：APPSTORE_CRAWLER__NOPE" in problems(excinfo)

    @pytest.mark.parametrize("name", ["APPSTORE_CRAWLER", "APPSTORE_NOT_A_SECTION__X", "APPSTORE_"])
    def test_environment_must_name_a_leaf_setting(self, tmp_path: Path, name: str) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, env={name: "1"})

        assert f"未知的环境变量配置项：{name}" in problems(excinfo)

    def test_unrelated_environment_is_ignored(self, tmp_path: Path) -> None:
        settings = load(
            tmp_path,
            env={"PATH": "x", "OTHER_APPSTORE_CRAWLER__X": "1", "APP_CONFIG_X": "1"},
        )

        assert settings == Settings()


class TestEnvironmentValidation:
    def test_environment_value_out_of_range(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, env={"APPSTORE_CRAWLER__GLOBAL_CONCURRENCY": "0"})

        assert "crawler.global_concurrency" in problems(excinfo)

    def test_environment_value_of_wrong_type(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError) as excinfo:
            load(tmp_path, env={"APPSTORE_CRAWLER__TIMEOUT_SECONDS": "abc"})

        assert "crawler.timeout_seconds" in problems(excinfo)

    def test_environment_name_is_case_insensitive(self, tmp_path: Path) -> None:
        settings = load(tmp_path, env={"APPSTORE_crawler__global_concurrency": "7"})

        assert settings.crawler.global_concurrency == 7

    def test_settings_are_immutable(self, tmp_path: Path) -> None:
        settings = load(tmp_path)

        with pytest.raises(ValidationError):
            settings.crawler.global_concurrency = 99  # type: ignore[misc]
