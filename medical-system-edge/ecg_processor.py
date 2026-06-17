"""Basic ECG waveform processing for edge-side analysis."""
import statistics


class ECGProcessor:
    """Process ECG waveform samples and detect basic rhythm abnormalities."""

    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def process(self, samples, sample_rate=250):
        """Analyze one ECG segment with rule-based first-stage screening."""
        if not isinstance(samples, list) or len(samples) < max(75, sample_rate // 2):
            return None

        numeric = [float(x) for x in samples if isinstance(x, (int, float))]
        if len(numeric) < max(75, sample_rate // 2):
            return None

        filtered = self._remove_baseline(numeric, sample_rate)
        denoised = self._smooth_signal(filtered, kernel_size=5)
        r_peaks = self._detect_r_peaks(denoised, sample_rate)
        rr_intervals = self._compute_rr_intervals(r_peaks, sample_rate)

        derived_hr = round(60.0 / statistics.mean(rr_intervals), 1) if rr_intervals else None
        rhythm_status, rhythm_message = self._classify_basic_rhythm(derived_hr, rr_intervals)
        irregular_rhythm = self._is_irregular(rr_intervals)
        af_suspected = self._detect_possible_af(rr_intervals)
        pvc_suspected = self._detect_possible_pvc(rr_intervals)
        quality = self._estimate_signal_quality(numeric, r_peaks)

        overall_status = rhythm_status
        if af_suspected or pvc_suspected:
            overall_status = "warning" if overall_status == "normal" else overall_status
        if quality == "poor":
            overall_status = "warning"

        message_parts = [rhythm_message]
        if af_suspected:
            message_parts.append("疑似房颤")
        if pvc_suspected:
            message_parts.append("疑似室早")
        if quality == "poor":
            message_parts.append("信号质量较差")

        second_stage_candidate = self._should_trigger_second_stage(
            rhythm_status=rhythm_status,
            irregular_rhythm=irregular_rhythm,
            af_suspected=af_suspected,
            pvc_suspected=pvc_suspected,
            quality=quality,
        )
        review_center_index = self._choose_review_center_index(
            samples_count=len(numeric),
            r_peaks=r_peaks,
            rr_intervals=rr_intervals,
            af_suspected=af_suspected,
            pvc_suspected=pvc_suspected,
        )

        return {
            "status": overall_status,
            "message": "，".join(message_parts),
            "sample_rate": sample_rate,
            "samples_count": len(numeric),
            "derived_heart_rate": derived_hr,
            "r_peak_count": len(r_peaks),
            "r_peak_indices": r_peaks[:32],
            "rr_intervals_ms": [round(rr * 1000, 1) for rr in rr_intervals[:20]],
            "rhythm_status": rhythm_status,
            "rhythm_message": rhythm_message,
            "irregular_rhythm": irregular_rhythm,
            "possible_af": af_suspected,
            "possible_pvc": pvc_suspected,
            "signal_quality": quality,
            "second_stage_candidate": second_stage_candidate,
            "review_center_index": review_center_index,
            "preview": [round(x, 4) for x in denoised[:40]],
        }

    def _remove_baseline(self, samples, sample_rate):
        baseline_window = max(5, sample_rate // 5)
        result = []
        for idx, value in enumerate(samples):
            start = max(0, idx - baseline_window)
            segment = samples[start : idx + 1]
            baseline = statistics.mean(segment)
            result.append(value - baseline)
        return result

    def _smooth_signal(self, samples, kernel_size=5):
        if kernel_size <= 1:
            return samples[:]
        radius = kernel_size // 2
        result = []
        for idx in range(len(samples)):
            start = max(0, idx - radius)
            end = min(len(samples), idx + radius + 1)
            result.append(statistics.mean(samples[start:end]))
        return result

    def _detect_r_peaks(self, samples, sample_rate):
        if len(samples) < 5:
            return []

        amplitude_std = statistics.pstdev(samples) if len(samples) > 1 else 0.0
        if amplitude_std == 0:
            return []

        threshold = statistics.mean(samples) + 0.9 * amplitude_std
        refractory = max(1, int(0.2 * sample_rate))
        peaks = []

        for idx in range(1, len(samples) - 1):
            current = samples[idx]
            if current < threshold:
                continue
            if current <= samples[idx - 1] or current < samples[idx + 1]:
                continue
            if peaks and idx - peaks[-1] < refractory:
                if current > samples[peaks[-1]]:
                    peaks[-1] = idx
                continue
            peaks.append(idx)
        return peaks

    def _compute_rr_intervals(self, r_peaks, sample_rate):
        rr_intervals = []
        for idx in range(1, len(r_peaks)):
            rr_samples = r_peaks[idx] - r_peaks[idx - 1]
            if rr_samples > 0:
                rr_intervals.append(rr_samples / float(sample_rate))
        return rr_intervals

    def _classify_basic_rhythm(self, derived_hr, rr_intervals):
        if derived_hr is None:
            return "warning", "R峰不足，暂无法稳定估计心率"
        if derived_hr > 120:
            return "critical", f"ECG推导心率过高，当前 {derived_hr}bpm"
        if derived_hr < 50:
            return "critical", f"ECG推导心率过低，当前 {derived_hr}bpm"
        if self._is_irregular(rr_intervals):
            return "warning", f"ECG节律不齐，推导心率 {derived_hr}bpm"
        return "normal", f"ECG节律基本正常，推导心率 {derived_hr}bpm"

    def _is_irregular(self, rr_intervals):
        if len(rr_intervals) < 4:
            return False
        mean_rr = statistics.mean(rr_intervals)
        if mean_rr == 0:
            return False
        rr_cv = statistics.pstdev(rr_intervals) / mean_rr
        return rr_cv >= 0.18

    def _detect_possible_af(self, rr_intervals):
        if len(rr_intervals) < 6:
            return False
        mean_rr = statistics.mean(rr_intervals)
        if mean_rr == 0:
            return False
        rr_cv = statistics.pstdev(rr_intervals) / mean_rr
        return rr_cv >= 0.22

    def _detect_possible_pvc(self, rr_intervals):
        if len(rr_intervals) < 3:
            return False
        mean_rr = statistics.mean(rr_intervals)
        for idx in range(len(rr_intervals) - 1):
            current_rr = rr_intervals[idx]
            next_rr = rr_intervals[idx + 1]
            if current_rr < 0.8 * mean_rr and next_rr > 1.2 * mean_rr:
                return True
        return False

    def _estimate_signal_quality(self, samples, r_peaks):
        if len(samples) < 10:
            return "poor"
        amplitude_span = max(samples) - min(samples)
        if amplitude_span < 0.05:
            return "poor"
        if len(r_peaks) < 2:
            return "poor"
        return "good"

    @staticmethod
    def _should_trigger_second_stage(rhythm_status, irregular_rhythm, af_suspected, pvc_suspected, quality):
        if quality == "poor":
            return False
        if rhythm_status in {"warning", "critical"}:
            return True
        if irregular_rhythm or af_suspected or pvc_suspected:
            return True
        return False

    @staticmethod
    def _choose_review_center_index(samples_count, r_peaks, rr_intervals, af_suspected, pvc_suspected):
        if samples_count <= 0:
            return 0
        if pvc_suspected and len(r_peaks) >= 2 and len(rr_intervals) >= 2:
            mean_rr = statistics.mean(rr_intervals)
            for idx in range(len(rr_intervals) - 1):
                current_rr = rr_intervals[idx]
                next_rr = rr_intervals[idx + 1]
                if current_rr < 0.8 * mean_rr and next_rr > 1.2 * mean_rr:
                    return int(r_peaks[min(idx + 1, len(r_peaks) - 1)])
        if af_suspected and r_peaks:
            return int(r_peaks[len(r_peaks) // 2])
        if r_peaks:
            return int(r_peaks[len(r_peaks) // 2])
        return samples_count // 2
