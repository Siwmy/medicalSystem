"""终端设备指令发送器 - 边端向终端设备下发控制指令"""
import json
import struct
import logging
import time
from data_store import DataStore

logger = logging.getLogger(__name__)

FRAME_HEADER = b'\xAA\x55'
FRAME_FOOTER = b'\x0D\x0A'

# 心率报警指令类型
CMD_HR_HIGH_ALERT = 0x01   # 心率过高告警
CMD_HR_LOW_ALERT = 0x02    # 心率过低告警
CMD_HR_ALERT_CANCEL = 0x03 # 心率告警解除


class DeviceCommander:
    """向终端设备发送控制指令，预留终端接口，待接入后实现"""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init()
        return cls._instance

    def _init(self):
        self.store = DataStore()
        self._mqtt_client = None
        self._http_endpoint = None  # 预留HTTP接口
        self._command_log = []      # 指令发送记录

    def set_mqtt_client(self, client):
        """设置MQTT客户端，用于向终端发布指令"""
        self._mqtt_client = client
        logger.info("终端MQTT客户端已配置")

    def set_http_endpoint(self, url):
        """设置终端HTTP接口地址（预留）"""
        self._http_endpoint = url
        logger.info(f"终端HTTP接口已配置: {url}")

    def send_heart_rate_alert(self, alert_type: str, value: float, device_id: int = 1):
        """
        向终端设备发送心率异常报警指令

        Args:
            alert_type: 'high' 心率过高, 'low' 心率过低
            value: 当前心率值
            device_id: 目标设备ID
        """
        if alert_type == 'high':
            cmd = CMD_HR_HIGH_ALERT
            direction = "过高"
        elif alert_type == 'low':
            cmd = CMD_HR_LOW_ALERT
            direction = "过低"
        else:
            logger.warning(f"未知报警类型: {alert_type}")
            return False

        # 构建二进制控制帧: 帧头(2B) + 设备ID(4B) + 指令类型(1B) + 心率值(2B) + 时间戳(4B) + 帧尾(2B)
        timestamp = int(time.time())
        frame = struct.pack('<2sIBHI2s',
                            FRAME_HEADER,
                            device_id,
                            cmd,
                            int(value),
                            timestamp,
                            FRAME_FOOTER)

        # 同时构建JSON格式指令（供HTTP接口使用）
        json_cmd = {
            "device_id": device_id,
            "command": "heart_rate_alert",
            "alert_type": alert_type,
            "heart_rate": value,
            "direction": direction,
            "timestamp": timestamp,
        }

        success = False

        # 尝试通过MQTT发送
        if self._mqtt_client:
            try:
                topic = f"health/device/{device_id}/command"
                self._mqtt_client.publish(topic, frame, qos=1)
                logger.info(f"[MQTT] 已向设备{device_id}发送心率{direction}告警指令")
                success = True
            except Exception as e:
                logger.error(f"[MQTT] 发送指令失败: {e}")

        # 尝试通过HTTP发送（预留）
        if self._http_endpoint:
            try:
                import requests
                resp = requests.post(
                    f"{self._http_endpoint}/command",
                    json=json_cmd,
                    timeout=3
                )
                if resp.status_code == 200:
                    logger.info(f"[HTTP] 已向设备{device_id}发送心率{direction}告警指令")
                    success = True
                else:
                    logger.warning(f"[HTTP] 设备响应异常: {resp.status_code}")
            except Exception as e:
                logger.debug(f"[HTTP] 发送失败(终端接口未接入): {e}")

        # 记录指令日志
        log_entry = {
            "time": timestamp,
            "device_id": device_id,
            "command": cmd,
            "alert_type": alert_type,
            "value": value,
            "delivered": success,
        }
        self._command_log.append(log_entry)

        if not success:
            logger.warning(f"心率{direction}告警指令未送达(终端接口未接入)，已记录待重发: HR={value}bpm")

        return success

    def send_alert_cancel(self, device_id: int = 1):
        """发送心率告警解除指令"""
        frame = struct.pack('<2sIBHI2s',
                            FRAME_HEADER,
                            device_id,
                            CMD_HR_ALERT_CANCEL,
                            0,
                            int(time.time()),
                            FRAME_FOOTER)

        if self._mqtt_client:
            try:
                self._mqtt_client.publish(f"health/device/{device_id}/command", frame, qos=1)
                logger.info(f"[MQTT] 已向设备{device_id}发送告警解除指令")
                return True
            except Exception as e:
                logger.error(f"[MQTT] 发送解除指令失败: {e}")
        return False

    def get_command_log(self, limit=50):
        """获取指令发送记录"""
        return self._command_log[-limit:]

    def get_pending_commands(self):
        """获取未送达的指令（待终端接口接入后重发）"""
        return [c for c in self._command_log if not c["delivered"]]
