"""SHT31 MQTT collection, SQLite and a local dashboard, independent of PeMS models."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import sqlite3
import threading
from typing import Literal

from .excel_export import export_response

from amqtt.broker import Broker
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
import paho.mqtt.client as mqtt
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CODE_ROOT = Path(__file__).resolve().parents[1]


def now():
    return datetime.now(timezone.utc).isoformat()


def device_connection_state(latest, server_time=None):
    """Report the physical ESP32 + SHT31 link from fresh telemetry, not broker readiness."""
    checked_at = datetime.fromisoformat(server_time) if server_time else datetime.now(timezone.utc)
    if not latest:
        return {"device_connected": False, "device_status": "disconnected",
                "latest_age_seconds": None, "freshness_limit_seconds": 10.0,
                "device_status_reason": "no_telemetry"}
    received_at = datetime.fromisoformat(latest["received_at"])
    if received_at.tzinfo is None:
        received_at = received_at.replace(tzinfo=timezone.utc)
    age = (checked_at - received_at).total_seconds()
    freshness_limit = max(10.0, float(latest.get("sample_interval_ms") or 0) * 3 / 1000)
    fresh = 0 <= age <= freshness_limit
    sensor_ok = latest.get("sensor_status") == "ok"
    if fresh and sensor_ok:
        status, reason = "connected", "fresh_valid_telemetry"
    elif fresh:
        status, reason = "sensor_error", f"sensor_{latest.get('sensor_status') or 'unknown'}"
    else:
        status, reason = "disconnected", "stale_telemetry"
    return {"device_connected": status == "connected", "device_status": status,
            "latest_age_seconds": round(age, 3), "freshness_limit_seconds": freshness_limit,
            "device_status_reason": reason}


class Measurements(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    temperature_c: float | None = Field(default=None, ge=-40, le=125)
    humidity_pct: float | None = Field(default=None, ge=0, le=100)


class Units(BaseModel):
    model_config = ConfigDict(extra="forbid")
    temperature_c: Literal["degC"]
    humidity_pct: Literal["%RH"]


class SensorTelemetry(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    schema_version: Literal["sht31.v1"]
    source: Literal["esp32_sht31"]
    device_id: str = Field(pattern=r"^esp32_sht31_[A-Za-z0-9_-]{1,32}$")
    boot_id: str = Field(pattern=r"^[0-9a-f]{16}$")
    message_id: str = Field(min_length=1, max_length=160)
    sequence_number: int = Field(ge=1, le=2**63-1, strict=True)
    uptime_ms: int = Field(ge=0, le=2**63-1, strict=True)
    timestamp: datetime | None
    time_quality: Literal["ntp", "unsynced"]
    measurements: Measurements
    units: Units
    sensor_status: Literal["ok", "read_error", "not_found"]
    sample_interval_ms: int = Field(ge=1000, le=3600000, strict=True)
    wifi_rssi_dbm: int = Field(ge=-127, le=0, strict=True)
    firmware_version: str = Field(min_length=1, max_length=64)

    @field_validator("timestamp")
    @classmethod
    def aware(cls, value):
        if value is not None:
            if value.tzinfo is None:
                raise ValueError("timestamp requires a timezone")
            return value.astimezone(timezone.utc)
        return value

    @model_validator(mode="after")
    def consistent(self):
        if self.message_id != f"{self.device_id}:{self.boot_id}:{self.sequence_number}":
            raise ValueError("message_id must match device, boot and sequence")
        if (self.timestamp is not None) != (self.time_quality == "ntp"):
            raise ValueError("unsynced time must be null; NTP time must be present")
        values = (self.measurements.temperature_c, self.measurements.humidity_pct)
        if self.sensor_status == "ok" and any(v is None for v in values):
            raise ValueError("ok requires both measurements")
        if self.sensor_status != "ok" and any(v is not None for v in values):
            raise ValueError("sensor errors require null measurements")
        return self


def validate_message(topic, raw, retained=False):
    if retained:
        raise ValueError("retained telemetry is not accepted as a fresh sample")
    if len(raw) > 4096:
        raise ValueError("payload exceeds 4096 bytes")
    payload = SensorTelemetry.model_validate_json(raw)
    if topic != f"iot/{payload.device_id}/telemetry":
        raise ValueError("topic/device mismatch")
    return payload


class SensorStore:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.path, check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
        CREATE TABLE IF NOT EXISTS hardware_readings(
          id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, boot_id TEXT NOT NULL,
          sequence_number INTEGER NOT NULL, message_id TEXT NOT NULL UNIQUE,
          uptime_ms INTEGER NOT NULL, timestamp TEXT, received_at TEXT NOT NULL,
          time_quality TEXT NOT NULL, temperature_c REAL, humidity_pct REAL,
          sensor_status TEXT NOT NULL, sample_interval_ms INTEGER NOT NULL,
          wifi_rssi_dbm INTEGER NOT NULL, firmware_version TEXT NOT NULL,
          mqtt_qos INTEGER NOT NULL, payload_sha256 TEXT NOT NULL, raw_json TEXT NOT NULL,
          UNIQUE(device_id,boot_id,sequence_number));
        CREATE INDEX IF NOT EXISTS hardware_session ON hardware_readings(device_id,boot_id,id);
        CREATE TABLE IF NOT EXISTS hardware_events(
          id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, kind TEXT NOT NULL,
          device_id TEXT, boot_id TEXT, detail TEXT NOT NULL);
        """)
        self.db.commit()

    def query(self, sql, args=()):
        with self.lock:
            return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def event(self, kind, detail, device=None, boot=None):
        with self.lock, self.db:
            self.db.execute("INSERT INTO hardware_events(created_at,kind,device_id,boot_id,detail) VALUES(?,?,?,?,?)",
                            (now(), kind, device, boot, str(detail)[:2000]))

    def ingest(self, p, received, qos):
        data = p.model_dump(mode="json")
        canonical = json.dumps(data, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(canonical.encode()).hexdigest()
        with self.lock, self.db:
            previous = self.db.execute("SELECT payload_sha256 FROM hardware_readings WHERE message_id=?",
                                       (p.message_id,)).fetchone()
            if previous:
                kind = "duplicate" if previous[0] == digest else "conflicting_message"
                self.db.execute("INSERT INTO hardware_events(created_at,kind,device_id,boot_id,detail) VALUES(?,?,?,?,?)",
                                (received, kind, p.device_id, p.boot_id, p.message_id))
                return False
            highest = self.db.execute("SELECT max(sequence_number) FROM hardware_readings WHERE device_id=? AND boot_id=?",
                                      (p.device_id, p.boot_id)).fetchone()[0]
            if highest is not None and p.sequence_number != highest + 1:
                kind = "gap_observed" if p.sequence_number > highest else "out_of_order"
                detail = json.dumps({"previous_highest": highest, "received_sequence": p.sequence_number})
                self.db.execute("INSERT INTO hardware_events(created_at,kind,device_id,boot_id,detail) VALUES(?,?,?,?,?)",
                                (received, kind, p.device_id, p.boot_id, detail))
            self.db.execute("""INSERT INTO hardware_readings(
              device_id,boot_id,sequence_number,message_id,uptime_ms,timestamp,received_at,time_quality,
              temperature_c,humidity_pct,sensor_status,sample_interval_ms,wifi_rssi_dbm,firmware_version,
              mqtt_qos,payload_sha256,raw_json) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
              (p.device_id,p.boot_id,p.sequence_number,p.message_id,p.uptime_ms,data["timestamp"],received,p.time_quality,
               p.measurements.temperature_c,p.measurements.humidity_pct,p.sensor_status,p.sample_interval_ms,
               p.wifi_rssi_dbm,p.firmware_version,qos,digest,canonical))
            return True

    def close(self):
        with self.lock:
            self.db.close()


@dataclass
class Settings:
    data_dir: Path = CODE_ROOT / "experiments" / "sht31_live"
    broker_bind: str = "0.0.0.0"
    mqtt_port: int = 18884
    api_host: str = "127.0.0.1"
    api_port: int = 8766
    client_host: str = "127.0.0.1"
    public_model_url: str = "http://127.0.0.1:8770"


class Receiver:
    def __init__(self, store, settings):
        self.store, self.settings = store, settings
        self.connected = threading.Event()
        self.subscribed = threading.Event()
        self.persistence_errors = 0
        self.broker = None
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"sht31-backend-{settings.mqtt_port}", clean_session=False, manual_ack=True)
        self.client.on_connect = self.on_connect
        self.client.on_subscribe = lambda *args: self.subscribed.set()
        self.client.on_disconnect = lambda *args: (self.connected.clear(), self.subscribed.clear())
        self.client.on_message = self.on_message
        self.client.reconnect_delay_set(1, 5)

    def on_connect(self, client, userdata, flags, reason, properties):
        if reason == 0:
            self.connected.set()
            client.subscribe("iot/+/telemetry", qos=1)

    def on_message(self, client, userdata, message):
        try:
            try:
                p = validate_message(message.topic, bytes(message.payload), message.retain)
            except ValueError as exc:
                self.store.event("invalid_payload", str(exc))
            else:
                self.store.ingest(p, now(), message.qos)
        except Exception:
            # Do not ACK if persisting either a sample or its rejection failed.
            self.persistence_errors += 1
            logging.exception("SHT31 persistence failed")
            return
        if message.qos:
            client.ack(message.mid, message.qos)

    async def start(self):
        logging.getLogger("amqtt").setLevel(logging.WARNING)
        self.broker = Broker({
            "listeners": {"default": {"type": "tcp", "bind": f"{self.settings.broker_bind}:{self.settings.mqtt_port}"}},
            "plugins": {"amqtt.plugins.authentication.AnonymousAuthPlugin": {"allow_anonymous": True}},
        })
        await self.broker.start()
        self.client.connect_async(self.settings.client_host, self.settings.mqtt_port, 30)
        self.client.loop_start()
        if not await asyncio.to_thread(self.subscribed.wait, 12):
            raise RuntimeError("SHT31 backend could not subscribe to its MQTT broker")

    async def close(self):
        self.client.disconnect()
        self.client.loop_stop()
        if self.broker:
            await self.broker.shutdown()


def create_app(settings=None, *, prediction_export=None):
    cfg = settings or Settings()

    def model_status():
        configured = (Path(cfg.data_dir).resolve() == Settings.data_dir.resolve()
            and (CODE_ROOT / 'experiments/sht31_model_20261109/training_lock.json').is_file())
        # This collector does not run the external worker or assert its readiness.
        return 'external_experimental_configured' if configured else 'model_not_ready'

    @asynccontextmanager
    async def lifespan(app):
        store = SensorStore(Path(cfg.data_dir) / "sht31.sqlite3")
        receiver = Receiver(store, cfg)
        app.state.store, app.state.receiver = store, receiver
        try:
            await receiver.start()
            yield
        finally:
            await receiver.close()
            store.close()

    app = FastAPI(title="ESP32–SHT31 Live", version="1.1", lifespan=lifespan)

    @app.get("/")
    def index():
        return FileResponse(CODE_ROOT / "static" / "hardware.html")

    @app.get("/favicon.ico", include_in_schema=False)
    def favicon():
        return Response(status_code=204)

    @app.get("/api/hardware/health")
    def health():
        store, receiver = app.state.store, app.state.receiver
        server_time = now()
        total = store.query("SELECT count(*) n FROM hardware_readings")[0]["n"]
        latest = store.query("SELECT * FROM hardware_readings ORDER BY id DESC LIMIT 1")
        if latest:
            latest = latest[0]
            latest.pop("raw_json"); latest.pop("payload_sha256")
        else:
            latest = None
        counts = store.query("SELECT kind,count(*) n FROM hardware_events GROUP BY kind")
        events = {r["kind"]: r["n"] for r in counts}
        device = device_connection_state(latest, server_time)
        return {"application": "sht31_live", "status": "ready" if receiver.subscribed.is_set() else "connecting",
                "mqtt_connected": receiver.connected.is_set(), "mqtt_port": cfg.mqtt_port,
                "stored": total, "latest": latest, "events": events,
                "persistence_errors": receiver.persistence_errors, "server_time": server_time, **device,
                "model_status": model_status(), "database": str(store.path),
                "experimental_model_url": cfg.public_model_url if model_status() == 'external_experimental_configured' else None}

    @app.get("/api/hardware/sessions")
    def sessions():
        return app.state.store.query("""SELECT device_id,boot_id,count(*) samples,
          min(received_at) first_received,max(received_at) last_received,
          sum(CASE WHEN sensor_status='ok' THEN 1 ELSE 0 END) valid_samples
          FROM hardware_readings GROUP BY device_id,boot_id ORDER BY max(id) DESC""")

    def session_rows(device_id, boot_id, limit=None, after_id=0):
        sql = "SELECT * FROM hardware_readings WHERE device_id=? AND boot_id=? AND id>? ORDER BY id DESC"
        args = [device_id, boot_id, after_id]
        if limit is not None:
            sql += " LIMIT ?"; args.append(limit)
        rows = app.state.store.query(sql, args)
        rows.reverse()
        for r in rows:
            r.pop("raw_json"); r.pop("payload_sha256")
            r["effective_timestamp"] = r["timestamp"] or r["received_at"]
            r["model_status"] = model_status()
        return rows

    @app.get("/api/hardware/readings")
    def readings(device_id: str, boot_id: str, limit: int = Query(500, ge=1, le=10000)):
        return session_rows(device_id, boot_id, limit)

    def annotated_rows(device_id, boot_id, *, details=False, after_id=0):
        rows = session_rows(device_id, boot_id, after_id=after_id)
        if not rows and after_id:
            return []
        if not rows:
            raise HTTPException(404, "No samples for this session")
        predictions = {}
        if prediction_export:
            predictions = (prediction_export(device_id, boot_id, after_id) if after_id
                           else prediction_export(device_id, boot_id))
        for row in rows:
            key = (row["id"], row["sequence_number"], row["received_at"])
            prediction = predictions.get(key, {})
            if details:
                row["prediction"] = prediction
            row.update({
                "sensor_ok": int(row["sensor_status"] == "ok"),
                "sensor_read_error": int(row["sensor_status"] == "read_error"),
                "sensor_not_found": int(row["sensor_status"] == "not_found"),
                "inference_state": prediction.get("inference_state"),
                "isolation_forest_label": prediction.get("isolation_forest_label"),
                "lstm_autoencoder_label": prediction.get("lstm_autoencoder_label"),
            })
        return rows

    @app.get("/api/hardware/capture")
    def capture(device_id: str, boot_id: str, after_id: int = Query(0, ge=0)):
        rows = annotated_rows(device_id, boot_id, details=True, after_id=after_id)
        fields = ("id", "time_quality", "mqtt_qos", "sequence_number", "received_at", "effective_timestamp", "temperature_c",
                  "humidity_pct", "sensor_status", "sample_interval_ms", "wifi_rssi_dbm",
                  "inference_state", "isolation_forest_label", "lstm_autoencoder_label", "prediction")
        events = app.state.store.query(
            "SELECT created_at,kind,detail FROM hardware_events "
            "WHERE device_id=? AND boot_id=? ORDER BY id DESC", (device_id, boot_id))
        return {"readings": [{key: row[key] for key in fields} for row in rows], "events": events}

    @app.get("/api/hardware/export")
    def export(device_id: str, boot_id: str, format: Literal["csv", "xlsx"] = "csv"):
        rows = annotated_rows(device_id, boot_id)
        return export_response(rows, tuple(rows[0]), format=format, filename="sht31_session",
                               excel_filename=f"sht31_{rows[0]['boot_id']}", sheet_name="ESP32-SHT31")

    @app.get("/api/hardware/events")
    def events():
        return app.state.store.query("SELECT * FROM hardware_events ORDER BY id DESC LIMIT 100")

    return app


def main():
    import uvicorn
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=Settings.data_dir)
    parser.add_argument("--broker-bind", default="0.0.0.0")
    parser.add_argument("--mqtt-port", type=int, default=18884)
    parser.add_argument("--api-host", default="127.0.0.1")
    parser.add_argument("--api-port", type=int, default=8766)
    args = parser.parse_args()
    cfg = Settings(**vars(args))
    uvicorn.run(create_app(cfg), host=cfg.api_host, port=cfg.api_port, log_level="info")


if __name__ == "__main__":
    main()
