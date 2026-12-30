"""Recount saved development metrics and verify new live predictions against raw input."""
from contextlib import closing
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import urllib.request

from lab.sht31_guards import GuardStream
from lab.sht31_guards_service import load_config

CODE = Path(__file__).resolve().parents[1]
OUT = CODE / 'experiments/sht31_guards_dev_20261117'
DATA = CODE / 'experiments/sht31_live/sht31.sqlite3'


def read_csv(path):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def get(path):
    with urllib.request.urlopen('http://127.0.0.1:8771' + path, timeout=5) as response:
        return response.read()


def main():
    config, lock = load_config(OUT)
    metrics = read_csv(OUT / 'development_metrics.csv')
    checked = 0
    for item in metrics:
        rows = read_csv(OUT / 'copies' / (item['case'] + '.csv'))
        eligible = [row for row in rows if row['common_evaluation_support'] == '1']
        truth = [row['injected_point_label'] == '1' for row in eligible]
        labels = [row[item['method']] == '1' for row in eligible]
        tp = sum(a and b for a, b in zip(truth, labels))
        fp = sum(not a and b for a, b in zip(truth, labels))
        fn = sum(a and not b for a, b in zip(truth, labels))
        tn = sum(not a and not b for a, b in zip(truth, labels))
        for name, expected in [('tp', tp), ('fp', fp), ('fn', fn), ('tn', tn)]:
            assert int(item[name]) == expected, (item['case'], item['method'], name)
        for name, expected in [
            ('precision', tp / (tp + fp) if tp + fp else None),
            ('recall', tp / (tp + fn) if tp + fn else None),
            ('f1', 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None)]:
            assert item[name] == '' if expected is None else abs(float(item[name]) - expected) < 1e-12
        event = [row for row in eligible if row['event_active'] == '1']
        if event:
            alarms = [row for row in event if row[item['method']] == '1']
            assert (item['event_detected'] == 'True') == bool(alarms)
            if alarms:
                delay = (int(alarms[0]['uptime_ms']) - int(event[0]['uptime_ms'])) / 1000
                assert abs(float(item['event_delay_s']) - delay) < 1e-12
            else:
                assert item['event_delay_s'] == ''
        checked += 1
    old = CODE / 'experiments/sht31_model_20261109'
    old_lock = json.loads((old / 'training_lock.json').read_text(encoding='utf-8'))
    assert all(hashlib.sha256((old / name).read_bytes()).hexdigest() == sha for name, sha in old_lock['files'].items())
    original = read_csv(OUT / 'background.csv')
    with closing(sqlite3.connect(DATA.resolve().as_uri() + '?mode=ro', uri=True)) as source:
        source.row_factory = sqlite3.Row
        stored = {row['id']: dict(row) for row in source.execute('SELECT * FROM hardware_readings WHERE id BETWEEN ? AND ?',
                  (int(original[0]['id']), int(original[-1]['id'])))}
    for row in original:
        for key, value in row.items():
            actual = stored[int(row['id'])][key]
            assert (float(value) == actual if isinstance(actual, (int, float)) else value == (actual or '')), (row['id'], key)
    exported = get('/api/guards/export')
    (OUT / 'live_export_verification.csv').write_bytes(exported)
    live = list(csv.DictReader(io.StringIO(exported.decode('utf-8-sig'))))
    assert len(live) >= 15, 'Need enough real future readings to finish both warmups'
    activation = json.loads((OUT / 'live/activation.json').read_text(encoding='utf-8'))
    with closing(sqlite3.connect(DATA.resolve().as_uri() + '?mode=ro', uri=True)) as source:
        source.row_factory = sqlite3.Row
        physical = [dict(row) for row in source.execute('SELECT * FROM hardware_readings WHERE id>? AND id<=? ORDER BY id',
                    (activation['after_reading_id'], int(live[-1]['reading_id'])))]
    assert [int(row['reading_id']) for row in live] == [row['id'] for row in physical]
    stream = GuardStream(config)
    for row, pred in zip(physical, live):
        assert json.loads(pred['guard_json']) == stream.process(row), row['id']
    api_rows = json.loads(get('/api/guards/predictions?limit=10000'))
    mapping = {row['reading_id']: row for row in api_rows}
    for pred in live:
        assert mapping[int(pred['reading_id'])]['guards'] == json.loads(pred['guard_json'])
    html = get('/').decode('utf-8')
    javascript = html.split('<script>', 1)[1].split('</script>', 1)[0]
    js_file = CODE.parent / 'tmp/verify_sht31_guards_ui.js'
    js_file.write_text(javascript, encoding='utf-8')
    subprocess.run(['node', '--check', str(js_file)], check=True)
    # A fixed-config diagnostic on an already observed, different old session.
    # Includes the hand intervention; its alert fraction is NOT a false-positive rate.
    old_background = CODE.parent / 'output/kiem_tra_ESP32_SHT31/soak_20261109_2120/physical_samples.csv'
    old_rows = read_csv(old_background)
    stream = GuardStream(config)
    retrospective = {name: {'scored': 0, 'alarms': 0} for name in ['frozen', 'ewma']}
    for row in old_rows:
        for key in ['id', 'sequence_number', 'uptime_ms', 'sample_interval_ms']:
            row[key] = int(row[key])
        row['temperature_c'] = float(row['temperature_c']) if row['temperature_c'] else None
        output = stream.process(row)
        for name in retrospective:
            branch = output[name]
            if branch and branch['label'] is not None:
                retrospective[name]['scored'] += 1
                retrospective[name]['alarms'] += branch['label']
    for values in retrospective.values():
        values['observed_alarm_fraction'] = values['alarms'] / values['scored'] if values['scored'] else None
    report = {'verified_at': datetime.now(timezone.utc).isoformat(), 'status': 'passed',
        'development_metric_rows_recounted': checked, 'original_physical_rows_unchanged': len(original),
        'old_model_locked_files_unchanged': len(old_lock['files']), 'live_predictions_recomputed': len(live),
        'live_api_csv_values_match': True, 'ui_javascript_syntax': 'passed',
        'visual_ui_verification': 'not performed: Windows native pipe and browser access host unavailable',
        'retrospective_old_session': {'role': 'Previously observed diagnostic, no threshold adjustment',
            'samples': len(old_rows), 'includes_operator_intervention': True, 'results': retrospective,
            'interpretation': 'Fixed reference from tonight may alert on other valid environments; not physical FPR or final generalization accuracy'},
        'calibration_role': lock['role'], 'physical_fault_accuracy': None}
    (OUT / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    main()
