# 系统结构图

## 总体结构

```mermaid
flowchart LR
    subgraph Terminal["终端层 medical-system-terminal"]
        Sim["terminal_device_simulator.py\n三位患者模拟\npatient_001 / patient_002 / patient_003"]
        Vital["普通体征\n心率 / 血压 / 血氧 / 体温"]
        ECG["ECG 波形\n采样率 / samples / 分析窗口"]
        Sim --> Vital
        Sim --> ECG
    end

    subgraph Edge["边缘端 medical-system-edge"]
        MQTT["MQTTHandler\n订阅 health/device/#"]
        Store["DataStore\n按 patient_id 分桶保存最新数据"]
        Processor["VitalSignProcessor\n按患者独立平滑和分析"]
        ECGProc["ECGProcessor + ECGModelInferer\n规则分析 / 模型推理"]
        Alert["AlertEngine\n按患者生成历史告警"]
        EdgeUI["Flask 页面\n点击患者显示对应数据\n当前异常实时计算"]
        Uploader["CloudUploader\n异步队列 / 批量上传"]
    end

    subgraph Cloud["云端 medical-system-cloud"]
        API["FastAPI\n/api/upload\n/api/upload/ecg"]
        PatientAPI["患者 / 趋势 / 告警 / 报告 API"]
        Report["llm_engine.py\n健康报告生成"]
    end

    subgraph Storage["云端存储"]
        MySQL["MySQL\npatients / alert_logs / reports"]
        Influx["InfluxDB\n体征时序 / ECG 时序"]
    end

    Vital -->|"MQTT telemetry"| MQTT
    ECG -->|"MQTT telemetry"| MQTT

    MQTT --> Store
    MQTT --> Processor
    MQTT --> ECGProc
    Processor --> Alert
    ECGProc --> Alert
    Store --> EdgeUI
    Alert --> EdgeUI

    Processor --> Uploader
    ECGProc --> Uploader
    Alert --> Uploader

    Uploader -->|"POST /api/upload"| API
    Uploader -->|"POST /api/upload/ecg"| API
    API --> MySQL
    API --> Influx
    PatientAPI --> MySQL
    PatientAPI --> Influx
    Report --> MySQL
    Report --> Influx
```

## 数据身份映射

```mermaid
flowchart LR
    P1["边缘端 patient_001"] --> H1["云端 patient_hash = sha256(patient_001)[:16]"]
    P2["边缘端 patient_002"] --> H2["云端 patient_hash = sha256(patient_002)[:16]"]
    P3["边缘端 patient_003"] --> H3["云端 patient_hash = sha256(patient_003)[:16]"]
```

## 运行时数据流

```mermaid
sequenceDiagram
    participant T as 终端模拟器
    participant E as 边缘端
    participant UI as 边缘端页面
    participant C as 云端 API
    participant M as MySQL
    participant I as InfluxDB

    T->>E: MQTT 上报 patient_id + 体征 + ECG
    E->>E: 按 patient_id 分桶
    E->>E: 体征平滑 / ECG 分析 / 告警判断
    UI->>E: GET /api/patients/online
    E-->>UI: 当前在线患者及各自最新数据
    UI->>E: GET /api/history/{metric}?patient_id=...
    E-->>UI: 当前患者趋势数据
    E->>C: POST /api/upload
    E->>C: POST /api/upload/ecg
    C->>M: ensure_patient / alert_logs / reports
    C->>I: 写入体征和 ECG 时序
```

## 职责边界

| 层级 | 主要职责 |
|---|---|
| 终端层 | 产生三位患者的模拟生理数据，通过 MQTT 上报 |
| 边缘端 | 实时接入、按患者分桶、体征处理、ECG 分析、本地展示、上传云端 |
| 云端 | 长期存储、趋势查询、历史告警、报告生成 |
| MySQL | 患者索引、告警日志、报告记录 |
| InfluxDB | 体征和 ECG 时序数据 |
