"""Download ECG datasets used by the second-stage arrhythmia classifier."""
from __future__ import annotations

import argparse
import shutil
import urllib.request
import zipfile
from pathlib import Path


DATASET_SPECS = {
    # "mitdb": {
    #     "url": "https://physionet.org/files/mitdb/1.0.0/",
    #     "type": "wfdb",
    #     "target": "mitdb",
    # },
    "afdb": {
        "url": "https://physionet.org/files/afdb/1.0.0/",
        "type": "wfdb",
        "target": "afdb",
    },
    # "challenge2017": {
    #     "url": "https://physionet.org/files/challenge-2017/1.0.0/training2017.zip",
    #     "type": "zip",
    #     "target": "challenge2017",
    #     "zip_name": "training2017.zip",
    # },
}


def _download_file(url: str, destination: Path):
    destination.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url) as response, destination.open("wb") as output:
        shutil.copyfileobj(response, output)


def _download_wfdb(dataset_name: str, target_dir: Path):
    import wfdb  # Imported lazily so the script still explains missing dependency cleanly.

    wfdb.dl_database(dataset_name, dl_dir=str(target_dir))


def _download_zip(url: str, zip_path: Path, extract_dir: Path):
    _download_file(url, zip_path)
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(extract_dir)


def download_dataset(dataset_key: str, output_root: Path):
    spec = DATASET_SPECS[dataset_key]
    target_dir = output_root / spec["target"]
    if spec["type"] == "wfdb":
        _download_wfdb(dataset_key, target_dir)
    elif spec["type"] == "zip":
        zip_path = output_root / spec["zip_name"]
        _download_zip(spec["url"], zip_path, target_dir)
    else:
        raise ValueError(f"Unsupported dataset type: {spec['type']}")


def parse_args():
    parser = argparse.ArgumentParser(description="Download ECG datasets for second-stage model training.")
    parser.add_argument(
        "--datasets",
        nargs="+",
        default=["afdb"],
        #default=["mitdb", "afdb", "challenge2017"],
        choices=sorted(DATASET_SPECS.keys()),
        help="Datasets to download.",
    )
    parser.add_argument(
        "--output-root",
        type=Path,
        default=Path("data/raw"),
        help="Root directory for raw downloaded datasets.",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    args.output_root.mkdir(parents=True, exist_ok=True)
    for dataset_key in args.datasets:
        print(f"Downloading {dataset_key} ...")
        download_dataset(dataset_key, args.output_root)
        print(f"Finished {dataset_key}")


if __name__ == "__main__":
    main()
