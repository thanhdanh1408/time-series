"""Build readable views of PeMS ground truth without changing experiment inputs."""

import csv
from datetime import datetime, timezone
from pathlib import Path
from tempfile import NamedTemporaryFile

from .common import ROOT
from .data import TYPES

TYPE_COLUMNS = {kind: f"label_{kind}" for kind in TYPES}
LABEL_COLUMNS = ("y_true", "anomaly_type", "label_background", *TYPE_COLUMNS.values())


def label_columns(y_true, kind):
    if (y_true, kind) != (0, "none") and not (y_true == 1 and kind in TYPE_COLUMNS):
        raise ValueError(f"Inconsistent reference label: {y_true}, {kind}")
    return {
        "y_true": y_true,
        "anomaly_type": kind,
        "label_background": int(y_true == 0),
        **{column: int(kind == name) for name, column in TYPE_COLUMNS.items()},
    }


def sample_key(row):
    timestamp = datetime.fromisoformat(row["timestamp"])
    if timestamp.tzinfo is None:
        raise ValueError("PeMS timestamp must include a time zone")
    return row["device_id"], timestamp.astimezone(timezone.utc)


def read_labeled_rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = {}
        for row in csv.DictReader(source):
            key = sample_key(row)
            if key in rows:
                raise ValueError(f"Duplicate reference sample {key} in {path.name}")
            labels = label_columns(int(row["y_true"]), row["anomaly_type"])
            rows[key] = {**row, **labels}
        return rows


def write_dataset_views(processed: Path, destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    for path in sorted(processed.glob("*_truth.csv")):
        rows = read_labeled_rows(path)
        fields = ("device_id", "timestamp", "sample_index", "scenario", "original_value",
                  "injected_value", *LABEL_COLUMNS)
        temp_path = None
        try:
            with NamedTemporaryFile(dir=destination, delete=False, mode="w",
                                    encoding="utf-8-sig", newline="") as output:
                temp_path = Path(output.name)
                writer = csv.DictWriter(output, fieldnames=fields)
                writer.writeheader()
                writer.writerows(rows.values())
            temp_path.replace(destination / path.name.replace("_truth.csv", "_labels.csv"))
        finally:
            if temp_path is not None:
                temp_path.unlink(missing_ok=True)


if __name__ == "__main__":
    write_dataset_views(ROOT / "data/processed", ROOT / "data/labeled_csv")
