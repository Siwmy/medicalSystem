"""In-memory edge-side data store."""
import time
from collections import deque
from threading import Lock

MAX_POINTS = 3600
MAX_ALERTS = 10000


class DataStore:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init()
        return cls._instance

    def _init(self):
        self._lock = Lock()
        self.data = {
            "heart_rate": deque(maxlen=MAX_POINTS),
            "blood_pressure_systolic": deque(maxlen=MAX_POINTS),
            "blood_pressure_diastolic": deque(maxlen=MAX_POINTS),
            "blood_oxygen": deque(maxlen=MAX_POINTS),
            "temperature": deque(maxlen=MAX_POINTS),
            "sleep": deque(maxlen=MAX_POINTS),
        }
        self.alerts = deque(maxlen=MAX_ALERTS)
        self.analysis = {}
        self.ecg_segments = deque(maxlen=120)
        self.devices = {}
        self.device_status = {
            "online": False,
            "last_heartbeat": 0,
            "last_device_id": None,
            "last_device_type": None,
            "last_topic": None,
        }

    def push(self, metric, value, ts=None, device_id=None, device_type=None):
        if ts is None:
            ts = time.time()
        point = {"value": value, "time": ts}
        if device_id is not None:
            point["device_id"] = str(device_id)
        if device_type is not None:
            point["device_type"] = device_type
        with self._lock:
            if metric in self.data:
                self.data[metric].append(point)

    def push_batch(self, payload: dict, ts=None, device_id=None, device_type=None):
        if ts is None:
            ts = time.time()
        with self._lock:
            for metric, value in payload.items():
                if metric in self.data:
                    point = {"value": value, "time": ts}
                    if device_id is not None:
                        point["device_id"] = str(device_id)
                    if device_type is not None:
                        point["device_type"] = device_type
                    self.data[metric].append(point)

    def get_latest(self, metric):
        with self._lock:
            d = self.data.get(metric)
            return d[-1] if d and len(d) > 0 else None

    def get_history(self, metric, seconds=600, device_id=None):
        cutoff = time.time() - seconds
        with self._lock:
            d = self.data.get(metric, deque())
            history = [p for p in d if p["time"] >= cutoff]
            if device_id:
                history = [p for p in history if str(p.get("device_id")) == str(device_id)]
            return history

    def get_all_latest(self):
        result = {}
        with self._lock:
            for metric, d in self.data.items():
                result[metric] = d[-1] if d and len(d) > 0 else None
        return result

    def update_analysis(self, payload: dict):
        with self._lock:
            for metric, info in payload.items():
                self.analysis[metric] = dict(info)

    def get_analysis(self, metric):
        with self._lock:
            info = self.analysis.get(metric)
            return dict(info) if info else None

    def get_all_analysis(self):
        with self._lock:
            return {metric: dict(info) for metric, info in self.analysis.items()}

    def push_ecg_segment(self, samples, analysis, ts=None, device_id=None, device_type=None):
        if ts is None:
            ts = time.time()
        segment = {
            "time": ts,
            "samples": list(samples),
            "analysis": dict(analysis) if analysis else None,
        }
        if device_id is not None:
            segment["device_id"] = str(device_id)
        if device_type is not None:
            segment["device_type"] = device_type
        with self._lock:
            self.ecg_segments.append(segment)

    def get_latest_ecg_segment(self):
        with self._lock:
            return dict(self.ecg_segments[-1]) if self.ecg_segments else None

    def get_recent_ecg_segments(self, limit=10):
        with self._lock:
            return list(self.ecg_segments)[-limit:]

    def add_alert(self, level, metric, message, value=None, patient_id=None):
        alert = {
            "time": time.time(),
            "level": level,
            "metric": metric,
            "message": message,
            "value": value,
            "patient_id": str(patient_id) if patient_id is not None else None,
        }
        with self._lock:
            self.alerts.append(alert)
        return alert

    def get_alerts(self, limit=20, patient_id=None):
        with self._lock:
            alerts = list(self.alerts)
            if patient_id:
                alerts = [alert for alert in alerts if str(alert.get("patient_id")) == str(patient_id)]
            return alerts[-limit:]

    def update_device_status(self, online, device_id=None, device_type=None, topic=None):
        now = time.time()
        device_id_str = str(device_id) if device_id is not None else None
        with self._lock:
            self.device_status["online"] = online
            self.device_status["last_heartbeat"] = now
            self.device_status["last_device_id"] = device_id_str
            self.device_status["last_device_type"] = device_type
            self.device_status["last_topic"] = topic

            if device_id_str is not None:
                device_info = self.devices.get(
                    device_id_str,
                    {
                        "device_id": device_id_str,
                        "device_type": device_type or "unknown",
                        "first_seen": now,
                    },
                )
                device_info["device_type"] = device_type or device_info.get("device_type", "unknown")
                device_info["online"] = online
                device_info["last_seen"] = now
                if topic:
                    device_info["last_topic"] = topic
                self.devices[device_id_str] = device_info

    def get_device_status(self):
        with self._lock:
            return dict(self.device_status)

    def get_devices(self):
        with self._lock:
            return [dict(info) for info in self.devices.values()]

    def _latest_metric_for_device_unlocked(self, metric, device_id):
        d = self.data.get(metric, deque())
        for point in reversed(d):
            if str(point.get("device_id")) == str(device_id):
                return dict(point)
        return None

    def _latest_ecg_for_device_unlocked(self, device_id):
        for segment in reversed(self.ecg_segments):
            if str(segment.get("device_id")) == str(device_id):
                return dict(segment)
        return None

    @staticmethod
    def _patient_sort_key(patient):
        patient_id = str(patient.get("patient_id", ""))
        prefix, _, suffix = patient_id.rpartition("_")
        if suffix.isdigit():
            return (prefix, int(suffix), patient_id)
        return (patient_id, 0, patient_id)

    def get_online_patients(self):
        with self._lock:
            patients = []
            for device_id, info in self.devices.items():
                if not info.get("online"):
                    continue
                patient = dict(info)
                patient["patient_id"] = str(device_id)
                patient["latest"] = {
                    metric: self._latest_metric_for_device_unlocked(metric, device_id)
                    for metric in self.data
                    if metric != "sleep"
                }
                patient["ecg"] = self._latest_ecg_for_device_unlocked(device_id)
                patients.append(patient)
            return sorted(patients, key=self._patient_sort_key)
