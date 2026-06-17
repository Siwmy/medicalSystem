# 边缘端使用手册（交付云端开发者）

## 1. 项目定位

本项目是智能健康监测系统的边缘端，负责接收终端设备或模拟设备产生的生命体征数据，在本地完成基础清洗、平滑、异常判断、告警生成，并将处理后的结构化数据自动批量上传到云端 API。

边缘端与云端之间采用 HTTP JSON 协议，默认上传到：

```text
POST http://localhost:8000/api/upload
```

在当前单机联调环境中：

- 云端项目：`E:\pycharm project\medical-process-system-master`
- 边缘端项目：`C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian`
- 云端页面/API：`http://localhost:8000`
- 边缘端页面/API：`http://localhost:5000`

## 2. 总体数据链路

```text
终端设备/模拟设备
  -> MQTT topic: health/device/#
  -> mqtt_handler.py
  -> vital_processor.py
  -> alert_engine.py
  -> cloud_uploader.py
  -> POST /api/upload
  -> 云端 InfluxDB/MySQL/前端展示
```

边缘端启动后会自动创建云端上传线程。只要边缘端收到完整生命体征数据，就会自动进入上传队列，并按配置批量发送到云端。

## 3. 运行环境

建议环境：

- Python 3.10+
- Windows PowerShell
- 云端 FastAPI 已启动
- 云端 Docker 依赖已启动：MySQL、InfluxDB、Mosquitto

安装边缘端依赖：

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
python -m pip install -r requirements.txt
```

主要依赖：

- `flask`：边缘端 Web/API 服务
- `paho-mqtt`：MQTT 设备数据接入
- `numpy` / `torch` / `onnxruntime`：ECG 相关处理与模型推理

## 4. 启动边缘端

### 4.1 连接真实云端

真实云端已在本机 `8000` 端口运行时，边缘端启动前设置：

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
$env:UPLOAD_URL="http://localhost:8000/api/upload"
$env:UPLOAD_INTERVAL="5"
$env:UPLOAD_BATCH_SIZE="1"
python edge_server.py
```

联调时建议：

- `UPLOAD_INTERVAL=5`：缩短上传等待时间，方便观察。
- `UPLOAD_BATCH_SIZE=1`：每条数据立即上传，方便定位问题。

正式运行可改为：

```powershell
$env:UPLOAD_INTERVAL="60"
$env:UPLOAD_BATCH_SIZE="100"
```

### 4.2 MQTT broker 说明

边缘端默认连接本机 MQTT broker：

```text
localhost:1883
```

订阅主题：

```text
health/device/#
```

如果本机暂时没有 MQTT broker，边缘端会等待约 20 秒后继续启动。此时仍然可以通过测试接口 `/api/test/vital` 注入数据，不影响云端上传联调。

## 5. 云端上传协议

边缘端向云端发送的是 JSON 数组，每个元素是一条体征记录。

请求：

```http
POST /api/upload
Content-Type: application/json
```

请求体示例：

```json
[
  {
    "patient_hash": "a1b2c3d4e5f6a7b8",
    "device_id": "watch_local_test_001",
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

字段说明：

| 字段 | 类型 | 必填 | 说明 |
|---|---:|:---:|---|
| `patient_hash` | string | 是 | 边缘端根据 `device_id` 做 SHA256 后取前 16 位，用作脱敏患者标识 |
| `device_id` | string | 是 | 设备 ID，例如 `watch_001` |
| `timestamp` | int | 是 | Unix 秒级时间戳 |
| `heart_rate` | number | 是 | 心率，单位 bpm |
| `bp_sys` | number | 是 | 收缩压，单位 mmHg |
| `bp_dia` | number | 是 | 舒张压，单位 mmHg |
| `spo2` | number | 是 | 血氧饱和度，单位 % |
| `temp` | number | 是 | 体温，单位摄氏度 |
| `has_alert` | bool | 是 | 本条数据是否包含告警 |
| `alerts` | array | 是 | 告警详情数组，无告警时为空数组 |

告警数组元素示例：

```json
{
  "field": "heart_rate",
  "value": "155",
  "severity": "critical",
  "message": "心率过高，当前 155bpm"
}
```

云端期望成功响应：

```json
{
  "status": "ok",
  "received": 1,
  "alerts": 0
}
```

## 6. 边缘端接收的数据格式

边缘端可通过 MQTT 接收 JSON 数据，推荐 topic：

```text
health/device/<device_type>/<device_id>/telemetry
```

智能手表数据示例：

```json
{
  "device_id": "watch_001",
  "device_type": "smart_watch",
  "timestamp": 1780329600,
  "heart_rate": 78,
  "blood_pressure_systolic": 120,
  "blood_pressure_diastolic": 80,
  "blood_oxygen": 98,
  "temperature": 36.6
}
```

ECG 设备可额外携带：

```json
{
  "device_id": "ecg_001",
  "device_type": "ecg_monitor",
  "timestamp": 1780329600,
  "heart_rate": 78,
  "blood_pressure_systolic": 120,
  "blood_pressure_diastolic": 80,
  "blood_oxygen": 98,
  "temperature": 36.6,
  "ecg_sample_rate": 250,
  "ecg": [0.01, 0.03, 0.12, 0.85]
}
```

注意：当前上传到云端 `/api/upload` 的主要是体征字段。ECG 波形会在边缘端本地处理、分析和展示，不直接作为 `/api/upload` 的主体字段上传。

## 7. 边缘端自动上传机制

实现文件：

```text
cloud_uploader.py
```

环境变量：

| 环境变量 | 默认值 | 说明 |
|---|---:|---|
| `UPLOAD_URL` | `http://localhost:8000/api/upload` | 云端上传接口 |
| `UPLOAD_INTERVAL` | `60` | 上传间隔，最小 5 秒 |
| `UPLOAD_BATCH_SIZE` | `100` | 每批最多上传记录数 |
| `UPLOAD_TIMEOUT` | `8` | 单次 HTTP 请求超时时间 |
| `UPLOAD_MAX_RETRY` | `6` | 单批上传最大重试次数 |
| `UPLOAD_MAX_QUEUE` | `5000` | 本地待上传队列最大长度 |

行为说明：

- 上传线程随 `MQTTHandler` 初始化自动启动。
- 体征字段不完整时不会进入上传队列。
- 上传失败会把当前批次放回队列，等待下一轮重试。
- 队列满时会丢弃最旧数据，并增加 `dropped` 计数。

## 8. 边缘端对外接口

边缘端默认地址：

```text
http://localhost:5000
```

常用接口：

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/api/latest` | 查看边缘端最新体征、设备状态、分析结果 |
| GET | `/api/history/<metric>` | 查看某个指标历史数据 |
| GET | `/api/alerts` | 查看边缘端本地告警 |
| GET | `/api/analysis` | 查看边缘端分析结果 |
| GET | `/api/patients/online` | 查看边缘端在线患者 |
| GET | `/api/cloud_uploader/status` | 查看云端上传线程状态 |
| POST | `/api/test/vital` | 不依赖 MQTT，注入一条测试体征数据 |

上传线程状态示例：

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

返回示例：

```json
{
  "running": true,
  "url": "http://localhost:8000/api/upload",
  "upload_interval": 5,
  "batch_size": 1,
  "queue_size": 0,
  "uploaded": 62,
  "failed": 0,
  "dropped": 0,
  "last_error": null,
  "last_upload_at": 1780329600
}
```

## 9. 快速联调流程

### 9.1 云端启动要求

云端 FastAPI 在本地启动：

```text
http://localhost:8000
```

云端 Docker 中 MySQL 端口若为：

```yaml
3306:3306
```

则云端 API 在宿主机启动时应设置：

```powershell
$env:MYSQL_HOST="127.0.0.1"
$env:MYSQL_PORT="3306"
```

否则可能出现 `/api/upload` 能收到数据，但 `/api/patients`、`/api/alerts/recent` 查询 MySQL 失败。

### 9.2 启动边缘端

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
$env:UPLOAD_URL="http://localhost:8000/api/upload"
$env:UPLOAD_INTERVAL="5"
$env:UPLOAD_BATCH_SIZE="1"
python edge_server.py
```

### 9.3 注入测试数据

```powershell
curl -Method POST http://localhost:5000/api/test/vital `
  -ContentType "application/json" `
  -Body '{"heart_rate":78,"blood_pressure_systolic":120,"blood_pressure_diastolic":80,"blood_oxygen":98,"temperature":36.6}'
```

### 9.4 查看边缘上传状态

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

预期：

- `running` 为 `true`
- `url` 为云端 `/api/upload`
- `uploaded` 持续增加
- `queue_size` 上传后回到 `0`
- `last_error` 为 `null`

### 9.5 查看云端日志

云端控制台出现类似日志即说明收到边缘端数据：

```text
[Cloud] INFO 收到 62 条数据, 0 条预警
POST /api/upload HTTP/1.1" 200 OK
```

### 9.6 云端 API 验证

```powershell
curl http://localhost:8000/api/patients
curl http://localhost:8000/api/alerts/recent
```

如需查询最新体征，先从 `/api/patients` 复制 `patient_hash`：

```powershell
curl http://localhost:8000/api/patients/<patient_hash>/latest
```

注意：云端 `/latest` 只查询最近 1 小时数据，测试时应使用实时数据。

## 10. 使用 MQTT 模拟终端设备

如果云端 Docker 已启动 Mosquitto，并映射到本机 `1883`，可以用边缘端内置模拟器向 MQTT 发送数据：

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
python ..\medical-system-terminal\terminal_device_simulator.py --device-type all --device-id patient --patients 3 --broker-host 127.0.0.1 --broker-port 1883 --interval 1
```

ECG 设备模拟：

```powershell
python ..\medical-system-terminal\terminal_device_simulator.py --device-type ecg_monitor --device-id ecg_demo_001 --broker-host 127.0.0.1 --broker-port 1883 --interval 1
```

## 11. 边缘端本地页面

启动 `edge_server.py` 后可访问：

```text
http://localhost:5000
```

页面包括：

- 心率：`/heart_rate`
- 血压：`/blood_pressure`
- 血氧：`/blood_oxygen`
- 体温：`/temperature`
- ECG：`/ecg`
- 睡眠：`/sleep`

这些页面主要用于边缘侧本地观察，云端开发者重点关注 `/api/upload` 和 `/api/cloud_uploader/status`。

## 12. 常见问题

### 12.1 云端日志显示收到数据，但患者列表报错

说明边缘到云端上传链路已通，问题多半在云端 MySQL 连接。

检查云端 API 的环境变量：

```powershell
$env:MYSQL_HOST="127.0.0.1"
$env:MYSQL_PORT="3306"
```

### 12.2 边缘端 `uploaded` 不增加

检查：

- `UPLOAD_URL` 是否指向真实云端 `/api/upload`
- 云端 API 是否已启动
- `last_error` 是否出现 `Connection refused`、`Timeout` 或 HTTP 错误
- 是否有完整体征数据进入边缘端

### 12.3 `queue_size` 持续增加

说明边缘端收到数据，但上传失败或云端不可达。恢复云端后，上传线程会自动重试。

### 12.4 云端 `/latest` 查不到刚才数据

检查：

- 云端 InfluxDB 是否连接正常
- 上传数据的 `timestamp` 是否是当前时间
- 云端 `/latest` 默认只查最近 1 小时

### 12.5 没有 MQTT broker 还能联调吗

可以。直接调用：

```powershell
curl -Method POST http://localhost:5000/api/test/vital `
  -ContentType "application/json" `
  -Body '{"heart_rate":78,"blood_pressure_systolic":120,"blood_pressure_diastolic":80,"blood_oxygen":98,"temperature":36.6}'
```

## 13. 交付给云端开发者的重点

云端只需要保证以下接口可用：

```text
POST /api/upload
Content-Type: application/json
Body: List[VitalReading]
```

边缘端会自动提供：

- `patient_hash` 脱敏患者标识
- 设备 ID
- 秒级时间戳
- 处理后的心率、血压、血氧、体温
- 告警标记与告警详情
- 失败重试与本地队列缓存

当前已验证：

```text
边缘端 -> 云端 /api/upload -> HTTP 200 OK
云端日志 -> 收到批量数据
```

后续云端重点检查：

- MySQL 端口配置是否与 Docker 映射一致
- InfluxDB 是否成功写入 `vital_signs`
- `/api/patients`、`/api/patients/{patient_hash}/latest`、`/api/alerts/recent` 是否能正常返回数据
