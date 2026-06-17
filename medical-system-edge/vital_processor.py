"""Edge-side processing strategies for vital signs."""
import statistics
from collections import deque


PROCESSING_RULES = {
    "heart_rate": {
        "name": "心率",  # 指标名称，用于生成分析结果和告警文本
        "unit": "bpm",  # 心率单位：每分钟心跳次数
        "valid_range": (30, 220),  # 原始心率有效范围，超出则视为异常采样点并丢弃
        "window": 5,  # 滑动窗口大小，使用最近 5 个点做平滑
        "trend_delta": 12,  # 判定“明显上升/下降”所需的最小变化幅度
        "tachy_threshold": 120,  # 心动过速阈值，高于该值判为严重异常
        "brady_threshold": 50,  # 心动过缓阈值，低于该值判为严重异常
        "warning_high": 100,  # 预警上限，达到该值说明接近异常范围
        "warning_low": 55,  # 预警下限，低于该值说明接近异常范围
    },
    "blood_pressure_systolic": {
        "name": "收缩压",  # 指标名称
        "unit": "mmHg",  # 血压单位：毫米汞柱
        "valid_range": (70, 220),  # 原始收缩压有效范围
        "window": 3,  # 平滑窗口大小，血压变化较慢，取最近 3 个点
        "trend_delta": 15,  # 收缩压显著变化的判断阈值
        "high_threshold": 160,  # 收缩压偏高阈值，高于该值触发高血压风险
        "low_threshold": 90,  # 收缩压偏低阈值，低于该值触发低血压风险
    },
    "blood_pressure_diastolic": {
        "name": "舒张压",  # 指标名称
        "unit": "mmHg",  # 血压单位：毫米汞柱
        "valid_range": (40, 140),  # 原始舒张压有效范围
        "window": 3,  # 平滑窗口大小
        "trend_delta": 10,  # 舒张压显著变化的判断阈值
        "high_threshold": 100,  # 舒张压偏高阈值
        "low_threshold": 60,  # 舒张压偏低阈值
    },
    "blood_oxygen": {
        "name": "血氧",  # 指标名称
        "unit": "%",  # 血氧饱和度单位：百分比
        "valid_range": (70, 100),  # 原始血氧有效范围
        "window": 3,  # 平滑窗口大小，抑制接触不稳带来的波动
        "critical_low": 90,  # 严重低氧阈值，低于该值判为高风险
        "low_threshold": 93,  # 一般低氧阈值，低于该值开始累计持续低氧次数
    },
    "temperature": {
        "name": "体温",  # 指标名称
        "unit": "°C",  # 体温单位：摄氏度
        "valid_range": (30.0, 43.0),  # 原始体温有效范围
        "window": 5,  # 平滑窗口大小，用于降低短时测温抖动
        "warning_high": 37.3,  # 体温偏高预警阈值
        "fever_high": 37.8,  # 发热判定阈值，高于该值判为严重异常
        "trend_delta": 0.5,  # 体温明显升高趋势的判断幅度
    },
}


class VitalSignProcessor:
    def __init__(self):
        # 为每种指标维护一个独立的滑动窗口，便于实时平滑处理。
        self._windows = {
            metric: deque(maxlen=rule["window"])
            for metric, rule in PROCESSING_RULES.items()
        }
        # 保存需要跨多个采样点累计的分析状态。
        self._analysis_state = {
            "blood_oxygen_low_count": 0,
            "temperature_rising_count": 0,
        }

    def process(self, payload: dict) -> tuple[dict, dict]:
        # 对一批原始体征做统一处理，输出“平滑后的值”和“分析结果”两部分。
        processed = {}
        analysis = {}

        if "heart_rate" in payload:
            hr_value = self._process_heart_rate(payload["heart_rate"])
            if hr_value is not None:
                processed["heart_rate"] = hr_value
                analysis["heart_rate"] = self._analyze_heart_rate(hr_value)

        bp_analysis = None
        if "blood_pressure_systolic" in payload or "blood_pressure_diastolic" in payload:
            bp_result = self._process_blood_pressure(
                payload.get("blood_pressure_systolic"),
                payload.get("blood_pressure_diastolic"),
            )
            processed.update(bp_result["processed"])
            bp_analysis = bp_result["analysis"]
            analysis.update(bp_analysis)

        if "blood_oxygen" in payload:
            spo2_value = self._process_generic("blood_oxygen", payload["blood_oxygen"], round_digits=0)
            if spo2_value is not None:
                processed["blood_oxygen"] = spo2_value
                analysis["blood_oxygen"] = self._analyze_blood_oxygen(spo2_value)

        if "temperature" in payload:
            temp_value = self._process_generic("temperature", payload["temperature"], round_digits=1)
            if temp_value is not None:
                processed["temperature"] = temp_value
                analysis["temperature"] = self._analyze_temperature(temp_value)

        # 血压除了分别分析收缩压和舒张压，还额外给出联合结论。
        if bp_analysis:
            combined = self._build_bp_combined_analysis(
                processed.get("blood_pressure_systolic"),
                processed.get("blood_pressure_diastolic"),
                bp_analysis,
            )
            if combined:
                analysis["blood_pressure"] = combined

        return processed, analysis

    def _process_heart_rate(self, value):
        # 心率当前先复用通用平滑逻辑，便于后续单独扩展心率特有处理。
        return self._process_generic("heart_rate", value, round_digits=0)

    def _process_generic(self, metric, value, round_digits=0):
        # 通用处理流程：空值过滤 -> 有效范围校验 -> 写入窗口 -> 求均值平滑。
        if value is None:
            return None

        rule = PROCESSING_RULES[metric]
        low, high = rule["valid_range"]
        numeric = float(value)
        if numeric < low or numeric > high:      #有效值检验
            return None

        window = self._windows[metric]
        window.append(numeric)
        smoothed = statistics.mean(window)
        if round_digits == 0:
            return int(round(smoothed))
        return round(smoothed, round_digits)

    def _process_blood_pressure(self, systolic, diastolic):
        # 血压必须成对分析；若收缩压和舒张压缺一，直接跳过。
        processed = {}
        analysis = {}

        if systolic is None or diastolic is None:
            return {"processed": processed, "analysis": analysis}

        sys_value = self._process_generic("blood_pressure_systolic", systolic, round_digits=0)
        dia_value = self._process_generic("blood_pressure_diastolic", diastolic, round_digits=0)
        if sys_value is None or dia_value is None:
            return {"processed": {}, "analysis": {}}

        # 基本生理约束：收缩压正常情况下应高于舒张压。
        if sys_value <= dia_value:
            return {"processed": {}, "analysis": {}}

        processed["blood_pressure_systolic"] = sys_value
        processed["blood_pressure_diastolic"] = dia_value
        analysis["blood_pressure_systolic"] = self._analyze_pressure("blood_pressure_systolic", sys_value)
        analysis["blood_pressure_diastolic"] = self._analyze_pressure("blood_pressure_diastolic", dia_value)
        return {"processed": processed, "analysis": analysis}

    def _analyze_heart_rate(self, value):
        # 心率分析同时考虑平滑后的数值落点和最近窗口内的变化趋势。
        rule = PROCESSING_RULES["heart_rate"]
        window = self._windows["heart_rate"]
        trend = self._compute_trend(window, rule["trend_delta"])

        if value > rule["tachy_threshold"]:
            status = "critical"
            message = f"心率过高，当前 {value}{rule['unit']}"
        elif value < rule["brady_threshold"]:
            status = "critical"
            message = f"心率过低，当前 {value}{rule['unit']}"
        elif value > rule["warning_high"] or value < rule["warning_low"]:
            status = "warning"
            message = f"心率接近异常范围，当前 {value}{rule['unit']}"
        else:
            status = "normal"
            message = f"心率稳定，当前 {value}{rule['unit']}"

        return {
            "status": status,
            "message": message,
            "trend": trend,
            "smoothed_value": value,
        }

    def _analyze_pressure(self, metric, value):
        # 收缩压和舒张压共用同一套分析逻辑，只是阈值参数不同。
        rule = PROCESSING_RULES[metric]
        window = self._windows[metric]
        trend = self._compute_trend(window, rule["trend_delta"])

        if value > rule["high_threshold"]:
            status = "critical"
            message = f"{rule['name']}偏高，当前 {value}{rule['unit']}"
        elif value < rule["low_threshold"]:
            status = "warning"
            message = f"{rule['name']}偏低，当前 {value}{rule['unit']}"
        else:
            status = "normal"
            message = f"{rule['name']}平稳，当前 {value}{rule['unit']}"

        return {
            "status": status,
            "message": message,
            "trend": trend,
            "smoothed_value": value,
        }

    def _build_bp_combined_analysis(self, systolic, diastolic, analysis):
        # 在单项分析之外，给出整体血压状态，便于前端直接展示“高血压预警”等结论。
        if systolic is None or diastolic is None:
            return None

        pulse_pressure = systolic - diastolic
        if systolic >= 160 or diastolic >= 100:
            level = "critical"
            category = "高血压预警"
        elif systolic < 90 or diastolic < 60:
            level = "warning"
            category = "低血压预警"
        elif systolic >= 140 or diastolic >= 90:
            level = "warning"
            category = "血压偏高"
        else:
            level = "normal"
            category = "血压正常"

        trend = "stable"
        if analysis.get("blood_pressure_systolic", {}).get("trend") == "rising" or analysis.get(
            "blood_pressure_diastolic", {}
        ).get("trend") == "rising":
            trend = "rising"
        elif analysis.get("blood_pressure_systolic", {}).get("trend") == "falling" or analysis.get(
            "blood_pressure_diastolic", {}
        ).get("trend") == "falling":
            trend = "falling"

        return {
            "status": level,
            "message": f"{category}，当前 {systolic}/{diastolic}mmHg",
            "category": category,
            "trend": trend,
            "pulse_pressure": pulse_pressure,
        }

    def _analyze_blood_oxygen(self, value):
        # 血氧的重点不是单点低，而是“是否持续低氧”，所以这里保留连续计数。
        rule = PROCESSING_RULES["blood_oxygen"]
        if value < rule["low_threshold"]:
            self._analysis_state["blood_oxygen_low_count"] += 1
        else:
            self._analysis_state["blood_oxygen_low_count"] = 0

        sustained = self._analysis_state["blood_oxygen_low_count"]
        if value < rule["critical_low"]:
            status = "critical"
            message = f"血氧明显偏低，当前 {value}{rule['unit']}"
        elif sustained >= 3:
            status = "warning"
            message = f"血氧持续偏低，当前 {value}{rule['unit']}"
        elif value < rule["low_threshold"]:
            status = "warning"
            message = f"血氧短时偏低，当前 {value}{rule['unit']}"
        else:
            status = "normal"
            message = f"血氧正常，当前 {value}{rule['unit']}"

        return {
            "status": status,
            "message": message,
            "smoothed_value": value,
            "sustained_low_count": sustained,
        }

    def _analyze_temperature(self, value):
        # 体温除了看绝对值，还要看是否连续升高，因此同时记录升温次数。
        rule = PROCESSING_RULES["temperature"]
        window = self._windows["temperature"]
        trend = self._compute_trend(window, rule["trend_delta"])

        if trend == "rising":
            self._analysis_state["temperature_rising_count"] += 1
        else:
            self._analysis_state["temperature_rising_count"] = 0

        rising_count = self._analysis_state["temperature_rising_count"]
        if value >= rule["fever_high"]:
            status = "critical"
            message = f"体温升高，当前 {value}{rule['unit']}"
        elif value >= rule["warning_high"] and rising_count >= 2:
            status = "warning"
            message = f"体温持续上升，当前 {value}{rule['unit']}"
        elif value >= rule["warning_high"]:
            status = "warning"
            message = f"体温偏高，当前 {value}{rule['unit']}"
        elif value < 35.5:
            status = "warning"
            message = f"体温偏低，当前 {value}{rule['unit']}"
        else:
            status = "normal"
            message = f"体温正常，当前 {value}{rule['unit']}"

        return {
            "status": status,
            "message": message,
            "trend": trend,
            "smoothed_value": value,
            "rising_count": rising_count,
        }

    @staticmethod
    def _compute_trend(window, delta_threshold):
        # 用窗口前半段和后半段均值做比较，判断最近是否存在明显上升或下降趋势。
        if len(window) < 3:
            return "stable"

        early = statistics.mean(list(window)[: max(1, len(window) // 2)])
        recent = statistics.mean(list(window)[len(window) // 2 :])
        delta = recent - early
        if delta >= delta_threshold:
            return "rising"
        if delta <= -delta_threshold:
            return "falling"
        return "stable"
