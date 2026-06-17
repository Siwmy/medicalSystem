"""
公共配置模块 — 统一管理所有服务的配置参数
"""
import os
from dataclasses import dataclass


def _load_env_file() -> None:
    env_path = os.path.join(os.path.dirname(__file__), "settings.env")
    if not os.path.exists(env_path):
        return
    with open(env_path, "r", encoding="utf-8") as f:
        for raw_line in f:
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_env_file()


def _env(key: str, default: str = "") -> str:
    return os.environ.get(key, default)


@dataclass
class MQTTConfig:
    broker: str = _env("MQTT_BROKER", "localhost")
    port: int = int(_env("MQTT_PORT", "1883"))
    topic: str = _env("MQTT_TOPIC", "devices/+/data")


@dataclass
class InfluxConfig:
    url: str = _env("INFLUX_URL", "http://localhost:8086")
    token: str = _env("INFLUX_TOKEN", "healthmon-token-2024")
    org: str = _env("INFLUX_ORG", "healthmon")
    bucket: str = _env("INFLUX_BUCKET", "vitals")


@dataclass
class MySQLConfig:
    host: str = _env("MYSQL_HOST", "localhost")
    port: int = int(_env("MYSQL_PORT", "3306"))
    user: str = _env("MYSQL_USER", "healthmon")
    password: str = _env("MYSQL_PASSWORD", "healthmon123")
    database: str = _env("MYSQL_DB", "health_monitor")

    @property
    def url(self) -> str:
        return (
            f"mysql+pymysql://{self.user}:{self.password}"
            f"@{self.host}:{self.port}/{self.database}?charset=utf8mb4"
        )


@dataclass
class LLMConfig:
    provider: str = _env("LLM_PROVIDER", "zhipu")
    api_base: str = _env("ZHIPU_API_BASE", "https://api.z.ai/api/paas/v4")
    api_key: str = _env("ZHIPU_API_KEY")
    model: str = _env("ZHIPU_MODEL", _env("LLM_MODEL", "glm-5.1"))
    temperature: float = float(_env("LLM_TEMPERATURE", "0.4"))
    max_tokens: int = int(_env("LLM_MAX_TOKENS", "4096"))
    timeout: int = int(_env("LLM_TIMEOUT", "120"))


@dataclass
class EdgeConfig:
    upload_url: str = _env("UPLOAD_URL", "http://localhost:8000/api/upload")
    upload_interval: int = int(_env("UPLOAD_INTERVAL", "60"))  # seconds
    alert_cooldown: int = int(_env("ALERT_COOLDOWN", "300"))    # seconds
    window_size: int = int(_env("WINDOW_SIZE", "10"))           # records per batch


@dataclass
class APIConfig:
    host: str = _env("API_HOST", "0.0.0.0")
    port: int = int(_env("API_PORT", "8000"))


# ── Thresholds ───────────────────────────────────────────────
VITAL_THRESHOLDS = {
    "heart_rate": {"low": 50, "high": 120, "critical_high": 150, "phys_max": 220, "phys_min": 30},
    "bp_sys":     {"low": 90,  "high": 140, "critical_high": 180},
    "bp_dia":     {"low": 60,  "high": 90,  "critical_high": 120},
    "spo2":       {"low": 90,  "critical_low": 85},
    "temp":       {"low": 35.5, "high": 37.5, "critical_high": 39.0},
}

# ── Singleton configs ────────────────────────────────────────
mqtt_cfg = MQTTConfig()
influx_cfg = InfluxConfig()
mysql_cfg = MySQLConfig()
llm_cfg = LLMConfig()
edge_cfg = EdgeConfig()
api_cfg = APIConfig()
