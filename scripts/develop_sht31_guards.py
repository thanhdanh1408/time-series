"""Explicit development-only calibration on reviewed background and corruption copies."""
import csv
from dataclasses import replace
from datetime import datetime, timezone
import hashlib
import itertools
import json
from pathlib import Path
import shutil
import sqlite3

import numpy as np
from lab.sht31_guards import GuardConfig, GuardStream
from lab.sht31_models import Detector

CODE = Path(__file__).resolve().parents[1]
OUT = CODE / 'experiments/sht31_guards_dev_20261117'
SOURCE = CODE.parent / 'output/thu_nen_20261117_buoi_toi/collection/physical_samples.csv'
OLD = CODE / 'experiments/sht31_model_20261109'


def now():
    return datetime.now(timezone.utc).isoformat()


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_csv(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def metrics(truth, labels):
    truth, labels = np.asarray(truth, bool), np.asarray(labels, bool)
    tp, fp = int((truth & labels).sum()), int((~truth & labels).sum())
    fn, tn = int((truth & ~labels).sum()), int((~truth & ~labels).sum())
    return {'tp': tp, 'fp': fp, 'fn': fn, 'tn': tn,
        'precision': tp / (tp + fp) if tp + fp else None,
        'recall': tp / (tp + fn) if tp + fn else None,
        'f1': 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None}


def guard_labels(rows, config):
    stream = GuardStream(config)
    results = [stream.process(row) for row in rows]
    return {name: np.array([bool(result[name] and result[name]['label']) for result in results])
            for name in ['frozen', 'ewma']}


def main():
    OUT.mkdir(exist_ok=False)
    (OUT / 'copies').mkdir()
    (OUT / 'provenance').mkdir()
    shutil.copyfile(SOURCE, OUT / 'background.csv')
    with SOURCE.open(encoding='utf-8-sig', newline='') as handle:
        raw = list(csv.DictReader(handle))
    rows = []
    for item in raw:
        row = dict(item)
        for key in ['id', 'sequence_number', 'uptime_ms', 'sample_interval_ms']:
            row[key] = int(row[key])
        row['temperature_c'] = float(row['temperature_c'])
        rows.append(row)
    assert len(rows) == 900 and len({row['boot_id'] for row in rows}) == 1
    assert all(b['sequence_number'] == a['sequence_number'] + 1 for a, b in zip(rows, rows[1:]))
    cut = 540
    train, validation = rows[:cut], rows[cut:]
    protocol = {
        'declared_at': now(), 'role': 'development_only',
        'previously_reviewed': 'All 900 background samples and old-model outputs reviewed before this study; not an unseen test',
        'source_sha256': digest(SOURCE), 'split': {'reference_fit_samples': cut, 'validation_samples': len(validation)},
        'reference': 'Median raw temperature of first 540 samples only; fixed for the whole stream',
        'frozen_grid': {'seconds': [20, 30, 60], 'epsilon_c': [0, .01]},
        'ewma_grid': {'lambda': [.05, .1, .2], 'limit_c': [.1, .2, .3, .5], 'persistence': 3, 'warmup_samples': 10},
        'selection': 'Each branch: maximize pooled pointwise F1 on its target corruption family subject to <=1% alerts on validation background; then higher event recall, lower background alarm rate, stable grid order',
        'comparison_support': 'All methods share support from 60 seconds after validation start; no point adjustment',
        'injection_seeds': [1711, 1712, 1713],
        'stuck_durations_s': [10, 20, 40, 80],
        'drift_durations_s': [20, 60, 180], 'drift_amplitudes_c': [.2, .5, 1], 'drift_directions': [-1, 1],
        'other_cases': 'Single +/-1 C spikes and +0.5 C level shift lasting 60 s for each seed',
        'event_definition': 'Declared injection interval, one event per copy; delay measured at first actual in-event alert; misses retained',
        'point_labels': 'Only samples numerically changed by injection; unmodified values not independently certified normal',
        'dependence': 'Copies reuse one 12-minute validation background; not independent sessions or final accuracy estimates',
        'deployment': 'Independent guard service and SQLite; never edit old IF/LSTM weights, thresholds, predictions, or sensor DB',
        'future_evaluation': 'Keep later operator-logged sessions separate; physical failure detection unverified',
        'source_readings': {'first': rows[0]['id'], 'last': rows[-1]['id']},
    }
    save(OUT / 'protocol.json', protocol)
    for path in [Path(__file__), CODE / 'lab/sht31_guards.py']:
        shutil.copyfile(path, OUT / 'provenance' / path.name)
    reference = float(np.median([row['temperature_c'] for row in train]))
    base_config = GuardConfig(reference)
    x = np.array([row['temperature_c'] for row in validation])
    ticks = np.array([row['uptime_ms'] for row in validation])
    mask = ticks - ticks[0] >= 60000
    cases = [{'name': 'background', 'family': 'background', 'seed': 0, 'rows': validation,
              'truth': np.zeros(len(x), bool), 'event': np.zeros(len(x), bool), 'start': None}]
    for seed in protocol['injection_seeds']:
        rng = np.random.default_rng(seed)
        specs = [('stuck', seconds, 0., 1) for seconds in protocol['stuck_durations_s']]
        specs += [('drift', seconds, amplitude, sign) for seconds, amplitude, sign in itertools.product(
            protocol['drift_durations_s'], protocol['drift_amplitudes_c'], [-1, 1])]
        specs += [('spike', 2, 1., sign) for sign in [-1, 1]] + [('level_shift', 60, .5, 1)]
        for family, seconds, amplitude, sign in specs:
            length = int(seconds / 2)
            start = int(rng.integers(60, len(x) - length - 30))
            stop = start + length
            values = x.copy()
            if family == 'stuck':
                values[start:stop] = x[start - 1]
            elif family == 'drift':
                values[start:stop] += sign * np.linspace(amplitude / length, amplitude, length)
            else:
                values[start:stop] += sign * amplitude
            changed = np.abs(values - x) > 1e-9
            event = np.zeros(len(x), bool)
            event[start:stop] = True
            name = f'{family}_{seconds}s_{sign * amplitude:g}c_seed{seed}'
            copied = [{**row, 'temperature_c': float(value)} for row, value in zip(validation, values)]
            cases.append({'name': name, 'family': family, 'seed': seed, 'rows': copied,
                          'truth': changed, 'event': event, 'start': start})
    # Calibrate branches separately; never use future physical data to select thresholds.
    candidates = []
    chosen = {}
    for branch, configs, family in [
        ('frozen', [replace(base_config, frozen_seconds=s, frozen_epsilon_c=e)
                    for s, e in itertools.product([20, 30, 60], [0, .01])], 'stuck'),
        ('ewma', [replace(base_config, ewma_lambda=l, ewma_limit_c=k)
                  for l, k in itertools.product([.05, .1, .2], [.1, .2, .3, .5])], 'drift')]:
        ranked = []
        for order, config in enumerate(configs):
            bg = guard_labels(validation, config)[branch]
            bg_rate = float(bg[mask].mean())
            truths, labels, detected = [], [], []
            for case in cases:
                if case['family'] != family:
                    continue
                pred = guard_labels(case['rows'], config)[branch]
                truths.extend(case['truth'][mask]); labels.extend(pred[mask])
                detected.append(bool((pred & case['event'] & mask).any()))
            score = metrics(truths, labels)
            record = {'branch': branch, **config.to_dict(), 'background_alarm_fraction': bg_rate,
                'event_recall': sum(detected) / len(detected), **score, 'feasible': bg_rate <= .01}
            candidates.append(record)
            if record['feasible']:
                ranked.append(((score['f1'] or 0, record['event_recall'], -bg_rate, -order), config))
        if not ranked:
            raise RuntimeError(f'No {branch} candidate respects background alarm budget; do not silently relax it')
        chosen[branch] = max(ranked, key=lambda item: item[0])[1]
    selected = replace(chosen['frozen'], ewma_lambda=chosen['ewma'].ewma_lambda,
                       ewma_limit_c=chosen['ewma'].ewma_limit_c)
    save(OUT / 'selected_config.json', selected.to_dict())
    write_csv(OUT / 'candidate_selection.csv', candidates)
    old_lock = json.loads((OLD / 'training_lock.json').read_text(encoding='utf-8'))
    assert all(digest(OLD / rel) == sha for rel, sha in old_lock['files'].items())
    detector = Detector(OLD / 'artifacts')
    records = []
    print(json.dumps({'stage': 'configuration_selected', 'config': selected.to_dict(), 'cases': len(cases)}), flush=True)
    for case in cases:
        values = [row['temperature_c'] for row in case['rows']]
        predictions = guard_labels(case['rows'], selected)
        for method, scores in detector.batch(values).items():
            predictions[method] = np.r_[np.zeros(15, bool), scores > detector.meta['thresholds'][method]]
        predictions['if_lstm_union'] = predictions['isolation_forest'] | predictions['lstm_autoencoder']
        predictions['guards_union'] = predictions['frozen'] | predictions['ewma']
        predictions['combined_union'] = predictions['if_lstm_union'] | predictions['guards_union']
        copied = []
        for i, row in enumerate(case['rows']):
            copied.append({'source_reading_id': row['id'], 'uptime_ms': row['uptime_ms'],
                'original_temperature_c': float(x[i]), 'input_temperature_c': row['temperature_c'],
                'injected_point_label': int(case['truth'][i]), 'event_active': int(case['event'][i]),
                'common_evaluation_support': int(mask[i]), **{name: int(pred[i]) for name, pred in predictions.items()}})
        write_csv(OUT / 'copies' / f"{case['name']}.csv", copied)
        for method, pred in predictions.items():
            detected = np.flatnonzero(pred & case['event'] & mask)
            delay = float((ticks[detected[0]] - ticks[case['start']]) / 1000) if len(detected) else None
            labels = pred[mask]
            records.append({'case': case['name'], 'family': case['family'], 'seed': case['seed'], 'method': method,
                **metrics(case['truth'][mask], labels), 'scored': int(mask.sum()),
                'alarms': int(labels.sum()), 'alarm_episodes': int(np.sum(labels & ~np.r_[False, labels[:-1]])),
                'has_event': case['start'] is not None,
                'event_detected': bool(len(detected)) if case['start'] is not None else None,
                'event_delay_s': delay})
    write_csv(OUT / 'development_metrics.csv', records)
    grouped = []
    for family in sorted({item['family'] for item in records}):
        for method in predictions:
            group = [item for item in records if item['family'] == family and item['method'] == method]
            counts = {key: sum(item[key] for item in group) for key in ['tp', 'fp', 'fn', 'tn']}
            tp, fp, fn = (counts[key] for key in ['tp', 'fp', 'fn'])
            delays = [item['event_delay_s'] for item in group if item['event_delay_s'] is not None]
            grouped.append({'family': family, 'method': method, **counts,
                'precision': tp / (tp + fp) if tp + fp else None,
                'recall': tp / (tp + fn) if tp + fn else None,
                'f1': 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else None,
                'events': sum(item['has_event'] for item in group),
                'detected_events': sum(bool(item['event_detected']) for item in group),
                'missed_events': sum(item['has_event'] and not item['event_detected'] for item in group),
                'median_detected_delay_s': float(np.median(delays)) if delays else None,
                'alarms': sum(item['alarms'] for item in group), 'scored': sum(item['scored'] for item in group)})
    write_csv(OUT / 'development_summary.csv', grouped)
    frozen_files = ['protocol.json', 'background.csv', 'selected_config.json',
                    'provenance/sht31_guards.py', 'provenance/develop_sht31_guards.py']
    save(OUT / 'guard_lock.json', {'version': 'sht31-guards-dev-20261117', 'locked_at': now(),
        'role': 'development_only', 'files': {name: digest(OUT / name) for name in frozen_files},
        'algorithm_sha256': digest(CODE / 'lab/sht31_guards.py')})
    assert all(digest(OLD / rel) == sha for rel, sha in old_lock['files'].items())
    save(OUT / 'result.json', {'status': 'completed_development_only', 'finished_at': now(),
        'cases': len(cases), 'comparison_rows': len(records), 'config': selected.to_dict(),
        'old_model_artifacts_unchanged': True, 'physical_sensor_failure_accuracy': None,
        'final_unseen_evaluation': 'pending new independently logged session', 'summary': grouped})
    def percent(value):
        return '—' if value is None else f'{100 * value:.1f}%'
    lines = ['# Kết quả phát triển bộ đóng băng và EWMA', '',
        '**Đây là kết quả phát triển trên dữ liệu đã xem và dùng chọn tham số, chưa phải kiểm tra cuối.**', '',
        'Nguồn: 900 mẫu thật tối 17/11; 540 mẫu đầu chỉ để lấy mức nền, 360 mẫu sau để chọn tham số và so sánh lỗi chèn. Các bản sao dùng chung nền nên có tương quan. IF/LSTM được giữ nguyên.', '',
        f'Mức nền cố định: {reference:.3f} °C. Cửa sổ đóng băng: {selected.frozen_seconds:g} s, dung sai {selected.frozen_epsilon_c:g} °C. EWMA lambda={selected.ewma_lambda:g}, giới hạn ±{selected.ewma_limit_c:g} °C, cần 3 lần vượt liên tiếp sau warmup.', '',
        '| Dạng | Phương án | Recall điểm | F1 điểm | Đợt phát hiện / tổng | Trễ trung vị trên đợt phát hiện |',
        '|---|---|---:|---:|---:|---:|']
    for item in grouped:
        if item['family'] in ['drift', 'stuck']:
            delay = '—' if item['median_detected_delay_s'] is None else f"{item['median_detected_delay_s']:.1f} s"
            lines.append(f"| {item['family']} | {item['method']} | {percent(item['recall'])} | {percent(item['f1'])} | {item['detected_events']} / {item['events']} | {delay} |")
    lines += ['', 'Không điều chỉnh nhãn cả đoạn theo một điểm phát hiện. Độ trễ chỉ tính trên các đợt được phát hiện; đợt bỏ sót được giữ trong bảng.', '',
        'Đóng băng ngắn hơn thời gian kiểm tra có thể bị bỏ sót. EWMA phát hiện lệch nền, có thể cảnh báo cả thay đổi môi trường thật và level shift; không xác nhận riêng lỗi drift vật lý.', '',
        'Bước tiếp theo: vận hành độc lập ở cổng 8771, thu các phiên mới có nhật ký và đánh giá trước khi quyết định thay đổi cấu hình. Không dùng lại số liệu phát triển này như bằng chứng tổng quát.', '',
        'Công thức EWMA tham khảo NIST: https://www.itl.nist.gov/div898/handbook/pmc/section3/pmc324.htm']
    (OUT / 'KET_QUA_PHAT_TRIEN.md').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(json.dumps({'status': 'completed_development_only', 'out': str(OUT), 'comparison_rows': len(records)}), flush=True)


if __name__ == '__main__':
    main()
