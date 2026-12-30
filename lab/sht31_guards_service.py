"""Independent experimental guard worker; physical source and old predictions are read-only."""
import argparse
from contextlib import asynccontextmanager, closing
import csv
from datetime import datetime, timezone
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import threading

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, Response
from .sht31_guards import GuardConfig, GuardStream

CODE = Path(__file__).resolve().parents[1]
DEFAULT_FOLDER = CODE / 'experiments/sht31_guards_dev_20261117'
DEFAULT_DATA = CODE / 'experiments/sht31_live/sht31.sqlite3'


def now():
    return datetime.now(timezone.utc).isoformat()


def read_source(data):
    db = sqlite3.connect(Path(data).resolve().as_uri() + '?mode=ro', uri=True, timeout=10)
    db.row_factory = sqlite3.Row
    return db


def load_config(folder):
    folder = Path(folder).resolve()
    lock = json.loads((folder / 'guard_lock.json').read_text(encoding='utf-8'))
    for relative, expected in lock['files'].items():
        path = (folder / relative).resolve()
        if not path.is_relative_to(folder) or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError('Guard lock mismatch: ' + relative)
    if hashlib.sha256((CODE / 'lab/sht31_guards.py').read_bytes()).hexdigest() != lock['algorithm_sha256']:
        raise ValueError('Guard algorithm changed since calibration; create a new version')
    config = GuardConfig(**json.loads((folder / 'selected_config.json').read_text(encoding='utf-8')))
    return config, lock


class Worker:
    def __init__(self, folder=DEFAULT_FOLDER, data=DEFAULT_DATA):
        self.folder, self.data = Path(folder), Path(data).resolve()
        runtime = self.folder / 'live'
        runtime.mkdir(exist_ok=True)
        manifest_path = runtime / 'activation.json'
        if not manifest_path.exists():
            with closing(read_source(self.data)) as source:
                cutoff = source.execute('SELECT coalesce(max(id),0) FROM hardware_readings').fetchone()[0]
            with manifest_path.open('x', encoding='utf-8') as handle:
                json.dump({'activated_at': now(), 'after_reading_id': cutoff,
                    'source_database': str(self.data), 'meaning': 'Only future physical readings are scored in this live branch'}, handle, indent=2)
        self.activation = json.loads(manifest_path.read_text(encoding='utf-8'))
        if Path(self.activation['source_database']).resolve() != self.data:
            raise ValueError('Live activation belongs to another physical database')
        self.db = sqlite3.connect(runtime / 'predictions.sqlite3', check_same_thread=False, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS predictions(
            reading_id INTEGER PRIMARY KEY, device_id TEXT, boot_id TEXT, sequence_number INTEGER,
            received_at TEXT, processed_at TEXT, temperature_c REAL, state TEXT, version TEXT, guard_json TEXT)''')
        self.db.commit()
        self.lock, self.stop = threading.RLock(), threading.Event()
        self.state = {'status': 'loading', 'error': None}
        self.thread = threading.Thread(target=self.run, name='sht31-guards', daemon=True)

    def query(self, sql, args=()):
        with self.lock:
            return [dict(row) for row in self.db.execute(sql, args)]

    def run(self):
        source = None
        try:
            config, lock = load_config(self.folder)
            stream = GuardStream(config)
            source = read_source(self.data)
            last = self.query('SELECT max(reading_id) value FROM predictions')[0]['value'] or self.activation['after_reading_id']
            # Exact reconstruction across restarts, including long-lived EWMA memory.
            for row in source.execute('SELECT * FROM hardware_readings WHERE id>? AND id<=? ORDER BY id',
                                      (self.activation['after_reading_id'], last)):
                stream.process(dict(row))
            self.state.update(status='ready', config=config.to_dict(), version=lock['version'],
                              calibration_role=lock['role'])
            while not self.stop.is_set():
                rows = source.execute('SELECT * FROM hardware_readings WHERE id>? ORDER BY id LIMIT 100', (last,)).fetchall()
                with self.lock, self.db:
                    for raw in rows:
                        row = dict(raw)
                        result = stream.process(row)
                        self.db.execute('INSERT OR IGNORE INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?)', (
                            row['id'], row['device_id'], row['boot_id'], row['sequence_number'],
                            row['received_at'], now(), row['temperature_c'], result['state'], lock['version'],
                            json.dumps(result, allow_nan=False)))
                        last = row['id']
                self.state.update(last_reading_id=last, updated_at=now())
                self.stop.wait(.25)
        except Exception as error:
            self.state.update(status='error', error=repr(error))
        finally:
            if source is not None:
                source.close()

    def close(self):
        self.stop.set()
        self.thread.join(timeout=15)
        if not self.thread.is_alive():
            self.db.close()


def create_app(folder=DEFAULT_FOLDER, data=DEFAULT_DATA):
    @asynccontextmanager
    async def lifespan(app):
        worker = Worker(folder, data)
        app.state.worker = worker
        worker.thread.start()
        try:
            yield
        finally:
            worker.close()

    app = FastAPI(title='SHT31 experimental frozen-data and EWMA checks', lifespan=lifespan)

    @app.get('/')
    def index():
        return FileResponse(CODE / 'static/sht31_guards.html')

    @app.get('/api/guards/health')
    def health():
        worker = app.state.worker
        latest = worker.query('SELECT * FROM predictions ORDER BY reading_id DESC LIMIT 1')
        total = worker.query('SELECT count(*) n FROM predictions')[0]['n']
        with closing(read_source(data)) as source:
            maximum = source.execute('SELECT coalesce(max(id),0) FROM hardware_readings').fetchone()[0]
        current = latest[0] if latest else None
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(current['received_at'])).total_seconds() if current else None
        if current:
            current['guards'] = json.loads(current.pop('guard_json'))
        return {**worker.state, 'application': 'sht31_guards', 'processed': total, 'latest': current,
            'latest_age_s': age, 'source_fresh': age is not None and 0 <= age <= 10,
            'backlog_records': max(0, maximum - (current['reading_id'] if current else worker.activation['after_reading_id'])),
            'activation': worker.activation, 'server_time': now(),
            'interpretation': 'Experimental suspicion and reference deviation; not confirmed sensor failure'}

    @app.get('/api/guards/predictions')
    def predictions(limit: int = Query(100, ge=1, le=10000)):
        rows = app.state.worker.query('SELECT * FROM predictions ORDER BY reading_id DESC LIMIT ?', (limit,))
        for row in rows:
            row['guards'] = json.loads(row.pop('guard_json'))
        return rows

    @app.get('/api/guards/export')
    def export():
        rows = app.state.worker.query('SELECT * FROM predictions ORDER BY reading_id')
        if not rows:
            raise HTTPException(404, 'No guard predictions yet')
        output = io.StringIO()
        writer = csv.DictWriter(output, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
        return Response('\ufeff' + output.getvalue(), media_type='text/csv; charset=utf-8',
                        headers={'Content-Disposition': 'attachment; filename="sht31_experimental_guards.csv"'})

    return app


def main():
    import uvicorn
    parser = argparse.ArgumentParser()
    parser.add_argument('--port', type=int, default=8771)
    parser.add_argument('--folder', type=Path, default=DEFAULT_FOLDER)
    args = parser.parse_args()
    scope_path = args.folder / 'scope_status.json'
    if scope_path.exists() and json.loads(scope_path.read_text(encoding='utf-8')).get('status') == 'deferred_to_future_work':
        raise SystemExit('Frozen-data/EWMA experiments are archived as future work; main prototype remains IF/LSTM.')
    uvicorn.run(create_app(args.folder), host='127.0.0.1', port=args.port)


if __name__ == '__main__':
    main()
