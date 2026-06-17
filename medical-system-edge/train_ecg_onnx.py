"""Training scaffold for a lightweight ECG 1D-CNN and ONNX export.

This script expects a prepared `.npz` dataset with:
    x_train, y_train, x_val, y_val
Optional:
    x_test, y_test, label_names

Each `x_*` array should be shape [N, signal_length] or [N, 1, signal_length].
Labels are integer-encoded.
"""
from __future__ import annotations

import argparse
import json
import math
import random
from dataclasses import dataclass
from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import torch
import torch.nn as nn
from torch.utils.data import DataLoader, Dataset


DEFAULT_LABELS = ["Normal", "AF", "PVC", "Other"]   #房颤 AF 室早 PVC


def set_seed(seed: int):
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)


class ECGWindowDataset(Dataset):
    def __init__(self, x: np.ndarray, y: np.ndarray):
        if x.ndim == 2:
            x = np.expand_dims(x, axis=1)
        if x.ndim != 3:
            raise ValueError(f"Expected x to have shape [N, 1, L] or [N, L], got {x.shape}")
        self.x = torch.tensor(x, dtype=torch.float32)
        self.y = torch.tensor(y, dtype=torch.long)

    def __len__(self):
        return len(self.y)

    def __getitem__(self, index):
        return self.x[index], self.y[index]


class ECG1DCNN(nn.Module):
    def __init__(self, num_classes: int = 4):
        super().__init__()
        self.features = nn.Sequential(
            nn.Conv1d(1, 16, kernel_size=7, padding=3),
            nn.BatchNorm1d(16),
            nn.ReLU(inplace=True),
            nn.MaxPool1d(2),
            nn.Conv1d(16, 32, kernel_size=5, padding=2),
            nn.BatchNorm1d(32),
            nn.ReLU(inplace=True),
            nn.MaxPool1d(2),
            nn.Conv1d(32, 64, kernel_size=3, padding=1),
            nn.BatchNorm1d(64),
            nn.ReLU(inplace=True),
            nn.MaxPool1d(2),
            nn.Conv1d(64, 128, kernel_size=3, padding=1),
            nn.BatchNorm1d(128),
            nn.ReLU(inplace=True),
            nn.AdaptiveAvgPool1d(1),
        )
        self.classifier = nn.Sequential(
            nn.Flatten(),
            nn.Linear(128, 64),
            nn.ReLU(inplace=True),
            nn.Dropout(0.2),
            nn.Linear(64, num_classes),
        )

    def forward(self, x):
        x = self.features(x)
        return self.classifier(x)


@dataclass
class EpochMetrics:
    loss: float
    accuracy: float
    macro_f1: float


def compute_metrics(logits: torch.Tensor, targets: torch.Tensor, num_classes: int) -> dict:
    preds = logits.argmax(dim=1)
    correct = (preds == targets).sum().item()
    accuracy = correct / max(1, len(targets))

    macro_f1_sum = 0.0
    for class_idx in range(num_classes):
        tp = ((preds == class_idx) & (targets == class_idx)).sum().item()
        fp = ((preds == class_idx) & (targets != class_idx)).sum().item()
        fn = ((preds != class_idx) & (targets == class_idx)).sum().item()
        precision = tp / max(1, tp + fp)
        recall = tp / max(1, tp + fn)
        f1 = 0.0 if (precision + recall) == 0 else 2 * precision * recall / (precision + recall)
        macro_f1_sum += f1
    macro_f1 = macro_f1_sum / num_classes
    return {"accuracy": accuracy, "macro_f1": macro_f1}


def run_epoch(model, loader, criterion, device, optimizer=None):
    is_train = optimizer is not None
    model.train(is_train)
    total_loss = 0.0
    total_samples = 0
    all_logits = []
    all_targets = []

    for signals, targets in loader:
        signals = signals.to(device)
        targets = targets.to(device)

        if is_train:
            optimizer.zero_grad()

        logits = model(signals)
        loss = criterion(logits, targets)

        if is_train:
            loss.backward()
            optimizer.step()

        batch_size = signals.size(0)
        total_loss += loss.item() * batch_size
        total_samples += batch_size
        all_logits.append(logits.detach().cpu())
        all_targets.append(targets.detach().cpu())

    all_logits = torch.cat(all_logits, dim=0)
    all_targets = torch.cat(all_targets, dim=0)
    summary = compute_metrics(all_logits, all_targets, num_classes=all_logits.shape[1])
    return EpochMetrics(
        loss=total_loss / max(1, total_samples),
        accuracy=summary["accuracy"],
        macro_f1=summary["macro_f1"],
    )


def class_weights_from_labels(labels: np.ndarray, num_classes: int) -> torch.Tensor:
    counts = np.bincount(labels, minlength=num_classes).astype(np.float32)
    counts[counts == 0] = 1.0
    weights = counts.sum() / counts
    weights = weights / weights.mean()
    return torch.tensor(weights, dtype=torch.float32)


def export_onnx(model: nn.Module, output_path: Path, signal_length: int, device: torch.device):
    model.eval()
    dummy_input = torch.randn(1, 1, signal_length, device=device)
    export_kwargs = {
        "input_names": ["ecg_signal"],
        "output_names": ["logits"],
        "dynamic_axes": {"ecg_signal": {0: "batch_size"}, "logits": {0: "batch_size"}},
        "opset_version": 17,
    }

    # Prefer the legacy exporter first because it avoids the extra `onnxscript`
    # dependency and is sufficient for this lightweight 1D-CNN.
    try:
        torch.onnx.export(
            model,
            (dummy_input,),
            str(output_path),
            dynamo=False,
            **export_kwargs,
        )
        return
    except TypeError:
        # Older PyTorch versions may not expose the `dynamo` argument.
        pass
    except ModuleNotFoundError as exc:
        if exc.name != "onnxscript":
            raise

    try:
        torch.onnx.export(
            model,
            (dummy_input,),
            str(output_path),
            **export_kwargs,
        )
    except ModuleNotFoundError as exc:
        if exc.name == "onnxscript":
            raise RuntimeError(
                "ONNX export requires the `onnxscript` package in the current PyTorch environment. "
                "Please install it with `python -m pip install onnxscript onnx` and rerun export."
            ) from exc
        raise


def save_metadata(output_dir: Path, config: dict, label_names: list[str], best_metrics: dict):
    metadata = {
        "config": config,
        "label_names": label_names,
        "best_metrics": best_metrics,
    }
    with (output_dir / "training_metadata.json").open("w", encoding="utf-8") as f:
        json.dump(metadata, f, ensure_ascii=False, indent=2)


def save_training_curves(output_dir: Path, history: list[dict]):
    if not history:
        return

    epochs = [item["epoch"] for item in history]

    fig, axes = plt.subplots(1, 2, figsize=(12, 4.8))

    axes[0].plot(epochs, [item["train_loss"] for item in history], label="train_loss", color="#2563eb")
    axes[0].plot(epochs, [item["val_loss"] for item in history], label="val_loss", color="#dc2626")
    axes[0].set_title("Loss Curve")
    axes[0].set_xlabel("Epoch")
    axes[0].set_ylabel("Loss")
    axes[0].grid(alpha=0.25)
    axes[0].legend()

    axes[1].plot(epochs, [item["train_macro_f1"] for item in history], label="train_macro_f1", color="#059669")
    axes[1].plot(epochs, [item["val_macro_f1"] for item in history], label="val_macro_f1", color="#d97706")
    axes[1].plot(epochs, [item["train_acc"] for item in history], label="train_acc", color="#7c3aed", linestyle="--")
    axes[1].plot(epochs, [item["val_acc"] for item in history], label="val_acc", color="#db2777", linestyle="--")
    axes[1].set_title("Accuracy / Macro F1")
    axes[1].set_xlabel("Epoch")
    axes[1].set_ylabel("Score")
    axes[1].set_ylim(0, 1.0)
    axes[1].grid(alpha=0.25)
    axes[1].legend()

    fig.tight_layout()
    fig.savefig(output_dir / "training_curves.png", dpi=180, bbox_inches="tight")
    plt.close(fig)


def parse_args():
    parser = argparse.ArgumentParser(description="Train a lightweight ECG classifier and export ONNX.")
    parser.add_argument("--dataset", type=Path, required=True, help="Prepared dataset .npz file.")
    parser.add_argument("--output-dir", type=Path, default=Path("models/training_runs/ecg_onnx"))
    parser.add_argument("--checkpoint", type=Path, default=None, help="Checkpoint path for export-only mode.")
    parser.add_argument("--export-only", action="store_true", help="Skip training and export ONNX from a checkpoint.")
    parser.add_argument("--epochs", type=int, default=30)
    parser.add_argument("--batch-size", type=int, default=64)
    parser.add_argument("--learning-rate", type=float, default=1e-3)
    parser.add_argument("--weight-decay", type=float, default=1e-4)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--num-workers", type=int, default=0)
    parser.add_argument("--device", type=str, default="cuda" if torch.cuda.is_available() else "cpu")
    parser.add_argument("--disable-class-weights", action="store_true")
    parser.add_argument(
        "--early-stop-patience",
        type=int,
        default=10,
        help="Stop training when validation macro F1 does not improve for this many epochs.",
    )
    parser.add_argument(
        "--min-delta",
        type=float,
        default=1e-4,
        help="Minimum validation macro F1 improvement required to reset early stopping patience.",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    set_seed(args.seed)

    args.output_dir.mkdir(parents=True, exist_ok=True)
    dataset_npz = np.load(args.dataset, allow_pickle=True)

    x_train = dataset_npz["x_train"]
    y_train = dataset_npz["y_train"]
    x_val = dataset_npz["x_val"]
    y_val = dataset_npz["y_val"]
    x_test = dataset_npz["x_test"] if "x_test" in dataset_npz else None
    y_test = dataset_npz["y_test"] if "y_test" in dataset_npz else None
    label_names = dataset_npz["label_names"].tolist() if "label_names" in dataset_npz else list(DEFAULT_LABELS)

    num_classes = len(label_names)
    signal_length = x_train.shape[-1]
    device = torch.device(args.device)
    model = ECG1DCNN(num_classes=num_classes).to(device)

    if args.export_only:
        checkpoint_path = args.checkpoint or (args.output_dir / "best_model.pt")
        if not checkpoint_path.exists():
            raise FileNotFoundError(
                f"Checkpoint not found for export-only mode: {checkpoint_path}"
            )
        checkpoint = torch.load(checkpoint_path, map_location=device)
        model.load_state_dict(checkpoint["model_state_dict"])

        checkpoint_signal_length = int(checkpoint.get("signal_length", signal_length))
        checkpoint_label_names = checkpoint.get("label_names", label_names)
        onnx_path = args.output_dir / "ecg_arrhythmia.onnx"
        export_onnx(model, onnx_path, signal_length=checkpoint_signal_length, device=device)
        print(f"Exported ONNX model to {onnx_path}")

        best_metrics = {
            "best_val_macro_f1": checkpoint.get("val_macro_f1"),
            "best_val_accuracy": checkpoint.get("val_accuracy"),
            "best_epoch": checkpoint.get("epoch"),
        }
        config = {
            "dataset": str(args.dataset),
            "output_dir": str(args.output_dir),
            "checkpoint": str(checkpoint_path),
            "export_only": True,
            "device": args.device,
            "signal_length": int(checkpoint_signal_length),
            "num_classes": int(len(checkpoint_label_names)),
        }
        save_metadata(args.output_dir, config=config, label_names=list(checkpoint_label_names), best_metrics=best_metrics)
        return

    train_ds = ECGWindowDataset(x_train, y_train)
    val_ds = ECGWindowDataset(x_val, y_val)
    test_ds = ECGWindowDataset(x_test, y_test) if x_test is not None and y_test is not None else None

    train_loader = DataLoader(
        train_ds,
        batch_size=args.batch_size,
        shuffle=True,
        num_workers=args.num_workers,
        drop_last=False,
    )
    val_loader = DataLoader(
        val_ds,
        batch_size=args.batch_size,
        shuffle=False,
        num_workers=args.num_workers,
        drop_last=False,
    )
    test_loader = None
    if test_ds is not None:
        test_loader = DataLoader(
            test_ds,
            batch_size=args.batch_size,
            shuffle=False,
            num_workers=args.num_workers,
            drop_last=False,
        )

    if args.disable_class_weights:
        criterion = nn.CrossEntropyLoss()
    else:
        weights = class_weights_from_labels(y_train, num_classes=num_classes).to(device)
        criterion = nn.CrossEntropyLoss(weight=weights)

    optimizer = torch.optim.Adam(
        model.parameters(),
        lr=args.learning_rate,
        weight_decay=args.weight_decay,
    )
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, T_max=max(1, args.epochs))

    best_val_f1 = -math.inf
    best_checkpoint_path = args.output_dir / "best_model.pt"
    history = []
    epochs_without_improvement = 0

    for epoch in range(1, args.epochs + 1):
        train_metrics = run_epoch(model, train_loader, criterion, device, optimizer=optimizer)
        val_metrics = run_epoch(model, val_loader, criterion, device, optimizer=None)
        scheduler.step()

        history_item = {
            "epoch": epoch,
            "train_loss": train_metrics.loss,
            "train_acc": train_metrics.accuracy,
            "train_macro_f1": train_metrics.macro_f1,
            "val_loss": val_metrics.loss,
            "val_acc": val_metrics.accuracy,
            "val_macro_f1": val_metrics.macro_f1,
        }
        history.append(history_item)
        print(
            f"Epoch {epoch:02d} | "
            f"train loss={train_metrics.loss:.4f} acc={train_metrics.accuracy:.4f} f1={train_metrics.macro_f1:.4f} | "
            f"val loss={val_metrics.loss:.4f} acc={val_metrics.accuracy:.4f} f1={val_metrics.macro_f1:.4f}"
        )

        if val_metrics.macro_f1 > best_val_f1 + args.min_delta:
            best_val_f1 = val_metrics.macro_f1
            epochs_without_improvement = 0
            torch.save(
                {
                    "model_state_dict": model.state_dict(),
                    "label_names": label_names,
                    "signal_length": signal_length,
                    "epoch": epoch,
                    "val_macro_f1": val_metrics.macro_f1,
                    "val_accuracy": val_metrics.accuracy,
                },
                best_checkpoint_path,
            )
            print(f"  Saved new best checkpoint to {best_checkpoint_path}")
        else:
            epochs_without_improvement += 1
            print(
                f"  No validation F1 improvement for {epochs_without_improvement} epoch(s) "
                f"(patience={args.early_stop_patience})"
            )

        if epochs_without_improvement >= args.early_stop_patience:
            print(
                f"Early stopping triggered at epoch {epoch}: "
                f"validation macro F1 did not improve by at least {args.min_delta} "
                f"for {args.early_stop_patience} consecutive epochs."
            )
            break

    with (args.output_dir / "history.json").open("w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)
    save_training_curves(args.output_dir, history)

    checkpoint = torch.load(best_checkpoint_path, map_location=device)
    model.load_state_dict(checkpoint["model_state_dict"])

    best_metrics = {
        "best_val_macro_f1": checkpoint["val_macro_f1"],
        "best_val_accuracy": checkpoint["val_accuracy"],
        "best_epoch": checkpoint["epoch"],
    }

    if test_loader is not None:
        test_metrics = run_epoch(model, test_loader, criterion, device, optimizer=None)
        best_metrics.update(
            {
                "test_loss": test_metrics.loss,
                "test_accuracy": test_metrics.accuracy,
                "test_macro_f1": test_metrics.macro_f1,
            }
        )
        print(
            f"Test | loss={test_metrics.loss:.4f} acc={test_metrics.accuracy:.4f} f1={test_metrics.macro_f1:.4f}"
        )

    onnx_path = args.output_dir / "ecg_arrhythmia.onnx"
    export_onnx(model, onnx_path, signal_length=signal_length, device=device)
    print(f"Exported ONNX model to {onnx_path}")

    config = {
        "dataset": str(args.dataset),
        "output_dir": str(args.output_dir),
        "epochs": args.epochs,
        "batch_size": args.batch_size,
        "learning_rate": args.learning_rate,
        "weight_decay": args.weight_decay,
        "seed": args.seed,
        "device": args.device,
        "early_stop_patience": args.early_stop_patience,
        "min_delta": args.min_delta,
        "signal_length": int(signal_length),
        "num_classes": int(num_classes),
    }
    save_metadata(args.output_dir, config=config, label_names=label_names, best_metrics=best_metrics)


if __name__ == "__main__":
    main()
