"""Command-line entry point for isolated Chapter 3 experiments."""
import argparse
import importlib
from importlib import metadata
import json
import os
from pathlib import Path
import subprocess
import sys

from .workspace import (
    CODE_ROOT, DEFAULT_EXPERIMENT, assert_development, create_experiment,
    experiment_path, set_state, snapshot_baseline, verify_snapshot,
)


def doctor():
    cache=CODE_ROOT/".cache/matplotlib"
    cache.mkdir(parents=True,exist_ok=True)
    os.environ.setdefault("MPLCONFIGDIR",str(cache))
    modules = {"numpy": "numpy", "pandas": "pandas", "scikit-learn": "sklearn",
               "tensorflow": "tensorflow", "fastapi": "fastapi", "uvicorn": "uvicorn",
               "amqtt": "amqtt", "paho-mqtt": "paho.mqtt.client", "pytest": "pytest"}
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    results = []
    for package, module in modules.items():
        try:
            imported = importlib.import_module(module)
            results.append({"package": package, "version": metadata.version(package), "ok": True,
                            "loaded_from": str(getattr(imported, "__file__", "namespace"))})
        except Exception as exc:
            results.append({"package": package, "ok": False, "error": str(exc)})
    independent = Path(sys.prefix).resolve() == (CODE_ROOT / ".venv").resolve()
    print(json.dumps({"python": sys.version, "executable": sys.executable, "prefix": sys.prefix,
                      "project_venv": independent, "packages": results}, ensure_ascii=False, indent=2))
    return 0 if independent and all(x["ok"] for x in results) else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description="IoT Outlier Lab — isolated Chapter 3 experiments")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="Check actual project Python and library imports")
    snap = commands.add_parser("snapshot", help="Archive/hash the baseline, excluding its environment")
    snap.add_argument("--source", type=Path, default=CODE_ROOT.parent / "iot_outlier_lab")
    snap.add_argument("--name", default="baseline_20261018")
    init = commands.add_parser("init", help="Create replay-only working copy from snapshot")
    init.add_argument("--experiment", default=DEFAULT_EXPERIMENT)
    init.add_argument("--snapshot", default="baseline_20261018")
    create = commands.add_parser("create", help="Create fresh exploratory experiment with raw data only")
    create.add_argument("--experiment", required=True)
    create.add_argument("--snapshot", default="baseline_20261018")
    create.add_argument("--seed", type=int, default=42)
    create.add_argument("--score", choices=["window_mse", "last_point_mse"], default="window_mse")
    create.add_argument("--epochs", type=int, default=12)
    commands.add_parser("list", help="List experiments")
    for action in ["prepare", "train", "evaluate", "serve", "verify", "start", "stop", "status"]:
        p = commands.add_parser(action)
        p.add_argument("--experiment", default=DEFAULT_EXPERIMENT)
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return doctor()
        if args.command == "snapshot":
            print(snapshot_baseline(args.source, args.name)); return 0
        if args.command == "init":
            verify_snapshot(args.snapshot)
            print(create_experiment(args.experiment, args.snapshot, replay=True)); return 0
        if args.command == "create":
            if args.epochs < 1:
                raise ValueError("epochs must be positive")
            print(create_experiment(args.experiment, args.snapshot, overrides={
                "seed": args.seed, "lstm_score": args.score, "epochs": args.epochs,
            })); return 0
        if args.command == "list":
            records = [json.loads(p.read_text(encoding="utf-8"))
                       for p in sorted((CODE_ROOT / "experiments").glob("*/experiment.json"))]
            print(json.dumps(records, ensure_ascii=False, indent=2)); return 0
        root = experiment_path(args.experiment)
        os.environ["LAB_EXPERIMENT"] = args.experiment
        if args.command in ["start", "stop", "status"]:
            from .launcher import start, stop, status
            print(json.dumps({"start": start, "stop": stop, "status": status}[args.command](args.experiment),
                             ensure_ascii=False, indent=2)); return 0
        if args.command == "prepare":
            assert_development(root)
            if (root / "data/manifest.json").exists():
                raise ValueError("Data already prepared; create a new experiment instead of overwriting")
            from .data import prepare
            prepare(); set_state(root, "data_ready")
        elif args.command == "train":
            assert_development(root)
            if (root / "artifacts/training_status.json").exists():
                raise ValueError("Training already attempted; create a new experiment to preserve evidence")
            if not (root / "data/manifest.json").is_file():
                raise ValueError("Prepare this experiment first")
            from .train import train
            train()
        elif args.command == "evaluate":
            from .evaluate import evaluate
            evaluate()
        elif args.command == "serve":
            from .unified import app
            from .common import CONFIG
            import uvicorn
            uvicorn.run(app, host=CONFIG["api_host"], port=CONFIG["api_port"], log_level="info")
        elif args.command == "verify":
            return subprocess.call([sys.executable, "-m", "scripts.verify_live"], cwd=CODE_ROOT, env=os.environ.copy())
        return 0
    except (ValueError, FileNotFoundError, FileExistsError) as exc:
        parser.exit(2, f"Error: {exc}\n")


if __name__ == "__main__":
    raise SystemExit(main())
