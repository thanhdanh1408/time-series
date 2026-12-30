"""Download measured PeMS flow; chronological splits and independently seeded injections."""
import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from .common import CONFIG, ROOT, save_json, utcnow
from .workspace import assert_development

TYPES = ["positive_spike", "negative_spike", "level_shift", "drift", "stuck_at"]


def inject(values, scale, seed, kind="mixed", strength=None, fraction=None):
    """Label only actual changes; labels concern injected corruptions, not real incidents."""
    x = np.asarray(values, dtype=float)
    y = x.copy()
    labels = np.zeros(len(x), dtype=int)
    types = np.full(len(x), "none", dtype=object)
    rng = np.random.default_rng(seed)
    strength = CONFIG["injection_strength"] if strength is None else strength
    fraction = CONFIG["injection_fraction"] if fraction is None else fraction
    if not np.isfinite(scale) or scale <= 0:
        raise ValueError("Injection requires nonzero training scale")
    if kind == "baseline":
        return y, labels, types
    if kind not in TYPES + ["mixed"]:
        raise ValueError("Unknown scenario")
    kinds = TYPES if kind == "mixed" else [kind]
    # No edits in initial context; evaluate both models on the same support.
    warmup = max(CONFIG["window_candidates"])
    available = np.arange(warmup, len(x))
    budget = min(int(len(x) * fraction), len(available))
    occupied = np.zeros(len(x), bool)
    for k, typ in enumerate(kinds):
        count = budget // len(kinds) + (k < budget % len(kinds))
        if not count:
            continue
        if typ.endswith("spike"):
            pool = available[~occupied[available]]
            positions = rng.choice(pool, min(count, len(pool)), replace=False)
            sign = -1 if typ == "negative_spike" else 1
            y[positions] = np.maximum(0, x[positions] + sign * strength * scale)
            occupied[positions] = True
            types[positions] = typ
        else:
            remaining = count
            for _ in range(1000):
                if remaining <= 0:
                    break
                size = min(remaining, int(rng.integers(6, 19)))
                begin = int(rng.integers(warmup, max(warmup + 1, len(x) - size + 1)))
                end = min(begin + size, len(x))
                if occupied[begin:end].any():
                    continue
                sl = slice(begin, end)
                if typ == "level_shift":
                    y[sl] = x[sl] + strength * scale
                elif typ == "drift":
                    y[sl] = x[sl] + np.linspace(0.1, 1, end - begin) * strength * scale
                else:
                    y[sl] = x[begin - 1]
                occupied[sl] = True
                types[sl] = typ
                remaining -= end - begin
    changed = ~np.isclose(y, x, atol=1e-10, rtol=0)
    labels[changed] = 1
    types[~changed] = "none"
    return y, labels, types


def prepare(force=False):
    assert_development(ROOT)
    if (ROOT/"data/manifest.json").exists():
        raise ValueError("Data already exists; create a new experiment instead of regenerating labels")
    raw = ROOT / "data/raw/PEMS04.npz"
    if force or not raw.exists():
        print("Downloading measured PeMS04 data from ASTGNN research repository...", flush=True)
        with requests.get(CONFIG["source_url"], stream=True, timeout=(15, 120)) as r:
            r.raise_for_status()
            tmp = raw.with_suffix(".download")
            with tmp.open("wb") as f:
                for chunk in r.iter_content(1024 * 1024):
                    f.write(chunk)
            tmp.replace(raw)
    with np.load(raw, allow_pickle=False) as archive:
        data = archive["data"]
    if data.shape != (16992, 307, 3) or not np.isfinite(data).all():
        raise ValueError(f"Unexpected PeMS04 archive: {data.shape}")
    timestamps = pd.date_range(CONFIG["start_local"], periods=len(data), freq="5min").tz_convert("UTC")
    ratios=CONFIG["split_ratios"]
    if len(ratios)!=3 or any(x<=0 for x in ratios) or not np.isclose(sum(ratios),1):
        raise ValueError("split_ratios must contain three positive fractions summing to one")
    ntrain, nval = int(len(data) * ratios[0]), int(len(data) * ratios[1])
    ranges = {"train": (0, ntrain), "validation": (ntrain, ntrain + nval), "test": (ntrain + nval, len(data))}
    profiles = []
    split_rows = []
    quality = []
    # Fixed node indices chosen before model evaluation, not by test performance.
    for node in CONFIG["node_indices"]:
        name = f"pems04_node_{node:03d}"
        flow = data[:, node, 0].astype(float)
        train = flow[:ntrain]
        seg_stds = [float(np.std(train[i:i+24], ddof=1)) for i in range(0, len(train)-23, 24)]
        scale = float(np.mean(seg_stds))
        if scale <= 0:
            raise ValueError("Constant training series")
        profiles.append({"device_id": name, "node_index": node, "unit": "vehicles/5min", "injection_scale": scale,
                         "train_min": float(train.min()), "train_max": float(train.max())})
        quality.append({"device_id": name, "missing": 0, "negative": int((flow < 0).sum()),
                        "zero_values": int((flow == 0).sum()), "policy": "Zeros retained; npz has no authoritative missingness mask."})
        for split, (a, b) in ranges.items():
            frame = pd.DataFrame({"device_id": name, "timestamp": timestamps[a:b].astype(str),
                                  "value": flow[a:b], "unit": "vehicles/5min", "sample_index": np.arange(a,b)})
            frame.to_csv(ROOT/f"data/processed/{name}_{split}_base.csv", index=False)
            split_rows.append({"device_id":name, "split":split, "count":b-a,
                               "start":str(timestamps[a]),"end":str(timestamps[b-1])})
            if split == "train":
                continue
            scenarios = ["mixed"] if split == "validation" else ["baseline", "mixed"] + TYPES
            for scenario in scenarios:
                seed = (123 if split == "validation" else 2026) + node
                values, labels, kinds = inject(flow[a:b], scale, seed, scenario)
                out = frame.copy()
                out["value"] = values
                # Ground truth is stored separately, never in MQTT payload or inference input.
                out.to_csv(ROOT/f"data/processed/{name}_{split}_{scenario}.csv", index=False)
                truth = frame[["device_id","timestamp","sample_index"]].copy()
                truth["original_value"] = flow[a:b]
                truth["injected_value"] = values
                truth["y_true"] = labels
                truth["anomaly_type"] = kinds
                truth["scenario"] = scenario
                truth.to_csv(ROOT/f"data/processed/{name}_{split}_{scenario}_truth.csv", index=False)
    meta = {"prepared_at":utcnow(), "dataset":"PeMS04 / flow channel", "shape":list(data.shape),
            "source_url":CONFIG["source_url"], "raw_sha256":hashlib.sha256(raw.read_bytes()).hexdigest(),
            "raw_bytes":raw.stat().st_size, "sample_minutes":5,
            "timestamp_policy":"Regular timestamps reconstructed from published Jan 1–Feb 28 2018 ordering, fixed PST (UTC-08); node indices are not verified physical station IDs.",
            "paper43_relation":"Same underlying PeMS traffic source; public ASTGNN/ASTGCN subset, NOT verified exact subset or reproduction of paper43.",
            "ground_truth_policy":"Labels mark injected modifications only. Unmodified background is not expert-verified normal or incident-free.",
            "carb_status":"Direct CARB endpoints timed out during setup; PeMS branch of paper43 selected. No CO data substituted.",
            "split_policy":"60/20/20 chronological, shared boundaries; no crossing windows; scaler/train statistics fit on train only.",
            "injection_policy":{"scale":"mean sample std (ddof=1) of disjoint 24-point training segments", "fraction":.05,"strength":3,"validation_seed":123,"test_seed":2026,"warmup":48},
            "profiles":profiles,"splits":split_rows,"quality":quality,
            "limitations":["Preprocessed public npz has no per-record quality flags or original station timestamps.",
                            "Real traffic events in the background may be flagged; injection labels do not adjudicate these.",
                            "No hardware experiment and no original hierarchical-clustering/M-estimator reproduction."]}
    meta["experiment_id"]=ROOT.name
    meta["split_policy"]=f"Chronological fractions {ratios}; shared boundaries; no crossing windows; train-only statistics"
    meta["injection_policy"].update(fraction=CONFIG["injection_fraction"],strength=CONFIG["injection_strength"],warmup=max(CONFIG["window_candidates"]))
    save_json(ROOT/"data/manifest.json",meta)
    pd.DataFrame(split_rows).to_csv(ROOT/"reports/data_splits.csv",index=False)
    save_json(ROOT/"reports/data_quality.json",quality)
    print(f"Prepared {len(profiles)} measured series; raw SHA256 {meta['raw_sha256']}",flush=True)
    return meta


def read_series(device, split, scenario="base"):
    return pd.read_csv(ROOT/f"data/processed/{device}_{split}_{scenario}.csv")


def read_truth(device, split, scenario):
    return pd.read_csv(ROOT/f"data/processed/{device}_{split}_{scenario}_truth.csv")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(); parser.add_argument("--force",action="store_true")
    prepare(parser.parse_args().force)
