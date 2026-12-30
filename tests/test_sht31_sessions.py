from datetime import datetime, timedelta, timezone
import json

from lab.sht31_inference import MODELS, PHASES, evaluate_session, group_sessions


def stamp(seconds):
    return (datetime(2026, 1, 1, tzinfo=timezone.utc) + timedelta(seconds=seconds)).isoformat()


def events():
    return [dict(at=stamp(60*i), kind=phase) for i, phase in enumerate(PHASES)]


def test_sessions():
    assert group_sessions([]) == []
    sequence = events()
    complete, partial, active = group_sessions(
        [dict(kind=PHASES[0], at=stamp(-1)), *sequence,
         dict(kind=PHASES[0], at=stamp(200)), dict(kind='finish', at=stamp(220)),
         dict(kind=PHASES[0], at=stamp(300))]
    )
    assert complete['events'] == sequence
    assert partial['status'] == 'complete'
    assert active['status'] == 'active'
    assert not evaluate_session(partial, [])['metrics']


def test_session_evaluation():
    session = group_sessions(events())[0]
    rows = [dict(received_at=stamp(t), state='ok', models_json=json.dumps({
        MODELS[0]: {'label': int(t >= 60)}, MODELS[1]: {'label': 0}
    })) for t in (4, 5, 55, 65, 115, 130)]
    assert not evaluate_session(session, rows[:2])['metrics']
    result = evaluate_session(session, rows)
    assert result['scored'] == 2
    assert result['metrics'][MODELS[0]]['f1'] == 1
    assert result['metrics'][MODELS[1]]['fn'] == 1


def test_legacy_sessions_are_read_only(tmp_path):
    from fastapi.testclient import TestClient
    from lab.sht31_inference import create_app, Worker

    app = create_app(tmp_path)
    worker = Worker(tmp_path)
    app.state.worker = worker
    api = TestClient(app)
    endpoint = '/api/model/sessions'
    journal = '/api/model/journal'

    try:
        path = tmp_path / 'operator_journal.jsonl'
        content = ''.join(json.dumps(event) + '\n' for event in events())
        path.write_text(content, encoding='utf8')
        assert api.post(journal, json={'kind': PHASES[0]}).status_code == 405
        assert api.delete(endpoint+'/1').status_code == 405
        assert api.get(endpoint+'/1').json()['status'] == 'complete'
        assert path.read_text(encoding='utf8') == content
    finally:
        api.close()
        worker.db.close()


def test_predictions_csv_filters_device_and_boot(tmp_path):
    import csv
    from fastapi.testclient import TestClient
    from lab.sht31_inference import create_app, Worker, session_predictions

    app = create_app(tmp_path)
    worker = Worker(tmp_path)
    app.state.worker = worker
    model = {MODELS[0]: {"label": 1, "score": 0.7, "threshold": 0.5}}
    try:
        for device, boot in [("a", "b"), ("a", "c"), ("d", "b")]:
            worker.db.execute("INSERT INTO predictions(device_id,boot_id,models_json) VALUES(?,?,?)",
                              (device, boot, json.dumps(model)))
        predictions = session_predictions(worker, "a", "b")
        assert len(predictions) == 1
        assert next(iter(predictions.values()))["isolation_forest_score"] == 0.7
        api = TestClient(app)
        url = "/api/model/export"
        assert api.get(url+"?device_id=a").status_code == 422
        result = api.get(url+"?device_id=a&boot_id=b")
        rows = list(csv.DictReader(result.content.decode("utf-8-sig").splitlines()))
        assert [(r["device_id"], r["boot_id"]) for r in rows] == [("a", "b")]
        assert rows[0]["isolation_forest_threshold"] == "0.5"
        assert len(api.get(url).text.splitlines()) == 4
    finally:
        worker.db.close()


def test_model_comparison_uses_labels_within_same_boot(tmp_path):
    from fastapi.testclient import TestClient
    from lab.sht31_inference import create_app, Worker

    (tmp_path / 'operator_journal.jsonl').write_text(
        ''.join(json.dumps(event)+'\n' for event in events()), encoding='utf8')
    worker = Worker(tmp_path)
    app = create_app(tmp_path)
    app.state.worker = worker
    try:
        for boot in ('one', 'two'):
            for t in (0, 10, 70, 180):
                payload = json.dumps({name: {'label': int(t == 70)} for name in MODELS})
                worker.db.execute('INSERT INTO predictions(device_id,boot_id,received_at,state,models_json) VALUES(?,?,?,?,?)',
                                  ('sensor', boot, stamp(t), 'ok', payload))
        api = TestClient(app)
        url = '/api/model/comparison'
        assert len(api.get(url).json()['evaluations']) == 2
        result = api.get(url+'?device_id=sensor&boot_id=one').json()['evaluations']
        assert len(result) == 1 and result[0]['scored'] == 2
        assert result[0]['metrics'][MODELS[0]]['f1'] == 1
        assert api.get(url+'?device_id=sensor&boot_id=missing').json()['evaluations'] == []
        assert api.get(url+'?device_id=sensor').status_code == 422
    finally:
        worker.db.close()
