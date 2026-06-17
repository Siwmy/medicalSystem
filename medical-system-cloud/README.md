# 智能健康监控系统 (Health Monitor System)

## 系统架构

```
┌─────────────────────────────────────────────────────────────────┐
│                     前端 (医生工作站)                              │
│            Chart.js + 原生 JS · 端口 8000                        │
└───────────────────────────┬─────────────────────────────────────┘
                            │ HTTP REST
┌───────────────────────────┴─────────────────────────────────────┐
│                   云端层 (FastAPI Gateway)                        │
│  ┌──────────┐  ┌───────────┐  ┌───────────┐  ┌──────────────┐  │
│  │ /upload  │  │ /patients │  │ /reports  │  │ /trend       │  │
│  └────┬─────┘  └─────┬─────┘  └─────┬─────┘  └──────┬───────┘  │
│       │              │              │               │           │
│  ┌────┴──────────────┴──────────────┴───────────────┴───────┐   │
│  │              InfluxDB 2.7 (时序)  +  MySQL 8.0 (关系)     │   │
│  └──────────────────────────────────────────────────────────┘   │
│                         ↕ 智谱 GLM API (大模型报告生成)           │
└─────────────────────────────────────────────────────────────────┘
                            │ HTTP POST
┌───────────────────────────┴─────────────────────────────────────┐
│                   边缘层 (Edge Processor)                        │
│  ┌──────────────┐  ┌─────────────┐  ┌──────────────────────┐   │
│  │ 滑动窗口去噪  │  │ 阈值预警引擎 │  │ SHA256 脱敏 + 加密   │   │
│  └──────┬───────┘  └──────┬──────┘  └──────────┬───────────┘   │
│         └─────────────────┴────────────────────┘               │
│                        MQTT Subscribe                          │
└───────────────────────────┬─────────────────────────────────────┘
                            │ MQTT Publish
┌───────────────────────────┴─────────────────────────────────────┐
│                   终端层 (数据模拟器)                              │
│        Python · 可穿戴设备模拟 · 心率/血压/血氧/体温               │
│                  MQTT Broker (Mosquitto :1883)                  │
└─────────────────────────────────────────────────────────────────┘
```

## 快速启动

### 1. 启动基础服务 (Docker)

```bash
cd health-monitor
docker compose up -d
```

等待所有服务健康运行（约 30 秒）：

```bash
docker compose ps
```

### 2. 安装 Python 依赖

```bash
pip install -r requirements.txt
```

### 3. 启动云端 API

```bash
cd health-monitor
python -m cloud.api.main
```

API 文档：http://localhost:8000/docs
前端界面：http://localhost:8000

### 4. 启动边缘处理器

```bash
cd health-monitor
cd ../medical-system-edge
python edge_server.py
```

### 5. 启动数据模拟器

```bash
cd health-monitor
cd ../medical-system-terminal
python terminal_device_simulator.py --device-type all --device-id demo_001 --broker-host 127.0.0.1 --broker-port 1883 --interval 1
```

## 模块说明

### 终端层 — `../medical-system-terminal/`
- `data_simulator.py`: 模拟 5 名患者的可穿戴设备
- 支持昼夜节律修正、高斯噪声、随机异常注入
- 可配置参数：`--broker`, `--port`, `--interval`, `--patients`, `--anomaly-rate`

### 边缘层 — `edge/`
- `edge_processor.py`: MQTT 订阅 + 滑动窗口处理
- **去噪**: 物理不可能值过滤（心率 > 220 或 < 30）
- **阈值预警**: 心率 > 120 / < 50, 血氧 < 90%, 血压 > 140/90, 体温 > 37.5°C
- **严重预警**: 心率 > 150, 血氧 < 85%, 血压 > 180/120, 体温 > 39°C
- **脱敏**: SHA256 哈希 patient_id
- **冷却机制**: 同类预警 5 分钟内不重复
- **批量上报**: 每 60 秒聚合后 POST 到云端

### 云端层 — `cloud/`
- `api/main.py`: FastAPI 网关，8 个 REST 端点
- `db/influx_client.py`: InfluxDB 读写（时序趋势、最新值、范围查询）
- `db/mysql_client.py`: MySQL 操作（患者、预警、报告 CRUD）
- `models/llm_engine.py`: 智谱 GLM API 调用 + Prompt 构造 + 降级规则引擎

### 前端 — `frontend/`
- 深色主题医生工作站
- 实时体征卡片（异常高亮）
- Chart.js 趋势图（心率/血压/血氧/体温切换）
- 预警列表
- 报告展示

### 配置 — `config/`
- `__init__.py`: 所有配置参数（支持环境变量覆盖）
- `settings.env`: 环境变量模板
- `mosquitto.conf`: MQTT Broker 配置
- `init.sql`: MySQL 数据库初始化

## API 端点一览

| 端点 | 方法 | 功能 |
|------|------|------|
| `/api/upload` | POST | 接收边缘层批量脱敏数据 |
| `/api/patients` | GET | 患者列表 |
| `/api/patients/{pid}/latest` | GET | 某患者最新体征 |
| `/api/patients/{pid}/trend` | GET | 时序趋势（降采样） |
| `/api/patients/{pid}/alerts` | GET | 患者预警记录 |
| `/api/reports/{pid}/generate` | POST | 大模型生成健康报告 |
| `/api/reports/{pid}` | GET | 历史报告 |
| `/api/stats` | GET | 系统统计 |

## 数据流全链路

```
模拟器 (2s/条) → Mosquitto (:1883)
      ↓
边缘处理器 订阅 devices/+/data
  → 滑动窗口去噪 (10条/批)
  → 阈值判定 → 预警日志
  → SHA256 脱敏
  → 60s 批量 POST → /api/upload
      ↓
FastAPI 收到数据
  → 写入 InfluxDB (vital_signs measurement)
  → 有预警 → 写入 MySQL alert_logs
      ↓
前端请求报告
  → InfluxDB 查询 7 天数据
  → 构造 Prompt → 智谱 GLM
  → 返回报告 → 存入 MySQL reports
  → 前端展示
```

## 大模型报告输入与 Prompt

报告生成接口 `/api/reports/{pid}/generate` 默认读取最近 168 小时数据。实际传入大模型的数据为：

- 脱敏患者标识：仅传入 `patient_hash` 前 8 位，不传入姓名、身份证号、手机号等直接身份信息。
- 体征统计摘要：心率、收缩压、舒张压、血氧饱和度、体温的均值、标准差、最小值、最大值、样本数。
- 最近每小时样本：最近 12 条 `time`、`heart_rate`、`bp_sys`、`bp_dia`、`spo2`、`temp`，用于辅助判断趋势。
- 预警记录：最多 20 条 `severity`、`alert_type/field`、`alert_value/value`、`message`、`created_at`。

Prompt 要求模型按固定 Markdown 结构输出：报告概览、关键指标摘要表、分项解读、异常预警分析、健康建议、后续监测计划和免责声明，并明确报告不能替代线下诊疗。

## 常见问题

**Q: 智谱 API 不可用或未配置怎么办？**
A: 系统内置规则引擎降级方案。当 `ZHIPU_API_KEY` 缺失、网络不可达或 API 返回错误时，会自动生成基于统计的模板报告。

**Q: 如何修改阈值？**
A: 编辑 `../medical-system-edge/alert_engine.py` 或 `../medical-system-edge/vital_processor.py` 中的阈值与分析规则。

**Q: 如何添加更多模拟患者？**
A: 推荐在 `medical-system-terminal/terminal_device_simulator.py` 中扩展生成逻辑；旧版多患者脚本已移动到 `medical-system-terminal/legacy_multi_patient_simulator.py`。

## 技术栈

- **边缘/终端**: Python 3.10+, Paho-MQTT, Pandas, NumPy
- **消息队列**: Eclipse Mosquitto 2.x
- **云端**: FastAPI, Uvicorn
- **时序数据库**: InfluxDB 2.7
- **关系数据库**: MySQL 8.0, SQLAlchemy
- **大模型**: 智谱 GLM (`glm-5.1`)
- **前端**: Chart.js, 原生 HTML/CSS/JS
- **容器化**: Docker Compose
