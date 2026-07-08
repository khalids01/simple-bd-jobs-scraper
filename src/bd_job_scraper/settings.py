import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = PROJECT_ROOT / "config.json"


@dataclass(frozen=True)
class Settings:
    request_delay_seconds: float
    request_timeout_seconds: float
    refresh_interval_seconds: int
    default_limit: int
    default_pages: int
    default_rpp: int
    fetch_on_start: bool = True


DEFAULT_CONFIG: dict[str, Any] = {
    "request_delay_seconds": 0.25,
    "request_timeout_seconds": 20,
    "refresh_interval_seconds": 21600,
    "default_limit": 20,
    "default_pages": 4,
    "default_rpp": 50,
    "fetchOnStart": True,
}


def _number(value: Any, default: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= 0 else default


def _integer(value: Any, default: int, minimum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed >= minimum else default


def _boolean(value: Any, default: bool) -> bool:
    return value if isinstance(value, bool) else default


def load_config() -> dict[str, Any]:
    if not CONFIG_PATH.exists():
        return DEFAULT_CONFIG

    with CONFIG_PATH.open(encoding="utf-8") as file:
        data = json.load(file)

    if not isinstance(data, dict):
        return DEFAULT_CONFIG

    return {**DEFAULT_CONFIG, **data}


def get_settings() -> Settings:
    config = load_config()
    return Settings(
        request_delay_seconds=_number(
            config.get("request_delay_seconds"),
            DEFAULT_CONFIG["request_delay_seconds"],
        ),
        request_timeout_seconds=_number(
            config.get("request_timeout_seconds"),
            DEFAULT_CONFIG["request_timeout_seconds"],
        ),
        refresh_interval_seconds=_integer(
            config.get("refresh_interval_seconds"),
            DEFAULT_CONFIG["refresh_interval_seconds"],
            60,
        ),
        default_limit=_integer(config.get("default_limit"), 100, 1),
        default_pages=_integer(config.get("default_pages"), 2, 1),
        default_rpp=min(_integer(config.get("default_rpp"), 50, 1), 50),
        fetch_on_start=_boolean(
            config.get("fetchOnStart"),
            DEFAULT_CONFIG["fetchOnStart"],
        ),
    )
