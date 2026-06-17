"""MQTT-style data receiver for edge-side health processing."""
import json
import logging
import struct
import threading
import time

from alert_engine import AlertEngine
from cloud_uploader import CloudUploader
from data_store import DataStore
from device_commander import DeviceCommander
from ecg_model_infer import ECGModelInferer
from ecg_processor import ECGProcessor
from vital_processor import VitalSignProcessor

logger = logging.getLogger(__name__)

FRAME_HEADER = b"\xAA\x55"
FRAME_FOOTER = b"\x0D\x0A"
DEVICE_TYPE_SMART_WATCH = "smart_watch"
DEVICE_TYPE_ECG_MONITOR = "ecg_monitor"
DEVICE_TYPE_UNKNOWN = "unknown"


def parse_frame(raw: bytes) -> dict | None:
    """Parse the custom wearable frame format."""
    try:
        if len(raw) < 19:
            return None
        if raw[:2] != FRAME_HEADER or raw[-2:] != FRAME_FOOTER:
            return None

        device_id = struct.unpack("<I", raw[2:6])[0]
        status = raw[6]
        hr = struct.unpack("<H", raw[7:9])[0]
        bp_sys = struct.unpack("<H", raw[9:11])[0]
        bp_dia = struct.unpack("<H", raw[11:13])[0]
        spo2 = raw[13]
        temp_raw = struct.unpack("<H", raw[14:16])[0]
        temp = temp_raw / 10.0

        return {
            "device_id": f"watch_{device_id:03d}",
            "device_type": DEVICE_TYPE_SMART_WATCH,
            "status": status,
            "heart_rate": hr,
            "blood_pressure_systolic": bp_sys,
            "blood_pressure_diastolic": bp_dia,
            "blood_oxygen": spo2,
            "temperature": temp,
        }
    except Exception as exc:
        logger.warning("Failed to parse frame: %s", exc)
        return None


def infer_device_type(topic, data):
    """Infer device type from explicit field first, then topic/payload capability."""
    explicit = data.get("device_type")
    if explicit in {DEVICE_TYPE_SMART_WATCH, DEVICE_TYPE_ECG_MONITOR}:
        return explicit

    topic = topic or ""
    if "ecg" in topic.lower():
        return DEVICE_TYPE_ECG_MONITOR
    if "watch" in topic.lower() or "wearable" in topic.lower():
        return DEVICE_TYPE_SMART_WATCH

    if isinstance(data.get("ecg"), list):
        return DEVICE_TYPE_ECG_MONITOR

    watch_metrics = {
        "heart_rate",
        "blood_pressure_systolic",
        "blood_pressure_diastolic",
        "blood_oxygen",
        "temperature",
    }
    if any(key in data for key in watch_metrics):
        return DEVICE_TYPE_SMART_WATCH

    return DEVICE_TYPE_UNKNOWN


def normalize_device_identity(topic, data):
    device_type = infer_device_type(topic, data)
    device_id = data.get("patient_id") or data.get("device_id")
    if device_id is None:
        if device_type == DEVICE_TYPE_ECG_MONITOR:
            device_id = "ecg_default_001"
        elif device_type == DEVICE_TYPE_SMART_WATCH:
            device_id = "watch_default_001"
        else:
            device_id = "device_unknown_001"
    return str(device_id), device_type


class MQTTHandler:
    """Receive health payloads and run the edge processing pipeline."""

    def __init__(self):
        self.store = DataStore()
        self.alert_engine = AlertEngine()
        self.commander = DeviceCommander()
        self.ecg_processor = ECGProcessor()
        self.ecg_model_inferer = ECGModelInferer()
        self.processors = {}
        self.cloud_uploader = CloudUploader()
        self.cloud_uploader.start()
        self._running = False
        self._mqtt_client = None

    def _processor_for_patient(self, patient_id):
        patient_key = str(patient_id)
        if patient_key not in self.processors:
            self.processors[patient_key] = VitalSignProcessor()
        return self.processors[patient_key]

    def on_message(self, topic, payload):
        """Handle one incoming message from a wearable or ECG monitor."""
        if isinstance(payload, str):
            try:
                data = json.loads(payload)
            except json.JSONDecodeError:
                data = parse_frame(payload.encode())
        elif isinstance(payload, bytes):
            try:
                data = json.loads(payload.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                data = parse_frame(payload)
        else:
            data = payload

        if data is None:
            logger.warning("Invalid payload discarded")
            return []

        if topic and topic.endswith("/status"):
            device_id, device_type = normalize_device_identity(topic, data)
            self.store.update_device_status(
                data.get("state", "online") != "offline",
                device_id=device_id,
                device_type=device_type,
                topic=topic,
            )
            logger.info("Received device status from %s (%s): %s", device_id, device_type, data.get("state", "unknown"))
            return []

        device_id, device_type = normalize_device_identity(topic, data)
        data["device_id"] = device_id
        data["device_type"] = device_type

        alerts = []
        metrics = {
            "heart_rate": data.get("heart_rate"),
            "blood_pressure_systolic": data.get("blood_pressure_systolic"),
            "blood_pressure_diastolic": data.get("blood_pressure_diastolic"),
            "blood_oxygen": data.get("blood_oxygen"),
            "temperature": data.get("temperature"),
        }

        processed_metrics, analyses = self._processor_for_patient(device_id).process(metrics)
        if processed_metrics:
            self.store.push_batch(
                processed_metrics,
                ts=data.get("timestamp"),
                device_id=device_id,
                device_type=device_type,
            )
            self.store.update_analysis(analyses)
            alerts.extend(self.alert_engine.check_batch(processed_metrics, analyses, patient_id=device_id))

            upload_event = {
                "device_id": device_id,
                "device_type": device_type,
                "timestamp": data.get("timestamp", time.time()),
                "heart_rate": processed_metrics.get("heart_rate"),
                "bp_sys": processed_metrics.get("blood_pressure_systolic"),
                "bp_dia": processed_metrics.get("blood_pressure_diastolic"),
                "spo2": processed_metrics.get("blood_oxygen"),
                "temp": processed_metrics.get("temperature"),
                "alerts": [
                    {
                        "field": alert.get("metric"),
                        "value": str(alert.get("value")) if alert.get("value") is not None else "",
                        "severity": alert.get("level", "warning"),
                        "message": alert.get("message", ""),
                    }
                    for alert in alerts
                ],
            }
            self.cloud_uploader.enqueue_vital_event(upload_event)

        ecg_samples = data.get("ecg")
        if isinstance(ecg_samples, list):
            sample_rate = data.get("ecg_sample_rate", 250)
            ecg_analysis = self.ecg_processor.process(ecg_samples, sample_rate=sample_rate)
            if ecg_analysis:
                ecg_analysis["device_id"] = device_id
                ecg_analysis["device_type"] = device_type

                model_result = self.ecg_model_inferer.infer(
                    ecg_samples,
                    sample_rate=sample_rate,
                    rule_analysis=ecg_analysis,
                )
                ecg_analysis["model_inference"] = model_result
                ecg_analysis["model_triggered"] = model_result.get("triggered", False)
                ecg_analysis["model_backend"] = model_result.get("backend")
                ecg_analysis["model_label"] = model_result.get("label")
                ecg_analysis["model_confidence"] = model_result.get("confidence", 0.0)
                ecg_analysis["model_message"] = model_result.get("message")

                self.store.push_ecg_segment(
                    ecg_samples,
                    ecg_analysis,
                    device_id=device_id,
                    device_type=device_type,
                )
                self.store.update_analysis({"ecg": ecg_analysis})
                self.cloud_uploader.enqueue_ecg_event(
                    {
                        "device_id": device_id,
                        "device_type": device_type,
                        "timestamp": data.get("timestamp", time.time()),
                        "sample_rate": sample_rate,
                        "samples": ecg_samples,
                        "analysis": ecg_analysis,
                    }
                )

                ecg_alert = self.alert_engine.check_ecg_analysis(ecg_analysis, patient_id=device_id)
                if ecg_alert:
                    alerts.append(ecg_alert)

                derived_hr = ecg_analysis.get("derived_heart_rate")
                if derived_hr is not None and "heart_rate" not in processed_metrics:
                    ecg_hr = int(round(derived_hr))
                    self.store.push(
                        "heart_rate",
                        ecg_hr,
                        device_id=device_id,
                        device_type=device_type,
                    )
                    self.store.update_analysis(
                        {
                            "heart_rate": {
                                "status": ecg_analysis.get("rhythm_status", "normal"),
                                "message": f"由ECG推导得到心率 {ecg_hr}bpm",
                                "trend": "stable",
                                "smoothed_value": ecg_hr,
                                "device_id": device_id,
                                "device_type": device_type,
                            }
                        }
                    )

        self.store.update_device_status(
            True,
            device_id=device_id,
            device_type=device_type,
            topic=topic,
        )
        if not processed_metrics and not isinstance(ecg_samples, list):
            logger.warning("No valid vital-sign data after edge processing")
        logger.info("Processed message from %s (%s)", device_id, device_type)
        return alerts

    def start_mqtt_listener(self, timeout_seconds=20, retry_interval=2):
        """Start a real MQTT listener when a broker is available.

        The handler will retry broker connection until `timeout_seconds` elapses.
        """
        try:
            import paho.mqtt.client as mqtt

            client = mqtt.Client(client_id="edge_health_guardian")
            client.on_connect = lambda c, u, f, rc: c.subscribe("health/device/#")
            client.on_message = lambda c, u, msg: self.on_message(msg.topic, msg.payload)

            deadline = time.time() + max(1, timeout_seconds)
            attempt = 0
            while time.time() < deadline:
                attempt += 1
                try:
                    client.connect("localhost", 1883, 60)
                    self._mqtt_client = client
                    self.commander.set_mqtt_client(client)
                    self._running = True
                    thread = threading.Thread(target=client.loop_start, daemon=True)
                    thread.start()
                    logger.info("MQTT listener started on attempt %s", attempt)
                    return True
                except Exception as exc:
                    remaining = max(0, int(deadline - time.time()))
                    logger.warning(
                        "MQTT broker not ready (attempt %s), retrying... remaining=%ss error=%s",
                        attempt,
                        remaining,
                        exc,
                    )
                    time.sleep(min(retry_interval, max(0.1, deadline - time.time())))

            logger.warning("MQTT listener start timed out after %s seconds", timeout_seconds)
            return False
        except ImportError:
            logger.info("paho-mqtt is not installed, MQTT listener unavailable")
            return False
