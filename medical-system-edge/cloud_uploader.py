"""Cloud upload worker for edge-to-cloud batch transmission."""
import hashlib
import json
import logging
import os
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

CLOUD_FIELD_ALIASES = {
    "heart_rate": ("heart_rate",),
    "bp_sys": ("bp_sys", "blood_pressure_systolic"),
    "bp_dia": ("bp_dia", "blood_pressure_diastolic"),
    "spo2": ("spo2", "blood_oxygen"),
    "temp": ("temp", "temperature"),
}

ALERT_FIELD_ALIASES = {
    "blood_pressure_systolic": "bp_sys",
    "blood_pressure_diastolic": "bp_dia",
    "blood_oxygen": "spo2",
    "temperature": "temp",
}


class CloudUploader:
    """Upload edge vital readings to cloud /api/upload with retry and buffering."""

    def __init__(self):
        self.upload_url = os.getenv("UPLOAD_URL", "http://localhost:8000/api/upload")
        if self.upload_url.rstrip("/").endswith("/upload"):
            default_ecg_url = self.upload_url.rstrip("/") + "/ecg"
        else:
            default_ecg_url = self.upload_url.rstrip("/") + "/api/upload/ecg"
        self.ecg_upload_url = os.getenv("ECG_UPLOAD_URL", default_ecg_url)
        self.upload_interval = max(int(os.getenv("UPLOAD_INTERVAL", "60")), 5)
        self.batch_size = max(int(os.getenv("UPLOAD_BATCH_SIZE", "100")), 1)
        self.max_queue = max(int(os.getenv("UPLOAD_MAX_QUEUE", "5000")), 100)
        self.request_timeout = float(os.getenv("UPLOAD_TIMEOUT", "8"))
        self.max_retry = max(int(os.getenv("UPLOAD_MAX_RETRY", "6")), 1)

        self._queue = deque(maxlen=self.max_queue)
        self._ecg_queue = deque(maxlen=self.max_queue)
        self._lock = threading.Lock()
        self._running = False
        self._thread = None
        self._dropped = 0
        self._ecg_dropped = 0
        self._uploaded = 0
        self._ecg_uploaded = 0
        self._failed = 0
        self._ecg_failed = 0
        self._last_error = None
        self._last_upload_at = None

    @staticmethod
    def _hash_patient(device_id: str) -> str:
        return hashlib.sha256(device_id.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _to_unix_seconds(ts_value):
        if ts_value is None:
            return int(time.time())
        if isinstance(ts_value, datetime):
            if ts_value.tzinfo is None:
                ts_value = ts_value.replace(tzinfo=timezone.utc)
            return int(ts_value.timestamp())
        try:
            numeric = float(ts_value)
            if numeric > 10_000_000_000_000:
                numeric = numeric / 1_000_000_000
            elif numeric > 10_000_000_000:
                numeric = numeric / 1000
            return int(numeric)
        except (TypeError, ValueError):
            try:
                parsed = datetime.fromisoformat(str(ts_value).replace("Z", "+00:00"))
                if parsed.tzinfo is None:
                    parsed = parsed.replace(tzinfo=timezone.utc)
                return int(parsed.timestamp())
            except ValueError:
                return int(time.time())

    @staticmethod
    def _first_present(event: dict, keys: tuple[str, ...]):
        for key in keys:
            if event.get(key) is not None:
                return event.get(key)
        return None

    @staticmethod
    def _to_number(value):
        if value is None:
            return None
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            return None
        return int(numeric) if numeric.is_integer() else numeric

    @staticmethod
    def _normalize_alert(alert: dict) -> dict:
        raw_field = str(alert.get("field") or alert.get("metric") or "unknown")
        field = ALERT_FIELD_ALIASES.get(raw_field, raw_field)
        return {
            "field": field,
            "value": alert.get("value", ""),
            "severity": alert.get("severity") or alert.get("level") or "warning",
            "message": alert.get("message", ""),
        }

    def _build_record(self, event: dict) -> dict | None:
        device_id = str(event.get("device_id") or "unknown")
        patient_hash = str(event.get("patient_hash") or self._hash_patient(device_id))
        alerts = [
            self._normalize_alert(alert)
            for alert in (event.get("alerts") or [])
            if isinstance(alert, dict)
        ]
        record = {
            "patient_hash": patient_hash,
            "device_id": device_id,
            "device_type": str(event.get("device_type") or "unknown"),
            "timestamp": self._to_unix_seconds(event.get("timestamp")),
            "has_alert": bool(alerts),
            "alerts": alerts,
        }

        for cloud_field, aliases in CLOUD_FIELD_ALIASES.items():
            record[cloud_field] = self._to_number(self._first_present(event, aliases))

        required = ["heart_rate", "bp_sys", "bp_dia", "spo2", "temp"]
        if any(record.get(key) is None for key in required):
            return None
        return record

    def enqueue_vital_event(self, event: dict):
        record = self._build_record(event)
        if record is None:
            return
        with self._lock:
            before = len(self._queue)
            self._queue.append(record)
            if len(self._queue) == before and before == self.max_queue:
                self._dropped += 1

    def _build_ecg_record(self, event: dict) -> dict | None:
        samples = event.get("samples") or event.get("ecg")
        if not isinstance(samples, list) or not samples:
            return None
        device_id = str(event.get("device_id") or "unknown")
        analysis = event.get("analysis") or {}
        return {
            "patient_hash": str(event.get("patient_hash") or self._hash_patient(device_id)),
            "device_id": device_id,
            "device_type": str(event.get("device_type") or "ecg_monitor"),
            "timestamp": self._to_unix_seconds(event.get("timestamp")),
            "sample_rate": int(event.get("sample_rate") or event.get("ecg_sample_rate") or 250),
            "samples": [self._to_number(value) for value in samples if self._to_number(value) is not None],
            "analysis": analysis if isinstance(analysis, dict) else {},
        }

    def enqueue_ecg_event(self, event: dict):
        record = self._build_ecg_record(event)
        if record is None:
            return
        with self._lock:
            before = len(self._ecg_queue)
            self._ecg_queue.append(record)
            if len(self._ecg_queue) == before and before == self.max_queue:
                self._ecg_dropped += 1

    def _drain_batch(self):
        batch = []
        with self._lock:
            while self._queue and len(batch) < self.batch_size:
                batch.append(self._queue.popleft())
        return batch

    def _drain_ecg_batch(self):
        batch = []
        with self._lock:
            while self._ecg_queue and len(batch) < self.batch_size:
                batch.append(self._ecg_queue.popleft())
        return batch

    def _prepend_batch(self, batch):
        with self._lock:
            for item in reversed(batch):
                self._queue.appendleft(item)

    def _prepend_ecg_batch(self, batch):
        with self._lock:
            for item in reversed(batch):
                self._ecg_queue.appendleft(item)

    def _post_json(self, payload, url=None):
        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url or self.upload_url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.request_timeout) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8", errors="ignore")
            return status, body

    def _send_with_retry(self, batch, url=None, is_ecg=False):
        wait_seconds = 2
        for attempt in range(1, self.max_retry + 1):
            try:
                status, _ = self._post_json(batch, url=url)
                if 200 <= status < 300:
                    if is_ecg:
                        self._ecg_uploaded += len(batch)
                    else:
                        self._uploaded += len(batch)
                    self._last_error = None
                    self._last_upload_at = int(time.time())
                    return True
                self._last_error = f"HTTP {status}"
            except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, OSError) as exc:
                self._last_error = str(exc)

            if attempt < self.max_retry:
                time.sleep(wait_seconds)
                wait_seconds = min(wait_seconds * 2, 60)

        if is_ecg:
            self._ecg_failed += len(batch)
        else:
            self._failed += len(batch)
        return False

    def _loop(self):
        logger.info("CloudUploader started: %s every %ss", self.upload_url, self.upload_interval)
        while self._running:
            did_work = False
            batch = self._drain_batch()
            if batch:
                did_work = True
                ok = self._send_with_retry(batch)
                if not ok:
                    self._prepend_batch(batch)
                    time.sleep(self.upload_interval)
                    continue

            ecg_batch = self._drain_ecg_batch()
            if ecg_batch:
                did_work = True
                ok = self._send_with_retry(ecg_batch, url=self.ecg_upload_url, is_ecg=True)
                if not ok:
                    self._prepend_ecg_batch(ecg_batch)
                    time.sleep(self.upload_interval)
                    continue

            if not did_work:
                time.sleep(1)
            elif len(batch) < self.batch_size and len(ecg_batch) < self.batch_size:
                time.sleep(self.upload_interval)

    def start(self):
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._loop, daemon=True, name="cloud-uploader")
        self._thread.start()

    def stop(self):
        self._running = False
        thread = self._thread
        if thread and thread.is_alive():
            thread.join(timeout=2)

    def get_status(self):
        with self._lock:
            queue_size = len(self._queue)
            ecg_queue_size = len(self._ecg_queue)
        return {
            "running": self._running,
            "url": self.upload_url,
            "ecg_url": self.ecg_upload_url,
            "upload_interval": self.upload_interval,
            "batch_size": self.batch_size,
            "queue_size": queue_size,
            "ecg_queue_size": ecg_queue_size,
            "uploaded": self._uploaded,
            "ecg_uploaded": self._ecg_uploaded,
            "failed": self._failed,
            "ecg_failed": self._ecg_failed,
            "dropped": self._dropped,
            "ecg_dropped": self._ecg_dropped,
            "last_error": self._last_error,
            "last_upload_at": self._last_upload_at,
        }
