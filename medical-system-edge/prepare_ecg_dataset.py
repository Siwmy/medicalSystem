"""Prepare a unified ECG dataset for ONNX model training.

Target classes:
    0 -> Normal
    1 -> AF
    2 -> PVC
    3 -> Other

Input raw datasets expected under:
    data/raw/mitdb
    data/raw/afdb
    data/raw/challenge2017

Output:
    data/processed/ecg_four_class_dataset.npz
"""
from __future__ import annotations

import argparse
import json
import random
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import wfdb


LABEL_NAMES = ["Normal", "AF", "PVC", "Other"]
LABEL_TO_INDEX = {name: idx for idx, name in enumerate(LABEL_NAMES)}

MITDB_NORMAL_SYMBOLS = {"N", "L", "R", "e", "j"}
MITDB_PVC_SYMBOLS = {"V", "E"}
MITDB_OTHER_SYMBOLS = {"A", "a", "J", "S", "F", "/", "f", "Q"}


@dataclass
class ECGSample:
    signal: np.ndarray
    label: str
    source: str
    record: str


def set_seed(seed: int):
    random.seed(seed)
    np.random.seed(seed)


def normalize_signal(signal: np.ndarray) -> np.ndarray:
    signal = signal.astype(np.float32)
    mean = float(signal.mean())
    std = float(signal.std())
    if std < 1e-6:
        std = 1.0
    return (signal - mean) / std


def resample_linear(signal: np.ndarray, source_fs: int, target_fs: int) -> np.ndarray:
    if source_fs == target_fs:
        return signal.astype(np.float32)
    duration = len(signal) / float(source_fs)
    target_len = max(1, int(round(duration * target_fs)))
    old_x = np.linspace(0.0, duration, num=len(signal), endpoint=False)
    new_x = np.linspace(0.0, duration, num=target_len, endpoint=False)
    return np.interp(new_x, old_x, signal).astype(np.float32)


def ensure_length(signal: np.ndarray, target_length: int) -> np.ndarray:
    if len(signal) == target_length:
        return signal.astype(np.float32)
    if len(signal) > target_length:
        start = (len(signal) - target_length) // 2
        return signal[start : start + target_length].astype(np.float32)
    padded = np.zeros(target_length, dtype=np.float32)
    padded[: len(signal)] = signal
    return padded


def list_records_from_headers(dataset_dir: Path) -> list[str]:
    return sorted(path.stem for path in dataset_dir.glob("*.hea"))


def collect_mitdb_samples(
    dataset_dir: Path,
    target_fs: int,
    window_seconds: float,
    max_per_class: int | None = None,
) -> list[ECGSample]:
    samples: list[ECGSample] = []
    target_length = int(target_fs * window_seconds)

    for record_name in list_records_from_headers(dataset_dir):
        record_path = dataset_dir / record_name
        try:
            signal, fields = wfdb.rdsamp(str(record_path))
            annotation = wfdb.rdann(str(record_path), "atr")
        except Exception:
            continue

        source_fs = int(fields["fs"])
        lead = signal[:, 0]
        half_window = int((window_seconds * source_fs) / 2)

        for sample_index, symbol in zip(annotation.sample, annotation.symbol):
            label = None
            if symbol in MITDB_NORMAL_SYMBOLS:
                label = "Normal"
            elif symbol in MITDB_PVC_SYMBOLS:
                label = "PVC"
            elif symbol in MITDB_OTHER_SYMBOLS:
                label = "Other"

            if label is None:
                continue

            start = sample_index - half_window
            end = sample_index + half_window
            if start < 0 or end > len(lead):
                continue

            segment = lead[start:end]
            segment = resample_linear(segment, source_fs, target_fs)
            segment = ensure_length(segment, target_length)
            segment = normalize_signal(segment)

            samples.append(
                ECGSample(
                    signal=segment,
                    label=label,
                    source="mitdb",
                    record=record_name,
                )
            )

    if max_per_class is not None:
        samples = limit_samples_per_class(samples, max_per_class=max_per_class)
    return samples


def collect_afdb_samples(
    dataset_dir: Path,
    target_fs: int,
    window_seconds: float,
    stride_seconds: float,
    max_per_class: int | None = None,
) -> list[ECGSample]:
    samples: list[ECGSample] = []
    target_length = int(target_fs * window_seconds)

    for record_name in list_records_from_headers(dataset_dir):
        record_path = dataset_dir / record_name
        try:
            signal, fields = wfdb.rdsamp(str(record_path))
            annotation = wfdb.rdann(str(record_path), "atr")
        except Exception:
            continue

        source_fs = int(fields["fs"])
        lead = signal[:, 0]
        stride = int(stride_seconds * source_fs)
        window = int(window_seconds * source_fs)
        if stride <= 0 or window <= 0 or len(lead) < window:
            continue

        af_ranges = []
        rhythm_samples = annotation.sample.tolist()
        rhythm_aux = list(annotation.aux_note)
        for idx, aux in enumerate(rhythm_aux):
            start = rhythm_samples[idx]
            end = rhythm_samples[idx + 1] if idx + 1 < len(rhythm_samples) else len(lead)
            note = aux.strip("\x00 ").upper()
            if "(AFIB" in note or "AFIB" in note:
                af_ranges.append((start, end))

        for start in range(0, len(lead) - window + 1, stride):
            end = start + window
            segment = lead[start:end]
            overlap_af = any(not (end <= af_start or start >= af_end) for af_start, af_end in af_ranges)
            label = "AF" if overlap_af else "Normal"

            segment = resample_linear(segment, source_fs, target_fs)
            segment = ensure_length(segment, target_length)
            segment = normalize_signal(segment)
            samples.append(
                ECGSample(
                    signal=segment,
                    label=label,
                    source="afdb",
                    record=record_name,
                )
            )

    if max_per_class is not None:
        samples = limit_samples_per_class(samples, max_per_class=max_per_class)
    return samples


def collect_challenge2017_samples(
    dataset_dir: Path,
    target_fs: int,
    window_seconds: float,
    max_per_class: int | None = None,
) -> list[ECGSample]:
    samples: list[ECGSample] = []
    target_length = int(target_fs * window_seconds)
    reference_path = dataset_dir / "REFERENCE.csv"
    if not reference_path.exists():
        return samples

    label_map = {
        "N": "Normal",
        "A": "AF",
        "O": "Other",
        "~": "Other",
    }

    with reference_path.open("r", encoding="utf-8") as f:
        lines = [line.strip() for line in f if line.strip()]

    for line in lines:
        record_name, raw_label = [item.strip() for item in line.split(",")[:2]]
        label = label_map.get(raw_label)
        if label is None:
            continue

        record_path = dataset_dir / record_name
        try:
            record = wfdb.rdrecord(str(record_path))
        except Exception:
            continue

        source_fs = int(record.fs)
        signal = record.p_signal[:, 0]
        signal = resample_linear(signal, source_fs, target_fs)
        signal = ensure_length(signal, target_length)
        signal = normalize_signal(signal)
        samples.append(
            ECGSample(
                signal=signal,
                label=label,
                source="challenge2017",
                record=record_name,
            )
        )

    if max_per_class is not None:
        samples = limit_samples_per_class(samples, max_per_class=max_per_class)
    return samples


def limit_samples_per_class(samples: list[ECGSample], max_per_class: int) -> list[ECGSample]:
    grouped: dict[str, list[ECGSample]] = {label: [] for label in LABEL_NAMES}
    for sample in samples:
        grouped.setdefault(sample.label, []).append(sample)

    limited = []
    for label, label_samples in grouped.items():
        random.shuffle(label_samples)
        limited.extend(label_samples[:max_per_class])
    return limited


def split_dataset(samples: list[ECGSample], train_ratio: float, val_ratio: float, seed: int):
    grouped: dict[str, list[ECGSample]] = {label: [] for label in LABEL_NAMES}
    for sample in samples:
        grouped[sample.label].append(sample)

    train_samples = []
    val_samples = []
    test_samples = []

    rng = random.Random(seed)
    for label, label_samples in grouped.items():
        rng.shuffle(label_samples)
        total = len(label_samples)
        train_end = int(total * train_ratio)
        val_end = train_end + int(total * val_ratio)
        train_samples.extend(label_samples[:train_end])
        val_samples.extend(label_samples[train_end:val_end])
        test_samples.extend(label_samples[val_end:])

    rng.shuffle(train_samples)
    rng.shuffle(val_samples)
    rng.shuffle(test_samples)
    return train_samples, val_samples, test_samples


def samples_to_arrays(samples: list[ECGSample]):
    if not samples:
        raise ValueError("Encountered an empty split while converting samples to arrays.")
    x = np.stack([sample.signal for sample in samples]).astype(np.float32)
    y = np.array([LABEL_TO_INDEX[sample.label] for sample in samples], dtype=np.int64)
    meta = [
        {
            "label": sample.label,
            "source": sample.source,
            "record": sample.record,
        }
        for sample in samples
    ]
    return x, y, meta


def save_npz(output_path: Path, train_samples, val_samples, test_samples, config: dict):
    x_train, y_train, meta_train = samples_to_arrays(train_samples)
    x_val, y_val, meta_val = samples_to_arrays(val_samples)
    x_test, y_test, meta_test = samples_to_arrays(test_samples)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(
        output_path,
        x_train=x_train,
        y_train=y_train,
        x_val=x_val,
        y_val=y_val,
        x_test=x_test,
        y_test=y_test,
        label_names=np.array(LABEL_NAMES, dtype=object),
    )

    metadata = {
        "config": config,
        "class_distribution": {
            "train": dict(Counter(int(v) for v in y_train)),
            "val": dict(Counter(int(v) for v in y_val)),
            "test": dict(Counter(int(v) for v in y_test)),
        },
        "meta_examples": {
            "train": meta_train[:10],
            "val": meta_val[:10],
            "test": meta_test[:10],
        },
    }
    with output_path.with_suffix(".json").open("w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)


def parse_args():
    parser = argparse.ArgumentParser(description="Prepare ECG four-class dataset for ONNX training.")
    parser.add_argument("--raw-root", type=Path, default=Path("data/raw"))
    parser.add_argument("--output", type=Path, default=Path("data/processed/ecg_four_class_dataset.npz"))
    parser.add_argument("--target-fs", type=int, default=250)
    parser.add_argument("--window-seconds", type=float, default=10.0)
    parser.add_argument("--stride-seconds", type=float, default=5.0)
    parser.add_argument("--train-ratio", type=float, default=0.7)
    parser.add_argument("--val-ratio", type=float, default=0.15)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--max-per-class", type=int, default=2000)
    return parser.parse_args()


def main():
    args = parse_args()
    set_seed(args.seed)

    raw_root = args.raw_root
    all_samples: list[ECGSample] = []

    mitdb_dir = raw_root / "mitdb"
    if mitdb_dir.exists():
        print("Collecting MIT-BIH samples ...")
        mitdb_samples = collect_mitdb_samples(
            mitdb_dir,
            target_fs=args.target_fs,
            window_seconds=args.window_seconds,
            max_per_class=args.max_per_class,
        )
        print(f"MIT-BIH collected: {len(mitdb_samples)}")
        all_samples.extend(mitdb_samples)

    afdb_dir = raw_root / "afdb"
    if afdb_dir.exists():
        print("Collecting AFDB samples ...")
        afdb_samples = collect_afdb_samples(
            afdb_dir,
            target_fs=args.target_fs,
            window_seconds=args.window_seconds,
            stride_seconds=args.stride_seconds,
            max_per_class=args.max_per_class,
        )
        print(f"AFDB collected: {len(afdb_samples)}")
        all_samples.extend(afdb_samples)

    challenge_dir = raw_root / "challenge2017"
    if challenge_dir.exists():
        print("Collecting Challenge 2017 samples ...")
        challenge_samples = collect_challenge2017_samples(
            challenge_dir,
            target_fs=args.target_fs,
            window_seconds=args.window_seconds,
            max_per_class=args.max_per_class,
        )
        print(f"Challenge 2017 collected: {len(challenge_samples)}")
        all_samples.extend(challenge_samples)

    if not all_samples:
        raise RuntimeError("No ECG samples were collected. Please check data/raw dataset directories.")

    print("Overall class distribution:")
    overall_counts = Counter(sample.label for sample in all_samples)
    for label in LABEL_NAMES:
        print(f"  {label}: {overall_counts.get(label, 0)}")

    missing_labels = [label for label in LABEL_NAMES if overall_counts.get(label, 0) == 0]
    if missing_labels:
        raise RuntimeError(
            "Missing one or more target classes in the prepared dataset: "
            + ", ".join(missing_labels)
            + ". Please make sure the corresponding raw datasets have been downloaded completely."
        )

    train_samples, val_samples, test_samples = split_dataset(
        all_samples,
        train_ratio=args.train_ratio,
        val_ratio=args.val_ratio,
        seed=args.seed,
    )
    print(f"Split sizes -> train: {len(train_samples)}, val: {len(val_samples)}, test: {len(test_samples)}")

    if not train_samples or not val_samples or not test_samples:
        raise RuntimeError("One or more dataset splits are empty. Try increasing raw data or adjusting split ratios.")

    config = {
        "raw_root": str(args.raw_root),
        "target_fs": args.target_fs,
        "window_seconds": args.window_seconds,
        "stride_seconds": args.stride_seconds,
        "train_ratio": args.train_ratio,
        "val_ratio": args.val_ratio,
        "seed": args.seed,
        "max_per_class": args.max_per_class,
        "labels": LABEL_NAMES,
    }
    save_npz(args.output, train_samples, val_samples, test_samples, config=config)
    print(f"Saved dataset to {args.output}")


if __name__ == "__main__":
    main()
