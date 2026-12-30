"""Hardware-branch tests use temporary databases and explicit test fixtures, not sensor records."""
from datetime import datetime, timezone
import json
import socket
import threading
import time

from fastapi.testclient import TestClient
import paho.mqtt.client as mqtt
import pytest

from lab.hardware_live import Settings, SensorStore, create_app, device_connection_state, validate_message


def packet(seq=1, boot="0123456789abcdef"):
    return {
        "schema_version": "sht31.v1", "source": "esp32_sht31", "device_id": "esp32_sht31_test",
        "boot_id": boot, "message_id": f"esp32_sht31_test:{boot}:{seq}",
        "sequence_number": seq, "uptime_ms": seq * 2000, "timestamp": None,
        "time_quality": "unsynced", "measurements": {"temperature_c": 27.5, "humidity_pct": 60},
        "units": {"temperature_c": "degC", "humidity_pct": "%RH"}, "sensor_status": "ok",
        "sample_interval_ms": 2000, "wifi_rssi_dbm": -45, "firmware_version": "pytest-fixture",
    }


def validated(p):
    return validate_message("iot/esp32_sht31_test/telemetry", json.dumps(p).encode())


@pytest.mark.parametrize("mutate", [
    lambda p: p.update(source="pems04_replay"),
    lambda p: p["measurements"].update(temperature_c=float("nan")),
    lambda p: p["measurements"].update(humidity_pct=101),
    lambda p: p.update(timestamp="2026-11-09T10:00:00", time_quality="ntp"),
    lambda p: p.update(time_quality="ntp"),
    lambda p: p.update(sensor_status="read_error"),
    lambda p: p.update(message_id="wrong"),
    lambda p: p.update(sequence_number=True),
    lambda p: p["measurements"].update(flow=50),
])
def test_sensor_contract_rejects_invalid_or_mixed_sources(mutate):
    p = packet(); mutate(p)
    with pytest.raises(ValueError):
        validated(p)


def test_topic_and_retained_validation():
    raw = json.dumps(packet()).encode()
    with pytest.raises(ValueError):
        validate_message("iot/another_device/telemetry", raw)
    with pytest.raises(ValueError):
        validate_message("iot/esp32_sht31_test/telemetry", raw, retained=True)


def test_error_measurements_are_null_and_do_not_become_zero(tmp_path):
    p = packet(); p.update(sensor_status="not_found", measurements={"temperature_c": None, "humidity_pct": None})
    store = SensorStore(tmp_path / "errors.sqlite3")
    try:
        store.ingest(validated(p), datetime.now(timezone.utc).isoformat(), 1)
        row = store.query("SELECT * FROM hardware_readings")[0]
        assert row["temperature_c"] is None and row["humidity_pct"] is None
        assert row["sensor_status"] == "not_found"
    finally:
        store.close()


def test_dedup_conflict_and_boot_sessions(tmp_path):
    store = SensorStore(tmp_path / "samples.sqlite3")
    received = datetime.now(timezone.utc).isoformat()
    try:
        p = packet()
        assert store.ingest(validated(p), received, 1)
        assert not store.ingest(validated(p), received, 1)
        p["measurements"]["temperature_c"] = 99
        assert not store.ingest(validated(p), received, 1)
        assert store.query("SELECT temperature_c FROM hardware_readings")[0]["temperature_c"] == 27.5
        assert store.ingest(validated(packet(3)), received, 1)
        assert store.ingest(validated(packet(2)), received, 1)
        assert store.ingest(validated(packet(1, "fedcba9876543210")), received, 1)
        kinds = {r["kind"] for r in store.query("SELECT kind FROM hardware_events")}
        assert {"duplicate", "conflicting_message", "gap_observed", "out_of_order"} <= kinds
        assert store.query("SELECT count(*) n FROM hardware_readings")[0]["n"] == 4
    finally:
        store.close()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_device_connection_requires_fresh_valid_sht31_telemetry():
    server_time = "2026-11-20T12:00:00+00:00"
    latest = {"received_at": "2026-11-20T11:59:56+00:00", "sample_interval_ms": 2000,
              "sensor_status": "ok"}
    assert device_connection_state(None, server_time)["device_status"] == "disconnected"
    assert device_connection_state(latest, server_time)["device_connected"] is True
    latest["received_at"] = "2026-11-20T11:59:40+00:00"
    assert device_connection_state(latest, server_time)["device_status_reason"] == "stale_telemetry"
    latest["received_at"] = "2026-11-20T12:00:01+00:00"
    assert device_connection_state(latest, server_time)["device_connected"] is False
    latest.update(received_at="2026-11-20T11:59:56+00:00", sensor_status="not_found")
    assert device_connection_state(latest, server_time)["device_status"] == "sensor_error"


def test_real_mqtt_to_sqlite_api_and_csv_in_temporary_instance(tmp_path):
    cfg = Settings(data_dir=tmp_path, broker_bind="127.0.0.1", mqtt_port=free_port())
    with TestClient(create_app(cfg)) as api:
        empty_health = api.get("/api/hardware/health").json()
        assert empty_health["stored"] == 0 and empty_health["device_connected"] is False
        assert "Chưa có bản tin" in api.get("/").text
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="sht31-pytest-publisher")
        connected = threading.Event()
        client.on_connect = lambda *args: connected.set()
        client.connect("127.0.0.1", cfg.mqtt_port, 20); client.loop_start()
        try:
            assert connected.wait(3)
            topic = "iot/esp32_sht31_test/telemetry"
            for p in [packet(), packet(), packet(2)]:
                info = client.publish(topic, json.dumps(p), qos=1, retain=False)
                info.wait_for_publish(timeout=3)
                assert info.is_published()
            client.publish(topic, '{"source":"pems04_replay"}', qos=1).wait_for_publish(timeout=3)
            deadline = time.monotonic() + 4
            while time.monotonic() < deadline:
                health = api.get("/api/hardware/health").json()
                if health["stored"] == 2 and health["events"].get("invalid_payload") == 1:
                    break
                time.sleep(.02)
            assert health["stored"] == 2
            assert health["device_connected"] is True
            assert health["events"]["duplicate"] == 1
            assert health["events"]["invalid_payload"] == 1
            assert health["model_status"] == "model_not_ready"
            assert health["latest"]["mqtt_qos"] == 1
            query = "?device_id=esp32_sht31_test&boot_id=0123456789abcdef"
            rows = api.get("/api/hardware/readings" + query).json()
            assert len(rows) == 2 and all(r["effective_timestamp"] == r["received_at"] for r in rows)
            assert all(r["timestamp"] is None and r["model_status"] == "model_not_ready" for r in rows)
            capture = api.get("/api/hardware/capture" + query).json()
            assert [r["sequence_number"] for r in capture["readings"]] == [1, 2]
            first, last = capture["readings"]
            for row, expected in [(first, [last]), (last, [])]:
                delta = api.get("/api/hardware/capture" + query + "&after_id=" + str(row["id"]))
                assert delta.json()["readings"] == expected
            assert [e["kind"] for e in capture["events"]] == ["duplicate"]
            assert api.get("/api/hardware/capture" + query.replace("0123456789abcdef", "other")).status_code == 404
            export = api.get("/api/hardware/export" + query)
            assert export.status_code == 200 and "27.5" in export.text
            excel = api.get("/api/hardware/export" + query + "&format=xlsx")
            assert excel.status_code == 200 and excel.content.startswith(b"PK")
            assert "0123456789abcdef.xlsx" in excel.headers["Content-Disposition"]
            assert len(api.get("/api/hardware/sessions").json()) == 1
        finally:
            client.disconnect(); client.loop_stop()
