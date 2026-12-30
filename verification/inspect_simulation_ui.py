import json
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe', headless=True)
    page = browser.new_page(viewport={"width": 1440, "height": 1000})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.goto('http://127.0.0.1:8765')
    page.wait_for_timeout(5000)
    print(json.dumps(page.evaluate('''() => ({
      plotly: typeof Plotly, flow: document.getElementById('flowChart').data?.length,
      points: document.getElementById('flowChart').data?.[0]?.x?.length,
      message: document.getElementById('controlMessage').textContent,
      stored: document.getElementById('stored').textContent,
      series: performance.getEntriesByType('resource').filter(x=>x.name.includes('/api/series')).map(x=>({url:x.name,ms:x.duration}))
    })'''), ensure_ascii=False))
    print('ERRORS', errors)
    page.screenshot(path=str(ROOT / 'simulation_before.png'), full_page=True)
    browser.close()
