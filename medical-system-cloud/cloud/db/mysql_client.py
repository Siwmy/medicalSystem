"""
MySQL 关系数据客户端 — 管理患者、预警、报告
"""
import logging
from datetime import datetime, timedelta
from decimal import Decimal
from typing import List, Dict, Any, Optional

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from config import mysql_cfg

log = logging.getLogger("mysql")


def _dt_iso(v: Any) -> Optional[str]:
    """将 DATETIME 转为 ISO 字符串（兼容 datetime / date 与驱动返回的 str）。"""
    if v is None:
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v)


def _json_scalar(v: Any) -> Any:
    """保证写入 JSON 响应的值可被序列化。"""
    if v is None:
        return None
    if isinstance(v, (bytes, bytearray)):
        return v.decode("utf-8", errors="replace")
    if isinstance(v, Decimal):
        return int(v) if v == v.to_integral() else float(v)
    if hasattr(v, "isoformat") and not isinstance(v, str):
        return v.isoformat()
    return v


engine = create_engine(
    mysql_cfg.url,
    pool_size=5,
    max_overflow=10,
    pool_recycle=3600,
    echo=False,
)
SessionLocal = sessionmaker(bind=engine)


def ensure_patient(patient_hash: str, age: int = None, gender: str = None):
    """确保患者记录存在，不存在则创建"""
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT id FROM patients WHERE patient_hash = :ph"),
            {"ph": patient_hash},
        )
        if result.fetchone() is None:
            conn.execute(
                text("INSERT INTO patients (patient_hash, age, gender) VALUES (:ph, :age, :gender)"),
                {"ph": patient_hash, "age": age if age is not None else 30, "gender": gender or "O"},
            )
            conn.commit()
            log.info(f"新患者注册: {patient_hash}")


def log_alert(patient_hash: str, alert_type: str, alert_value: str,
              severity: str, message: str):
    """写入预警记录"""
    with engine.connect() as conn:
        conn.execute(
            text("""INSERT INTO alert_logs (patient_hash, alert_type, alert_value, severity, message)
                    VALUES (:ph, :at, :av, :sev, :msg)"""),
            {"ph": patient_hash, "at": alert_type, "av": alert_value,
             "sev": severity, "msg": message},
        )
        conn.commit()


def save_report(patient_hash: str, report_content: str, llm_model: str,
                data_start: datetime = None, data_end: datetime = None) -> int:
    """保存健康报告，返回报告 ID"""
    with engine.connect() as conn:
        result = conn.execute(
            text("""INSERT INTO reports (patient_hash, report_content, llm_model,
                    data_range_start, data_range_end)
                    VALUES (:ph, :rc, :lm, :ds, :de)"""),
            {"ph": patient_hash, "rc": report_content, "lm": llm_model,
             "ds": data_start, "de": data_end},
        )
        conn.commit()
        return result.lastrowid


def get_reports(patient_hash: str, limit: int = 10) -> List[Dict[str, Any]]:
    """获取患者历史报告"""
    with engine.connect() as conn:
        result = conn.execute(
            text("""SELECT id, patient_hash, report_content, llm_model,
                    data_range_start, data_range_end, created_at
                    FROM reports WHERE patient_hash = :ph
                    ORDER BY created_at DESC LIMIT :lim"""),
            {"ph": patient_hash, "lim": limit},
        )
        rows = result.fetchall()
        return [
            {
                "id": _json_scalar(r[0]),
                "patient_hash": _json_scalar(r[1]),
                "report_content": _json_scalar(r[2]),
                "llm_model": _json_scalar(r[3]),
                "data_range_start": _dt_iso(r[4]),
                "data_range_end": _dt_iso(r[5]),
                "created_at": _dt_iso(r[6]),
            }
            for r in rows
        ]


def get_alerts(patient_hash: str, limit: int = 50) -> List[Dict[str, Any]]:
    """获取患者预警记录"""
    with engine.connect() as conn:
        result = conn.execute(
            text("""SELECT id, patient_hash, alert_type, alert_value,
                    severity, message, created_at
                    FROM alert_logs WHERE patient_hash = :ph
                    ORDER BY created_at DESC LIMIT :lim"""),
            {"ph": patient_hash, "lim": limit},
        )
        rows = result.fetchall()
        return [
            {
                "id": _json_scalar(r[0]),
                "patient_hash": _json_scalar(r[1]),
                "alert_type": _json_scalar(r[2]),
                "alert_value": _json_scalar(r[3]),
                "severity": _json_scalar(r[4]),
                "message": _json_scalar(r[5]),
                "created_at": _dt_iso(r[6]),
            }
            for r in rows
        ]


def get_recent_alerts(hours: int = 24) -> List[Dict[str, Any]]:
    """获取所有患者最近N小时的预警"""
    cutoff = datetime.utcnow() - timedelta(hours=hours)
    with engine.connect() as conn:
        result = conn.execute(
            text("""SELECT id, patient_hash, alert_type, alert_value,
                    severity, message, created_at
                    FROM alert_logs
                    WHERE created_at >= :cutoff
                    ORDER BY created_at DESC"""),
            {"cutoff": cutoff},
        )
        rows = result.fetchall()
        return [
            {
                "id": _json_scalar(r[0]),
                "patient_hash": _json_scalar(r[1]),
                "alert_type": _json_scalar(r[2]),
                "alert_value": _json_scalar(r[3]),
                "severity": _json_scalar(r[4]),
                "message": _json_scalar(r[5]),
                "created_at": _dt_iso(r[6]),
            }
            for r in rows
        ]


def get_all_patients() -> List[Dict[str, Any]]:
    """获取所有患者"""
    with engine.connect() as conn:
        result = conn.execute(
            text("SELECT id, patient_hash, age, gender, created_at FROM patients ORDER BY id")
        )
        rows = result.fetchall()
        return [
            {
                "id": _json_scalar(r[0]),
                "patient_hash": _json_scalar(r[1]),
                "age": _json_scalar(r[2]),
                "gender": _json_scalar(r[3]),
                "created_at": _dt_iso(r[4]),
            }
            for r in rows
        ]
