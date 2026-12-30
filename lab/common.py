import json
import os
from pathlib import Path
from .workspace import CODE_ROOT, experiment_path, now, write_json

ROOT = experiment_path()
CONFIG = json.loads((ROOT / "config.json").read_text(encoding="utf-8"))
for name in ["data/raw", "data/processed", "artifacts", "reports/figures", "runtime"]:
    (ROOT / name).mkdir(parents=True, exist_ok=True)
os.environ.setdefault("MPLCONFIGDIR", str(ROOT / "runtime/matplotlib"))


def utcnow():
    return now()


def save_json(path, data):
    write_json(path, data)


def load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def tensorflow():
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "2")
    os.environ.setdefault("TF_ENABLE_ONEDNN_OPTS", "0")
    os.environ.setdefault("CUDA_VISIBLE_DEVICES", "-1")
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    import tensorflow as tf
    try:
        tf.config.threading.set_inter_op_parallelism_threads(1)
        tf.config.threading.set_intra_op_parallelism_threads(4)
    except RuntimeError:
        pass
    return tf

