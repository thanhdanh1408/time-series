import json

import numpy as np
import pytest

from lab import workspace
from lab.models import ae_scores


@pytest.fixture
def isolated(tmp_path, monkeypatch):
    monkeypatch.setattr(workspace, "CODE_ROOT", tmp_path)
    source = tmp_path / "original"
    (source / "data/raw").mkdir(parents=True)
    (source / "data/processed").mkdir()
    (source / "artifacts").mkdir()
    (source / "reports").mkdir()
    (source / "data/manifest.json").write_text('{}')
    (source / "data/raw/PEMS04.npz").write_bytes(b"raw")
    (source / "artifacts/model.bin").write_bytes(b"model")
    (source / "reports/live_verification.json").write_text('{"old":true}')
    (source / "config.json").write_text('{"seed":42}')
    workspace.snapshot_baseline(source, "reference")
    return tmp_path


@pytest.mark.parametrize("identifier", ["../old", "D:/old", "a/b", "..", "CON"])
def test_experiment_ids_cannot_escape_project(identifier):
    with pytest.raises(ValueError):
        workspace.checked_directory("experiments", identifier)


def test_snapshot_tamper_is_detected_before_create(isolated):
    (isolated / "snapshots/reference/artifacts/model.bin").write_bytes(b"changed")
    with pytest.raises(ValueError, match="checksum"):
        workspace.create_experiment("new", snapshot="reference")
    assert not (isolated / "experiments/new").exists()


def test_fresh_experiment_cannot_inherit_models_or_live_history(isolated):
    root = workspace.create_experiment("development", snapshot="reference")
    assert (root / "data/raw/PEMS04.npz").read_bytes() == b"raw"
    assert not (root / "data/manifest.json").exists()
    assert not list((root / "artifacts").iterdir())
    assert not list((root / "runtime").iterdir())
    with pytest.raises(FileExistsError):
        workspace.create_experiment("development", snapshot="reference")


def test_replay_copy_preserves_offline_provenance_and_blocks_training(isolated):
    root = workspace.create_experiment("replay", snapshot="reference", replay=True)
    assert (root / "reports/live_verification.inherited.json").exists()
    assert not (root / "reports/live_verification.json").exists()
    with pytest.raises(ValueError, match="Imported"):
        workspace.assert_development(root)
    record = json.loads((root / "experiment.json").read_text())
    assert record["kind"] == "imported_baseline"
    assert record["evaluation_role"] == "exploratory_existing_test"


def test_evaluation_lock_detects_config_change(isolated):
    root = workspace.create_experiment("development", snapshot="reference")
    (root / "data/manifest.json").write_text('{}')
    workspace.seal_training(root)
    workspace.verify_training_lock(root)
    (root / "config.json").write_text('{"seed":43}')
    with pytest.raises(ValueError, match="changed after training lock"):
        workspace.verify_training_lock(root)


def test_last_point_score_changes_support_without_future_observations():
    class Tensor:
        def __init__(self, value): self.value = value
        def numpy(self): return self.value
    class ZeroReconstruction:
        def __call__(self, value, training=False): return Tensor(np.zeros_like(value))
    model = ZeroReconstruction()
    sequence = np.array([[[3.], [0.]], [[0.], [3.]]])
    np.testing.assert_allclose(ae_scores(model, sequence), [4.5, 4.5])
    np.testing.assert_allclose(ae_scores(model, sequence, mode="last_point_mse"), [0., 9.])
    with pytest.raises(ValueError):
        ae_scores(model, sequence, mode="unknown")
