"""Device simulator for edge-side testing."""
import logging
import math
import random
import struct
import threading
import time

from data_store import DataStore
from mqtt_handler import (
    DEVICE_TYPE_ECG_MONITOR,
    DEVICE_TYPE_SMART_WATCH,
    FRAME_FOOTER,
    FRAME_HEADER,
    MQTTHandler,
)

logger = logging.getLogger(__name__)


class DeviceSimulator:
    """Simulate both a smart watch and an ECG monitor."""

    def __init__(self):
        self.store = DataStore()
        self.handler = MQTTHandler()
        self._running = False
        self._thread = None
        self._t = 0

    def _generate_heart_rate(self):
        base = 72 + 8 * math.sin(self._t * 0.02)
        noise = random.gauss(0, 2)
        spike = random.choice([0, 0, 0, 0, 0, 0, 0, 15, -10])
        return max(40, min(180, round(base + noise + spike)))

    def _generate_blood_pressure(self):
        sys_base = 120 + 10 * math.sin(self._t * 0.015) + random.gauss(0, 3)
        dia_base = 80 + 6 * math.sin(self._t * 0.015 + 0.5) + random.gauss(0, 2)
        spike = random.choice([0, 0, 0, 0, 0, 20, -15])
        sys_val = max(70, min(200, round(sys_base + spike)))
        dia_val = max(40, min(130, round(dia_base + spike * 0.5)))
        return sys_val, dia_val

    def _generate_blood_oxygen(self):
        base = 97 + 1.5 * math.sin(self._t * 0.01)
        noise = random.gauss(0, 0.5)
        drop = random.choice([0, 0, 0, 0, 0, 0, -4])
        return max(85, min(100, round(base + noise + drop)))

    def _generate_temperature(self):
        base = 36.5 + 0.3 * math.sin(self._t * 0.008)
        noise = random.gauss(0, 0.1)
        fever = random.choice([0, 0, 0, 0, 0, 0, 0, 1.5])
        return max(34.0, min(42.0, round(base + noise + fever, 1)))

    def _generate_ecg_segment(self, sample_rate=250, duration=2.0):
        samples = []
        total = int(sample_rate * duration)
        beat_interval = max(0.45, 60.0 / max(self._generate_heart_rate(), 50))
        pvc_index = random.choice([-1, -1, -1, int(sample_rate * duration * 0.65)])

        for i in range(total):
            t = i / sample_rate
            phase = t % beat_interval
            baseline = 0.03 * math.sin(2 * math.pi * 0.3 * t)
            p_wave = 0.08 * math.exp(-((phase - 0.12) ** 2) / 0.0015)
            q_wave = -0.12 * math.exp(-((phase - 0.18) ** 2) / 0.0003)
            r_wave = 1.1 * math.exp(-((phase - 0.2) ** 2) / 0.00018)
            s_wave = -0.2 * math.exp(-((phase - 0.23) ** 2) / 0.0004)
            t_wave = 0.28 * math.exp(-((phase - 0.38) ** 2) / 0.006)
            noise = random.gauss(0, 0.015)
            value = baseline + p_wave + q_wave + r_wave + s_wave + t_wave + noise
            if pvc_index == i:
                value += 0.9
            samples.append(round(value, 4))

        return samples

    def generate_frame(self) -> bytes:
        hr = self._generate_heart_rate()
        bp_sys, bp_dia = self._generate_blood_pressure()
        spo2 = self._generate_blood_oxygen()
        temp_raw = int(self._generate_temperature() * 10)
        return struct.pack(
            "<2sIHHHHBH2s",
            FRAME_HEADER,
            0x00000001,
            0x01,
            hr,
            bp_sys,
            bp_dia,
            spo2,
            temp_raw,
            FRAME_FOOTER,
        )

    def _build_watch_payload(self):
        hr = self._generate_heart_rate()
        bp_sys, bp_dia = self._generate_blood_pressure()
        spo2 = self._generate_blood_oxygen()
        temp = self._generate_temperature()
        return {
            "device_id": "watch_001",
            "device_type": DEVICE_TYPE_SMART_WATCH,
            "heart_rate": hr,
            "blood_pressure_systolic": bp_sys,
            "blood_pressure_diastolic": bp_dia,
            "blood_oxygen": spo2,
            "temperature": temp,
        }

    def _build_ecg_monitor_payload(self):
        hr = self._generate_heart_rate()
        bp_sys, bp_dia = self._generate_blood_pressure()
        spo2 = self._generate_blood_oxygen()
        temp = self._generate_temperature()
        return {
            "device_id": "ecg_001",
            "device_type": DEVICE_TYPE_ECG_MONITOR,
            "heart_rate": hr,
            "blood_pressure_systolic": bp_sys,
            "blood_pressure_diastolic": bp_dia,
            "blood_oxygen": spo2,
            "temperature": temp,
            "ecg": self._generate_ecg_segment(),
            "ecg_sample_rate": 250,
        }

    def _run(self):
        logger.info("Device simulator started (1Hz)")
        while self._running:
            self._t += 1
            watch_payload = self._build_watch_payload()
            ecg_payload = self._build_ecg_monitor_payload()

            self.handler.on_message("health/device/watch", watch_payload)
            self.handler.on_message("health/device/ecg", ecg_payload)
            time.sleep(1)

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self):
        self._running = False
        if self._thread:
            self._thread.join(timeout=3)
