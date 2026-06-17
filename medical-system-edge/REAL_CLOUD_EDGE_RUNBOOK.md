# 边缘端连接真实云端联调说明

云端项目路径：

```text
E:\pycharm project\medical-process-system-master
```

边缘端项目路径：

```text
C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian
```

## 1. 当前端口关系

真实云端 FastAPI 同时提供前端页面和 API：

- 前端页面：`http://localhost:8000/`
- 上传接口：`http://localhost:8000/api/upload`
- API 文档：`http://localhost:8000/docs`

所以边缘端上传地址应配置为：

```powershell
$env:UPLOAD_URL="http://localhost:8000/api/upload"
```

不要同时启动 `local_cloud_server.py`，因为真实云端已经占用了 `8000` 端口。

## 2. 云端数据库端口注意事项

云端项目的 `docker-compose.yml` 中 MySQL 映射是：

```yaml
ports:
  - "3306:3306"
```

如果 FastAPI 是在宿主机/PyCharm 中启动的，云端 API 应该连接宿主机端口 `3306`。

启动云端 API 前建议设置：

```powershell
cd "E:\pycharm project\medical-process-system-master"
$env:MYSQL_HOST="localhost"
$env:MYSQL_PORT="3306"
$env:MYSQL_USER="healthmon"
$env:MYSQL_PASSWORD="healthmon123"
$env:MYSQL_DB="health_monitor"
$env:INFLUX_URL="http://localhost:8086"
$env:INFLUX_TOKEN="healthmon-token-2024"
$env:INFLUX_ORG="healthmon"
$env:INFLUX_BUCKET="vitals"
python -m cloud.api.main
```

如果 API 已经启动过，需要停止后重新启动，环境变量才会生效。

自检：

```powershell
curl http://localhost:8000/api/stats
curl http://localhost:8000/api/patients
```

预期不再返回 MySQL 500 错误。

## 3. 启动边缘端并连接真实云端

在边缘端项目中新开终端：

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
$env:UPLOAD_URL="http://localhost:8000/api/upload"
$env:UPLOAD_INTERVAL="5"
$env:UPLOAD_BATCH_SIZE="1"
python edge_server.py
```

说明：

- `UPLOAD_INTERVAL=5` 和 `UPLOAD_BATCH_SIZE=1` 只用于联调，方便快速看到上传结果。
- 正式运行可改回 `UPLOAD_INTERVAL=60`、`UPLOAD_BATCH_SIZE=100`。

## 4. 不依赖 MQTT 的快速测试

边缘服务启动后，再开一个终端：

```powershell
curl -Method POST http://localhost:5000/api/test/vital `
  -ContentType "application/json" `
  -Body '{"heart_rate":78,"blood_pressure_systolic":120,"blood_pressure_diastolic":80,"blood_oxygen":98,"temperature":36.6}'
```

查看边缘上传器：

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

预期：

- `url` 是 `http://localhost:8000/api/upload`
- `uploaded` 增加
- `queue_size` 上传后回到 `0`
- `last_error` 为 `null`

## 5. 在真实云端验证数据

先看患者列表：

```powershell
curl http://localhost:8000/api/patients
```

复制返回的 `patient_hash`，查询最新体征：

```powershell
curl http://localhost:8000/api/patients/<patient_hash>/latest
```

注意：云端 `/latest` 只查询最近 1 小时的数据，所以测试时要使用边缘端实时产生的数据，不要用很早的固定时间戳。

## 6. 已验证结论

当前真实云端的 `/api/upload` 可以接收边缘端格式的数据，测试返回：

```json
{"status":"ok","received":1,"alerts":0}
```

但 `/api/stats`、`/api/patients` 当前出现 MySQL 连接错误，优先检查云端 API 的 `MYSQL_PORT` 是否设置为 `3306`。
