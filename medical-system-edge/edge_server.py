"""Edge Flask server for web pages and APIs."""
import hashlib
import logging
import time
from flask import Flask, jsonify, render_template, request

from alert_engine import AlertEngine
from data_store import DataStore
from device_commander import DeviceCommander
from device_simulator import DeviceSimulator
from ecg_model_infer import ECGModelInferer
from mqtt_handler import MQTTHandler

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(name)s] %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)

app = Flask(__name__)
store = DataStore()
alert_engine = AlertEngine()
commander = DeviceCommander()
simulator = DeviceSimulator()
ecg_model_inferer = ECGModelInferer()
mqtt_handler = MQTTHandler()


def anonymize_id(device_id: str) -> str:
    """Hash the device identifier before cloud upload."""
    return hashlib.sha256(device_id.encode()).hexdigest()[:16]


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/heart_rate")
def heart_rate():
    return render_template("heart_rate.html")


@app.route("/sleep")
def sleep():
    return render_template("sleep.html")


@app.route("/blood_pressure")
def blood_pressure():
    return render_template("blood_pressure.html")


@app.route("/blood_oxygen")
def blood_oxygen():
    return render_template("blood_oxygen.html")


@app.route("/ecg")
def ecg():
    return render_template("ecg.html")


@app.route("/temperature")
def temperature():
    return render_template("temperature.html")


@app.route("/api/latest")
def api_latest():
    latest = store.get_all_latest()
    analysis = store.get_all_analysis()
    device = store.get_device_status()
    devices = store.get_devices()
    patients = store.get_online_patients()
    result = {}

    for metric, point in latest.items():
        if point:
            result[metric] = {
                "value": point["value"],
                "time": point["time"],
                "analysis": analysis.get(metric),
                "device_id": point.get("device_id"),
                "device_type": point.get("device_type"),
            }
        else:
            result[metric] = None

    if "blood_pressure" in analysis:
        result["blood_pressure_analysis"] = analysis["blood_pressure"]
    result["device"] = device
    result["devices"] = devices
    result["patients"] = patients
    result["mqtt_listener"] = {"running": mqtt_handler._running}
    return jsonify(result)


@app.route("/api/history/<metric>")
def api_history(metric):
    seconds = request.args.get("seconds", 600, type=int)
    patient_id = request.args.get("patient_id")
    return jsonify(store.get_history(metric, seconds, device_id=patient_id))


@app.route("/api/alerts")
def api_alerts():
    limit = request.args.get("limit", 20, type=int)
    patient_id = request.args.get("patient_id")
    return jsonify(store.get_alerts(limit, patient_id=patient_id))


@app.route("/api/thresholds")
def api_thresholds():
    return jsonify(alert_engine.get_thresholds())


@app.route("/api/analysis")
def api_analysis():
    return jsonify(store.get_all_analysis())


@app.route("/api/devices")
def api_devices():
    return jsonify(store.get_devices())


@app.route("/api/patients/online")
def api_online_patients():
    return jsonify(store.get_online_patients())


@app.route("/api/patients/<patient_id>/alerts")
def api_patient_alerts(patient_id):
    limit = request.args.get("limit", 20, type=int)
    return jsonify(store.get_alerts(limit, patient_id=patient_id))


@app.route("/api/ecg/latest")
def api_ecg_latest():
    return jsonify(store.get_latest_ecg_segment())


@app.route("/api/ecg/history")
def api_ecg_history():
    limit = request.args.get("limit", 10, type=int)
    return jsonify(store.get_recent_ecg_segments(limit))


@app.route("/api/ecg/model_status")
def api_ecg_model_status():
    return jsonify(ecg_model_inferer.get_status())


@app.route("/api/sleep_summary")
def api_sleep_summary():
    data = store.get_history("sleep", 28800)
    if not data:
        return jsonify({"deep": 0, "light": 0, "rem": 0, "awake": 0, "total": 0})

    deep = sum(1 for item in data if item["value"] == 2)
    light = sum(1 for item in data if item["value"] == 1)
    rem = sum(1 for item in data if item["value"] == 3)
    awake = sum(1 for item in data if item["value"] == 0)
    total = len(data)
    return jsonify(
        {
            "deep": deep,
            "light": light,
            "rem": rem,
            "awake": awake,
            "total": total,
            "deep_pct": round(deep / max(total, 1) * 100),
            "light_pct": round(light / max(total, 1) * 100),
            "rem_pct": round(rem / max(total, 1) * 100),
            "awake_pct": round(awake / max(total, 1) * 100),
        }
    )


@app.route("/api/anonymized_data")
def api_anonymized_data():
    latest = store.get_all_latest()
    analysis = store.get_all_analysis()
    device = store.get_device_status()
    result = {}

    for metric, point in latest.items():
        if point:
            result[metric] = {
                "value": point["value"],
                "time": point["time"],
                "analysis": analysis.get(metric),
                "device_type": point.get("device_type"),
            }

    if "blood_pressure" in analysis:
        result["blood_pressure_analysis"] = analysis["blood_pressure"]
    result["device_id"] = anonymize_id(str(device.get("last_heartbeat", "unknown")))
    result["anonymized"] = True
    return jsonify(result)


@app.route("/api/cloud_uploader/status")
def api_cloud_uploader_status():
    return jsonify(mqtt_handler.cloud_uploader.get_status())


@app.route("/api/test/vital", methods=["POST"])
def api_test_vital():
    data = request.get_json(silent=True) or {}
    payload = {
        "device_id": data.get("device_id", "watch_local_test_001"),
        "device_type": data.get("device_type", "smart_watch"),
        "timestamp": data.get("timestamp", time.time()),
        "heart_rate": data.get("heart_rate", 78),
        "blood_pressure_systolic": data.get("blood_pressure_systolic", 120),
        "blood_pressure_diastolic": data.get("blood_pressure_diastolic", 80),
        "blood_oxygen": data.get("blood_oxygen", 98),
        "temperature": data.get("temperature", 36.6),
    }
    alerts = mqtt_handler.on_message("health/device/local_test/telemetry", payload)
    return jsonify({"status": "queued", "payload": payload, "alerts": alerts})


@app.route("/api/commands/log")
def api_command_log():
    limit = request.args.get("limit", 50, type=int)
    return jsonify(commander.get_command_log(limit))


@app.route("/api/commands/pending")
def api_pending_commands():
    return jsonify(commander.get_pending_commands())


@app.route("/api/device/endpoint", methods=["POST"])
def api_set_device_endpoint():
    data = request.get_json()
    if not data or "url" not in data:
        return jsonify({"error": "闇€瑕佹彁渚?url 鍙傛暟"}), 400
    commander.set_http_endpoint(data["url"])
    return jsonify({"status": "ok", "endpoint": data["url"]})


if __name__ == "__main__":
    mqtt_wait_seconds = 20
    logger.info("Starting MQTT listener, waiting up to %s seconds for broker...", mqtt_wait_seconds)
    mqtt_started = mqtt_handler.start_mqtt_listener(timeout_seconds=mqtt_wait_seconds)
    if mqtt_started:
        logger.info("MQTT listener is active, waiting for terminal devices")
    else:
        logger.warning(
            "MQTT broker unavailable after %s seconds. Built-in simulator is disabled; "
            "edge server will continue running and wait for broker/device recovery.",
            mqtt_wait_seconds,
        )

    logger.info("Starting edge server at http://localhost:5000")
    app.run(host="0.0.0.0", port=5000, debug=False, threaded=True)

