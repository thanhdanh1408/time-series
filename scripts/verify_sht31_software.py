"""Exercise a separate temporary MQTT/API/browser instance using explicit software fixtures."""
import csv
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

CODE = Path(__file__).resolve().parents[1]
WORK = CODE.parent
sys.path.insert(0, str(WORK / 'tmp' / 'wiring3d_tools'))
import paho.mqtt.client as mqtt
from playwright.sync_api import sync_playwright


def free_port():
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


def main():
    folder = Path(tempfile.mkdtemp(prefix='sht31_browser_', dir=WORK / 'tmp'))
    api_port, mqtt_port = free_port(), free_port()
    while api_port == mqtt_port:
        mqtt_port = free_port()
    url = f'http://127.0.0.1:{api_port}'
    startup = None
    if os.name == 'nt':
        startup = subprocess.STARTUPINFO()
        startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startup.wShowWindow = subprocess.SW_HIDE
    out = (folder / 'server.log').open('wb')
    child = subprocess.Popen([sys.executable, '-m', 'lab.hardware_live', '--data-dir', str(folder),
        '--broker-bind', '127.0.0.1', '--api-port', str(api_port), '--mqtt-port', str(mqtt_port)],
        cwd=CODE, stdin=subprocess.DEVNULL, stdout=out, stderr=out, startupinfo=startup)
    client = None
    try:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            if child.poll() is not None:
                raise RuntimeError((folder / 'server.log').read_text(errors='replace'))
            try:
                with urllib.request.urlopen(url + '/api/hardware/health', timeout=1) as response:
                    health = json.load(response)
                if health['status'] == 'ready':
                    break
            except OSError:
                pass
            time.sleep(.1)
        else:
            raise RuntimeError('Temporary server readiness timeout')
        assert health['stored'] == 0
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id='sht31-browser-fixture')
        connected = threading.Event()
        client.on_connect = lambda *args: connected.set()
        client.connect('127.0.0.1', mqtt_port, 20); client.loop_start()
        assert connected.wait(3)
        boot = 'aaaaaaaa11111111'; device = 'esp32_sht31_software_test'
        for seq in range(1, 7):
            payload = {'schema_version':'sht31.v1', 'source':'esp32_sht31', 'device_id':device,
                'boot_id':boot, 'message_id':f'{device}:{boot}:{seq}', 'sequence_number':seq,
                'uptime_ms':seq*2000,
                'timestamp':(datetime.now(timezone.utc)-timedelta(seconds=14-seq*2)).isoformat(),
                'time_quality':'ntp', 'measurements':{'temperature_c':27+seq/10,'humidity_pct':60+seq},
                'units':{'temperature_c':'degC','humidity_pct':'%RH'}, 'sensor_status':'ok',
                'sample_interval_ms':2000, 'wifi_rssi_dbm':-50, 'firmware_version':'software-test-only'}
            info = client.publish(f'iot/{device}/telemetry', json.dumps(payload), qos=1)
            info.wait_for_publish(timeout=3); assert info.is_published()
        errors = []
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
            page = browser.new_page(viewport={'width':1366,'height':1000})
            page.on('pageerror', lambda error: errors.append(str(error)))
            page.goto(url)
            page.wait_for_function("document.getElementById('stored').textContent === '6'")
            page.wait_for_function("document.querySelectorAll('#rows tr').length === 6")
            assert '27.60' in page.locator('#temperature').inner_text()
            assert '66.00' in page.locator('#humidity').inner_text()
            assert 'NTP' in page.locator('#clockQuality').inner_text()
            assert 'Thu số đo gốc' in page.locator('.badge').inner_text()
            assert 'Đã kết nối ESP32 + SHT31' in page.locator('#status').inner_text()
            assert 'connected' in (page.locator('#status').get_attribute('class') or '').split()
            with page.expect_download() as download:
                page.locator('#export').click()
            export = folder / 'software_test_export.csv'
            download.value.save_as(export)
            with export.open(encoding='utf-8-sig') as f:
                exported = list(csv.DictReader(f))
            assert len(exported) == 6 and all(r['device_id'] == device for r in exported)
            page.screenshot(path=str(folder / 'dashboard_software_test.png'), full_page=True)
            page.set_viewport_size({'width':390,'height':844})
            page.wait_for_timeout(200)
            assert page.evaluate('document.documentElement.scrollWidth <= innerWidth')
            assert not errors, errors
            browser.close()
        result = {'result':'passed', 'data_origin':'explicit software fixture, not ESP32 measurements',
            'test_database':str(folder / 'sht31.sqlite3'), 'production_database_touched':False,
            'checks':['temporary broker QoS1','SQLite -> API','temperature/humidity cards','NTP display',
                      'six rows in browser','CSV download and count','mobile width','no page errors'],
            'page_errors':errors, 'firmware_wifi_end_to_end':'not yet run on physical ESP32'}
        output = CODE / 'verification' / 'hardware_software_verification.json'
        output.parent.mkdir(exist_ok=True)
        output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        if client:
            client.disconnect(); client.loop_stop()
        child.terminate(); child.wait(timeout=10); out.close()


if __name__ == '__main__':
    main()
