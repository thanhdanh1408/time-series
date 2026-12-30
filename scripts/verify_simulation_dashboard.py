"""Exercise all corruption scenarios through the real dashboard and MQTT backend.

Requires the optional playwright package and a local Chrome installation.
By default, read existing truth files to include every corruption on every node.
Pass --ticks 3399 to replay the entire test split for each scenario.
"""
import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import csv
import sys
import time

import requests
from playwright.sync_api import sync_playwright


def main():
    sys.stdout.reconfigure(encoding='utf-8')
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://127.0.0.1:8765')
    parser.add_argument('--ticks', type=int, default=0, help='0 selects enough samples to cover every corruption on every node')
    args = parser.parse_args()
    output = Path('verification') / ('simulation_' + datetime.now().strftime('%Y%m%d_%H%M%S'))
    output.mkdir(parents=True)
    client = requests.Session()

    def api(path):
        response = client.get(args.url + path, timeout=30)
        response.raise_for_status()
        return response.json()

    health = api('/api/health')
    assert not any(r['status'] in ('publishing', 'draining') for r in api('/api/runs'))
    evidence = {'started_at': datetime.now(timezone.utc).isoformat(), 'health': health, 'cases': []}
    scenarios = ['positive_spike', 'negative_spike', 'level_shift', 'drift', 'stuck_at', 'mixed']
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe', headless=True)
        page = browser.new_page(viewport={'width': 1440, 'height': 1000})
        errors = []
        page.on('pageerror', lambda e: errors.append(str(e)))
        page.goto(args.url)
        page.wait_for_function("document.getElementById('deviceSelect').options.length > 0 && !document.getElementById('startButton').disabled")
        for scenario in scenarios:
            ticks = args.ticks
            if not ticks:
                coverage = []
                for device in health['devices']:
                    truth_path = Path('experiments') / health['experiment_id'] / f'data/processed/{device}_test_{scenario}_truth.csv'
                    with truth_path.open(encoding='utf-8-sig', newline='') as source:
                        first = {}
                        for i, row in enumerate(csv.DictReader(source)):
                            if row['y_true'] == '1':
                                first.setdefault(row['anomaly_type'], i)
                    coverage.extend(first.values())
                ticks = max(180, max(coverage) + 100)
            page.select_option('#scenarioSelect', scenario)
            page.fill('#tickInput', str(ticks))
            page.fill('#intervalInput', '0.01')
            start = time.monotonic()
            with page.expect_response(lambda r: r.url.endswith('/api/replay') and r.request.method == 'POST') as response:
                page.click('#startButton')
            run = response.value.json()['run_id']
            case = {'scenario': scenario, 'run_id': run, 'ticks': ticks, 'first_chart_seconds': None, 'devices': {}}
            print(f'START {scenario} {run}', flush=True)
            next_log = start + 20
            while time.monotonic() - start < 900:
                page.wait_for_timeout(500)
                item = next(r for r in api('/api/runs') if r['id'] == run)
                view = page.evaluate("({run:currentRun,signature:lastSignature,points:document.getElementById('flowChart').data?.[0]?.x?.length||0,message:document.getElementById('controlMessage').textContent})")
                # Clear the previous run's chart before counting new rendering.
                if case['first_chart_seconds'] is None and view['signature'].startswith(run + '|') and 0 < view['points'] < ticks:
                    case['first_chart_seconds'] = round(time.monotonic() - start, 3)
                    page.locator('.chart-panel').screenshot(path=str(output / f'{scenario}_live.png'))
                if time.monotonic() >= next_log:
                    print(f"PROGRESS {scenario} {item['status']} stored={item['stored']} published={item['published']} points={view['points']} message={view['message']}", flush=True)
                    next_log += 20
                if item['status'] in ('complete', 'error', 'stopped'):
                    break
            case['seconds'] = round(time.monotonic() - start, 3)
            case['run'] = item
            case['evaluation'] = api('/api/evaluate/' + run)
            for device in health['devices']:
                page.select_option('#deviceSelect', device)
                page.wait_for_function("n => document.getElementById('flowChart').data?.[0]?.x?.length === n", arg=ticks, timeout=15000)
                # Wait for the selected node's refresh even when the point counts match.
                page.wait_for_function('!busy', timeout=15000)
                rows = api(f'/api/series?run_id={run}&device_id={device}&limit=3399')
                samples = {r['id']: r for r in rows}
                expected = [r['value'] for r in samples.values()]
                page.wait_for_function("expected => JSON.stringify(document.getElementById('flowChart').data?.[0]?.y) === JSON.stringify(expected)", arg=expected, timeout=15000)
                labels = Counter(r['anomaly_type'] for r in samples.values() if r['y_true'] == 1)
                chart = page.evaluate("({flow:document.getElementById('flowChart').data[0].x.length,score:document.getElementById('scoreChart').data.length,markers:document.getElementById('flowChart').querySelectorAll('.scatterlayer .point').length})")
                case['devices'][device] = {'samples': len(samples), 'labels': dict(labels), 'chart': chart}
                page.locator('.chart-panel').screenshot(path=str(output / f'{scenario}_{device}.png'))
            case['checks'] = {
                'complete': item['status'] == 'complete',
                'all_readings': item['stored'] == ticks * len(health['devices']),
                'no_errors': item['errors'] == 0 and item['pending'] == 0,
                'all_models': len(case['evaluation']['metrics']) == 2 * len(health['devices']),
                'parity': all(m['offline_label_agreement'] == 1 and m['max_score_difference'] < 1e-5 for m in case['evaluation']['metrics']),
                'live_chart': case['first_chart_seconds'] is not None,
                'all_charts': all(d['chart']['flow'] == ticks and d['chart']['score'] == 2 for d in case['devices'].values()),
                'label_coverage': all(set(d['labels']) == (set(scenarios[:-1]) if scenario == 'mixed' else {scenario}) for d in case['devices'].values()),
            }
            evidence['cases'].append(case)
            evidence['browser_errors'] = errors
            evidence['all_passed'] = all(all(c['checks'].values()) for c in evidence['cases']) and not errors
            (output / 'results.json').write_text(json.dumps(evidence, indent=2, ensure_ascii=False), encoding='utf-8')
            print(f"DONE {scenario} {case['seconds']}s first_chart={case['first_chart_seconds']} checks={case['checks']}", flush=True)
            page.wait_for_function("!document.getElementById('startButton').disabled", timeout=15000)
        browser.close()
    print(str(output), flush=True)
    assert evidence['all_passed'], 'See results.json'


if __name__ == '__main__':
    main()
