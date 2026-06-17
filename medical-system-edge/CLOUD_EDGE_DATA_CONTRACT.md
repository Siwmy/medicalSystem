# 云边数据契约

版本：2026-06-09

本文档描述边缘端向云端 `/api/upload` 上报生命体征数据时使用的统一 JSON 契约。云端也提供 `GET /api/schema/vitals` 返回当前运行中的契约信息。

## 上报入口

```http
POST /api/upload
Content-Type: application/json
```

请求体必须是数组，每个元素是一条处理后的生命体征记录。

```json
[
  {
    "patient_hash": "a1b2c3d4e5f6a7b8",
    "device_id": "watch_local_test_001",
    "device_type": "smart_watch",
    "timestamp": 1780329600,
    "heart_rate": 78,
    "bp_sys": 120,
    "bp_dia": 80,
    "spo2": 98,
    "temp": 36.6,
    "has_alert": false,
    "alerts": []
  }
]
```

## 字段

| 字段 | 类型 | 必填 | 说明 |
|---|---:|:---:|---|
| `patient_hash` | string | 是 | 患者/设备脱敏 ID，默认由 `device_id` 做 SHA256 后取前 16 位 |
| `device_id` | string | 是 | 原始设备 ID |
| `device_type` | string | 否 | 设备类型，例如 `smart_watch`、`ecg_monitor`，缺省为 `unknown` |
| `timestamp` | int | 是 | UTC Unix 秒级时间戳；边缘端和云端兼容毫秒/纳秒数值和 ISO 字符串输入 |
| `heart_rate` | number | 是 | 心率，单位 bpm |
| `bp_sys` | number | 是 | 收缩压，单位 mmHg |
| `bp_dia` | number | 是 | 舒张压，单位 mmHg |
| `spo2` | number | 是 | 血氧饱和度，单位 `%` |
| `temp` | number | 是 | 体温，单位摄氏度 |
| `has_alert` | bool | 否 | 本条记录是否有告警；云端会按 `alerts` 自动归一 |
| `alerts` | array | 否 | 告警详情数组 |

## 字段别名

边缘端本地处理使用长字段名，云端存储使用短字段名。上传器和云端入口都兼容以下别名：

| 边缘/设备字段 | 云端字段 |
|---|---|
| `blood_pressure_systolic` | `bp_sys` |
| `blood_pressure_diastolic` | `bp_dia` |
| `blood_oxygen` | `spo2` |
| `temperature` | `temp` |

## 告警格式

```json
{
  "field": "heart_rate",
  "value": 155,
  "severity": "critical",
  "message": "心率过高，当前 155bpm"
}
```

告警字段 `field` 同样使用云端短字段名；如果边缘端传入长字段名，云端会归一后写入 MySQL `alert_logs.alert_type`。

## 云端存储对齐

InfluxDB measurement：`vital_signs`

Tags：

| Tag | 来源 |
|---|---|
| `patient_hash` | `patient_hash` |
| `device_id` | `device_id` |
| `device_type` | `device_type` |

Fields：

`heart_rate`、`bp_sys`、`bp_dia`、`spo2`、`temp`

