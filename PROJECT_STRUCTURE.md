# 项目结构

当前项目按云边端三层拆分：

功能查看与链路验证见 `PROJECT_FEATURE_VIEW_GUIDE.md`。

```text
D:\medical-system
├─ medical-system-cloud      云端：FastAPI、MySQL、InfluxDB、前端页面、报告生成
├─ medical-system-edge       边缘端：Flask 页面/API、MQTT 接入、体征处理、告警、云端上传
└─ medical-system-terminal   终端：模拟智能手表/ECG 设备，产生生理数据并发布 MQTT
```

## 启动顺序

### 1. 云端

```powershell
cd D:\medical-system\medical-system-cloud
docker compose up -d
python -m pip install -r requirements.txt
$env:MYSQL_HOST="127.0.0.1"
$env:MYSQL_PORT="3307"
python -m cloud.api.main
```

### 2. 边缘端

```powershell
cd D:\medical-system\medical-system-edge
python -m pip install -r requirements.txt
$env:UPLOAD_URL="http://localhost:8000/api/upload"
$env:UPLOAD_INTERVAL="5"
$env:UPLOAD_BATCH_SIZE="1"
python edge_server.py
```

### 3. 终端模拟器

```powershell
cd D:\medical-system\medical-system-terminal
python -m pip install -r requirements.txt
python terminal_device_simulator.py --device-type all --device-id patient --patients 3 --broker-host 127.0.0.1 --broker-port 1883 --interval 5
python terminal_device_simulator.py --device-type all --device-id patient --patients 3 --broker-host 127.0.0.1 --broker-port 1883 --interval 5 --ecg-window-seconds 6
```

单独 ECG 模拟：

```powershell
python terminal_device_simulator.py --device-type ecg_monitor --device-id ecg_demo_001 --broker-host 127.0.0.1 --broker-port 1883 --interval 5
```

## 数据流

```text
medical-system-terminal
  -> MQTT health/device/<device_type>/<device_id>/telemetry
  -> medical-system-edge
  -> POST http://localhost:8000/api/upload
  -> medical-system-cloud
```
