"""Regression checks for dashboard initialization and Plotly lifecycle."""
import json
from pathlib import Path
from playwright.sync_api import sync_playwright

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe', headless=True)
    page = browser.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.route('**/api/experiments', lambda route: route.fulfill(status=503, content_type='application/json', body='{"detail":"offline metrics unavailable"}'))
    page.goto('http://127.0.0.1:8765')
    page.wait_for_function("document.getElementById('flowChart').data?.[0]?.x?.length > 0 && document.getElementById('comparisonScope').textContent.includes('offline metrics unavailable')")
    first = page.locator('#clock').inner_text()
    page.wait_for_function("t => document.getElementById('clock').textContent !== t", arg=first)
    page.evaluate('''async () => {
      while (busy) await new Promise(resolve => setTimeout(resolve, 10));
      busy = true;
      const rows = await api(`/api/series?run_id=${currentRun}&device_id=${$('deviceSelect').value}&limit=3399`);
      await drawSeries([]);
      if ($('flowChart')._fullLayout) throw new Error('Previous Plotly state was not purged');
      await drawSeries(rows);
      if (!$('flowChart').data[0].x.length || $('scoreChart').data.length !== 2) throw new Error('Charts did not recover');
      busy = false;
    }''')
    page.locator('.chart-panel').screenshot(path='verification/simulation_recovery.png')
    result = {'offline_metrics_failure_keeps_live_chart': True, 'polling_continues': True, 'empty_then_nonempty_renders': True, 'browser_errors': errors}
    reports = sorted(Path('verification').glob('simulation_*/results.json'))
    if reports:
        evidence = json.loads(reports[-1].read_text(encoding='utf-8'))
        exact = []
        for case in evidence['cases']:
            page.wait_for_function('!busy')
            page.select_option('#runSelect', case['run_id'])
            for device in evidence['health']['devices']:
                page.wait_for_function('!busy')
                page.select_option('#deviceSelect', device)
                rows = page.request.get(f"http://127.0.0.1:8765/api/series?run_id={case['run_id']}&device_id={device}&limit=3399").json()
                expected = [row['value'] for row in {r['id']: r for r in rows}.values()]
                page.wait_for_function("values => JSON.stringify(document.getElementById('flowChart').data?.[0]?.y) === JSON.stringify(values)", arg=expected, timeout=15000)
                exact.append({'scenario': case['scenario'], 'device': device, 'points': len(expected), 'exact_values_match': True})
                page.locator('.chart-panel').screenshot(path=str(reports[-1].parent / f"{case['scenario']}_{device}.png"))
        result['exact_chart_checks'] = exact
    Path('verification/simulation_recovery.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(result)
    assert not errors
    browser.close()
