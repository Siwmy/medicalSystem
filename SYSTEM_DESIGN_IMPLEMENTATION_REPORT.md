# 云边端协同智能医疗数据处理系统设计实现报告

## 1. 项目概述

本项目实现了一个面向智能健康监测场景的云边端协同系统。系统由终端、边缘端和云端三层组成：终端模拟智能手表和 ECG 监护设备，持续采集并上报患者生命体征；边缘端负责实时接入、数据清洗、指标分析、异常预警、ECG 初筛与本地展示；云端负责长期存储、患者管理、趋势查询、历史告警查询和健康报告生成。

系统的核心目标不是简单采集数据，而是通过云边端分工，将低时延、强实时的分析任务放在边缘端，将需要统一管理、长期存储和跨时间范围分析的任务放在云端。这样既降低了云端压力，也保证了异常体征能够在本地快速发现和展示。

项目目录按三层拆分：

| 层级 | 目录 | 主要职责 |
|---|---|---|
| 终端 | `medical-system-terminal` | 模拟可穿戴设备和 ECG 设备，生成或回放数据，通过 MQTT 发布遥测和状态 |
| 边缘端 | `medical-system-edge` | 订阅 MQTT 数据，完成清洗、平滑、分析、告警、ECG 推理、本地 API 和云端上传 |
| 云端 | `medical-system-cloud` | 提供 FastAPI 网关、医生工作台页面、MySQL/InfluxDB 存储、报告生成和查询接口 |

## 2. 总体架构设计

系统采用“终端采集、边缘智能、云端汇聚”的架构。终端通过 MQTT Broker 将遥测数据发布到统一主题；边缘端订阅 `health/device/#`，对不同设备、不同患者的数据进行实时处理；处理后的脱敏数据由 `CloudUploader` 批量上传到云端 REST API；云端将体征和 ECG 数据写入 InfluxDB，将患者索引、告警日志和健康报告写入 MySQL。

```mermaid
flowchart LR
    T["终端设备模拟器<br/>智能手表 / ECG 监护仪"] -->|MQTT telemetry/status| B["Mosquitto Broker"]
    B -->|订阅 health/device/#| E["边缘端 Flask + MQTTHandler"]
    E --> P["体征清洗与滑动窗口分析"]
    E --> G["ECG 规则分析 + 模型复核"]
    P --> A["AlertEngine 本地告警"]
    G --> A
    E --> L["边缘端本地页面/API"]
    E --> U["CloudUploader<br/>脱敏、队列、批量上传、重试"]
    U -->|POST /api/upload| C["云端 FastAPI"]
    U -->|POST /api/upload/ecg| C
    C --> I["InfluxDB<br/>体征/ECG 时序数据"]
    C --> M["MySQL<br/>患者、告警、报告"]
    C --> R["LLM/规则健康报告生成"]
```

系统运行时的典型链路如下：

1. 终端生成 `patient_001`、`patient_002`、`patient_003` 等患者数据，并发布到 `health/device/<device_type>/<device_id>/telemetry`。
2. 边缘端 `MQTTHandler` 接收消息，识别设备类型和患者标识。
3. 边缘端为每个患者维护独立的 `VitalSignProcessor`，避免多个患者数据混入同一个滑动窗口。
4. 边缘端将生命体征写入本地 `DataStore`，同时执行阈值和连续异常判断。
5. 若数据包含 ECG 波形，边缘端执行 R 峰检测、心率推导、节律异常判断，并在需要时调用 ONNX 模型或占位模型二次复核。
6. 边缘端将处理后的体征、ECG 片段和告警信息加入上传队列。
7. 云端接收脱敏后的 `patient_hash` 数据，体征和 ECG 进入 InfluxDB，患者索引和告警进入 MySQL。
8. 医生工作台通过云端 API 查询患者、最新体征、趋势、ECG、告警和健康报告。

## 3. 终端功能设计与实现

终端位于 `medical-system-terminal`，核心实现文件是 `terminal_device_simulator.py`。它用于模拟真实智能医疗终端设备，包括智能手表和 ECG 监护仪。

### 3.1 数据采集与生成

终端支持两类数据来源：

| 数据来源 | 实现方式 | 用途 |
|---|---|---|
| 生成模式 | `GeneratedSignalSource` | 生成心率、血压、血氧、体温和 ECG 波形，适合实时演示 |
| 回放模式 | `FileReplaySource` | 从 JSON、JSONL、CSV、TXT 文件回放数据，适合复现实验数据 |

生成模式会模拟不同患者的异常窗口。例如 `patient_001` 会周期性出现心率升高和体温升高，`patient_002` 会周期性出现血氧偏低，`patient_003` 会周期性出现血压升高。这种设计使系统在演示时能够稳定触发边缘端告警和云端历史记录。

### 3.2 设备类型与遥测内容

终端支持三种启动方式：

| 参数 | 含义 |
|---|---|
| `--device-type smart_watch` | 仅模拟智能手表，发布普通生命体征 |
| `--device-type ecg_monitor` | 模拟 ECG 设备，发布生命体征和 ECG 波形 |
| `--device-type all` | 同时模拟多名患者，默认三位患者 |

智能手表数据包含：

- 心率 `heart_rate`
- 收缩压 `blood_pressure_systolic`
- 舒张压 `blood_pressure_diastolic`
- 血氧 `blood_oxygen`
- 体温 `temperature`

ECG 监护数据在上述体征基础上增加：

- ECG 采样率 `ecg_sample_rate`
- ECG 波形数组 `ecg`

### 3.3 MQTT 通信协议

终端通过 Paho-MQTT 连接到 `127.0.0.1:1883` 的 Mosquitto Broker，采用统一主题规范：

| 主题 | 功能 |
|---|---|
| `health/device/<device_type>/<device_id>/telemetry` | 发布体征和 ECG 遥测 |
| `health/device/<device_type>/<device_id>/status` | 发布在线、离线和心跳状态 |
| `health/device/<device_id>/command` | 订阅下行控制命令 |

每次发布遥测时，终端都会补充 `patient_id`、`device_id`、`device_type`、`protocol_version` 和 `timestamp`，保证边缘端能够识别患者身份、设备类型和采样时间。

## 4. 边缘端功能设计与实现

边缘端位于 `medical-system-edge`，核心入口是 `edge_server.py`。它同时承担本地 Web 服务、MQTT 接入、数据处理、异常预警、设备状态管理和云端上传职责。

### 4.1 MQTT 接入与设备识别

`MQTTHandler` 订阅 `health/device/#`，可以处理 JSON 遥测、设备状态消息，也兼容自定义二进制帧。系统通过 `infer_device_type` 和 `normalize_device_identity` 从消息字段、主题或数据能力推断设备类型和患者标识。

边缘端收到 `/status` 主题后更新设备在线状态；收到 `/telemetry` 主题后进入处理流水线。设备状态和最近数据存入内存单例 `DataStore`，前端页面和 API 可直接查询。

### 4.2 生命体征处理

生命体征处理由 `VitalSignProcessor` 完成。它的核心逻辑包括：

| 处理步骤 | 实现说明 |
|---|---|
| 有效范围校验 | 过滤明显不符合生理范围的数据，例如心率低于 30 或高于 220 |
| 滑动窗口平滑 | 不同指标使用不同窗口，心率和体温使用 5 点窗口，血压和血氧使用 3 点窗口 |
| 趋势分析 | 比较窗口前半段和后半段均值，判断上升、下降或稳定 |
| 指标分析 | 为心率、血压、血氧、体温生成 `normal`、`warning`、`critical` 状态和说明 |
| 多患者隔离 | `MQTTHandler` 为每个患者创建独立处理器，保证分析状态互不干扰 |

主要阈值包括：

| 指标 | 告警逻辑 |
|---|---|
| 心率 | 高于 120 或低于 50 判为严重异常，接近阈值时生成预警 |
| 收缩压 | 高于 160 判为严重异常，低于 90 判为预警 |
| 舒张压 | 高于 100 判为严重异常，低于 60 判为预警 |
| 血氧 | 低于 90 判为严重低氧，低于 93 且持续出现判为预警 |
| 体温 | 高于 37.8 判为发热异常，高于 37.3 且持续升高判为预警 |

### 4.3 ECG 分析与模型复核

ECG 数据由 `ECGProcessor` 和 `ECGModelInferer` 两级处理。

第一阶段是规则分析，主要流程为：

1. 校验 ECG 样本长度。
2. 去除基线漂移。
3. 平滑降噪。
4. 检测 R 峰。
5. 计算 RR 间期。
6. 推导心率。
7. 判断节律异常、疑似房颤、疑似室早和信号质量。

当规则分析发现异常或存在复核条件时，系统进入第二阶段模型推理。`ECGModelInferer` 优先加载 `models/training_runs/ecg_onnx/ecg_arrhythmia.onnx`，在安装 `onnxruntime` 且模型存在时使用 ONNX Runtime 推理；如果模型或依赖不可用，则自动降级到占位分类器。模型输出统一为 `Normal`、`AF`、`PVC`、`Other` 等分类结果，并返回置信度、标签和说明。

这种两级结构的好处是：边缘端可以先用规则算法快速筛查，只有存在风险的 ECG 片段才触发模型复核，降低计算开销，也更贴近边缘设备资源受限的应用场景。

### 4.4 告警与本地控制

告警由 `AlertEngine` 负责。它不是单点触发，而是结合处理结果和连续异常次数。例如心率、血压、血氧等指标需要达到配置的连续异常次数后才生成告警，从而降低偶发噪声导致的误报。

边缘端告警会写入本地 `DataStore.alerts`，供本地页面和接口查询。如果心率进入严重异常状态，系统还会通过 `DeviceCommander` 发送心率告警命令；当心率恢复正常时发送取消命令，体现边缘端对终端的下行控制能力。

### 4.5 本地展示和 API

边缘端通过 Flask 提供页面和 API。主要页面包括：

- `/heart_rate`
- `/blood_pressure`
- `/blood_oxygen`
- `/temperature`
- `/ecg`
- `/sleep`

主要 API 包括：

| 接口 | 功能 |
|---|---|
| `/api/latest` | 查询边缘端最新体征、设备和患者状态 |
| `/api/history/<metric>` | 查询本地某指标历史数据 |
| `/api/alerts` | 查询本地告警 |
| `/api/patients/online` | 查询在线患者 |
| `/api/ecg/latest` | 查询最新 ECG 片段 |
| `/api/ecg/model_status` | 查询 ECG 模型状态 |
| `/api/cloud_uploader/status` | 查询上传队列和上传结果 |

这些接口使边缘端即使在云端暂时不可用时，也可以独立完成本地监护和告警展示。

### 4.6 云端上传机制

`CloudUploader` 是边缘端和云端之间的集成关键。它负责将边缘处理后的数据转换成云端契约格式，并异步批量上传。

主要设计如下：

| 机制 | 实现 |
|---|---|
| 脱敏 | 使用 `sha256(device_id)[:16]` 生成 `patient_hash` |
| 队列缓存 | 普通体征和 ECG 分别维护上传队列 |
| 批量上传 | 根据 `UPLOAD_BATCH_SIZE` 控制批量大小 |
| 周期上传 | 根据 `UPLOAD_INTERVAL` 控制上传周期，默认不低于 5 秒 |
| 失败重试 | 使用指数退避重试，失败后将批次放回队列 |
| 队列保护 | 设置最大队列长度，满队列时统计丢弃数量 |

普通体征上传到 `/api/upload`，ECG 片段上传到 `/api/upload/ecg`。上传记录中字段统一为云端格式：`heart_rate`、`bp_sys`、`bp_dia`、`spo2`、`temp`。

## 5. 云端功能设计与实现

云端位于 `medical-system-cloud`，核心入口是 `cloud/api/main.py`。云端由 FastAPI 网关、前端页面、InfluxDB 时序存储、MySQL 关系存储和报告生成模块组成。

### 5.1 FastAPI 网关

云端 API 负责接收边缘端数据并向前端提供查询能力。主要接口包括：

| 接口 | 方法 | 功能 |
|---|---|---|
| `/api/upload` | POST | 接收边缘端批量体征数据 |
| `/api/upload/ecg` | POST | 接收边缘端批量 ECG 片段 |
| `/api/schema/vitals` | GET | 返回云边数据契约 |
| `/api/patients` | GET | 查询患者列表 |
| `/api/patients/{patient_hash}/latest` | GET | 查询患者最新体征 |
| `/api/patients/{patient_hash}/trend` | GET | 查询某项指标趋势 |
| `/api/patients/{patient_hash}/ecg/latest` | GET | 查询患者最新 ECG |
| `/api/patients/{patient_hash}/ecg/history` | GET | 查询患者 ECG 历史片段 |
| `/api/patients/{patient_hash}/alerts` | GET | 查询患者告警 |
| `/api/alerts/recent` | GET | 查询最近全局告警 |
| `/api/reports/{patient_hash}/generate` | POST | 生成健康报告 |
| `/api/reports/{patient_hash}` | GET | 查询历史报告 |
| `/api/stats` | GET | 查询系统统计 |

云端使用 Pydantic 模型定义数据契约。`VitalReading` 负责校验体征数据，`ECGReading` 负责校验 ECG 数据。云端还兼容字段别名，例如边缘端若上传 `blood_pressure_systolic`，云端可以归一化为 `bp_sys`。

### 5.2 时序数据存储

InfluxDB 用于保存高频时序数据，由 `InfluxStore` 封装读写逻辑。

普通体征写入 `vital_signs` measurement，包含：

- 标签：`patient_hash`、`device_id`、`device_type`
- 字段：`heart_rate`、`bp_sys`、`bp_dia`、`spo2`、`temp`
- 时间：边缘上传的 Unix 秒级时间戳

ECG 片段写入 `ecg_segments` measurement，包含：

- 标签：`patient_hash`、`device_id`、`device_type`
- 字段：`sample_rate`、`samples_json`、`analysis_json`
- 派生字段：`derived_heart_rate`、`model_confidence`、`rhythm_status`、`model_label`、`message`

云端查询趋势时使用 InfluxDB 的 `aggregateWindow` 做降采样，避免前端一次拉取过多点位。

### 5.3 关系数据存储

MySQL 用于保存结构化业务数据，由 `mysql_client.py` 封装。数据库初始化文件为 `config/init.sql`，包括三张核心表：

| 表 | 用途 |
|---|---|
| `patients` | 保存脱敏患者索引、年龄、性别和创建时间 |
| `alert_logs` | 保存告警类型、告警值、严重级别、消息和时间 |
| `reports` | 保存健康报告内容、模型名称和数据时间范围 |

云端在接收上传数据时会先调用 `ensure_patient`，保证 `patient_hash` 对应的患者记录存在；如果数据包含告警，则写入 `alert_logs`；生成报告后写入 `reports`。

### 5.4 健康报告生成

健康报告由 `cloud/models/llm_engine.py` 实现。系统从 InfluxDB 拉取患者最近一段时间的体征数据，从 MySQL 拉取告警记录，然后构造中文 Prompt 调用 Ollama 生成健康评估报告。

报告内容包括：

- 总体健康状况评估
- 心率、血压、血氧、体温分析
- 异常事件分析
- 健康建议
- 后续监测建议

如果 Ollama 不可用，云端会自动生成基于统计规则的备用报告，保证报告功能不会因为大模型服务不可用而完全中断。

### 5.5 云端前端展示

云端前端位于 `frontend/index.html`，默认由 FastAPI 根路径 `/` 提供。页面面向医生工作台，展示患者列表、最新体征、趋势图、ECG 波形、告警和报告。前端通过 REST API 获取云端数据，Chart.js 用于趋势和波形展示。

## 6. 云边端协作机制

### 6.1 数据上行协作

终端、边缘端、云端的数据上行链路如下：

```text
终端模拟器
  -> MQTT Broker: health/device/<device_type>/<device_id>/telemetry
  -> 边缘端 MQTTHandler
  -> VitalSignProcessor / ECGProcessor / AlertEngine
  -> CloudUploader 队列
  -> FastAPI /api/upload 和 /api/upload/ecg
  -> InfluxDB + MySQL
  -> 云端前端和查询 API
```

在该链路中，终端负责“产生原始数据”，边缘端负责“实时理解数据”，云端负责“长期保存和综合分析”。

### 6.2 身份映射与脱敏协作

终端和边缘端内部使用真实设备标识或患者模拟标识，例如 `patient_001`。上传云端前，边缘端将设备标识转换为 `patient_hash = sha256(device_id)[:16]`。云端只以 `patient_hash` 建立患者索引，从而实现基础脱敏。

这种设计兼顾了两点：

- 边缘端保留真实设备标识，便于现场调试、设备管理和本地告警。
- 云端使用脱敏标识，便于集中存储和展示时降低隐私风险。

### 6.3 实时性与长期性的分工

边缘端强调实时性，因此采用内存 `DataStore` 保存最近数据和告警，Flask API 可快速返回本地状态。云端强调长期性，因此使用 InfluxDB 保存时序数据，使用 MySQL 保存业务数据。

当云端暂时不可用时，边缘端仍能继续接收终端数据、分析异常、展示本地页面，并将待上传数据缓存在队列中；云端恢复后，`CloudUploader` 会继续上传积压数据。

### 6.4 告警协作

告警首先在边缘端产生，因为异常生命体征需要低时延响应。边缘端将告警加入本地 `DataStore`，同时随体征上传到云端。云端接收后写入 `alert_logs`，形成可查询的历史告警记录。

因此，告警具备双层价值：

- 边缘端用于现场实时处置。
- 云端用于历史追踪、统计分析和报告生成。

## 7. 三端集成实现

### 7.1 通信集成

系统同时使用 MQTT 和 HTTP REST 两类协议：

| 集成位置 | 协议 | 说明 |
|---|---|---|
| 终端到边缘端 | MQTT | 适合设备遥测、状态心跳和下行命令 |
| 边缘端到云端 | HTTP REST | 适合批量数据上传和云端统一 API |
| 云端到前端 | HTTP REST | 前端按需查询患者、趋势、告警和报告 |

MQTT Broker 由云端目录的 Docker Compose 启动，服务端口为 `1883`。边缘端通过 Paho-MQTT 订阅主题，终端通过 Paho-MQTT 发布主题。

### 7.2 数据契约集成

云边之间通过固定 JSON 契约集成。普通体征记录示例：

```json
{
  "patient_hash": "e3b0c44298fc1c14",
  "device_id": "patient_001",
  "device_type": "ecg_monitor",
  "timestamp": 1710000000,
  "heart_rate": 78,
  "bp_sys": 120,
  "bp_dia": 80,
  "spo2": 98,
  "temp": 36.6,
  "has_alert": false,
  "alerts": []
}
```

ECG 记录示例：

```json
{
  "patient_hash": "e3b0c44298fc1c14",
  "device_id": "patient_001",
  "device_type": "ecg_monitor",
  "timestamp": 1710000000,
  "sample_rate": 250,
  "samples": [0.01, 0.04, 0.12],
  "analysis": {
    "derived_heart_rate": 75.2,
    "rhythm_status": "normal",
    "model_label": "Normal",
    "model_confidence": 0.78
  }
}
```

云端通过 `/api/schema/vitals` 暴露契约说明，便于边缘端或其他设备开发者对接。

### 7.3 部署集成

云端依赖通过 Docker Compose 管理，包括：

- Mosquitto MQTT Broker
- InfluxDB 2.7
- MySQL 8.0

启动顺序为：

1. 启动云端依赖和云端 API。
2. 启动边缘端 Flask 服务和 MQTT 监听器。
3. 启动终端模拟器。

推荐命令如下：

```powershell
cd D:\medical-system\medical-system-cloud
docker compose up -d
python -m cloud.api.main
```

```powershell
cd D:\medical-system\medical-system-edge
$env:UPLOAD_URL="http://localhost:8000/api/upload"
python edge_server.py
```

```powershell
cd D:\medical-system\medical-system-terminal
python terminal_device_simulator.py --device-type all --device-id patient --patients 3 --broker-host 127.0.0.1 --broker-port 1883 --interval 5
```

### 7.4 配置集成

系统大量使用环境变量实现灵活配置。云端配置在 `medical-system-cloud/config/__init__.py` 中统一封装，边缘上传配置由 `CloudUploader` 读取。

| 配置项 | 用途 |
|---|---|
| `MYSQL_HOST`、`MYSQL_PORT`、`MYSQL_USER`、`MYSQL_PASSWORD` | MySQL 连接 |
| `INFLUX_URL`、`INFLUX_TOKEN`、`INFLUX_ORG`、`INFLUX_BUCKET` | InfluxDB 连接 |
| `OLLAMA_URL`、`OLLAMA_MODEL` | 大模型报告生成 |
| `UPLOAD_URL`、`ECG_UPLOAD_URL` | 边缘端上传地址 |
| `UPLOAD_INTERVAL`、`UPLOAD_BATCH_SIZE`、`UPLOAD_MAX_QUEUE` | 上传周期、批量大小和队列长度 |
| `ECG_MODEL_PATH` | 边缘端 ECG ONNX 模型路径 |

## 8. 关键实现特点

### 8.1 边缘优先的实时处理

项目将清洗、平滑、异常判断和 ECG 初筛放在边缘端完成。这样可以避免所有原始数据都上传云端后再处理，降低网络和云端压力，同时让本地页面可以第一时间展示异常。

### 8.2 多患者独立处理

边缘端根据 `device_id` 为不同患者维护独立处理器和状态，避免多个患者共享滑动窗口导致分析结果串扰。这一点在多患者模拟模式下非常关键。

### 8.3 数据脱敏上传

边缘端上传前将患者标识转换为短哈希，云端以 `patient_hash` 作为患者主键，实现基础隐私保护。云端仍保留 `device_id` 标签用于调试和数据追溯，但患者索引和业务表以脱敏标识为核心。

### 8.4 时序和关系数据分库存储

体征和 ECG 这类高频数据适合 InfluxDB；患者、告警、报告这类业务实体适合 MySQL。项目通过双数据库设计降低了单一数据库承担所有数据类型的复杂度。

### 8.5 上传队列与失败恢复

边缘端上传采用异步队列、批量发送和指数退避重试。云端短暂不可用时，边缘端不会立即丢失处理结果，而是将数据放回队列等待下次上传。

### 8.6 大模型报告的降级策略

健康报告优先调用 Ollama 生成。如果大模型不可用，云端自动生成规则报告，保证系统功能完整性。这种降级策略提升了系统演示和部署的稳定性。

## 9. 系统验证方式

端到端验证可以按以下顺序进行：

1. 打开边缘端 `/api/patients/online`，确认能看到 `patient_001`、`patient_002`、`patient_003`。
2. 打开边缘端 `/api/latest`，确认有心率、血压、血氧、体温和 ECG 数据。
3. 打开边缘端 `/api/cloud_uploader/status`，确认 `running=true`，且 `uploaded` 或 `ecg_uploaded` 持续增加。
4. 打开云端 `/api/patients`，确认云端产生 `patient_hash`。
5. 打开云端 `/api/patients/{patient_hash}/latest`，确认能查到最新体征。
6. 打开云端 `/api/patients/{patient_hash}/trend?field=heart_rate`，确认趋势数据可查询。
7. 打开云端 `/api/patients/{patient_hash}/ecg/latest`，确认 ECG 波形和分析结果可查询。
8. 打开云端 `/api/reports/{patient_hash}/generate`，验证健康报告生成。

## 10. 总结

本项目实现了一个完整的云边端协同智能医疗数据处理系统。终端负责模拟真实医疗设备并持续上报生命体征和 ECG 数据；边缘端承担实时处理、异常预警、ECG 分析、本地展示和脱敏上传；云端承担统一 API、长期存储、趋势查询、历史告警和健康报告生成。

从实现上看，系统具备清晰的职责边界和可验证的数据链路：MQTT 完成终端到边缘端的实时接入，HTTP REST 完成边缘端到云端的数据汇聚，InfluxDB 与 MySQL 分别承载时序数据和业务数据，边缘端的队列与重试机制保证云端集成具备一定容错能力。整体架构符合云边端协同系统的典型设计思路，也体现了医疗监测系统对实时性、可靠性和隐私保护的基本要求。
