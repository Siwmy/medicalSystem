"""
数据模拟器 — 模拟多台可穿戴设备，周期性发布 MQTT 体征数据
支持多患者、异常注入、趋势与噪声
"""
import json
import time
import math
import random
import hashlib
import argparse
import threading
from datetime import datetime, timezone

import paho.mqtt.client as mqtt


# ── 生理基线参数 ─────────────────────────────────────────────
PATIENT_PROFILES = [
    {"id": "P10001", "age": 35, "gender": "M", "base_hr": 72,  "base_sys": 120, "base_dia": 78,  "base_spo2": 98, "base_temp": 36.6},
    {"id": "P10002", "age": 58, "gender": "F", "base_hr": 78,  "base_sys": 135, "base_dia": 85,  "base_spo2": 96, "base_temp": 36.4},
    {"id": "P10003", "age": 28, "gender": "M", "base_hr": 65,  "base_sys": 115, "base_dia": 72,  "base_spo2": 99, "base_temp": 36.7},
    {"id": "P10004", "age": 45, "gender": "F", "base_hr": 82,  "base_sys": 128, "base_dia": 82,  "base_spo2": 97, "base_temp": 36.5},
    {"id": "P10005", "age": 67, "gender": "M", "base_hr": 70,  "base_sys": 142, "base_dia": 88,  "base_spo2": 95, "base_temp": 36.3},
]

DEVICE_TYPES = ["watch_01", "watch_02", "bp_monitor", "sp02_sensor"]


def noise(amplitude: float = 1.0) -> float:
    """高斯噪声"""
    return random.gauss(0, amplitude)


def circadian_modifier(t: datetime) -> float:
    """昼夜节律修正 — 夜间心率偏低"""
    hour = t.hour + t.minute / 60
    return -8 * math.sin(math.pi * (hour - 6) / 12)  # 凌晨最低


def inject_anomaly(base_val: float, field: str, anomaly_rate: float = 0.02) -> float:
    """随机注入异常值（模拟疾病/运动场景）"""
    if random.random() > anomaly_rate:
        return base_val
    if field == "heart_rate":
        return random.choice([35, 160, 180])  # 心动过缓/过速
    if field == "spo2":
        return random.choice([82, 85, 87])     # 低血氧
    if field == "bp_sys":
        return random.choice([175, 190])       # 高血压
    if field == "bp_dia":
        return random.choice([110, 115])
    if field == "temp":
        return random.choice([39.2, 39.8])     # 高热
    return base_val


def generate_reading(profile: dict, device_id: str, anomaly_rate: float = 0.02) -> dict:
    """生成一条完整的体征数据（含噪声和异常注入）"""
    now = datetime.now()
    circadian = circadian_modifier(now)

    hr_base = profile["base_hr"] + circadian + noise(3)
    sys_base = profile["base_sys"] + noise(4)
    dia_base = profile["base_dia"] + noise(3)
    spo2_base = profile["base_spo2"] + noise(0.3)
    temp_base = profile["base_temp"] + noise(0.15)

    # 异常注入（每个字段独立触发一次）
    hr_val  = inject_anomaly(hr_base,  "heart_rate", anomaly_rate)
    sys_val = inject_anomaly(sys_base, "bp_sys",     anomaly_rate)
    dia_val = inject_anomaly(dia_base, "bp_dia",     anomaly_rate)
    spo2_val= inject_anomaly(spo2_base,"spo2",       anomaly_rate)
    temp_val= inject_anomaly(temp_base,"temp",       anomaly_rate)

    return {
        "patient_id": profile["id"],
        "device_id": device_id,
        "timestamp": int(now.timestamp()),
        "heart_rate": round(max(30,  min(220, hr_val)),  1),
        "bp_sys":     round(max(60,  min(220, sys_val)), 1),
        "bp_dia":     round(max(40,  min(140, dia_val)), 1),
        "spo2":       round(max(70,  min(100, spo2_val)),1),
        "temp":       round(max(34,  min(42,  temp_val)),2),
    }


def run_simulator(broker: str, port: int, interval: float, patient_count: int, anomaly_rate: float):
    """主循环：多线程模拟多设备"""
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="simulator-main")
    client.connect(broker, port, 60)
    client.loop_start()

    profiles = PATIENT_PROFILES[:patient_count]
    print(f"[Simulator] 已启动 — {len(profiles)} 患者, 间隔 {interval}s, 异常率 {anomaly_rate}")
    print(f"[Simulator] Broker → {broker}:{port}")

    tick = 0
    try:
        while True:
            for p in profiles:
                device = random.choice(DEVICE_TYPES)
                reading = generate_reading(p, device, anomaly_rate=anomaly_rate)

                topic = f"devices/{device}/data"
                payload = json.dumps(reading, ensure_ascii=False)
                client.publish(topic, payload, qos=1)

                ts = datetime.fromtimestamp(reading["timestamp"]).strftime("%H:%M:%S")
                if tick % 10 == 0:
                    print(f"  [{ts}] {p['id']} | HR={reading['heart_rate']} "
                          f"BP={reading['bp_sys']}/{reading['bp_dia']} "
                          f"SpO2={reading['spo2']} T={reading['temp']}")

            tick += 1
            time.sleep(interval)
    except KeyboardInterrupt:
        print("\n[Simulator] 已停止")
    finally:
        client.loop_stop()
        client.disconnect()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Health Monitor Data Simulator")
    parser.add_argument("--broker", default="localhost", help="MQTT broker host")
    parser.add_argument("--port", type=int, default=1883, help="MQTT broker port")
    parser.add_argument("--interval", type=float, default=2.0, help="Seconds between readings")
    parser.add_argument("--patients", type=int, default=3, help="Number of patients to simulate")
    parser.add_argument("--anomaly-rate", type=float, default=0.03, help="Anomaly injection rate")
    args = parser.parse_args()

    run_simulator(args.broker, args.port, args.interval, args.patients, args.anomaly_rate)
