"""
大模型分析引擎 - 调用智谱 GLM API 生成健康报告
"""
import json
import logging
from datetime import datetime
from typing import Any, Dict, List

import requests

from config import llm_cfg

log = logging.getLogger("llm")


VITAL_LABELS = {
    "heart_rate": "心率 (bpm)",
    "bp_sys": "收缩压 (mmHg)",
    "bp_dia": "舒张压 (mmHg)",
    "spo2": "血氧饱和度 (%)",
    "temp": "体温 (degC)",
}


def _fmt_num(value: Any, digits: int = 1) -> str:
    try:
        if value is None:
            return "-"
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "-"


def _time_range(vitals: List[Dict]) -> str:
    times = [v.get("time") or v.get("timestamp") for v in vitals if v.get("time") or v.get("timestamp")]
    if not times:
        return "未提供"
    return f"{min(times)} 至 {max(times)}"


def _build_data_payload(patient_hash: str, vitals: List[Dict], alerts: List[Dict]) -> Dict[str, Any]:
    import pandas as pd

    df = pd.DataFrame(vitals)
    fields = [field for field in VITAL_LABELS if field in df.columns and df[field].notna().any()]

    stats = []
    for field in fields:
        series = pd.to_numeric(df[field], errors="coerce").dropna()
        if series.empty:
            continue
        stats.append({
            "field": field,
            "label": VITAL_LABELS[field],
            "mean": round(float(series.mean()), 1),
            "std": round(float(series.std()), 1) if len(series) > 1 else 0.0,
            "min": round(float(series.min()), 1),
            "max": round(float(series.max()), 1),
            "count": int(series.count()),
        })

    samples = []
    for row in vitals[-12:]:
        samples.append({
            "time": row.get("time") or row.get("timestamp"),
            "heart_rate": row.get("heart_rate"),
            "bp_sys": row.get("bp_sys"),
            "bp_dia": row.get("bp_dia"),
            "spo2": row.get("spo2"),
            "temp": row.get("temp"),
        })

    normalized_alerts = []
    for alert in alerts[:20]:
        normalized_alerts.append({
            "severity": alert.get("severity"),
            "type": alert.get("alert_type") or alert.get("field"),
            "value": alert.get("alert_value") or alert.get("value"),
            "message": alert.get("message"),
            "created_at": str(alert.get("created_at") or ""),
        })

    return {
        "patient": {
            "de_identified_id": f"{patient_hash[:8]}...",
            "privacy_note": "仅使用脱敏患者标识，未传入姓名、身份证号、手机号等直接身份信息。",
        },
        "data_scope": {
            "time_range": _time_range(vitals),
            "aggregation": "InfluxDB 最近指定时间范围内的每小时均值",
            "vital_record_count": len(vitals),
            "alert_record_count": len(alerts),
        },
        "vital_statistics": stats,
        "recent_hourly_samples": samples,
        "alerts": normalized_alerts,
    }


def build_health_prompt(patient_hash: str, vitals: List[Dict], alerts: List[Dict]) -> str:
    """
    根据体征数据和预警记录构造 Prompt。

    传入大模型的数据包括：
    - 脱敏患者 ID 前 8 位；
    - InfluxDB 查询到的每小时均值体征：time、heart_rate、bp_sys、bp_dia、spo2、temp；
    - 上述体征的统计值：均值、标准差、最小值、最大值、样本数；
    - 最近 12 条每小时样本，用于判断趋势；
    - MySQL 中最近最多 20 条预警：severity、alert_type/field、alert_value/value、message、created_at。
    """
    if not vitals:
        return "该患者暂无体征数据，请提示数据不足，不能生成完整健康监测报告。"

    payload = _build_data_payload(patient_hash, vitals, alerts)
    data_json = json.dumps(payload, ensure_ascii=False, indent=2, default=str)

    return f"""你是一名临床医学背景的健康监测报告助手。请基于下方 JSON 数据生成中文 Markdown 医疗健康监测报告。

重要边界：
- 只能依据输入数据进行分析，不要编造患者年龄、性别、既往史、用药史或诊断结果。
- 这是健康监测报告，不是最终诊断；涉及高风险异常时应建议及时线下就医或联系医生。
- 不要输出寒暄、聊天式开场或代码块。
- 报告要专业、克制、可读，适合医生工作台展示。

必须使用以下固定结构和标题：
# 健康监测报告

## 一、报告概览
- 报告生成时间：{datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
- 患者标识：使用输入中的脱敏 ID
- 数据范围：使用输入中的 time_range
- 数据粒度：说明为每小时均值
- 数据点数量：使用输入中的 vital_record_count
- 报告结论：用 1 句话给出“总体平稳 / 需关注 / 建议就医”等分级

## 二、关键指标摘要
请用 Markdown 表格输出，列为：指标、均值、最小值、最大值、波动情况、临床关注点。

## 三、分项解读
按心率、血压、血氧饱和度、体温分别解读。每项包括：数据表现、可能意义、需要关注的情况。

## 四、异常预警分析
如果有预警，按严重程度和出现时间总结；如果没有预警，明确说明“本次数据范围内未记录异常预警”。

## 五、健康建议
输出 4-6 条可执行建议，覆盖休息、饮食、运动、复测、就医触发条件。不要夸大结论。

## 六、后续监测计划
用项目符号说明建议重点观察的指标和复查频率。

## 七、免责声明
说明本报告由系统根据可穿戴/监测设备数据自动生成，仅供健康管理和医生参考，不能替代线下诊疗。

输入数据 JSON：
{data_json}
"""


def _extract_chat_content(data: Dict[str, Any]) -> str:
    choices = data.get("choices") or []
    if not choices:
        return ""
    message = choices[0].get("message") or {}
    return (message.get("content") or "").strip()


def generate_report(patient_hash: str, vitals: List[Dict],
                    alerts: List[Dict], model: str = None) -> Dict[str, Any]:
    """
    调用智谱 OpenAI-compatible Chat Completions API 生成健康报告。

    Returns:
        {"report": "...", "model": "...", "success": True/False, "error": "..."}
    """
    model = model or llm_cfg.model
    prompt = build_health_prompt(patient_hash, vitals, alerts)

    if not llm_cfg.api_key:
        error_msg = "未配置 ZHIPU_API_KEY，无法调用智谱大模型 API"
        log.error(error_msg)
        return {"report": "", "model": model, "success": False, "error": error_msg}

    log.info(f"正在为患者 {patient_hash[:8]} 生成报告 (provider={llm_cfg.provider}, model={model})")

    try:
        resp = requests.post(
            f"{llm_cfg.api_base.rstrip('/')}/chat/completions",
            headers={
                "Authorization": f"Bearer {llm_cfg.api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {
                        "role": "system",
                        "content": "你是严谨的中文医疗健康监测报告助手，擅长把结构化生命体征数据整理成专业 Markdown 报告。",
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": llm_cfg.temperature,
                "top_p": 0.8,
                "max_tokens": llm_cfg.max_tokens,
            },
            timeout=llm_cfg.timeout,
        )

        try:
            data = resp.json()
        except ValueError:
            data = {}

        if resp.status_code != 200:
            detail = data.get("error") or data.get("message") or resp.text[:500]
            error_msg = f"智谱 API 返回 HTTP {resp.status_code}: {detail}"
            log.error(error_msg)
            return {"report": "", "model": model, "success": False, "error": error_msg}

        report_text = _extract_chat_content(data)
        if not report_text:
            error_msg = f"智谱 API 返回空内容: {data}"
            log.error(error_msg)
            return {"report": "", "model": model, "success": False, "error": error_msg}

        log.info(f"报告生成成功 ({len(report_text)} 字)")
        return {
            "report": report_text,
            "model": model,
            "success": True,
            "error": None,
        }

    except requests.ConnectionError:
        error_msg = f"无法连接智谱 API 服务 ({llm_cfg.api_base})"
        log.error(error_msg)
        return {"report": "", "model": model, "success": False, "error": error_msg}
    except requests.Timeout:
        error_msg = f"智谱 API 请求超时 ({llm_cfg.timeout}s)"
        log.error(error_msg)
        return {"report": "", "model": model, "success": False, "error": error_msg}
    except Exception as e:
        error_msg = f"生成报告异常: {str(e)}"
        log.error(error_msg)
        return {"report": "", "model": model, "success": False, "error": error_msg}
