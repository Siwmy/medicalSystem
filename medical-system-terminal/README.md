# 终端模拟器

该目录用于模拟真实终端设备，持续产生生理数据并通过 MQTT 发布给边缘端。

## 推荐模拟器

`terminal_device_simulator.py` 支持：

- 智能手表：心率、血压、血氧、体温
- ECG 监护设备：生命体征 + ECG 波形片段
- 自动发布在线/离线状态
- 从 JSON / JSONL / CSV / TXT 文件回放数据

## 安装依赖

```powershell
cd D:\medical-system\medical-system-terminal
python -m pip install -r requirements.txt
```

## 一起启动智能手表和 ECG 模拟器

```powershell
python terminal_device_simulator.py `
  --device-type all `
  --device-id patient `
  --patients 3 `
  --broker-host 127.0.0.1 `
  --broker-port 1883 `
  --interval 1
```

该命令会同时启动三位在线患者，每位患者都包含普通体征和 ECG 波形：

```text
health/device/ecg_monitor/patient_001/telemetry
health/device/ecg_monitor/patient_002/telemetry
health/device/ecg_monitor/patient_003/telemetry
```

## 单独启动智能手表模拟器

```powershell
python terminal_device_simulator.py `
  --device-type smart_watch `
  --device-id watch_demo_001 `
  --broker-host 127.0.0.1 `
  --broker-port 1883 `
  --interval 1
```

发布主题：

```text
health/device/smart_watch/watch_demo_001/telemetry
```

## 单独启动 ECG 模拟器

```powershell
python terminal_device_simulator.py `
  --device-type ecg_monitor `
  --device-id ecg_demo_001 `
  --broker-host 127.0.0.1 `
  --broker-port 1883 `
  --interval 1
```

发布主题：

```text
health/device/ecg_monitor/ecg_demo_001/telemetry
```

## 启动顺序

```text
1. medical-system-cloud    启动 Docker 依赖和云端 API
2. medical-system-edge     启动 edge_server.py
3. medical-system-terminal 启动 terminal_device_simulator.py
```

## 旧版多患者模拟器

`legacy_multi_patient_simulator.py` 是从旧云端目录迁移过来的历史脚本，发布旧 topic：`devices/<device>/data`。新链路推荐使用 `terminal_device_simulator.py`。
