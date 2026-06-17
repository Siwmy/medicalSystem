# 项目功能查看指南

本文档用于说明项目启动后，如何查看云端、边缘端、终端模拟器以及云边端数据链路是否正常工作。

## 1. 启动顺序

建议按以下顺序启动：

```text
1. medical-system-cloud      云端依赖和云端 API
2. medical-system-edge       边缘端服务
3. medical-system-terminal   终端设备模拟器
```

完整启动命令见 `PROJECT_STRUCTURE.md`。

## 2. 查看云端功能

云端默认地址：

```text
http://localhost:8000
```

### 2.1 云端首页

浏览器打开：

```text
http://localhost:8000
```

可查看云端前端页面，用于展示患者、生命体征趋势、ECG 波形、告警和报告。
选择 ECG 设备对应的患者后，`ECG 波形` 卡片会显示最新 ECG 曲线、采样率、样本数、推导心率和模型/节律摘要。

### 2.2 Swagger API 文档

浏览器打开：

```text
http://localhost:8000/docs
```

重点查看这些接口：

| 接口 | 用途 |
|---|---|
| `POST /api/upload` | 接收边缘端上传的生命体征数据 |
| `GET /api/patients` | 查看云端已识别患者 |
| `GET /api/patients/{patient_hash}/latest` | 查看某个患者最新体征 |
| `GET /api/patients/{patient_hash}/trend` | 查看某个指标趋势 |
| `GET /api/patients/{patient_hash}/ecg/latest` | 查看某个患者最新 ECG 波形 |
| `GET /api/patients/{patient_hash}/ecg/history` | 查看某个患者 ECG 历史片段 |
| `GET /api/patients/{patient_hash}/alerts` | 查看某个患者告警 |
| `GET /api/alerts/recent` | 查看最近全局告警 |
| `GET /api/schema/vitals` | 查看云边数据契约 |
| `GET /api/stats` | 查看云端统计信息 |

### 2.3 命令行查看云端数据

查看患者列表：

```powershell
curl http://localhost:8000/api/patients
```

查看最近告警：

```powershell
curl http://localhost:8000/api/alerts/recent
```

查看云边数据格式：

```powershell
curl http://localhost:8000/api/schema/vitals
```

拿到 `patient_hash` 后查看最新体征：

```powershell
curl http://localhost:8000/api/patients/<patient_hash>/latest
```

查看心率趋势：

```powershell
curl "http://localhost:8000/api/patients/<patient_hash>/trend?field=heart_rate&hours=1&window=1m"
```

查看最新 ECG：

```powershell
curl http://localhost:8000/api/patients/<patient_hash>/ecg/latest
```

## 3. 查看边缘端功能

边缘端默认地址：

```text
http://localhost:5000
```

### 3.1 边缘端首页

浏览器打开：

```text
http://localhost:5000
```

可查看边缘端本地监控页面。

### 3.2 分项页面

| 页面 | 用途 |
|---|---|
| `http://localhost:5000/heart_rate` | 查看心率 |
| `http://localhost:5000/blood_pressure` | 查看血压 |
| `http://localhost:5000/blood_oxygen` | 查看血氧 |
| `http://localhost:5000/temperature` | 查看体温 |
| `http://localhost:5000/ecg` | 查看 ECG |
| `http://localhost:5000/sleep` | 查看睡眠 |

### 3.3 边缘端 API

查看最新边缘端数据：

```powershell
curl http://localhost:5000/api/latest
```

查看本地告警：

```powershell
curl http://localhost:5000/api/alerts
```

查看边缘端分析结果：

```powershell
curl http://localhost:5000/api/analysis
```

查看设备列表：

```powershell
curl http://localhost:5000/api/patients/online
```

查看 ECG 最新片段：

```powershell
curl http://localhost:5000/api/ecg/latest
```

查看 ECG 模型状态：

```powershell
curl http://localhost:5000/api/ecg/model_status
```

查看云端上传线程状态：

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

重点字段：

| 字段 | 含义 |
|---|---|
| `running` | 上传线程是否运行 |
| `url` | 当前上传到哪个云端接口 |
| `queue_size` | 待上传队列长度 |
| `uploaded` | 已成功上传数量 |
| `failed` | 上传失败累计数量 |
| `dropped` | 队列满时丢弃数量 |
| `last_error` | 最近一次上传错误 |
| `last_upload_at` | 最近一次成功上传时间 |

## 4. 查看终端模拟器功能

终端模拟器目录：

```powershell
cd D:\medical-system\medical-system-terminal
```

推荐一条命令同时启动智能手表和 ECG 设备：

```powershell
python terminal_device_simulator.py --device-type all --device-id patient --patients 3 --broker-host 127.0.0.1 --broker-port 1883 --interval 5
```

启动后会持续发布三位患者的 MQTT 数据，每位患者都包含普通体征和 ECG：

```text
health/device/ecg_monitor/patient_001/telemetry
health/device/ecg_monitor/patient_002/telemetry
health/device/ecg_monitor/patient_003/telemetry
```

终端窗口中应持续看到类似：

```text
Published telemetry | device=patient_001 type=ecg_monitor
Published telemetry | device=patient_002 type=ecg_monitor
Published telemetry | device=patient_003 type=ecg_monitor
```

如果只想启动智能手表：

```powershell
python terminal_device_simulator.py --device-type smart_watch --device-id watch_demo_001 --broker-host 127.0.0.1 --broker-port 1883 --interval 5
```

如果只想启动 ECG：

```powershell
python terminal_device_simulator.py --device-type ecg_monitor --device-id ecg_demo_001 --broker-host 127.0.0.1 --broker-port 1883 --interval 5
```

## 5. 查看端到端链路

启动终端模拟器后，按这个顺序验证：

### 5.1 边缘端是否收到设备

```powershell
curl http://localhost:5000/api/patients/online
```

预期能看到：

```text
patient_001
patient_002
patient_003
```

### 5.2 边缘端是否产生最新数据

```powershell
curl http://localhost:5000/api/latest
```

预期能看到：

```text
heart_rate
blood_pressure_systolic
blood_pressure_diastolic
blood_oxygen
temperature
ecg
```

### 5.3 边缘端是否上传云端

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

预期：

```text
running = true
uploaded 持续增加
queue_size 接近 0
last_error = null
```

### 5.4 云端是否收到患者

```powershell
curl http://localhost:8000/api/patients
```

预期返回至少一个 `patient_hash`。

### 5.5 云端是否能查最新体征

```powershell
curl http://localhost:8000/api/patients/<patient_hash>/latest
```

预期返回：

```text
heart_rate
bp_sys
bp_dia
spo2
temp
device_id
device_type
timestamp
```

## 6. 常见现象

### 6.1 终端模拟器连接失败

通常是 MQTT broker 没启动。先确认云端 Docker 依赖已启动：

```powershell
cd D:\medical-system\medical-system-cloud
docker compose ps
```

### 6.2 边缘端没有设备

检查终端模拟器是否正在运行，且 broker 地址是：

```text
127.0.0.1:1883
```

### 6.3 边缘端有数据但云端没有患者

查看上传状态：

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

如果 `last_error` 不为空，优先检查：

```text
UPLOAD_URL 是否为 http://localhost:8000/api/upload
云端 API 是否启动
云端 MySQL / InfluxDB 是否正常
```

### 6.4 云端 `/latest` 查不到刚生成的数据

确认上传数据的 `timestamp` 是当前时间，并且 InfluxDB 连接正常。

## 7. 推荐查看顺序

```text
1. http://localhost:5000/api/patients/online
2. http://localhost:5000/api/latest
3. http://localhost:5000/api/cloud_uploader/status
4. http://localhost:8000/api/patients
5. http://localhost:8000/api/patients/<patient_hash>/latest
6. http://localhost:8000/docs
```

## Edge patient alert APIs

边缘端告警现在按患者区分，可用下面两个接口查看某个患者的本地告警：

```powershell
curl "http://localhost:5000/api/alerts?patient_id=patient_001"
curl http://localhost:5000/api/patients/patient_001/alerts
```
