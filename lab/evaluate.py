"""Explicit, one-time test scoring after a validation-only training lock."""
import numpy as np
import pandas as pd

from .common import ROOT, load_json, save_json, utcnow
from .data import TYPES, read_series, read_truth
from .models import Detector, ae_scores, if_features, metrics, windows
from .workspace import assert_development, set_state, verify_training_lock


def evaluate():
    record = assert_development(ROOT)
    if record["state"] != "trained_validation":
        raise ValueError("Test evaluation requires a completed validation-only training experiment")
    verify_training_lock(ROOT)
    if (ROOT / "reports/test_metrics.csv").exists():
        raise ValueError("Test results already exist; do not overwrite evidence")
    set_state(ROOT, "test_evaluating")
    manifest = load_json(ROOT / "data/manifest.json")
    results = []
    for profile in manifest["profiles"]:
        device = profile["device_id"]
        detector = Detector(device)
        common = detector.meta["common_warmup"]
        for scenario in ["baseline", "mixed"] + TYPES:
            frame = read_series(device, "test", scenario)
            truth = read_truth(device, "test", scenario)
            if not frame.timestamp.equals(truth.timestamp):
                raise ValueError("Truth timestamps do not match the test input")
            scaled = detector.scaler.transform(frame.value.to_numpy().reshape(-1, 1))[:, 0]
            output = frame.copy()
            output["y_true"] = truth.y_true
            output["anomaly_type"] = truth.anomaly_type
            for model in ["isolation_forest", "lstm_autoencoder"]:
                config = detector.meta[model]
                sequence = windows(scaled, config["window"])
                scores = (-detector.forest.score_samples(if_features(sequence)) if model == "isolation_forest"
                          else ae_scores(detector.autoencoder, sequence, mode=config.get("score_mode", "window_mse")))
                full = np.full(len(frame), np.nan)
                full[config["window"] - 1:] = scores
                prediction = full[common:] > config["threshold"]
                output[model + "_score"] = full
                output[model + "_label"] = np.where(np.arange(len(frame)) >= common,
                                                     full > config["threshold"], np.nan)
                results.append({"device_id": device, "scenario": scenario, "model": model,
                                "window": config["window"], "threshold": config["threshold"],
                                "excluded_warmup": common, "alarm_rate": float(prediction.mean()),
                                **metrics(truth.y_true.to_numpy()[common:], prediction)})
            output.to_csv(ROOT / f"reports/{device}_test_{scenario}_predictions.csv", index=False)
    frame = pd.DataFrame(results)
    frame.to_csv(ROOT / "reports/test_metrics.csv", index=False)
    grouped = frame.groupby(["scenario", "model"])[["tp", "fp", "fn", "tn"]].sum().reset_index()
    for name, numerator, denominator in [
        ("precision", grouped.tp, grouped.tp + grouped.fp),
        ("recall", grouped.tp, grouped.tp + grouped.fn),
        ("f1", 2 * grouped.tp, 2 * grouped.tp + grouped.fp + grouped.fn),
    ]:
        grouped[name] = (numerator / denominator.replace(0, np.nan)).fillna(0)
    grouped.to_csv(ROOT / "reports/micro_metrics.csv", index=False)
    save_json(ROOT / "reports/evaluation.json", {
        "evaluated_at": utcnow(), "experiment_id": record["id"],
        "evaluation_role": record["evaluation_role"], "selection": "validation_only",
        "interpretation": "Injected corruptions; existing previously observed PeMS04 test, not independent confirmation",
    })
    from .report import generate
    generate()
    set_state(ROOT, "evaluated")
    print(f"Test evaluation saved to {ROOT / 'reports'}", flush=True)


if __name__ == "__main__":
    evaluate()
