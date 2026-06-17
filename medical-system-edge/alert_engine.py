"""Edge-side alert engine for processed vital signs."""
import logging
from data_store import DataStore
from device_commander import DeviceCommander

logger = logging.getLogger(__name__)

THRESHOLDS = {
    "heart_rate": {"low": 50, "high": 120, "unit": "bpm", "name": "心率"},
    "blood_pressure_systolic": {"low": 90, "high": 160, "unit": "mmHg", "name": "收缩压"},
    "blood_pressure_diastolic": {"low": 60, "high": 100, "unit": "mmHg", "name": "舒张压"},
    "blood_pressure": {"low": 90, "high": 140, "unit": "mmHg", "name": "血压"},
    "blood_oxygen": {"low": 93, "high": 100, "unit": "%", "name": "血氧"},
    "temperature": {"low": 35.5, "high": 37.8, "unit": "°C", "name": "体温"},
}

CONSECUTIVE_RULES = {
    "heart_rate": 3,
    "blood_pressure_systolic": 3,
    "blood_pressure_diastolic": 3,
    "blood_pressure": 2,
    "blood_oxygen": 3,
    "temperature": 2,
}


class AlertEngine:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init()
        return cls._instance

    def _init(self):
        self.store = DataStore()
        self.commander = DeviceCommander()
        self._abnormal_count = {}
        self._hr_alert_active = set()

    def _counter_key(self, metric, patient_id=None):
        return (str(patient_id) if patient_id is not None else "__global__", metric)

    def check(self, metric, value, analysis=None, patient_id=None):
        if metric not in THRESHOLDS or value is None:
            return None

        info = analysis or {}
        status = info.get("status", "normal")
        if status == "normal":
            self._clear_metric_alert(metric, patient_id=patient_id)
            return None

        counter_key = self._counter_key(metric, patient_id)
        self._abnormal_count[counter_key] = self._abnormal_count.get(counter_key, 0) + 1
        required = CONSECUTIVE_RULES.get(metric, 3)
        if self._abnormal_count[counter_key] < required:
            return None

        level = "critical" if status == "critical" else "warning"
        message = info.get("message") or self._build_fallback_message(metric, value)
        alert = self.store.add_alert(level, metric, message, value, patient_id=patient_id)

        if metric == "heart_rate" and status == "critical":
            alert_type = "high" if value > THRESHOLDS["heart_rate"]["high"] else "low"
            self._hr_alert_active.add(str(patient_id) if patient_id is not None else "__global__")
            self.commander.send_heart_rate_alert(alert_type, value)
            logger.warning("Heart-rate alert triggered, HR=%sbpm", value)

        self._abnormal_count[counter_key] = 0
        return alert

    def _clear_metric_alert(self, metric, patient_id=None):
        counter_key = self._counter_key(metric, patient_id)
        patient_key = str(patient_id) if patient_id is not None else "__global__"
        if metric == "heart_rate" and patient_key in self._hr_alert_active:
            self._hr_alert_active.discard(patient_key)
            self.commander.send_alert_cancel()
            logger.info("Heart rate recovered, cancel command sent")
        self._abnormal_count[counter_key] = 0

    def _build_fallback_message(self, metric, value):
        cfg = THRESHOLDS[metric]
        direction = "偏低" if value < cfg["low"] else "偏高"
        return f"{cfg['name']}{direction}，当前 {value}{cfg['unit']}，正常范围 {cfg['low']}-{cfg['high']}{cfg['unit']}"

    def check_batch(self, payload, analyses=None, patient_id=None):
        alerts = []
        analyses = analyses or {}
        for metric, value in payload.items():
            alert = self.check(metric, value, analyses.get(metric), patient_id=patient_id)
            if alert:
                alerts.append(alert)
        bp_analysis = analyses.get("blood_pressure")
        if bp_analysis:
            bp_value = None
            if payload.get("blood_pressure_systolic") is not None and payload.get("blood_pressure_diastolic") is not None:
                bp_value = f"{payload.get('blood_pressure_systolic')}/{payload.get('blood_pressure_diastolic')}"
            alert = self.check("blood_pressure", bp_value, bp_analysis, patient_id=patient_id)
            if alert:
                alerts.append(alert)
        return alerts

    def check_ecg_analysis(self, analysis, patient_id=None):
        if not analysis:
            return None

        status = analysis.get("status", "normal")
        if status == "normal":
            self._abnormal_count[self._counter_key("ecg", patient_id)] = 0
            return None

        metric = "ecg"
        counter_key = self._counter_key(metric, patient_id)
        self._abnormal_count[counter_key] = self._abnormal_count.get(counter_key, 0) + 1
        required = 2
        if self._abnormal_count[counter_key] < required:
            return None

        level = "critical" if analysis.get("rhythm_status") == "critical" else "warning"
        value = analysis.get("derived_heart_rate")
        alert = self.store.add_alert(level, metric, analysis.get("message", "ECG异常"), value, patient_id=patient_id)
        self._abnormal_count[counter_key] = 0
        return alert

    @staticmethod
    def get_thresholds():
        return THRESHOLDS
