"""Second-stage ECG model inference interface.

This module prefers a real ONNX Runtime backend when an exported ONNX model is
available. If the model file or runtime dependency is missing, it falls back to
the built-in placeholder classifier so the edge pipeline remains usable.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

import numpy as np

logger = logging.getLogger(__name__)


DEFAULT_CLASSES = ["Normal", "AF", "PVC", "Other"]
DEFAULT_SIGNAL_LENGTH = 2500
DEFAULT_REVIEW_SECONDS = 10
TARGET_SAMPLE_RATE = 250


class ECGModelInferer:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._init()
        return cls._instance

    def _init(self):
        self.model_path = self._resolve_model_path()
        self.backend = "placeholder"
        self.ready = True
        self.reason = "Using built-in placeholder second-stage classifier"
        self.class_names = list(DEFAULT_CLASSES)
        self.signal_length = DEFAULT_SIGNAL_LENGTH
        self.review_seconds = DEFAULT_REVIEW_SECONDS
        self.session = None
        self.input_name = "ecg_signal"
        self.output_name = "logits"
        self._try_initialize_onnx_backend()

    def _resolve_model_path(self) -> str:
        explicit = os.environ.get("ECG_MODEL_PATH")
        if explicit:
            return explicit

        candidates = [
            Path("models/ecg_arrhythmia.onnx"),
            Path("models/training_runs/ecg_onnx/ecg_arrhythmia.onnx"),
        ]
        for candidate in candidates:
            if candidate.exists():
                return str(candidate)
        return str(candidates[-1])

    def _try_initialize_onnx_backend(self):
        model_path = Path(self.model_path)
        if not model_path.exists():
            self.reason = f"ONNX model not found at {model_path}, using placeholder backend"
            return

        try:
            import onnxruntime as ort
        except ImportError:
            self.reason = "onnxruntime is not installed, using placeholder backend"
            return

        metadata_path = model_path.parent / "training_metadata.json"
        if metadata_path.exists():
            try:
                metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
                self.class_names = metadata.get("label_names", self.class_names)
                config = metadata.get("config", {})
                self.signal_length = int(config.get("signal_length", self.signal_length))
            except Exception as exc:
                logger.warning("Failed to read ONNX metadata from %s: %s", metadata_path, exc)

        try:
            self.session = ort.InferenceSession(str(model_path), providers=["CPUExecutionProvider"])
            self.input_name = self.session.get_inputs()[0].name
            self.output_name = self.session.get_outputs()[0].name
            self.backend = "onnxruntime"
            self.ready = True
            self.reason = f"Loaded ONNX model from {model_path}"
            logger.info("Loaded second-stage ECG ONNX model from %s", model_path)
        except Exception as exc:
            self.session = None
            self.backend = "placeholder"
            self.ready = True
            self.reason = f"Failed to load ONNX model ({exc}), using placeholder backend"
            logger.warning("Failed to initialize ONNX ECG model: %s", exc)

    def get_status(self):
        return {
            "backend": self.backend,
            "ready": self.ready,
            "model_path": self.model_path,
            "reason": self.reason,
            "class_names": self.class_names,
            "signal_length": self.signal_length,
            "review_seconds": self.review_seconds,
        }

    def should_run(self, rule_analysis):
        if not rule_analysis:
            return False
        return bool(rule_analysis.get("second_stage_candidate"))

    def infer(self, samples, sample_rate=250, rule_analysis=None):
        """Run second-stage inference and return a uniform result schema."""
        if not isinstance(samples, list) or len(samples) < max(75, sample_rate // 2):
            return {
                "triggered": False,
                "backend": self.backend,
                "label": None,
                "confidence": 0.0,
                "scores": {},
                "message": "ECG片段过短，未执行第二层模型复核",
            }

        if not self.should_run(rule_analysis):
            return {
                "triggered": False,
                "backend": self.backend,
                "label": None,
                "confidence": 0.0,
                "scores": {},
                "message": "第一层规则未命中复核条件，跳过第二层模型推理",
            }

        review_window = self.extract_review_window(samples, sample_rate=sample_rate, rule_analysis=rule_analysis)
        reviewed_samples = review_window["samples"]

        if self.session is not None and self.backend == "onnxruntime":
            try:
                result = self._infer_with_onnx(reviewed_samples, sample_rate=sample_rate)
                result["review_window"] = review_window
                return result
            except Exception as exc:
                logger.warning("ONNX inference failed, falling back to placeholder backend: %s", exc)

        scores = self._placeholder_scores(rule_analysis or {})
        label = max(scores, key=scores.get)
        confidence = round(scores[label], 3)
        message = f"第二层占位模型判定为 {label}，置信度 {confidence}"
        return {
            "triggered": True,
            "backend": "placeholder",
            "label": label,
            "confidence": confidence,
            "scores": scores,
            "message": message,
            "review_window": review_window,
        }

    def extract_review_window(self, samples, sample_rate, rule_analysis=None):
        signal = np.asarray(samples, dtype=np.float32).reshape(-1)
        center_index = int((rule_analysis or {}).get("review_center_index", len(signal) // 2))
        center_index = max(0, min(center_index, max(0, len(signal) - 1)))

        window_length = int(self.review_seconds * sample_rate)
        if window_length <= 0:
            window_length = len(signal)

        if len(signal) <= window_length:
            start = 0
            end = len(signal)
        else:
            half = window_length // 2
            start = max(0, center_index - half)
            end = start + window_length
            if end > len(signal):
                end = len(signal)
                start = max(0, end - window_length)

        return {
            "center_index": center_index,
            "start_index": start,
            "end_index": end,
            "window_seconds": round((end - start) / float(sample_rate), 3),
            "samples_count": int(end - start),
            "samples": signal[start:end].astype(np.float32).tolist(),
        }

    def _infer_with_onnx(self, samples, sample_rate):
        x = self._prepare_input(samples, sample_rate)
        logits = self.session.run([self.output_name], {self.input_name: x})[0][0]
        probs = self._softmax(logits)
        scores = {
            label: round(float(prob), 4)
            for label, prob in zip(self.class_names, probs)
        }
        label_index = int(np.argmax(probs))
        label = self.class_names[label_index]
        confidence = round(float(probs[label_index]), 4)
        message = f"第二层ONNX模型判定为 {label}，置信度 {confidence}"
        return {
            "triggered": True,
            "backend": "onnxruntime",
            "label": label,
            "confidence": confidence,
            "scores": scores,
            "message": message,
        }

    def _prepare_input(self, samples, sample_rate):
        signal = np.asarray(samples, dtype=np.float32)
        if signal.ndim != 1:
            signal = signal.reshape(-1)

        if sample_rate != TARGET_SAMPLE_RATE:
            signal = self._resample_linear(signal, source_fs=sample_rate, target_fs=TARGET_SAMPLE_RATE)

        signal = self._normalize_signal(signal)
        signal = self._ensure_length(signal, self.signal_length)
        return signal.reshape(1, 1, self.signal_length).astype(np.float32)

    @staticmethod
    def _normalize_signal(signal: np.ndarray) -> np.ndarray:
        mean = float(signal.mean())
        std = float(signal.std())
        if std < 1e-6:
            std = 1.0
        return (signal - mean) / std

    @staticmethod
    def _ensure_length(signal: np.ndarray, target_length: int) -> np.ndarray:
        if len(signal) == target_length:
            return signal.astype(np.float32)
        if len(signal) > target_length:
            start = (len(signal) - target_length) // 2
            return signal[start : start + target_length].astype(np.float32)
        padded = np.zeros(target_length, dtype=np.float32)
        padded[: len(signal)] = signal
        return padded

    @staticmethod
    def _resample_linear(signal: np.ndarray, source_fs: int, target_fs: int) -> np.ndarray:
        if source_fs == target_fs:
            return signal.astype(np.float32)
        duration = len(signal) / float(source_fs)
        target_len = max(1, int(round(duration * target_fs)))
        old_x = np.linspace(0.0, duration, num=len(signal), endpoint=False)
        new_x = np.linspace(0.0, duration, num=target_len, endpoint=False)
        return np.interp(new_x, old_x, signal).astype(np.float32)

    @staticmethod
    def _softmax(logits):
        logits = np.asarray(logits, dtype=np.float32)
        shifted = logits - np.max(logits)
        exp = np.exp(shifted)
        return exp / np.sum(exp)

    def _placeholder_scores(self, rule_analysis):
        scores = {
            "Normal": 0.78,
            "AF": 0.07,
            "PVC": 0.07,
            "Other": 0.08,
        }

        if rule_analysis.get("possible_af"):
            scores = {
                "Normal": 0.06,
                "AF": 0.84,
                "PVC": 0.04,
                "Other": 0.06,
            }
        elif rule_analysis.get("possible_pvc"):
            scores = {
                "Normal": 0.08,
                "AF": 0.05,
                "PVC": 0.80,
                "Other": 0.07,
            }
        elif rule_analysis.get("irregular_rhythm"):
            scores = {
                "Normal": 0.18,
                "AF": 0.52,
                "PVC": 0.12,
                "Other": 0.18,
            }
        elif rule_analysis.get("rhythm_status") == "critical":
            scores = {
                "Normal": 0.10,
                "AF": 0.12,
                "PVC": 0.12,
                "Other": 0.66,
            }

        return {label: round(value, 3) for label, value in scores.items()}
