# 边缘端与云端单机联调说明

本文档用于在同一台电脑上部署“云端模拟服务”和“边缘端服务”，验证边缘数据可以上传到云端接口。

## 1. 单机联调结构

```text
边缘测试数据
  -> edge_server.py /api/test/vital
  -> MQTTHandler
  -> CloudUploader
  -> POST http://localhost:8000/api/upload
  -> local_cloud_server.py 内存存储
```

服务端口：

- 本地云端：`http://localhost:8000`
- 边缘端：`http://localhost:5000`

## 2. 终端 A：启动本地云端

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
python local_cloud_server.py
```

自检：

```powershell
curl http://localhost:8000/api/health
```

预期返回类似：

```json
{"patients":0,"readings":0,"status":"ok"}
```

## 3. 终端 B：启动边缘端

`CloudUploader` 默认上传地址已经是 `http://localhost:8000/api/upload`。为了测试更快，建议设置：

```powershell
cd "C:\Users\29864\Desktop\云计算与边缘智能应用及原理\health guaedian"
$env:UPLOAD_URL="http://localhost:8000/api/upload"
$env:UPLOAD_INTERVAL="5"
$env:UPLOAD_BATCH_SIZE="1"
python edge_server.py
```

说明：

- 如果本机没有 MQTT broker，边缘端会等待一段时间后继续启动。
- 单机联调可以直接使用 `/api/test/vital` 注入测试数据，不依赖 MQTT。

## 4. 终端 C：产生边缘测试数据

正常体征：

```powershell
curl -Method POST http://localhost:5000/api/test/vital `
  -ContentType "application/json" `
  -Body '{"heart_rate":78,"blood_pressure_systolic":120,"blood_pressure_diastolic":80,"blood_oxygen":98,"temperature":36.6}'
```

异常体征示例：

```powershell
curl -Method POST http://localhost:5000/api/test/vital `
  -ContentType "application/json" `
  -Body '{"heart_rate":155,"blood_pressure_systolic":168,"blood_pressure_diastolic":102,"blood_oxygen":89,"temperature":38.2}'
```

## 5. 查看边缘上传状态

```powershell
curl http://localhost:5000/api/cloud_uploader/status
```

重点看：

- `running` 应为 `true`
- `url` 应为 `http://localhost:8000/api/upload`
- `uploaded` 应增加
- `queue_size` 上传后应回到 `0`
- `last_error` 应为 `null`

## 6. 查看本地云端数据

查看患者：

```powershell
curl http://localhost:8000/api/patients
```

查看最近上传记录：

```powershell
curl http://localhost:8000/api/debug/readings
```

查看最近告警：

```powershell
curl http://localhost:8000/api/alerts/recent
```

查询某个患者最新数据：

```powershell
curl http://localhost:8000/api/patients/<patient_hash>/latest
```

其中 `<patient_hash>` 从 `/api/patients` 返回结果中复制。

## 7. 切换到真实云端

单机模拟跑通后，如果要连接真实云端，只需要把边缘端启动前的上传地址改成真实云端地址：

```powershell
$env:UPLOAD_URL="http://<CLOUD_IP>:8000/api/upload"
python edge_server.py
```

本地云端模拟服务只用于传输链路测试，数据保存在内存中，关闭进程后会清空。
