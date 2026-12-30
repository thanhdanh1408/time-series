"""Read-only confirmation of real ESP32 telemetry after firmware repair."""
import json
from pathlib import Path
import sqlite3
import time

import requests
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent
BASE = 'http://127.0.0.1:8765'


def health():
    response = requests.get(BASE + '/hardware/api/hardware/health', timeout=10)
    response.raise_for_status()
    return response.json()


first = health()
time.sleep(4)
last = health()
assert first['device_connected'] and last['device_connected']
assert last['stored'] > first['stored']
assert last['latest']['sequence_number'] > first['latest']['sequence_number']
assert last['latest']['sensor_status'] == 'ok'
assert last['latest']['firmware_version'] == 'sht31-mqtt-v1.2.2-i2c-recovery'
database = Path(last['database']).resolve()
with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as connection:
    row = connection.execute('SELECT temperature_c,humidity_pct,sensor_status FROM hardware_readings WHERE id=?', (last['latest']['id'],)).fetchone()
assert row == (last['latest']['temperature_c'], last['latest']['humidity_pct'], 'ok')
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path='C:/Program Files/Google/Chrome/Application/chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 1440, 'height': 1000})
    page.goto(BASE + '/hardware/')
    page.wait_for_function("document.getElementById('status')?.textContent.includes('Đã kết nối ESP32 + SHT31')", timeout=15000)
    status = page.locator('#status').inner_text()
    page.screenshot(path=str(ROOT / 'dashboard_connected.png'))
    browser.close()
result = {'before': first, 'after': last, 'continuous_real_telemetry': True, 'database_matches_api': True, 'dashboard_status': status}
(ROOT / 'result.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
print(json.dumps({'continuous_real_telemetry': True, 'database_matches_api': True, 'stored': last['stored'], 'latest': last['latest']}, ensure_ascii=True))
