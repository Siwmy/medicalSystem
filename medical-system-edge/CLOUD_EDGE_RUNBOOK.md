# 边缘端与云端联调运行说明（双机）

## 1. 目标

本文档用于指导在 **两台设备** 上完成以下工作：

1. 云端服务启动并对外可访问。  
2. 边缘端服务将生命体征数据上传到云端 `/api/upload`。  
3. 通过接口与日志验证数据传输、入库与告警链路。  

---

## 2. 环境准备

- 云端机器：部署 FastAPI 网关（含 `/api/upload`）。
- 边缘机器：本项目（Flask + MQTT handler + cloud uploader）。
- 两台机器处于同一网络可互通。

建议版本：

- Python 3.10+
- 依赖安装（两端按各自项目执行）

---

## 3. 云端启动步骤

### 3.1 获取云端机器 IP

在云端机器 PowerShell 执行：

```powershell
ipconfig
```

记录 IPv4 地址，例如：`192.168.1.50`。

### 3.2 启动云端 API

在云端工程目录执行（示例，按你们实际入口调整）：

```powershell
uvicorn cloud.api.main:app --host 0.0.0.0 --port 8000
```

> 必须是 `--host 0.0.0.0`，否则边缘机无法访问。

### 3.3 云端自检

在云端机器本机访问：

- `http://localhost:8000/docs`
- `http://localhost:8000/redoc`

若可打开，说明云端服务正常。

### 3.4 放通防火墙端口（如需要）

在云端机器放通 TCP `8000`。

---

## 4. 边缘端启动步骤

### 4.1 进入边缘项目目录

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
```

### 4.2 安装依赖

```powershell
python -m pip install -r requirements.txt
```

### 4.3 配置上传地址与上传参数

将 `<CLOUD_IP>` 替换为云端机器 IP，例如 `192.168.1.50`：

```powershell
$env:UPLOAD_URL="http://<CLOUD_IP>:8000/api/upload"
$env:UPLOAD_INTERVAL="10"
$env:UPLOAD_BATCH_SIZE="20"
$env:UPLOAD_TIMEOUT="8"
$env:UPLOAD_MAX_RETRY="6"
```

说明：

- `UPLOAD_INTERVAL=10` 仅用于联调加速；正式环境建议恢复 `60`。
- 以上为当前终端会话生效；重开终端需重新设置。

### 4.4 启动边缘服务

```powershell
python edge_server.py
```

默认监听：`http://0.0.0.0:5000`

---

## 5. 连通性检查（双机）

在边缘机器测试云端连通：

```powershell
curl http://<CLOUD_IP>:8000/docs
```

若返回 HTML 内容，说明网络连通。

如果失败，按顺序排查：

1. 云端是否监听 `0.0.0.0:8000`  
2. 云端防火墙是否放行  
3. 双机是否同网段或可路由  

---

## 6. 数据传输测试步骤

## 6.1 查看边缘上传器状态接口

边缘端新增了状态接口：

- `GET /api/cloud_uploader/status`

访问：

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

重点字段解释：

- `running`：上传线程是否运行
- `url`：当前云端上传地址
- `queue_size`：待上传队列长度
- `uploaded`：累计上传成功条数
- `failed`：累计失败条数
- `last_error`：最近错误
- `last_upload_at`：最近成功上传时间（Unix 秒）

## 6.2 产生边缘数据

可使用你现有设备或模拟器向边缘 MQTT 通道发送数据。  
只要边缘侧进入 `mqtt_handler.on_message` 并形成完整生命体征字段，即会进入上传队列。

生命体征有效上传要求（当前实现）：

- `heart_rate`
- `blood_pressure_systolic`
- `blood_pressure_diastolic`
- `blood_oxygen`
- `temperature`

## 6.3 验证边缘是否成功上传

连续查看：

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

预期：

- `uploaded` 持续增长
- `queue_size` 在上传后回落
- `last_error` 为 `null` 或空

## 6.4 验证云端是否收到并入库

在云端侧检查 API：

- `GET /api/patients`
- `GET /api/patients/{patient_hash}/latest`
- `GET /api/alerts/recent`

若云端接入了 Influx/MySQL，也可直接查库确认：

- Influx measurement：`vital_signs`
- MySQL 表：`patients`、`alert_logs`

---

## 7. 断网补传测试

1. 先保持边缘持续接收数据。  
2. 临时断开边缘到云端网络（或停云端服务）。  
3. 观察 `queue_size` 增长、`failed` 增长。  
4. 恢复网络/重启云端。  
5. 观察队列逐步下降、`uploaded` 再次增长。

通过标准：

- 数据不丢（或仅在极端队列满时触发 `dropped`）
- 恢复后自动重试并补传

---

## 8. 常见问题与处理

### 8.1 `Connection refused`

- 云端服务未启动，或未监听 `0.0.0.0`。

### 8.2 `Timeout`

- 网络不可达、路由不通或防火墙拦截。

### 8.3 `404 /api/upload`

- 云端接口路径与文档版本不一致。

### 8.4 `422 Unprocessable Entity`

- 上传 JSON 字段与云端 Pydantic 模型不一致。  
- 优先检查：`timestamp` 类型、`alerts` 数组结构、必填字段是否缺失。

### 8.5 云端有数据但前端看不到

- `patient_hash` 不一致（建议统一 16 位 SHA256 截断规则）。

---

## 9. 建议的联调验收清单

- [ ] 边缘 `cloud_uploader` 状态接口返回正常
- [ ] `UPLOAD_URL` 指向云端机器 IP
- [ ] `uploaded` 随时间增长
- [ ] 云端 `/api/patients` 有新增患者
- [ ] 云端 `/latest` 可查到最新体征
- [ ] 云端 `/alerts/recent` 可查到异常告警
- [ ] 断网恢复后可自动补传

---

## 10. 已实现接口位置（边缘项目）

- 上传器实现：`C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian\cloud_uploader.py`
- 状态接口：`C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian\edge_server.py`
- 上传接入点：`C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian\mqtt_handler.py`
