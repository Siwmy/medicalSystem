"""
云端 API 网关 — FastAPI 主应用
端点:
  POST /api/upload              接收边缘层批量数据
  GET  /api/patients            患者列表
  GET  /api/patients/{pid}/latest     最新体征
  GET  /api/patients/{pid}/trend      时序趋势
  GET  /api/patients/{pid}/alerts     预警记录
  POST /api/reports/{pid}/generate    生成健康报告
  GET  /api/reports/{pid}             历史报告
  GET  /api/stats                     系统统计
"""
import os
import sys
import logging
from datetime import datetime, timedelta, timezone
from typing import Any, List, Optional
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, model_validator

# 添加项目根目录到 Python 路径
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import api_cfg
from cloud.db.influx_client import InfluxStore
from cloud.db import mysql_client as mysql
from cloud.models.llm_engine import generate_report

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [Cloud] %(levelname)s %(message)s",
)
log = logging.getLogger("cloud")

# ── 全局实例 ─────────────────────────────────────────────────
influx_store: Optional[InfluxStore] = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global influx_store
    log.info("=" * 50)
    log.info("  Health Monitor — Cloud API Gateway")
    log.info("=" * 50)
    try:
        influx_store = InfluxStore()
        log.info("✓ InfluxDB 连接成功")
    except Exception as e:
        log.warning(f"✗ InfluxDB 连接失败: {e}")
        influx_store = None
    yield
    if influx_store:
        influx_store.close()


app = FastAPI(
    title="智能健康监控系统 API",
    description="Health Monitor System — Cloud Gateway",
    version="1.0.0",
    lifespan=lifespan,
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── 数据模型 ─────────────────────────────────────────────────

VITAL_FIELDS = ["heart_rate", "bp_sys", "bp_dia", "spo2", "temp"]
FIELD_ALIASES = {
    "blood_pressure_systolic": "bp_sys",
    "blood_pressure_diastolic": "bp_dia",
    "blood_oxygen": "spo2",
    "temperature": "temp",
}
UPLOAD_CONTRACT_VERSION = "2026-06-09"


def _coerce_unix_seconds(value: Any) -> Any:
    if value is None:
        return value
    try:
        numeric = float(value)
        if numeric > 10_000_000_000_000:
            numeric = numeric / 1_000_000_000
        elif numeric > 10_000_000_000:
            numeric = numeric / 1000
        return int(numeric)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=timezone.utc)
            return int(parsed.timestamp())
        except ValueError:
            return value


class VitalReading(BaseModel):
    patient_hash: str
    device_id: str = "unknown"
    device_type: str = "unknown"
    timestamp: int
    heart_rate: float
    bp_sys: float
    bp_dia: float
    spo2: float
    temp: float
    has_alert: bool = False
    alerts: list[dict[str, Any]] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize_alias_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        for source, target in FIELD_ALIASES.items():
            if target not in normalized and source in normalized:
                normalized[target] = normalized[source]
        if "timestamp" in normalized:
            normalized["timestamp"] = _coerce_unix_seconds(normalized["timestamp"])
        return normalized


class ECGReading(BaseModel):
    patient_hash: str
    device_id: str = "unknown"
    device_type: str = "ecg_monitor"
    timestamp: int
    sample_rate: int = 250
    samples: list[float]
    analysis: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def normalize_ecg_input(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        normalized = dict(data)
        if "timestamp" in normalized:
            normalized["timestamp"] = _coerce_unix_seconds(normalized["timestamp"])
        if "sample_rate" not in normalized and "ecg_sample_rate" in normalized:
            normalized["sample_rate"] = normalized["ecg_sample_rate"]
        if "samples" not in normalized and "ecg" in normalized:
            normalized["samples"] = normalized["ecg"]
        return normalized


class TrendQuery(BaseModel):
    hours: int = Field(default=24, ge=1, le=168)
    field: str = Field(default="heart_rate")
    window: str = Field(default="5m")


class ReportRequest(BaseModel):
    hours: int = Field(default=168, ge=1, le=720)
    model: Optional[str] = None


def _normalize_field(field: Any) -> str:
    field_name = str(field or "unknown")
    return FIELD_ALIASES.get(field_name, field_name)


def _normalize_alert(alert: dict[str, Any]) -> dict[str, Any]:
    return {
        "field": _normalize_field(alert.get("field") or alert.get("metric")),
        "value": alert.get("value", ""),
        "severity": alert.get("severity") or alert.get("level") or "warning",
        "message": alert.get("message", ""),
    }


def _normalize_record(record: VitalReading) -> dict[str, Any]:
    data = record.model_dump()
    data["device_id"] = str(data.get("device_id") or "unknown")
    data["device_type"] = str(data.get("device_type") or "unknown")
    data["alerts"] = [
        _normalize_alert(alert)
        for alert in data.get("alerts", [])
        if isinstance(alert, dict)
    ]
    data["has_alert"] = bool(data["alerts"])
    return data


# ── API 端点 ─────────────────────────────────────────────────

def _normalize_ecg_record(record: ECGReading) -> dict[str, Any]:
    data = record.model_dump()
    data["device_id"] = str(data.get("device_id") or "unknown")
    data["device_type"] = str(data.get("device_type") or "ecg_monitor")
    data["sample_rate"] = int(data.get("sample_rate") or 250)
    data["samples"] = [float(value) for value in data.get("samples", [])]
    data["analysis"] = data.get("analysis") or {}
    return data


@app.get("/")
async def root():
    return FileResponse(
        os.path.join(
            os.path.dirname(__file__), "..", "..", "frontend", "index.html"
        )
    )


@app.get("/api/schema/vitals")
async def get_vital_schema():
    return {
        "version": UPLOAD_CONTRACT_VERSION,
        "upload_endpoint": "/api/upload",
        "record_type": "List[VitalReading]",
        "required_fields": [
            "patient_hash",
            "device_id",
            "timestamp",
            *VITAL_FIELDS,
        ],
        "optional_fields": ["device_type", "has_alert", "alerts"],
        "vital_fields": VITAL_FIELDS,
        "field_aliases": FIELD_ALIASES,
        "timestamp": "unix_seconds_utc",
        "alert_fields": ["field", "value", "severity", "message"],
        "alert_field_aliases": FIELD_ALIASES,
    }


@app.post("/api/upload")
async def upload_vitals(records: List[VitalReading]):
    """接收边缘层批量上报的脱敏体征数据"""
    if not records:
        raise HTTPException(400, "空数据")

    # 1. 写入 InfluxDB
    normalized_records = [_normalize_record(r) for r in records]

    try:
        for r in normalized_records:
            mysql.ensure_patient(r["patient_hash"])
    except Exception as e:
        log.error(f"MySQL patient ensure failed: {e}")
        raise HTTPException(503, f"MySQL unavailable: {e}")

    if influx_store:
        try:
            influx_store.write_vitals(normalized_records)
        except Exception as e:
            log.error(f"InfluxDB 写入失败: {e}")

    # 2. 处理预警
    alert_count = 0
    for r in normalized_records:
        # 确保患者存在
        try:
            mysql.ensure_patient(r["patient_hash"])
        except Exception:
            pass

        # 写入预警日志
        if r["has_alert"] and r["alerts"]:
            for alert in r["alerts"]:
                try:
                    mysql.log_alert(
                        patient_hash=r["patient_hash"],
                        alert_type=alert.get("field", "unknown"),
                        alert_value=str(alert.get("value", "")),
                        severity=alert.get("severity", "warning"),
                        message=alert.get("message", ""),
                    )
                    alert_count += 1
                except Exception as e:
                    log.error(f"预警写入失败: {e}")

    log.info(f"收到 {len(records)} 条数据, {alert_count} 条预警")
    return {"status": "ok", "received": len(records), "alerts": alert_count}


@app.post("/api/upload/ecg")
async def upload_ecg(records: List[ECGReading]):
    if not records:
        raise HTTPException(400, "empty ECG data")
    normalized_records = [_normalize_ecg_record(r) for r in records]

    try:
        for r in normalized_records:
            mysql.ensure_patient(r["patient_hash"])
    except Exception as e:
        log.error(f"MySQL patient ensure failed for ECG: {e}")
        raise HTTPException(503, f"MySQL unavailable: {e}")

    if not influx_store:
        raise HTTPException(503, "InfluxDB unavailable")

    try:
        influx_store.write_ecg_segments(normalized_records)
    except Exception as e:
        log.error(f"InfluxDB ECG write failed: {e}")
        raise HTTPException(500, f"ECG write failed: {e}")

    # 处理 ECG 预警
    alert_count = 0
    for r in normalized_records:
        analysis = r.get("analysis") or {}
        status = analysis.get("status", "normal")
        if status in ("warning", "critical"):
            try:
                mysql.log_alert(
                    patient_hash=r["patient_hash"],
                    alert_type="ecg",
                    alert_value=str(analysis.get("derived_heart_rate", "")),
                    severity=status,
                    message=analysis.get("message", "ECG异常"),
                )
                alert_count += 1
            except Exception as e:
                log.error(f"ECG预警写入失败: {e}")

    log.info(f"收到 {len(records)} 条ECG数据, {alert_count} 条预警")
    return {"status": "ok", "received": len(normalized_records), "alerts": alert_count}


@app.get("/api/patients")
async def list_patients():
    """获取所有患者列表"""
    try:
        return mysql.get_all_patients()
    except Exception as e:
        log.exception("患者列表查询失败")
        raise HTTPException(500, f"查询失败: {e}")


@app.get("/api/patients/{patient_hash}/latest")
async def get_latest(patient_hash: str):
    """获取某患者最新体征"""
    if not influx_store:
        raise HTTPException(503, "InfluxDB 未连接")
    result = influx_store.query_latest(patient_hash)
    if result is None:
        raise HTTPException(404, "无数据")
    return result


@app.get("/api/patients/{patient_hash}/ecg/latest")
async def get_latest_ecg(patient_hash: str):
    if not influx_store:
        raise HTTPException(503, "InfluxDB unavailable")
    result = influx_store.query_latest_ecg(patient_hash)
    if result is None:
        raise HTTPException(404, "no ECG data")
    return result


@app.get("/api/patients/{patient_hash}/ecg/history")
async def get_ecg_history(patient_hash: str, limit: int = Query(default=10, ge=1, le=50)):
    if not influx_store:
        raise HTTPException(503, "InfluxDB unavailable")
    return influx_store.query_recent_ecg(patient_hash, limit)


@app.get("/api/patients/{patient_hash}/trend")
async def get_trend(
    patient_hash: str,
    hours: int = Query(default=24, ge=1, le=168),
    field: str = Query(default="heart_rate"),
    window: str = Query(default="5m"),
):
    """获取时序趋势数据"""
    if not influx_store:
        raise HTTPException(503, "InfluxDB 未连接")

    valid_fields = ["heart_rate", "bp_sys", "bp_dia", "spo2", "temp"]
    if field not in valid_fields:
        raise HTTPException(400, f"无效字段，可选: {valid_fields}")

    data = influx_store.query_trend(patient_hash, hours, field, window)
    return {"patient_hash": patient_hash, "field": field, "hours": hours, "data": data}


@app.get("/api/patients/{patient_hash}/alerts")
async def get_alerts(patient_hash: str, limit: int = Query(default=50, ge=1, le=200)):
    """获取患者预警记录"""
    try:
        return mysql.get_alerts(patient_hash, limit)
    except Exception as e:
        raise HTTPException(500, f"查询失败: {e}")


@app.get("/api/alerts/recent")
async def get_recent_alerts(hours: int = Query(default=24, ge=1, le=168)):
    """获取最近预警"""
    try:
        return mysql.get_recent_alerts(hours)
    except Exception as e:
        raise HTTPException(500, f"查询失败: {e}")


@app.post("/api/reports/{patient_hash}/generate")
async def generate_health_report(patient_hash: str, req: ReportRequest = None):
    """触发大模型生成健康报告"""
    if req is None:
        req = ReportRequest()

    if not influx_store:
        raise HTTPException(503, "InfluxDB 未连接")

    # 1. 从 InfluxDB 拉取数据
    vitals = influx_store.query_range_data(patient_hash, req.hours)
    if not vitals:
        raise HTTPException(404, "该患者无体征数据，无法生成报告")

    # 2. 从 MySQL 获取预警记录
    try:
        alerts = mysql.get_alerts(patient_hash, limit=50)
    except Exception:
        alerts = []

    # 3. 生成报告
    result = generate_report(patient_hash, vitals, alerts, req.model)

    if not result["success"]:
        # 即使生成失败也返回一个模板报告（脚注会带上真实失败原因）
        fallback_report = _generate_fallback_report(
            patient_hash, vitals, alerts, llm_error=result.get("error")
        )
        result["report"] = fallback_report

    # 4. 存储报告
    try:
        report_id = mysql.save_report(
            patient_hash=patient_hash,
            report_content=result["report"],
            llm_model=result["model"],
            data_start=_parse_ts(vitals[0]) if vitals else None,
            data_end=_parse_ts(vitals[-1]) if vitals else None,
        )
    except Exception as e:
        log.error(f"报告存储失败: {e}")
        report_id = None

    return {
        "report_id": report_id,
        "patient_hash": patient_hash,
        "report": result["report"],
        "model": result["model"],
        "data_points": len(vitals),
        "success": result["success"],
        "error": result.get("error"),
    }


@app.get("/api/reports/{patient_hash}")
async def get_reports(patient_hash: str, limit: int = Query(default=10, ge=1, le=50)):
    """获取历史报告"""
    try:
        return mysql.get_reports(patient_hash, limit)
    except Exception as e:
        raise HTTPException(500, f"查询失败: {e}")


@app.get("/api/stats")
async def get_stats():
    """系统统计"""
    try:
        patients = mysql.get_all_patients()
        recent_alerts = mysql.get_recent_alerts(24)
        return {
            "total_patients": len(patients),
            "alerts_24h": len(recent_alerts),
            "critical_alerts_24h": len([a for a in recent_alerts if a["severity"] == "critical"]),
            "influx_connected": influx_store is not None,
        }
    except Exception as e:
        return {"error": str(e)}


def _parse_ts(record: dict):
    """安全地从记录中解析时间（兼容 'time' / 'timestamp' 字段）"""
    val = record.get("time") or record.get("timestamp")
    if val is None:
        return None
    if isinstance(val, (int, float)):
        return datetime.fromtimestamp(val)
    if isinstance(val, str):
        try:
            return datetime.fromisoformat(val)
        except ValueError:
            return None
    return val  # 已经是 datetime


def _generate_fallback_report(
    patient_hash: str, vitals: list, alerts: list, llm_error: str = None
) -> str:
    """当大模型不可用时，生成基于规则的模板报告"""
    import pandas as pd
    df = pd.DataFrame(vitals)
    time_values = [r.get("time") or r.get("timestamp") for r in vitals if r.get("time") or r.get("timestamp")]
    time_range = f"{min(time_values)} 至 {max(time_values)}" if time_values else "未提供"
    lines = [
        "# 健康监测报告",
        "",
        "## 一、报告概览",
        f"- 报告生成时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 患者标识：{patient_hash[:8]}...",
        f"- 数据范围：{time_range}",
        "- 数据粒度：每小时均值",
        f"- 数据点数量：{len(vitals)}",
        "- 报告结论：本报告由规则引擎生成，仅提供基础统计摘要，建议结合临床情况进一步判断。",
        "",
        "## 二、关键指标摘要",
        "| 指标 | 均值 | 最小值 | 最大值 | 波动情况 | 临床关注点 |",
        "| --- | --- | --- | --- | --- | --- |",
    ]

    for field, label in [("heart_rate", "心率"), ("bp_sys", "收缩压"),
                          ("bp_dia", "舒张压"), ("spo2", "血氧"), ("temp", "体温")]:
        if field in df.columns and df[field].notna().any():
            series = pd.to_numeric(df[field], errors="coerce").dropna()
            mean = series.mean()
            std = series.std()
            min_value = series.min()
            max_value = series.max()
            concern = "暂未见明显异常"
            if field == "heart_rate":
                if mean > 100:
                    concern = "平均心率偏快，建议关注"
                elif mean < 55:
                    concern = "平均心率偏低，建议关注"
            elif field == "spo2":
                if mean < 95:
                    concern = "血氧偏低，建议及时复测或就医"
            elif field in ("bp_sys", "bp_dia"):
                if field == "bp_sys" and mean > 140:
                    concern = "收缩压偏高，建议监测血压趋势"
                if field == "bp_dia" and mean > 90:
                    concern = "舒张压偏高，建议监测血压趋势"
            elif field == "temp" and mean > 37.5:
                concern = "体温偏高，建议关注感染或炎症相关表现"
            lines.append(
                f"| {label} | {mean:.1f} | {min_value:.1f} | {max_value:.1f} | 标准差 {std:.1f} | {concern} |"
            )

    lines.extend([
        "",
        "## 三、分项解读",
        "- 心率、血压、血氧饱和度和体温的详细解释需结合患者症状、病史、用药和线下检查结果。",
        "- 当前规则引擎仅根据均值、范围和预警记录进行基础判断，不输出诊断结论。",
        "",
        "## 四、异常预警分析",
    ])

    if alerts:
        lines.append(f"本次数据范围内共记录 {len(alerts)} 次预警。")
        for a in alerts[:10]:
            lines.append(f"- [{a['severity']}] {a.get('message', a.get('alert_type', ''))}")
    else:
        lines.append("本次数据范围内未记录异常预警。")

    lines.extend([
        "",
        "## 五、健康建议",
        "- 保持规律作息，避免连续熬夜、过度疲劳和大量摄入刺激性饮品。",
        "- 若心率、血压、血氧或体温持续异常，建议及时复测并咨询医生。",
        "- 运动强度应循序渐进；出现胸闷、气促、头晕等症状时应停止运动并就医。",
        "- 建议继续保持设备佩戴和数据上传，以便观察趋势变化。",
        "",
        "## 六、后续监测计划",
        "- 建议每日关注心率、血压、血氧饱和度和体温趋势。",
        "- 如出现 critical 级别预警或多个指标同时异常，建议尽快线下就医。",
        "",
        "## 七、免责声明",
        "本报告由系统根据可穿戴/监测设备数据自动生成，仅供健康管理和医生参考，不能替代线下诊疗。",
    ])

    if llm_error:
        lines.append(
            f"注：未能使用大模型生成报告（{llm_error}），以上为规则引擎自动摘要。"
        )
    else:
        lines.append("注：未能调用大模型，此报告由规则引擎自动生成。")
    return "\n".join(lines)


# ── 静态文件（前端） ─────────────────────────────────────────
FRONTEND_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "frontend")
if os.path.isdir(FRONTEND_DIR):
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "cloud.api.main:app",
        host=api_cfg.host,
        port=api_cfg.port,
        reload=True,
    )
