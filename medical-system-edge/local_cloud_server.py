"""Local cloud API stub for single-machine edge-to-cloud testing."""
from __future__ import annotations

import time
from threading import Lock

from flask import Flask, jsonify, request

app = Flask(__name__)
_lock = Lock()
_readings: list[dict] = []
_patients: dict[str, dict] = {}
_alerts: list[dict] = []
VITAL_FIELDS = ["heart_rate", "bp_sys", "bp_dia", "spo2", "temp"]
FIELD_ALIASES = {
    "blood_pressure_systolic": "bp_sys",
    "blood_pressure_diastolic": "bp_dia",
    "blood_oxygen": "spo2",
    "temperature": "temp",
}


def _normalize_record(record: dict) -> dict:
    normalized = dict(record)
    normalized["device_id"] = str(normalized.get("device_id") or "unknown")
    normalized["device_type"] = str(normalized.get("device_type") or "unknown")
    for source, target in FIELD_ALIASES.items():
        if target not in normalized and source in normalized:
            normalized[target] = normalized[source]
    alerts = []
    for alert in normalized.get("alerts") or []:
        if not isinstance(alert, dict):
            continue
        field = alert.get("field") or alert.get("metric") or "unknown"
        alerts.append(
            {
                "field": FIELD_ALIASES.get(str(field), str(field)),
                "value": alert.get("value", ""),
                "severity": alert.get("severity") or alert.get("level") or "warning",
                "message": alert.get("message", ""),
            }
        )
    normalized["alerts"] = alerts
    normalized["has_alert"] = bool(alerts)
    return normalized


def _ensure_patient(patient_hash: str) -> dict:
    patient = _patients.get(patient_hash)
    if patient is None:
        patient = {
            "id": len(_patients) + 1,
            "patient_hash": patient_hash,
            "age": 30,
            "gender": "O",
            "created_at": int(time.time()),
        }
        _patients[patient_hash] = patient
    return patient


def _validate_record(record: dict) -> str | None:
    required = ["patient_hash", "timestamp", "heart_rate", "bp_sys", "bp_dia", "spo2", "temp"]
    missing = [field for field in required if record.get(field) is None]
    if missing:
        return f"missing required fields: {', '.join(missing)}"
    return None


@app.get("/")
def index():
    return jsonify({"service": "local-cloud", "status": "ok"})


@app.get("/api/health")
def health():
    return jsonify({"status": "ok", "readings": len(_readings), "patients": len(_patients)})


@app.get("/api/schema/vitals")
def vital_schema():
    return jsonify(
        {
            "version": "2026-06-09",
            "upload_endpoint": "/api/upload",
            "required_fields": ["patient_hash", "device_id", "timestamp", *VITAL_FIELDS],
            "optional_fields": ["device_type", "has_alert", "alerts"],
            "vital_fields": VITAL_FIELDS,
            "field_aliases": FIELD_ALIASES,
        }
    )


@app.post("/api/upload")
def upload():
    payload = request.get_json(silent=True)
    if not isinstance(payload, list) or not payload:
        return jsonify({"detail": "request body must be a non-empty JSON array"}), 400

    accepted = []
    new_alerts = []
    for index, record in enumerate(payload):
        if not isinstance(record, dict):
            return jsonify({"detail": f"item {index} must be an object"}), 422
        normalized = _normalize_record(record)
        error = _validate_record(normalized)
        if error:
            return jsonify({"detail": f"item {index}: {error}"}), 422

        normalized["received_at"] = int(time.time())
        accepted.append(normalized)

        patient_hash = str(normalized["patient_hash"])
        for alert in normalized.get("alerts") or []:
            if not isinstance(alert, dict):
                continue
            new_alerts.append(
                {
                    "id": len(_alerts) + len(new_alerts) + 1,
                    "patient_hash": patient_hash,
                    "alert_type": alert.get("field"),
                    "alert_value": str(alert.get("value", "")),
                    "severity": alert.get("severity", "warning"),
                    "message": alert.get("message", ""),
                    "created_at": int(time.time()),
                }
            )

    with _lock:
        for record in accepted:
            _ensure_patient(str(record["patient_hash"]))
        _readings.extend(accepted)
        _alerts.extend(new_alerts)

    return jsonify({"status": "ok", "received": len(accepted), "alerts": len(new_alerts)})


@app.get("/api/patients")
def patients():
    with _lock:
        return jsonify(list(_patients.values()))


@app.get("/api/patients/<patient_hash>/latest")
def patient_latest(patient_hash):
    with _lock:
        for record in reversed(_readings):
            if str(record.get("patient_hash")) == patient_hash:
                return jsonify(record)
    return jsonify({"detail": "no data for patient"}), 404


@app.get("/api/patients/<patient_hash>/alerts")
def patient_alerts(patient_hash):
    limit = request.args.get("limit", 50, type=int)
    with _lock:
        data = [item for item in _alerts if str(item.get("patient_hash")) == patient_hash]
    return jsonify(data[-limit:])


@app.get("/api/alerts/recent")
def recent_alerts():
    limit = request.args.get("limit", 50, type=int)
    with _lock:
        return jsonify(_alerts[-limit:])


@app.get("/api/debug/readings")
def debug_readings():
    limit = request.args.get("limit", 20, type=int)
    with _lock:
        return jsonify(_readings[-limit:])


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=8000, debug=False, threaded=True)
