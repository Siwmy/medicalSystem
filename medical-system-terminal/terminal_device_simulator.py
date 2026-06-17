"""Terminal-side device simulator for smart watches and ECG monitors.

Features:
- Switch between `smart_watch` and `ecg_monitor`
- MQTT-based connection to the edge node / broker
- Connection status and heartbeat publishing
- Two data sources:
  1. generated: synthetic telemetry / ECG waveform
  2. file: replay telemetry from JSON/JSONL/CSV/TXT files
- Subscribe to downlink command topics for future device control simulation

Recommended MQTT topics:
- Telemetry: `health/device/<device_type>/<device_id>/telemetry`
- Status: `health/device/<device_type>/<device_id>/status`
- Command: `health/device/<device_id>/command`

The current edge node already subscribes to `health/device/#`, so this simulator
is compatible with the existing edge-side code.
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import math
import random
import signal
import sys
import threading
import time
from pathlib import Path

import paho.mqtt.client as mqtt

DEVICE_TYPE_SMART_WATCH = "smart_watch"
DEVICE_TYPE_ECG_MONITOR = "ecg_monitor"
DEVICE_TYPE_ALL = "all"
SUPPORTED_DEVICE_TYPES = {DEVICE_TYPE_SMART_WATCH, DEVICE_TYPE_ECG_MONITOR, DEVICE_TYPE_ALL}
SOURCE_GENERATED = "generated"
SOURCE_FILE = "file"

logger = logging.getLogger("terminal_device_simulator")


def parse_args():
    parser = argparse.ArgumentParser(description="MQTT terminal simulator for smart watch / ECG monitor.")
    parser.add_argument(
        "--device-type",
        choices=sorted(SUPPORTED_DEVICE_TYPES),
        help="Device type to simulate. If omitted, interactive prompt will be used.",
    )
    parser.add_argument("--device-id", help="Device identifier. Defaults depend on device type.")
    parser.add_argument("--source", choices=[SOURCE_GENERATED, SOURCE_FILE], default=SOURCE_GENERATED)
    parser.add_argument("--data-file", type=Path, help="Input file for replay mode.")
    parser.add_argument("--broker-host", default="127.0.0.1")
    parser.add_argument("--broker-port", type=int, default=1883)
    parser.add_argument("--username")
    parser.add_argument("--password")
    parser.add_argument("--qos", type=int, default=1)
    parser.add_argument("--interval", type=float, default=5.0, help="Publish interval in seconds.")
    parser.add_argument("--patients", type=int, default=3, help="Number of patients to simulate in --device-type all mode.")
    parser.add_argument("--ecg-sample-rate", type=int, default=250)
    parser.add_argument("--ecg-window-seconds", type=float, default=2.0)
    parser.add_argument("--log-level", default="INFO")
    return parser.parse_args()


def choose_device_type(initial_value: str | None) -> str:
    if initial_value:
        return initial_value
    print("请选择模拟设备类型：")
    print("1. smart_watch")
    print("2. ecg_monitor")
    print("3. all")
    choice = input("输入 1、2 或 3: ").strip()
    if choice == "3":
        return DEVICE_TYPE_ALL
    return DEVICE_TYPE_ECG_MONITOR if choice == "2" else DEVICE_TYPE_SMART_WATCH


def default_device_id(device_type: str) -> str:
    if device_type == DEVICE_TYPE_ECG_MONITOR:
        return "ecg_terminal_001"
    if device_type == DEVICE_TYPE_ALL:
        return "terminal_001"
    return "watch_terminal_001"


class GeneratedSignalSource:
    """Synthetic data generator for both device types."""

    def __init__(self, device_type: str, ecg_sample_rate: int, ecg_window_seconds: float):
        self.device_type = device_type
        self.ecg_sample_rate = ecg_sample_rate
        self.ecg_window_seconds = ecg_window_seconds
        self._t = 0

    def next_payload(self, device_id: str) -> dict:
        self._t += 1
        self._current_device_id = device_id
        bp_sys, bp_dia = self._generate_blood_pressure()
        payload = {
            "device_id": device_id,
            "device_type": self.device_type,
            "protocol_version": "v1",
            "timestamp": time.time(),
            "heart_rate": self._generate_heart_rate(),
            "blood_pressure_systolic": bp_sys,
            "blood_pressure_diastolic": bp_dia,
            "blood_oxygen": self._generate_blood_oxygen(),
            "temperature": self._generate_temperature(),
        }
        if self.device_type == DEVICE_TYPE_ECG_MONITOR:
            payload["ecg_sample_rate"] = self.ecg_sample_rate
            payload["ecg"] = self._generate_ecg_segment(
                sample_rate=self.ecg_sample_rate,
                duration=self.ecg_window_seconds,
            )
        return payload

    def _patient_number(self):
        suffix = str(getattr(self, "_current_device_id", "")).rsplit("_", 1)[-1]
        return int(suffix) if suffix.isdigit() else 0

    def _in_patient_window(self, patient_number, period, start, end):
        return self._patient_number() == patient_number and start <= (self._t % period) < end

    def _generate_heart_rate(self):
        if self._in_patient_window(1, 60, 10, 20):
            return max(40, min(180, round(132 + random.gauss(0, 3))))
        base = 72 + 8 * math.sin(self._t * 0.02)
        noise = random.gauss(0, 2)
        spike = random.choice([0, 0, 0, 0, 0, 0, 12, -8])
        return max(40, min(180, round(base + noise + spike)))

    def _generate_blood_pressure(self):
        if self._in_patient_window(3, 55, 12, 24):
            sys_val = round(168 + random.gauss(0, 4))
            dia_val = round(104 + random.gauss(0, 3))
            return max(70, min(200, sys_val)), max(40, min(130, dia_val))
        sys_base = 120 + 10 * math.sin(self._t * 0.015) + random.gauss(0, 3)
        dia_base = 80 + 6 * math.sin(self._t * 0.015 + 0.5) + random.gauss(0, 2)
        spike = random.choice([0, 0, 0, 15, -10])
        sys_val = max(70, min(200, round(sys_base + spike)))
        dia_val = max(40, min(130, round(dia_base + spike * 0.5)))
        return sys_val, dia_val

    def _generate_blood_oxygen(self):
        if self._in_patient_window(2, 50, 8, 18):
            return max(85, min(100, round(89 + random.gauss(0, 1))))
        base = 97 + 1.2 * math.sin(self._t * 0.01)
        noise = random.gauss(0, 0.4)
        drop = random.choice([0, 0, 0, 0, -3])
        return max(85, min(100, round(base + noise + drop)))

    def _generate_temperature(self):
        if self._in_patient_window(1, 70, 30, 42):
            return max(34.0, min(42.0, round(38.2 + random.gauss(0, 0.12), 1)))
        base = 36.5 + 0.3 * math.sin(self._t * 0.008)
        noise = random.gauss(0, 0.08)
        fever = random.choice([0, 0, 0, 0, 0.8])
        return max(34.0, min(42.0, round(base + noise + fever, 1)))

    def _generate_ecg_segment(self, sample_rate=250, duration=2.0):
        samples = []
        total = int(sample_rate * duration)

        # 基础心率，加入随机波动模拟节律不齐
        base_hr = max(50, self._generate_heart_rate())

        # 25% 概率注入房颤样节律（RR间期随机化），25% 概率心率偏高
        afib_mode = random.random() < 0.25
        tachy_mode = not afib_mode and random.random() < 0.25

        # 预计算每个心拍的 beat_interval 和是否有 PVC
        beat_intervals = []
        pvc_flags = []
        t_cursor = 0.0
        while t_cursor < duration + max(0.5, 60.0 / base_hr):
            hr_for_beat = base_hr
            if afib_mode:
                hr_for_beat = base_hr + random.gauss(0, 18)  # 房颤：RR间期高度不规则
            elif tachy_mode:
                hr_for_beat = base_hr + random.gauss(8, 4)   # 心率偏高
            else:
                hr_for_beat = base_hr + random.gauss(0, 3)   # 正常轻微波动

            interval = max(0.35, 60.0 / max(hr_for_beat, 35))
            beat_intervals.append(interval)
            pvc_flags.append(random.random() < 0.18)  # 18% 概率早搏
            t_cursor += interval

        # 逐采样点合成波形
        beat_idx = 0
        phase_in_beat = 0.0
        current_interval = beat_intervals[0] if beat_intervals else 0.8
        for i in range(total):
            t = i / sample_rate

            # 推进心拍
            while phase_in_beat >= current_interval and beat_idx < len(beat_intervals) - 1:
                phase_in_beat -= current_interval
                beat_idx += 1
                current_interval = beat_intervals[beat_idx]

            phase = phase_in_beat
            baseline = 0.03 * math.sin(2 * math.pi * 0.3 * t)

            # 波形幅度随机微调，模拟信号质量波动
            amp_scale = 1.0 + random.gauss(0, 0.06) if random.random() < 0.08 else 1.0

            p_wave = 0.08 * amp_scale * math.exp(-((phase - 0.12) ** 2) / 0.0015)
            q_wave = -0.12 * amp_scale * math.exp(-((phase - 0.18) ** 2) / 0.0003)
            r_wave = 1.1 * amp_scale * math.exp(-((phase - 0.2) ** 2) / 0.00018)
            s_wave = -0.2 * amp_scale * math.exp(-((phase - 0.23) ** 2) / 0.0004)
            t_wave = 0.28 * amp_scale * math.exp(-((phase - 0.38) ** 2) / 0.006)

            # 噪声偶尔加大，模拟接触不良
            noise_level = 0.06 if random.random() < 0.06 else 0.015
            noise = random.gauss(0, noise_level)

            value = baseline + p_wave + q_wave + r_wave + s_wave + t_wave + noise

            # PVC 宽大畸形
            if pvc_flags[beat_idx]:
                pvc_phase = phase
                pvc_wide = 1.6 * math.exp(-((pvc_phase - 0.22) ** 2) / 0.0006)
                pvc_neg = -0.7 * math.exp(-((pvc_phase - 0.26) ** 2) / 0.0012)
                value += pvc_wide + pvc_neg

            samples.append(round(value, 4))
            phase_in_beat += 1.0 / sample_rate

        return samples


class FileReplaySource:
    """Replay data from JSON / JSONL / CSV / TXT files."""

    def __init__(self, device_type: str, data_file: Path, ecg_sample_rate: int, ecg_window_seconds: float):
        if data_file is None:
            raise ValueError("Replay mode requires --data-file")
        self.device_type = device_type
        self.data_file = data_file
        self.ecg_sample_rate = ecg_sample_rate
        self.ecg_window_seconds = ecg_window_seconds
        self.records = self._load_records()
        if not self.records:
            raise ValueError(f"No records loaded from {data_file}")
        self._index = 0

    def next_payload(self, device_id: str) -> dict:
        record = dict(self.records[self._index])
        self._index = (self._index + 1) % len(self.records)
        record["device_id"] = device_id
        record["device_type"] = self.device_type
        record["protocol_version"] = record.get("protocol_version", "v1")
        record["timestamp"] = time.time()
        return record

    def _load_records(self) -> list[dict]:
        suffix = self.data_file.suffix.lower()
        if suffix == ".json":
            return self._load_json()
        if suffix == ".jsonl":
            return self._load_jsonl()
        if suffix == ".csv":
            if self.device_type == DEVICE_TYPE_ECG_MONITOR:
                return self._load_ecg_waveform_csv()
            return self._load_watch_csv()
        if suffix in {".txt", ".log"} and self.device_type == DEVICE_TYPE_ECG_MONITOR:
            return self._load_ecg_waveform_txt()
        raise ValueError(f"Unsupported replay file format: {self.data_file.suffix}")

    def _load_json(self) -> list[dict]:
        content = json.loads(self.data_file.read_text(encoding="utf-8"))
        if isinstance(content, dict):
            content = [content]
        if not isinstance(content, list):
            raise ValueError("JSON replay file must contain an object or a list of objects")
        return [self._normalize_record(item) for item in content]

    def _load_jsonl(self) -> list[dict]:
        records = []
        for line in self.data_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line:
                records.append(self._normalize_record(json.loads(line)))
        return records

    def _load_watch_csv(self) -> list[dict]:
        records = []
        with self.data_file.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                record = {
                    "heart_rate": self._to_int(row.get("heart_rate") or row.get("hr")),
                    "blood_pressure_systolic": self._to_int(row.get("blood_pressure_systolic") or row.get("bp_sys")),
                    "blood_pressure_diastolic": self._to_int(row.get("blood_pressure_diastolic") or row.get("bp_dia")),
                    "blood_oxygen": self._to_int(row.get("blood_oxygen") or row.get("spo2")),
                    "temperature": self._to_float(row.get("temperature") or row.get("temp")),
                }
                records.append(self._normalize_record(record))
        return records

    def _load_ecg_waveform_csv(self) -> list[dict]:
        samples = []
        with self.data_file.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.reader(f)
            for row in reader:
                if not row:
                    continue
                try:
                    samples.append(float(row[0]))
                except ValueError:
                    continue
        return self._chunk_waveform(samples)

    def _load_ecg_waveform_txt(self) -> list[dict]:
        samples = []
        for line in self.data_file.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                samples.append(float(line.split(",")[0]))
            except ValueError:
                continue
        return self._chunk_waveform(samples)

    def _chunk_waveform(self, samples: list[float]) -> list[dict]:
        window_len = int(self.ecg_sample_rate * self.ecg_window_seconds)
        if window_len <= 0:
            raise ValueError("ECG window length must be positive")
        if len(samples) < window_len:
            raise ValueError("ECG waveform file is shorter than one window")

        records = []
        step = window_len
        for start in range(0, len(samples) - window_len + 1, step):
            segment = samples[start : start + window_len]
            records.append(
                self._normalize_record(
                    {
                        "heart_rate": None,
                        "blood_pressure_systolic": None,
                        "blood_pressure_diastolic": None,
                        "blood_oxygen": None,
                        "temperature": None,
                        "ecg_sample_rate": self.ecg_sample_rate,
                        "ecg": [round(v, 4) for v in segment],
                    }
                )
            )
        return records

    def _normalize_record(self, record: dict) -> dict:
        normalized = dict(record)
        if self.device_type == DEVICE_TYPE_ECG_MONITOR:
            normalized.setdefault("ecg_sample_rate", self.ecg_sample_rate)
            if "ecg" in normalized and isinstance(normalized["ecg"], str):
                normalized["ecg"] = [float(item) for item in normalized["ecg"].split(",") if item.strip()]
        return normalized

    @staticmethod
    def _to_int(value):
        if value in {None, ""}:
            return None
        return int(float(value))

    @staticmethod
    def _to_float(value):
        if value in {None, ""}:
            return None
        return float(value)


class TerminalDeviceSimulator:
    def __init__(self, args):
        self.args = args
        self.device_type = args.device_type
        self.device_id = args.device_id or default_device_id(self.device_type)
        self.connection_state = "disconnected"
        self.last_publish_time = None
        self._stop_event = threading.Event()
        self._client = mqtt.Client(client_id=f"terminal-sim-{self.device_id}")
        if args.username:
            self._client.username_pw_set(args.username, args.password)
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_message = self._on_message

        if args.source == SOURCE_FILE:
            self.source = FileReplaySource(
                device_type=self.device_type,
                data_file=args.data_file,
                ecg_sample_rate=args.ecg_sample_rate,
                ecg_window_seconds=args.ecg_window_seconds,
            )
        else:
            self.source = GeneratedSignalSource(
                device_type=self.device_type,
                ecg_sample_rate=args.ecg_sample_rate,
                ecg_window_seconds=args.ecg_window_seconds,
            )

    @property
    def telemetry_topic(self) -> str:
        return f"health/device/{self.device_type}/{self.device_id}/telemetry"

    @property
    def status_topic(self) -> str:
        return f"health/device/{self.device_type}/{self.device_id}/status"

    @property
    def command_topics(self) -> list[str]:
        return [
            f"health/device/{self.device_id}/command",
            f"health/device/{self.device_type}/{self.device_id}/command",
            f"health/device/{self.device_type}/command",
        ]

    def _on_connect(self, client, userdata, flags, rc):
        self.connection_state = "connected" if rc == 0 else f"connect_failed:{rc}"
        logger.info("MQTT connect result: %s", self.connection_state)
        if rc == 0:
            for topic in self.command_topics:
                client.subscribe(topic, qos=self.args.qos)
                logger.info("Subscribed command topic: %s", topic)
            self._publish_status("online")

    def _on_disconnect(self, client, userdata, rc):
        self.connection_state = "disconnected"
        logger.warning("MQTT disconnected: rc=%s", rc)

    def _on_message(self, client, userdata, msg):
        payload = msg.payload.decode("utf-8", errors="replace")
        logger.info("Received downlink command | topic=%s payload=%s", msg.topic, payload)

    def _publish_status(self, state: str):
        status_payload = {
            "patient_id": self.device_id,
            "device_id": self.device_id,
            "device_type": self.device_type,
            "state": state,
            "timestamp": time.time(),
            "connection_state": self.connection_state,
            "source": self.args.source,
        }
        self._client.publish(self.status_topic, json.dumps(status_payload, ensure_ascii=False), qos=self.args.qos)

    def _publish_payload(self, payload: dict):
        payload.setdefault("patient_id", self.device_id)
        self._client.publish(self.telemetry_topic, json.dumps(payload, ensure_ascii=False), qos=self.args.qos)
        self.last_publish_time = time.time()
        logger.info(
            "Published telemetry | device=%s type=%s topic=%s",
            self.device_id,
            self.device_type,
            self.telemetry_topic,
        )

    def run(self):
        logger.info(
            "Starting terminal simulator | device_id=%s device_type=%s source=%s broker=%s:%s",
            self.device_id,
            self.device_type,
            self.args.source,
            self.args.broker_host,
            self.args.broker_port,
        )
        self._client.connect(self.args.broker_host, self.args.broker_port, keepalive=30)
        self._client.loop_start()
        try:
            while not self._stop_event.is_set():
                payload = self.source.next_payload(self.device_id)
                self._publish_payload(payload)
                self._publish_status("online")
                time.sleep(self.args.interval)
        finally:
            try:
                self._publish_status("offline")
            except Exception:
                pass
            self._client.loop_stop()
            self._client.disconnect()

    def stop(self, *_args):
        logger.info("Stopping terminal simulator...")
        self._stop_event.set()


def _clone_args_for_device(args, device_type: str, device_id: str):
    cloned = argparse.Namespace(**vars(args))
    cloned.device_type = device_type
    cloned.device_id = device_id
    return cloned


def run_all_simulators(args):
    if args.source == SOURCE_FILE:
        raise ValueError("--device-type all does not support --source file; start replay devices separately.")

    base_id = args.device_id or "patient"
    patient_count = max(int(args.patients or 3), 1)
    specs = [
        (DEVICE_TYPE_ECG_MONITOR, f"{base_id}_{index:03d}")
        for index in range(1, patient_count + 1)
    ]
    simulators = [
        TerminalDeviceSimulator(_clone_args_for_device(args, device_type, device_id))
        for device_type, device_id in specs
    ]

    def stop_all(*_args):
        logger.info("Stopping all terminal simulators...")
        for simulator in simulators:
            simulator.stop()

    signal.signal(signal.SIGINT, stop_all)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, stop_all)

    threads = [
        threading.Thread(target=simulator.run, daemon=True, name=f"sim-{simulator.device_id}")
        for simulator in simulators
    ]
    for thread in threads:
        thread.start()

    try:
        while any(thread.is_alive() for thread in threads):
            time.sleep(0.5)
    except KeyboardInterrupt:
        stop_all()
    finally:
        for thread in threads:
            thread.join(timeout=3)


def main():
    args = parse_args()
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper(), logging.INFO),
        format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    )
    args.device_type = choose_device_type(args.device_type)
    if args.device_type == DEVICE_TYPE_ALL:
        try:
            run_all_simulators(args)
        except Exception as exc:
            logger.exception("All-device simulator failed: %s", exc)
            sys.exit(1)
        return

    simulator = TerminalDeviceSimulator(args)
    signal.signal(signal.SIGINT, simulator.stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, simulator.stop)
    try:
        simulator.run()
    except KeyboardInterrupt:
        simulator.stop()
    except Exception as exc:
        logger.exception("Simulator failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
