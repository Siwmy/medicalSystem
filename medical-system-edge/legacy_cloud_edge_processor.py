"""
边缘层实时处理引擎 — 订阅 MQTT，滑动窗口去噪、阈值预警、脱敏、上报云端
"""
import json
import time
import hashlib
import logging
import threading
from collections import defaultdict, deque
from datetime import datetime
from typing import List, Dict, Any, Optional

import pandas as pd
import numpy as np
import requests
import paho.mqtt.client as mqtt

# 添加项目根目录到 Python 路径
import sys, os
CLOUD_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "medical-system-cloud"))
sys.path.insert(0, CLOUD_DIR)

from config import mqtt_cfg, edge_cfg, VITAL_THRESHOLDS

# ── 配置（优先使用 config 模块）────────────────────────────────
MQTT_BROKER   = mqtt_cfg.broker
MQTT_PORT     = mqtt_cfg.port
MQTT_TOPIC    = mqtt_cfg.topic
UPLOAD_URL    = edge_cfg.upload_url
UPLOAD_INTERVAL = edge_cfg.upload_interval
WINDOW_SIZE   = edge_cfg.window_size
ALERT_COOLDOWN = edge_cfg.alert_cooldown
LOG_FILE = "edge_alerts.log"

# ── 阈值定义 ─────────────────────────────────────────────────
THRESHOLDS = VITAL_THRESHOLDS

# ── 日志 ─────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [Edge] %(levelname)s %(message)s",
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
    ],
)
log = logging.getLogger("edge")

VITAL_FIELDS = ["heart_rate", "bp_sys", "bp_dia", "spo2", "temp"]


# ── 工具函数 ─────────────────────────────────────────────────

def desensitize(patient_id: str) -> str:
    """SHA256 脱敏"""
    return hashlib.sha256(patient_id.encode()).hexdigest()[:16]


def classify_severity(field: str, value: float) -> Optional[str]:
    """判断异常严重等级"""
    t = THRESHOLDS.get(field, {})
    if "critical_high" in t and value >= t["critical_high"]:
        return "critical"
    if "critical_low" in t and value <= t["critical_low"]:
        return "critical"
    if "high" in t and value >= t["high"]:
        return "warning"
    if "low" in t and value <= t["low"]:
        return "warning"
    return None


def is_physically_impossible(field: str, value: float) -> bool:
    """物理不可能值检测（传感器故障/极端噪声）"""
    t = THRESHOLDS.get(field, {})
    if "phys_max" in t and value > t["phys_max"]:
        return True
    if "phys_min" in t and value < t["phys_min"]:
        return True
    return False


# ── 滑动窗口处理器 ───────────────────────────────────────────

class WindowProcessor:
    """按 patient_id 维护滑动窗口，做去噪与统计"""

    def __init__(self, window_size: int = WINDOW_SIZE):
        self.window_size = window_size
        self.windows: Dict[str, deque] = defaultdict(lambda: deque(maxlen=window_size))
        self.alert_cooldowns: Dict[str, float] = {}  # key: "patient_hash:field" → last_alert_time

    def add(self, record: dict) -> dict:
        """添加记录，返回处理后的记录（含异常标记）"""
        pid = record["patient_id"]
        self.windows[pid].append(record)

        # 用窗口数据做异常检测
        alerts = self._check_thresholds(record)
        record["alerts"] = alerts
        record["has_alert"] = len(alerts) > 0
        return record

    def _check_thresholds(self, record: dict) -> list:
        """阈值检测 + 冷却"""
        alerts = []
        pid_hash = desensitize(record["patient_id"])
        now = time.time()

        for field in VITAL_FIELDS:
            val = record.get(field)
            if val is None:
                continue

            # 物理不可能值
            if is_physically_impossible(field, val):
                log.warning(f"物理异常: patient={pid_hash} {field}={val}")
                continue

            severity = classify_severity(field, val)
            if severity:
                cooldown_key = f"{pid_hash}:{field}"
                last = self.alert_cooldowns.get(cooldown_key, 0)
                if now - last >= ALERT_COOLDOWN:
                    self.alert_cooldowns[cooldown_key] = now
                    alert = {
                        "field": field,
                        "value": val,
                        "severity": severity,
                        "threshold": THRESHOLDS[field],
                        "message": f"{field} = {val} [{severity}]",
                    }
                    alerts.append(alert)
                    log.warning(f"⚠ 预警: {pid_hash} | {alert['message']}")
        return alerts

    def get_stats(self, patient_id: str) -> dict:
        """窗口统计量"""
        data = list(self.windows.get(patient_id, []))
        if not data:
            return {}
        df = pd.DataFrame(data)
        stats = {}
        for f in VITAL_FIELDS:
            if f in df.columns:
                stats[f] = {
                    "mean": round(df[f].mean(), 2),
                    "std": round(df[f].std(), 2),
                    "min": round(df[f].min(), 2),
                    "max": round(df[f].max(), 2),
                    "count": int(df[f].count()),
                }
        return stats


# ── 云端上报器 ───────────────────────────────────────────────

class CloudUploader:
    """批量上传处理后的数据到云端"""

    def __init__(self, upload_url: str, interval: int = UPLOAD_INTERVAL):
        self.upload_url = upload_url
        self.interval = interval
        self.buffer: List[Dict[str, Any]] = []
        self.lock = threading.Lock()

    def enqueue(self, record: dict):
        with self.lock:
            # 脱敏
            upload_record = {
                "patient_hash": desensitize(record["patient_id"]),
                "device_id": record["device_id"],
                "device_type": record.get("device_type", "unknown"),
                "timestamp": record["timestamp"],
                "heart_rate": record["heart_rate"],
                "bp_sys": record["bp_sys"],
                "bp_dia": record["bp_dia"],
                "spo2": record["spo2"],
                "temp": record["temp"],
                "has_alert": record.get("has_alert", False),
                "alerts": record.get("alerts", []),
            }
            self.buffer.append(upload_record)

    def flush(self):
        with self.lock:
            if not self.buffer:
                return
            batch = self.buffer.copy()
            self.buffer.clear()

        try:
            resp = requests.post(self.upload_url, json=batch, timeout=10)
            if resp.status_code == 200:
                log.info(f"☁ 已上报 {len(batch)} 条数据 → 云端")
            else:
                log.error(f"☁ 上报失败: HTTP {resp.status_code} — {resp.text[:200]}")
                # 失败重入队
                with self.lock:
                    self.buffer.extend(batch)
        except Exception as e:
            log.error(f"☁ 上报异常: {e}")
            with self.lock:
                self.buffer.extend(batch)

    def start_periodic_flush(self):
        """启动定时 flush 线程"""
        def _loop():
            while True:
                time.sleep(self.interval)
                self.flush()

        t = threading.Thread(target=_loop, daemon=True)
        t.start()
        log.info(f"☁ 定时上报已启动，间隔 {self.interval}s")


# ── MQTT 主循环 ──────────────────────────────────────────────

class EdgeProcessor:
    def __init__(self):
        self.window = WindowProcessor(WINDOW_SIZE)
        self.uploader = CloudUploader(UPLOAD_URL, UPLOAD_INTERVAL)
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id="edge-processor",
        )
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.msg_count = 0

    def _on_connect(self, client, userdata, flags, rc, properties=None):
        if rc == 0:
            log.info(f"✓ 已连接 MQTT Broker ({MQTT_BROKER}:{MQTT_PORT})")
            client.subscribe(MQTT_TOPIC, qos=1)
            log.info(f"✓ 已订阅: {MQTT_TOPIC}")
        else:
            log.error(f"✗ 连接失败: rc={rc}")

    def _on_message(self, client, userdata, msg):
        try:
            record = json.loads(msg.payload.decode())
            self.msg_count += 1

            # 滑动窗口处理 + 异常检测
            processed = self.window.add(record)

            # 入队等待批量上报
            self.uploader.enqueue(processed)

            if self.msg_count % 50 == 0:
                log.info(f"已处理 {self.msg_count} 条消息")

        except json.JSONDecodeError:
            log.warning(f"JSON 解析失败: {msg.payload[:100]}")
        except Exception as e:
            log.error(f"处理异常: {e}")

    def start(self):
        log.info("=" * 50)
        log.info("  Health Monitor — Edge Processor")
        log.info("=" * 50)
        self.uploader.start_periodic_flush()
        self.client.connect(MQTT_BROKER, MQTT_PORT, 60)
        try:
            self.client.loop_forever()
        except KeyboardInterrupt:
            log.info("\n正在关闭...")
            self.uploader.flush()
            self.client.disconnect()


if __name__ == "__main__":
    processor = EdgeProcessor()
    processor.start()
