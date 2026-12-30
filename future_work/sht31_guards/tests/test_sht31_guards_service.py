from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import time

from fastapi.testclient import TestClient
import pytest
from lab.sht31_guards import GuardConfig, GuardStream
from lab.sht31_guards_service import CODE, create_app, load_config


def setup(tmp_path):
    folder = tmp_path / 'guards'
    folder.mkdir()
    config = GuardConfig(30, frozen_seconds=4, ewma_warmup_samples=2, device_id='fixture')
    path = folder / 'selected_config.json'
    path.write_text(json.dumps(config.to_dict()), encoding='utf-8')
    lock = {'version': 'pytest-fixture', 'role': 'software_test',
        'files': {'selected_config.json': hashlib.sha256(path.read_bytes()).hexdigest()},
        'algorithm_sha256': hashlib.sha256((CODE / 'lab/sht31_guards.py').read_bytes()).hexdigest()}
    (folder / 'guard_lock.json').write_text(json.dumps(lock), encoding='utf-8')
    data = tmp_path / 'physical_fixture.sqlite3'
    with sqlite3.connect(data) as db:
        db.execute('''CREATE TABLE hardware_readings(id INTEGER PRIMARY KEY, device_id TEXT,
            boot_id TEXT, sequence_number INTEGER, uptime_ms INTEGER, sample_interval_ms INTEGER,
            temperature_c REAL, received_at TEXT, sensor_status TEXT)''')
    return folder, data, config


def insert(data, seq, temperature=30):
    row = {'id': seq, 'device_id': 'fixture', 'boot_id': 'a', 'sequence_number': seq,
        'uptime_ms': seq * 2000, 'sample_interval_ms': 2000, 'temperature_c': temperature,
        'received_at': datetime.now(timezone.utc).isoformat(), 'sensor_status': 'ok'}
    with sqlite3.connect(data) as db:
        db.execute('INSERT INTO hardware_readings VALUES(?,?,?,?,?,?,?,?,?)', tuple(row.values()))
    return row


def wait(api, count):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        health = api.get('/api/guards/health').json()
        assert health['status'] != 'error', health
        if health['processed'] == count and health['status'] == 'ready':
            return health
        time.sleep(.02)
    raise AssertionError(health)


def test_activation_scores_only_future_source_and_exports_original_ids(tmp_path):
    folder, data, _ = setup(tmp_path)
    insert(data, 1)
    with TestClient(create_app(folder, data)) as api:
        wait(api, 0)
        assert api.get('/api/guards/export').status_code == 404
        for seq in range(2, 8):
            insert(data, seq)
        health = wait(api, 6)
        assert health['activation']['after_reading_id'] == 1
        assert health['latest']['reading_id'] == 7
        assert health['latest']['guards']['frozen']['label'] == 1
        assert health['source_fresh'] is True
        assert 'Nghi đóng băng' in api.get('/').text
        exported = api.get('/api/guards/export')
        assert exported.status_code == 200
        assert len(exported.text.lstrip('\ufeff').splitlines()) == 7
        assert [row['reading_id'] for row in api.get('/api/guards/predictions').json()] == list(range(7, 1, -1))
    with sqlite3.connect(data) as db:
        assert db.execute('SELECT count(*) FROM hardware_readings').fetchone()[0] == 7
        assert db.execute("SELECT count(*) FROM sqlite_master WHERE type='table'").fetchone()[0] == 1


def test_service_restart_replays_exact_ewma_state_without_overwriting_predictions(tmp_path):
    folder, data, config = setup(tmp_path)
    offline = GuardStream(config)
    with TestClient(create_app(folder, data)) as api:
        wait(api, 0)
        for seq in range(1, 21):
            offline.process(insert(data, seq, 30 + seq * .02))
        wait(api, 20)
        before = api.get('/api/guards/predictions').json()
    with TestClient(create_app(folder, data)) as api:
        wait(api, 20)
        assert api.get('/api/guards/predictions').json() == before
        expected = offline.process(insert(data, 21, 30.42))
        assert wait(api, 21)['latest']['guards'] == expected


def test_configuration_tampering_is_rejected(tmp_path):
    folder, _, _ = setup(tmp_path)
    (folder / 'selected_config.json').write_text('{}', encoding='utf-8')
    with pytest.raises(ValueError, match='lock mismatch'):
        load_config(folder)


def test_stale_measurement_is_never_reported_as_fresh(tmp_path):
    folder, data, _ = setup(tmp_path)
    with TestClient(create_app(folder, data)) as api:
        wait(api, 0)
        insert(data, 1)
        with sqlite3.connect(data) as db:
            db.execute("UPDATE hardware_readings SET received_at='2026-01-01T00:00:00+00:00'")
        health = wait(api, 1)
        assert health['source_fresh'] is False
        assert health['latest_age_s'] > 10
