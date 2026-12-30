"""Inspect the existing physical ESP32 stream through the visible dashboard, API and SQLite.

This script never publishes MQTT messages, reflashes/resets the ESP32 or changes wiring.
"""
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import statistics
import sys
import time
import urllib.parse
import urllib.request

CODE = Path(__file__).resolve().parents[1]
WORK = CODE.parent
sys.path.insert(0, str(WORK / 'tmp' / 'wiring3d_tools'))
from playwright.sync_api import sync_playwright

BASE = 'http://127.0.0.1:8766'


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=5) as response:
        return json.load(response)


def main():
    captured = datetime.now().astimezone()
    folder = WORK / 'output' / 'kiem_tra_ESP32_SHT31' / ('kiem_tra_MQTT_' + captured.strftime('%Y%m%d_%H%M%S'))
    folder.mkdir(parents=True, exist_ok=False)
    before = get('/api/hardware/health')
    assert before['application'] == 'sht31_live' and before['status'] == 'ready'
    assert before['stored'] > 0 and before['latest']['device_id'] == 'esp32_sht31_01'
    device = before['latest']['device_id']; boot = before['latest']['boot_id']
    params = urllib.parse.urlencode({'device_id': device, 'boot_id': boot})
    page_errors = []
    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',
            headless=False,
        )
        try:
            page = browser.new_page(viewport={'width':1366,'height':950}, device_scale_factor=1)
            page.on('pageerror', lambda error: page_errors.append(str(error)))
            page.goto(BASE)
            page.wait_for_function("Number(document.getElementById('stored').textContent.replace(/[^0-9]/g,'')) > 0")
            page.select_option('#session', f'{device}|{boot}')
            page.wait_for_function("document.querySelectorAll('#rows tr').length > 1")
            assert '°C' in page.locator('#temperature').inner_text()
            assert '%RH' in page.locator('#humidity').inner_text()
            assert '—' not in page.locator('#temperature').inner_text()
            assert '—' not in page.locator('#humidity').inner_text()
            assert 'NTP' in page.locator('#clockQuality').inner_text()
            assert 'Thu số đo gốc' in page.locator('.badge').inner_text()
            count_first = int(''.join(c for c in page.locator('#stored').inner_text() if c.isdigit()))
            deadline = time.monotonic() + 12
            while time.monotonic() < deadline:
                page.wait_for_timeout(1000)
                count_later = int(''.join(c for c in page.locator('#stored').inner_text() if c.isdigit()))
                if count_later > count_first:
                    break
            else:
                raise AssertionError('No new live sample appeared on the dashboard within 12 seconds')
            page.locator('#temperaturePlot').hover()
            page.screenshot(path=str(folder / 'dashboard_SHT31_thuc_te.png'), full_page=True)
            displayed = {name: page.locator('#' + name).inner_text() for name in
                         ['temperature','humidity','stored','rssi','clockQuality','sensorState','lastSeen']}
            with page.expect_download() as download:
                page.locator('#export').click()
            csv_path = folder / 'du_lieu_SHT31_thuc_te.csv'
            download.value.save_as(csv_path)
            page.locator('#rows').scroll_into_view_if_needed()
            page.wait_for_timeout(250)
            assert not page_errors, page_errors
        finally:
            browser.close()

    with csv_path.open(encoding='utf-8-sig', newline='') as f:
        exported = list(csv.DictReader(f))
    assert exported, 'Export is empty'
    assert all(r['device_id'] == device and r['boot_id'] == boot for r in exported)
    ids = [int(r['id']) for r in exported]
    assert ids == sorted(set(ids))
    cutoff = max(ids)
    database = Path(before['database']).resolve()
    assert database.parent == (CODE / 'experiments' / 'sht31_live').resolve()
    with sqlite3.connect(database.as_uri() + '?mode=ro', uri=True) as db:
        db.row_factory = sqlite3.Row
        stored = [dict(r) for r in db.execute(
            'SELECT * FROM hardware_readings WHERE device_id=? AND boot_id=? AND id<=? ORDER BY id',
            (device, boot, cutoff))]
    assert len(stored) == len(exported)
    for row, saved in zip(exported, stored):
        assert int(row['id']) == saved['id']
        assert int(row['sequence_number']) == saved['sequence_number']
        assert row['message_id'] == saved['message_id']
        assert row['sensor_status'] == saved['sensor_status']
        for key in ['temperature_c', 'humidity_pct']:
            assert (float(row[key]) if row[key] else None) == saved[key]
    api_rows = get('/api/hardware/readings?' + params + '&limit=10000')
    indexed = {r['id']: r for r in api_rows}
    for saved in stored:
        assert saved['id'] in indexed
        for key in ['temperature_c','humidity_pct','sequence_number','sensor_status']:
            assert indexed[saved['id']][key] == saved[key]
    after = get('/api/hardware/health')
    assert after['stored'] > before['stored']
    latest_age = (datetime.fromisoformat(after['server_time']) - datetime.fromisoformat(after['latest']['received_at'])).total_seconds()
    assert latest_age < 10
    values = [r for r in stored if r['sensor_status'] == 'ok']
    assert values and after['latest']['sensor_status'] == 'ok'
    gaps = [{'after': a['sequence_number'], 'before': b['sequence_number'],
             'missing_count': b['sequence_number']-a['sequence_number']-1}
            for a,b in zip(stored, stored[1:]) if b['sequence_number'] > a['sequence_number']+1]
    deltas = [(datetime.fromisoformat(b['received_at'])-datetime.fromisoformat(a['received_at'])).total_seconds()
              for a,b in zip(stored,stored[1:])]
    result = {
        'result':'passed_current_live_flow', 'checked_at_local':captured.isoformat(timespec='seconds'),
        'data_origin':'existing physical ESP32 stream; this verification published no MQTT fixtures',
        'device_id':device, 'boot_id':boot, 'firmware_version':after['latest']['firmware_version'],
        'stored_before':before['stored'], 'stored_after':after['stored'], 'exported_samples':len(exported),
        'csv_matches_sqlite':True, 'csv_matches_api':True, 'dashboard_updated_live':True,
        'valid_sensor_samples':len(values), 'sensor_error_samples':len(stored)-len(values),
        'mqtt_qos_values':sorted(set(r['mqtt_qos'] for r in stored)),
        'time_quality_values':sorted(set(r['time_quality'] for r in stored)),
        'first_sequence':stored[0]['sequence_number'], 'last_sequence':stored[-1]['sequence_number'],
        'unobserved_initial_sequence_count':stored[0]['sequence_number']-1,
        'observed_internal_gaps':gaps,
        'median_receive_interval_seconds':statistics.median(deltas) if deltas else None,
        'temperature_c_range':[min(r['temperature_c'] for r in values),max(r['temperature_c'] for r in values)],
        'humidity_pct_range':[min(r['humidity_pct'] for r in values),max(r['humidity_pct'] for r in values)],
        'backend_events':after['events'], 'persistence_errors':after['persistence_errors'],
        'latest_sample_age_seconds':latest_age, 'latest_measurement':after['latest'],
        'displayed_values':displayed, 'page_errors':page_errors,
        'database':str(database), 'csv':str(csv_path),
        'scope':'short live flow verification; no Wi-Fi outage/reboot/long-run/ML evaluation performed',
    }
    (folder / 'ket_qua_kiem_tra.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder / 'health_before.json').write_text(json.dumps(before, ensure_ascii=False, indent=2), encoding='utf-8')
    (folder / 'health_after.json').write_text(json.dumps(after, ensure_ascii=False, indent=2), encoding='utf-8')
    (CODE / 'verification' / 'hardware_physical_verification.latest.json').write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    report = f'''# Kiểm tra luồng ESP32 – Wi-Fi – MQTT – SQLite – Dashboard

Thời điểm: {result['checked_at_local']}.

**Kết quả: luồng thu dữ liệu thật đang hoạt động trong lượt kiểm tra này.** Đã mở Chrome để kiểm tra dashboard, quan sát bộ đếm tăng, bấm xuất CSV và đối chiếu bản xuất với API và SQLite đọc ở chế độ chỉ đọc. Không phát bản tin giả hoặc nạp/reset ESP32 trong quá trình kiểm tra.

- Thiết bị: `{device}`; boot: `{boot}`; firmware: `{result['firmware_version']}`.
- Bản tin trong database tăng từ {before['stored']} lên {after['stored']} trong khi kiểm tra.
- CSV xuất được {len(exported)} mẫu của phiên; khớp database và API theo ID, sequence và số đo tại cùng mốc chốt.
- Mẫu hợp lệ: {len(values)}; lỗi cảm biến trong bản xuất: {len(stored)-len(values)}.
- QoS đã nhận: {result['mqtt_qos_values']}; chất lượng thời gian: {result['time_quality_values']}.
- Khoảng nhận trung vị: {result['median_receive_interval_seconds']} giây; đây không phải phép đo độ trễ đầu cuối.
- Dải nhiệt độ: {result['temperature_c_range'][0]}–{result['temperature_c_range'][1]} °C; độ ẩm: {result['humidity_pct_range'][0]}–{result['humidity_pct_range'][1]} %RH.
- Sự kiện backend: `{json.dumps(after['events'],ensure_ascii=False)}`; lỗi lưu dữ liệu: {after['persistence_errors']}.
- Không ghi nhận lỗi JavaScript trên dashboard.

## Tính liên tục và giới hạn

Các sequence đã lưu trong bản xuất bắt đầu ở {stored[0]['sequence_number']} và kết thúc ở {stored[-1]['sequence_number']}. Có {result['unobserved_initial_sequence_count']} sequence đầu phiên không có trong database, và {len(gaps)} khoảng thiếu nội bộ trong phần đã lưu. Không kết luận không mất mẫu toàn phiên. Firmware chưa có hàng đợi ngoại tuyến; chưa xác định nguyên nhân cụ thể của các sequence đầu không xuất hiện chỉ từ lượt kiểm tra này.

Đây là kiểm tra ngắn luồng thu số đo đang chạy, chưa hiệu chuẩn cảm biến và không đánh giá chất lượng mô hình/G1. Kết quả mô hình thử nghiệm, chạy dài và phục hồi được lưu trong các hồ sơ riêng; không suy ra kết quả của chúng chỉ từ lượt kiểm tra này.

## Bằng chứng

- `dashboard_SHT31_thuc_te.png`: ảnh trang dashboard thật.
- `du_lieu_SHT31_thuc_te.csv`: dữ liệu xuất qua nút trên dashboard.
- `ket_qua_kiem_tra.json`: kết quả đối chiếu chi tiết.
- `health_before.json` và `health_after.json`: trạng thái trước/sau.

Database gốc: `{database}`. Các bản ghi vẫn tiếp tục được thu sau mốc CSV nếu ESP32 và server còn hoạt động.
'''
    (folder / 'KET_QUA_KIEM_TRA_MQTT.md').write_text(report, encoding='utf-8')
    print(json.dumps(result, ensure_ascii=True, indent=2))
    print('REPORT_FOLDER=' + str(folder))


if __name__ == '__main__':
    main()
