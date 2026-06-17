"""
InfluxDB 时序数据客户端
"""
import json
from datetime import datetime, timedelta
from typing import List, Dict, Any, Optional

from influxdb_client import InfluxDBClient, Point, WritePrecision
from influxdb_client.client.write_api import SYNCHRONOUS
from influxdb_client.client.query_api import QueryApi

from config import influx_cfg


class InfluxStore:
    def __init__(self):
        self.client = InfluxDBClient(
            url=influx_cfg.url,
            token=influx_cfg.token,
            org=influx_cfg.org,
        )
        self.write_api = self.client.write_api(write_options=SYNCHRONOUS)
        self.query_api: QueryApi = self.client.query_api()
        self.bucket = influx_cfg.bucket
        self.org = influx_cfg.org

    def write_vitals(self, records: List[Dict[str, Any]]):
        """批量写入体征数据"""
        points = []
        for r in records:
            point = (
                Point("vital_signs")
                .tag("patient_hash", r["patient_hash"])
                .tag("device_id", r.get("device_id", "unknown"))
                .tag("device_type", r.get("device_type", "unknown"))
                .field("heart_rate", float(r.get("heart_rate", 0)))
                .field("bp_sys", float(r.get("bp_sys", 0)))
                .field("bp_dia", float(r.get("bp_dia", 0)))
                .field("spo2", float(r.get("spo2", 0)))
                .field("temp", float(r.get("temp", 0)))
                .time(datetime.utcfromtimestamp(r["timestamp"]), WritePrecision.S)
            )
            points.append(point)

        if points:
            self.write_api.write(bucket=self.bucket, org=self.org, record=points)

    def write_ecg_segments(self, records: List[Dict[str, Any]]):
        points = []
        for r in records:
            analysis = r.get("analysis") or {}
            point = (
                Point("ecg_segments")
                .tag("patient_hash", r["patient_hash"])
                .tag("device_id", r.get("device_id", "unknown"))
                .tag("device_type", r.get("device_type", "ecg_monitor"))
                .field("sample_rate", int(r.get("sample_rate", 250)))
                .field("samples_json", json.dumps(r.get("samples", []), ensure_ascii=False))
                .field("analysis_json", json.dumps(analysis, ensure_ascii=False))
                .field("derived_heart_rate", float(analysis.get("derived_heart_rate") or 0))
                .field("model_confidence", float(analysis.get("model_confidence") or 0))
                .field("rhythm_status", str(analysis.get("rhythm_status") or analysis.get("status") or "unknown"))
                .field("model_label", str(analysis.get("model_label") or ""))
                .field("message", str(analysis.get("message") or analysis.get("model_message") or ""))
                .time(datetime.utcfromtimestamp(r["timestamp"]), WritePrecision.S)
            )
            points.append(point)

        if points:
            self.write_api.write(bucket=self.bucket, org=self.org, record=points)

    def query_latest_ecg(self, patient_hash: str) -> Optional[Dict[str, Any]]:
        query = f'''
        from(bucket: "{self.bucket}")
          |> range(start: -24h)
          |> filter(fn: (r) => r._measurement == "ecg_segments")
          |> filter(fn: (r) => r.patient_hash == "{patient_hash}")
          |> last()
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
        '''
        try:
            tables = self.query_api.query(query, org=self.org)
            if tables and tables[0].records:
                rec = tables[0].records[0]
                return self._ecg_record_to_dict(rec)
        except Exception as e:
            print(f"[Influx] query_latest_ecg error: {e}")
        return None

    def query_recent_ecg(self, patient_hash: str, limit: int = 10) -> List[Dict[str, Any]]:
        query = f'''
        from(bucket: "{self.bucket}")
          |> range(start: -24h)
          |> filter(fn: (r) => r._measurement == "ecg_segments")
          |> filter(fn: (r) => r.patient_hash == "{patient_hash}")
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
          |> sort(columns: ["_time"], desc: true)
          |> limit(n: {limit})
        '''
        try:
            tables = self.query_api.query(query, org=self.org)
            result = []
            for table in tables:
                for rec in table.records:
                    result.append(self._ecg_record_to_dict(rec))
            return result
        except Exception as e:
            print(f"[Influx] query_recent_ecg error: {e}")
            return []

    @staticmethod
    def _safe_json_loads(value, fallback):
        if not value:
            return fallback
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return fallback

    def _ecg_record_to_dict(self, rec) -> Dict[str, Any]:
        values = rec.values
        return {
            "timestamp": values.get("_time"),
            "device_id": values.get("device_id"),
            "device_type": values.get("device_type"),
            "sample_rate": values.get("sample_rate"),
            "samples": self._safe_json_loads(values.get("samples_json"), []),
            "analysis": self._safe_json_loads(values.get("analysis_json"), {}),
            "derived_heart_rate": values.get("derived_heart_rate"),
            "model_confidence": values.get("model_confidence"),
            "rhythm_status": values.get("rhythm_status"),
            "model_label": values.get("model_label"),
            "message": values.get("message"),
        }

    def query_latest(self, patient_hash: str) -> Optional[Dict[str, Any]]:
        """查询某患者最新体征"""
        query = f'''
        from(bucket: "{self.bucket}")
          |> range(start: -1h)
          |> filter(fn: (r) => r._measurement == "vital_signs")
          |> filter(fn: (r) => r.patient_hash == "{patient_hash}")
          |> last()
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
        '''
        try:
            tables = self.query_api.query(query, org=self.org)
            if tables and tables[0].records:
                rec = tables[0].records[0]
                return {
                    "timestamp": rec.values.get("_time"),
                    "device_id": rec.values.get("device_id"),
                    "device_type": rec.values.get("device_type"),
                    "heart_rate": rec.values.get("heart_rate"),
                    "bp_sys": rec.values.get("bp_sys"),
                    "bp_dia": rec.values.get("bp_dia"),
                    "spo2": rec.values.get("spo2"),
                    "temp": rec.values.get("temp"),
                }
        except Exception as e:
            print(f"[Influx] query_latest error: {e}")
        return None

    def query_trend(self, patient_hash: str, hours: int = 24,
                    field: str = "heart_rate", window: str = "5m") -> List[Dict]:
        """查询时序趋势（降采样）"""
        query = f'''
        from(bucket: "{self.bucket}")
          |> range(start: -{hours}h)
          |> filter(fn: (r) => r._measurement == "vital_signs")
          |> filter(fn: (r) => r.patient_hash == "{patient_hash}")
          |> filter(fn: (r) => r._field == "{field}")
          |> aggregateWindow(every: {window}, fn: mean, createEmpty: false)
          |> yield(name: "mean")
        '''
        try:
            tables = self.query_api.query(query, org=self.org)
            result = []
            for table in tables:
                for rec in table.records:
                    result.append({
                        "time": rec.values.get("_time").isoformat() if rec.values.get("_time") else None,
                        "value": rec.values.get("_value"),
                    })
            return result
        except Exception as e:
            print(f"[Influx] query_trend error: {e}")
            return []

    def query_range_data(self, patient_hash: str, hours: int = 168) -> List[Dict]:
        """查询某时间段内的所有体征数据（用于报告生成）"""
        query = f'''
        from(bucket: "{self.bucket}")
          |> range(start: -{hours}h)
          |> filter(fn: (r) => r._measurement == "vital_signs")
          |> filter(fn: (r) => r.patient_hash == "{patient_hash}")
          |> aggregateWindow(every: 1h, fn: mean, createEmpty: false)
          |> pivot(rowKey: ["_time"], columnKey: ["_field"], valueColumn: "_value")
        '''
        try:
            tables = self.query_api.query(query, org=self.org)
            result = []
            for table in tables:
                for rec in table.records:
                    result.append({
                        "time": rec.values.get("_time").isoformat() if rec.values.get("_time") else None,
                        "device_id": rec.values.get("device_id"),
                        "device_type": rec.values.get("device_type"),
                        "heart_rate": rec.values.get("heart_rate"),
                        "bp_sys": rec.values.get("bp_sys"),
                        "bp_dia": rec.values.get("bp_dia"),
                        "spo2": rec.values.get("spo2"),
                        "temp": rec.values.get("temp"),
                    })
            return result
        except Exception as e:
            print(f"[Influx] query_range_data error: {e}")
            return []

    def close(self):
        self.client.close()
