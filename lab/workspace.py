"""Standard-library experiment isolation and baseline archives."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3

CODE_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EXPERIMENT = "baseline_replay"


def now():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    os.replace(temporary, path)


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def checked_directory(category, identifier):
    reserved = {"CON", "PRN", "AUX", "NUL"} | {f"{p}{n}" for p in ("COM", "LPT") for n in range(1, 10)}
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", identifier) or identifier.upper() in reserved:
        raise ValueError("ID must contain 1-64 ASCII letters, numbers, underscores or hyphens; no paths.")
    base = (CODE_ROOT / category).resolve()
    target = (base / identifier).resolve()
    if not base.is_relative_to(CODE_ROOT.resolve()) or not target.is_relative_to(base):
        raise ValueError("Workspace destination escapes source_code")
    return target


def experiment_path(identifier=None, require=True):
    identifier = identifier or os.environ.get("LAB_EXPERIMENT", DEFAULT_EXPERIMENT)
    path = checked_directory("experiments", identifier)
    if require and not (path / "experiment.json").is_file():
        raise ValueError(f"Experiment {identifier!r} does not exist. Run python -m lab.cli init first.")
    return path


def _copy_tree(source, destination):
    shutil.copytree(source, destination, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache", "*.pyc"))


def snapshot_baseline(source, identifier="baseline_20261018"):
    source = Path(source).resolve()
    if not (source / "config.json").is_file() or not (source / "data/manifest.json").is_file():
        raise ValueError("Baseline source must contain config.json and data/manifest.json")
    target = checked_directory("snapshots", identifier)
    if source == target or target.is_relative_to(source):
        raise ValueError("Snapshot destination must not be inside its source")
    target.mkdir(parents=True, exist_ok=False)
    record = {"id": identifier, "source": str(source), "created_at": now(), "status": "copying"}
    write_json(target / "snapshot.json", record)
    for name in ["lab", "static", "tests", "scripts", "data", "artifacts", "reports"]:
        if (source / name).is_dir():
            _copy_tree(source / name, target / name)
    for name in ["config.json", "pyproject.toml", "uv.lock", "README.md", "PROJECT_STATUS.md"]:
        if (source / name).is_file():
            shutil.copy2(source / name, target / name)
    database = source / "runtime/lab.sqlite3"
    if database.is_file():
        (target / "runtime").mkdir()
        with sqlite3.connect(database.as_uri() + "?mode=ro", uri=True) as original:
            with sqlite3.connect(target / "runtime/lab.sqlite3") as backup:
                original.backup(backup)
    record["files"] = {
        p.relative_to(target).as_posix(): digest(p)
        for p in sorted(target.rglob("*")) if p.is_file() and p.name != "snapshot.json"
    }
    record.update(status="complete", finished_at=now())
    write_json(target / "snapshot.json", record)
    return target


def verify_snapshot(identifier="baseline_20261018"):
    path = checked_directory("snapshots", identifier)
    manifest = json.loads((path / "snapshot.json").read_text(encoding="utf-8"))
    if manifest["status"] != "complete":
        raise ValueError("Snapshot did not complete")
    for relative, expected in manifest["files"].items():
        item = (path / relative).resolve()
        if not item.is_relative_to(path) or not item.is_file() or digest(item) != expected:
            raise ValueError(f"Snapshot checksum failed: {relative}")
    return manifest


def create_experiment(identifier, snapshot="baseline_20261018", replay=False, overrides=None):
    provenance = verify_snapshot(snapshot)
    source = checked_directory("snapshots", snapshot)
    target = checked_directory("experiments", identifier)
    config = json.loads((source / "config.json").read_text(encoding="utf-8"))
    if replay and overrides:
        raise ValueError("Imported replay must keep the original model/data configuration")
    config.update(overrides or {})
    config.setdefault("lstm_score", "window_mse")
    target.mkdir(parents=True, exist_ok=False)
    for directory in ["data/raw", "data/processed", "artifacts", "reports/figures", "runtime"]:
        (target / directory).mkdir(parents=True, exist_ok=True)
    if replay:
        for name in ["data", "artifacts", "reports"]:
            shutil.copytree(source / name, target / name, dirs_exist_ok=True)
        for name in ["live_verification.json", "environment.json"]:
            inherited = target / "reports" / name
            if inherited.exists():
                inherited.rename(inherited.with_suffix(".inherited.json"))
    else:
        shutil.copy2(source / "data/raw/PEMS04.npz", target / "data/raw/PEMS04.npz")
    write_json(target / "config.json", config)
    write_json(target / "experiment.json", {
        "id": identifier, "created_at": now(), "kind": "imported_baseline" if replay else "development",
        "state": "replay_ready" if replay else "created", "snapshot": snapshot,
        "snapshot_created_at": provenance["created_at"],
        "evidence_origin": "Inherited offline baseline; live database starts empty" if replay else "New exploratory experiment",
        "evaluation_role": "exploratory_existing_test", "hardware_enabled": False,
    })
    return target


def set_state(root, state, **values):
    path = root / "experiment.json"
    record = json.loads(path.read_text(encoding="utf-8"))
    record.update(state=state, updated_at=now(), **values)
    write_json(path, record)


def assert_development(root):
    record = json.loads((root / "experiment.json").read_text(encoding="utf-8"))
    if record["kind"] != "development":
        raise ValueError("Imported baseline replay cannot be prepared or trained. Create a new experiment.")
    return record


def seal_training(root):
    archive=root/"provenance/source"
    archive.mkdir(parents=True,exist_ok=False)
    for item in sorted((CODE_ROOT/"lab").glob("*.py")):
        shutil.copy2(item,archive/item.name)
    files = [root / "config.json", root / "data/manifest.json"]
    files += sorted((root / "artifacts").glob("pems04_node_*/*"))
    files += sorted((root / "data/processed").glob("*.csv"))
    write_json(root / "training_lock.json", {
        "locked_at": now(), "selection": "validation_only", "test_used_for_selection": False,
        "source_archive":"provenance/source",
        "files": {p.relative_to(root).as_posix(): digest(p) for p in files if p.is_file()},
        "source_files": {p.name: digest(p) for p in sorted((CODE_ROOT / "lab").glob("*.py"))},
    })


def verify_training_lock(root):
    lock = json.loads((root / "training_lock.json").read_text(encoding="utf-8"))
    for name, checksum in lock["files"].items():
        p = (root / name).resolve()
        if not p.is_relative_to(root.resolve()) or not p.is_file() or digest(p) != checksum:
            raise ValueError(f"Data/model/config changed after training lock: {name}")
    for name, checksum in lock["source_files"].items():
        if digest(CODE_ROOT / "lab" / name) != checksum:
            raise ValueError(f"Source changed after training lock: {name}. Use a new experiment.")
    return lock
