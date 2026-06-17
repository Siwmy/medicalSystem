# 云端接口文档 & 数据入库格式

> 智能健康监控系统（Health Monitor System）— 云端层（FastAPI Gateway）
> 来源代码：`cloud/api/main.py`、`cloud/db/influx_client.py`、`cloud/db/mysql_client.py`、`config/init.sql`
> 文档版本：与 API `version: 1.0.0` 对应

---

## 1. 概述

| 项目 | 说明 |
|------|------|
| 服务框架 | FastAPI + Uvicorn |
| 默认监听 | `0.0.0.0:8000`（`API_HOST` / `API_PORT` 可覆盖） |
| 在线文档 | Swagger UI: `http://localhost:8000/docs` ·  ReDoc: `http://localhost:8000/redoc` |
| 数据格式 | 请求/响应均为 `application/json`（`/` 与 `/static` 除外） |
| 鉴权 | **无**（当前版本未启用认证，CORS 全开放 `allow_origins=["*"]`） |
| 时序库 | InfluxDB 2.7，measurement = `vital_signs` |
| 关系库 | MySQL 8.0，库名 `health_monitor` |
| 患者标识 | `patient_hash` — 边缘层对原始 `patient_id` 做 `SHA256` 后取前 16 位十六进制 |

### 数据流

```
边缘层  --(60s 批量 POST)-->  /api/upload
                                  ├── 体征 → InfluxDB (vital_signs)
                                  └── 预警 → MySQL  (alert_logs) + 确保 patients 存在
前端  --(GET)-->  /api/patients /latest /trend /alerts /stats
前端  --(POST)-->  /api/reports/{pid}/generate  → InfluxDB 取数 → 智谱 GLM → MySQL (reports)
```

---

## 2. 通用约定

- **基础路径**：除根路径 `/` 外，所有业务接口前缀为 `/api`。
- **路径参数 `patient_hash`**：16 位脱敏哈希字符串。
- **时间**：
  - 上行 `timestamp` 为 **Unix 秒级整数（UTC）**。
  - InfluxDB 返回的时间为 **ISO 8601 字符串**。
  - MySQL 返回的时间为 **ISO 8601 字符串**（`created_at` 等，UTC 入库）。
- **错误响应**：FastAPI 标准结构 `{"detail": "<错误信息>"}`，并附带对应 HTTP 状态码。

| 状态码 | 含义 | 触发场景 |
|--------|------|----------|
| 400 | 参数错误 | 空上传数据、无效 `field` 字段 |
| 404 | 无数据 | 患者无最新体征、报告无可用数据 |
| 422 | 校验失败 | 请求体不符合 Pydantic 模型（FastAPI 自动） |
| 503 | 依赖不可用 | InfluxDB 未连接 |
| 500 | 服务端异常 | MySQL 查询失败等 |

---

## 3. 接口清单

| # | 方法 | 路径 | 功能 | 数据源 |
|---|------|------|------|--------|
| 1 | GET  | `/` | 返回前端页面 `index.html` | 静态文件 |
| 2 | POST | `/api/upload` | 接收边缘层批量脱敏体征 | Influx + MySQL |
| 3 | GET  | `/api/patients` | 患者列表 | MySQL |
| 4 | GET  | `/api/patients/{patient_hash}/latest` | 最新体征 | InfluxDB |
| 5 | GET  | `/api/patients/{patient_hash}/trend` | 时序趋势（降采样） | InfluxDB |
| 6 | GET  | `/api/patients/{patient_hash}/alerts` | 患者预警记录 | MySQL |
| 7 | GET  | `/api/alerts/recent` | 全局最近预警 | MySQL |
| 8 | POST | `/api/reports/{patient_hash}/generate` | 大模型生成健康报告 | Influx+MySQL+智谱 GLM |
| 9 | GET  | `/api/reports/{patient_hash}` | 历史报告 | MySQL |
| 10 | GET | `/api/stats` | 系统统计 | MySQL |

---

### 3.1 `POST /api/upload` — 上报批量体征数据

边缘层每 ~60s 调用一次，请求体为体征记录**数组**。

**请求体**：`List[VitalReading]`

| 字段 | 类型 | 必填 | 默认 | 说明 |
|------|------|:---:|------|------|
| `patient_hash` | string | ✓ | — | 16 位 SHA256 脱敏 ID |
| `device_id` | string | ✗ | `"unknown"` | 设备标识（入 Influx 时作为 `device_type` tag） |
| `timestamp` | int | ✓ | — | Unix 秒级时间戳（UTC） |
| `heart_rate` | float | ✓ | — | 心率 bpm |
| `bp_sys` | float | ✓ | — | 收缩压 mmHg |
| `bp_dia` | float | ✓ | — | 舒张压 mmHg |
| `spo2` | float | ✓ | — | 血氧饱和度 % |
| `temp` | float | ✓ | — | 体温 °C |
| `has_alert` | bool | ✗ | `false` | 该条是否含预警 |
| `alerts` | array | ✗ | `[]` | 预警明细数组，见下 |

**`alerts[]` 元素结构**（由边缘层 `_check_thresholds` 产生）：

| 字段 | 类型 | 说明 | 是否入库 |
|------|------|------|:---:|
| `field` | string | 触发指标，如 `heart_rate` → 入库为 `alert_type` | ✓ |
| `value` | number | 触发值 → 入库为 `alert_value`（转字符串） | ✓ |
| `severity` | string | `warning` / `critical` | ✓ |
| `message` | string | 文本描述，如 `heart_rate = 165 [critical]` | ✓ |
| `threshold` | object | 阈值字典，仅日志/调试用 | ✗（云端忽略） |

**请求示例**：

```json
POST /api/upload
Content-Type: application/json

[
  {
    "patient_hash": "a1b2c3d4e5f6a7b8",
    "device_id": "wearable-01",
    "timestamp": 1759310400,
    "heart_rate": 78.0,
    "bp_sys": 120.0,
    "bp_dia": 80.0,
    "spo2": 98.0,
    "temp": 36.6,
    "has_alert": false,
    "alerts": []
  },
  {
    "patient_hash": "a1b2c3d4e5f6a7b8",
    "device_id": "wearable-01",
    "timestamp": 1759310460,
    "heart_rate": 165.0,
    "bp_sys": 150.0,
    "bp_dia": 95.0,
    "spo2": 88.0,
    "temp": 37.8,
    "has_alert": true,
    "alerts": [
      {"field": "heart_rate", "value": 165.0, "severity": "critical", "message": "heart_rate = 165.0 [critical]"},
      {"field": "spo2", "value": 88.0, "severity": "warning", "message": "spo2 = 88.0 [warning]"}
    ]
  }
]
```

**响应** `200`：

```json
{ "status": "ok", "received": 2, "alerts": 2 }
```

> 说明：`received` = 收到记录数，`alerts` = 实际写入 `alert_logs` 的预警条数。
> 服务端逐条 `ensure_patient(patient_hash)`，患者不存在则以默认 `age=30, gender='O'` 自动注册。
> InfluxDB 写入失败仅记日志、不影响接口返回；空数组返回 `400 空数据`。

---

### 3.2 `GET /api/patients` — 患者列表

**响应** `200`：

```json
[
  { "id": 1, "patient_hash": "a1b2c3d4e5f6a7b8", "age": 30, "gender": "O", "created_at": "2026-06-01T08:00:00" }
]
```

---

### 3.3 `GET /api/patients/{patient_hash}/latest` — 最新体征

查询 InfluxDB 近 1 小时内该患者最后一条体征。

**响应** `200`：

```json
{
  "timestamp": "2026-06-01T08:01:00+00:00",
  "heart_rate": 165.0,
  "bp_sys": 150.0,
  "bp_dia": 95.0,
  "spo2": 88.0,
  "temp": 37.8
}
```

**错误**：`404 无数据`（近 1h 无记录）、`503 InfluxDB 未连接`。

---

### 3.4 `GET /api/patients/{patient_hash}/trend` — 时序趋势

**Query 参数**：

| 参数 | 类型 | 默认 | 约束 | 说明 |
|------|------|------|------|------|
| `hours` | int | 24 | 1–168 | 回溯时长（小时） |
| `field` | string | `heart_rate` | 见下 | 指标字段 |
| `window` | string | `5m` | InfluxDB duration | 降采样窗口（`mean` 聚合） |

`field` 取值：`heart_rate` / `bp_sys` / `bp_dia` / `spo2` / `temp`（其它返回 `400`）。

**响应** `200`：

```json
{
  "patient_hash": "a1b2c3d4e5f6a7b8",
  "field": "heart_rate",
  "hours": 24,
  "data": [
    { "time": "2026-06-01T07:00:00+00:00", "value": 76.3 },
    { "time": "2026-06-01T07:05:00+00:00", "value": 81.0 }
  ]
}
```

---

### 3.5 `GET /api/patients/{patient_hash}/alerts` — 患者预警记录

**Query 参数**：`limit`（int，默认 50，范围 1–200）。按 `created_at` 倒序。

**响应** `200`：

```json
[
  {
    "id": 12,
    "patient_hash": "a1b2c3d4e5f6a7b8",
    "alert_type": "heart_rate",
    "alert_value": "165.0",
    "severity": "critical",
    "message": "heart_rate = 165.0 [critical]",
    "created_at": "2026-06-01T08:01:00"
  }
]
```

---

### 3.6 `GET /api/alerts/recent` — 全局最近预警

**Query 参数**：`hours`（int，默认 24，范围 1–168）。返回所有患者最近 N 小时预警，结构同 3.5。

---

### 3.7 `POST /api/reports/{patient_hash}/generate` — 生成健康报告

从 InfluxDB 拉取数据 → 构造 Prompt → 调用智谱 GLM API 生成报告 → 存入 MySQL `reports`。

**请求体**：`ReportRequest`（可省略，省略时用默认值）

| 字段 | 类型 | 默认 | 约束 | 说明 |
|------|------|------|------|------|
| `hours` | int | 168 | 1–720 | 取数时间范围（小时，默认 7 天） |
| `model` | string\|null | `null` | — | 指定智谱模型，留空用 `ZHIPU_MODEL`（默认 `glm-5.1`） |

**请求示例**：

```json
POST /api/reports/a1b2c3d4e5f6a7b8/generate
{ "hours": 168, "model": "glm-5.1" }
```

**响应** `200`：

```json
{
  "report_id": 5,
  "patient_hash": "a1b2c3d4e5f6a7b8",
  "report": "# 健康监测报告 ...",
  "model": "glm-5.1",
  "data_points": 168,
  "success": true,
  "error": null
}
```

> 降级行为：智谱 API 不可用或 `ZHIPU_API_KEY` 未配置时 `success=false`，`error` 含失败原因，但仍返回**规则引擎生成的模板报告**（`report` 字段非空），并照常存库。
> **错误**：`404 该患者无体征数据`、`503 InfluxDB 未连接`。

**传入大模型的数据**：

- 脱敏患者标识：`patient_hash` 前 8 位。
- 体征统计摘要：`heart_rate`、`bp_sys`、`bp_dia`、`spo2`、`temp` 的均值、标准差、最小值、最大值、样本数。
- 最近 12 条每小时样本：`time`、`heart_rate`、`bp_sys`、`bp_dia`、`spo2`、`temp`。
- 最近最多 20 条预警：`severity`、`alert_type/field`、`alert_value/value`、`message`、`created_at`。

Prompt 固定要求模型输出 Markdown 报告：报告概览、关键指标摘要表、分项解读、异常预警分析、健康建议、后续监测计划和免责声明。

---

### 3.8 `GET /api/reports/{patient_hash}` — 历史报告

**Query 参数**：`limit`（int，默认 10，范围 1–50）。按 `created_at` 倒序。

**响应** `200`：

```json
[
  {
    "id": 5,
    "patient_hash": "a1b2c3d4e5f6a7b8",
    "report_content": "# 健康监测报告 ...",
    "llm_model": "glm-5.1",
    "data_range_start": "2026-05-25T08:00:00",
    "data_range_end": "2026-06-01T08:00:00",
    "created_at": "2026-06-01T08:05:00"
  }
]
```

---

### 3.9 `GET /api/stats` — 系统统计

**响应** `200`：

```json
{
  "total_patients": 3,
  "alerts_24h": 14,
  "critical_alerts_24h": 2,
  "influx_connected": true
}
```

---

## 4. 数据入库格式

系统采用**双库存储**：时序体征入 InfluxDB，关系型元数据（患者 / 预警 / 报告）入 MySQL。

### 4.1 InfluxDB（时序库）

| 项目 | 值 |
|------|----|
| org | `healthmon` |
| bucket | `vitals` |
| measurement | `vital_signs` |
| 写入精度 | 秒（`WritePrecision.S`） |

**Tag（索引维度）**

| Tag | 来源字段 | 说明 |
|-----|----------|------|
| `patient_hash` | `patient_hash` | 脱敏患者 ID |
| `device_type` | `device_id` | 设备标识（缺省 `unknown`） |

**Field（数值）** — 全部以 `float` 写入：

| Field | 单位 | 来源 |
|-------|------|------|
| `heart_rate` | bpm | `heart_rate` |
| `bp_sys` | mmHg | `bp_sys` |
| `bp_dia` | mmHg | `bp_dia` |
| `spo2` | % | `spo2` |
| `temp` | °C | `temp` |

**Timestamp**：由上行 `timestamp`（Unix 秒）转 UTC 写入。

**Line Protocol 示意**：

```
vital_signs,patient_hash=a1b2c3d4e5f6a7b8,device_type=wearable-01 heart_rate=165,bp_sys=150,bp_dia=95,spo2=88,temp=37.8 1759310460
```

> 预警明细（`alerts`）**不入** InfluxDB，只写入 MySQL `alert_logs`。

### 4.2 MySQL（关系库）

库名 `health_monitor`，字符集 `utf8mb4 / utf8mb4_unicode_ci`，引擎 `InnoDB`。建表脚本见 `config/init.sql`。

#### 表 `patients` — 患者

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | INT | PK, AUTO_INCREMENT | 主键 |
| `patient_hash` | VARCHAR(64) | NOT NULL, UNIQUE | 脱敏 ID（实际 16 位） |
| `age` | INT | 可空，默认写 30 | 年龄 |
| `gender` | ENUM('M','F','O') | 默认 'O' | 性别 |
| `created_at` | DATETIME | 默认 CURRENT_TIMESTAMP | 注册时间 |

索引：`idx_patient_hash (patient_hash)`。
写入：`/api/upload` 时 `ensure_patient()` 幂等插入（存在则跳过）。

#### 表 `alert_logs` — 预警

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | INT | PK, AUTO_INCREMENT | 主键 |
| `patient_hash` | VARCHAR(64) | NOT NULL | 脱敏 ID |
| `alert_type` | VARCHAR(50) | NOT NULL | 来自 `alerts[].field` |
| `alert_value` | VARCHAR(100) | 可空 | 来自 `alerts[].value`（转字符串） |
| `severity` | ENUM('warning','critical') | 默认 'warning' | 严重程度 |
| `message` | TEXT | 可空 | 来自 `alerts[].message` |
| `created_at` | DATETIME | 默认 CURRENT_TIMESTAMP | 入库时间 |

索引：`idx_patient_time (patient_hash, created_at)`、`idx_alert_type (alert_type)`。

#### 表 `reports` — 健康报告

| 字段 | 类型 | 约束 | 说明 |
|------|------|------|------|
| `id` | INT | PK, AUTO_INCREMENT | 主键（接口返回 `report_id`） |
| `patient_hash` | VARCHAR(64) | NOT NULL | 脱敏 ID |
| `report_content` | TEXT | NOT NULL | 报告正文（Markdown） |
| `llm_model` | VARCHAR(50) | 可空 | 生成所用模型 |
| `data_range_start` | DATETIME | 可空 | 取数起始时间 |
| `data_range_end` | DATETIME | 可空 | 取数结束时间 |
| `created_at` | DATETIME | 默认 CURRENT_TIMESTAMP | 生成时间 |

索引：`idx_patient_reports (patient_hash, created_at)`。

---

## 5. 阈值与预警分级（参考）

由边缘层判定后随 `alerts` 上报（`config/__init__.py: VITAL_THRESHOLDS`）：

| 指标 | warning（偏低/偏高） | critical |
|------|----------------------|----------|
| 心率 heart_rate | < 50 或 > 120 | > 150（物理范围 30–220，越界丢弃） |
| 收缩压 bp_sys | < 90 或 > 140 | > 180 |
| 舒张压 bp_dia | < 60 或 > 90 | > 120 |
| 血氧 spo2 | < 90 | < 85 |
| 体温 temp | < 35.5 或 > 37.5 | > 39.0 |

---

## 6. 连接配置（默认值，均可用环境变量覆盖）

| 服务 | 默认地址 | 关键环境变量 |
|------|----------|--------------|
| API | `0.0.0.0:8000` | `API_HOST` / `API_PORT` |
| InfluxDB | `http://localhost:8086`，token `healthmon-token-2024` | `INFLUX_URL` / `INFLUX_TOKEN` / `INFLUX_ORG` / `INFLUX_BUCKET` |
| MySQL | `localhost:3306`，库 `health_monitor`，用户 `healthmon` | `MYSQL_HOST` / `MYSQL_PORT` / `MYSQL_USER` / `MYSQL_PASSWORD` / `MYSQL_DB` |
| 智谱 GLM | `https://api.z.ai/api/paas/v4`，模型 `glm-5.1` | `ZHIPU_API_BASE` / `ZHIPU_API_KEY` / `ZHIPU_MODEL` / `LLM_TEMPERATURE` / `LLM_MAX_TOKENS` / `LLM_TIMEOUT` |
| 上报地址（边缘） | `http://localhost:8000/api/upload` | `UPLOAD_URL` / `UPLOAD_INTERVAL` |
