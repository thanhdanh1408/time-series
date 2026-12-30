"""Independent read-only consumer of physical measurements, experimental IF/LSTM UI."""
import argparse
import csv
import io
from contextlib import asynccontextmanager
from datetime import datetime,timezone,timedelta
import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import time
from fastapi import FastAPI,Query,HTTPException
from fastapi.responses import FileResponse,Response
from .sht31_models import Detector,Stream
from .hardware_live import device_connection_state

ROOT=Path(__file__).resolve().parents[1]
MODEL=ROOT/'experiments/sht31_model_20261109'
DATA=ROOT/'experiments/sht31_live/sht31.sqlite3'
MODELS = ("isolation_forest", "lstm_autoencoder")
PREDICTION_FIELDS = ("label", "score", "threshold", "inference_ms")


def prediction_columns(models, fields=PREDICTION_FIELDS):
    return {
        f"{name}_{field}": (models or {}).get(name, {}).get(field)
        for name in MODELS for field in fields
    }


def session_predictions(worker, device_id, boot_id, after_id=0):
    rows = worker.query("""SELECT reading_id, sequence_number, received_at, state, evaluation_role, model_version, models_json
                           FROM predictions WHERE device_id=? AND boot_id=? AND reading_id>?""", (device_id, boot_id, after_id))
    return {
        (row["reading_id"], row["sequence_number"], row["received_at"]): {
            "inference_state": row["state"],
            "evaluation_role": row["evaluation_role"],
            "model_version": row["model_version"],
            **prediction_columns(json.loads(row["models_json"]) if row["models_json"] else None),
        }
        for row in rows
    }

def now():return datetime.now(timezone.utc).isoformat()

class Worker:
    def __init__(self,model=MODEL,data=DATA):
        self.model,self.data=Path(model),Path(data);self.stop=threading.Event()
        self.lock=threading.RLock();self.state={'status':'loading','error':None}
        self.output=self.model/'inference.sqlite3'
        self.db=sqlite3.connect(self.output,check_same_thread=False,timeout=10);self.db.row_factory=sqlite3.Row
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('''CREATE TABLE IF NOT EXISTS predictions(
          reading_id INTEGER PRIMARY KEY,device_id TEXT,boot_id TEXT,sequence_number INTEGER,
          temperature_c REAL,received_at TEXT,processed_at TEXT,state TEXT,
          evaluation_role TEXT,model_version TEXT,preprocess_ms REAL,models_json TEXT)''');self.db.commit()
        self.thread=threading.Thread(target=self.run,name='sht31-inference',daemon=True)

    def query(self,sql,args=()):
        with self.lock:return [dict(r) for r in self.db.execute(sql,args)]

    def run(self):
      try:
        lock=json.loads((self.model/'training_lock.json').read_text())
        for rel,h in lock['files'].items():
          p=(self.model/rel).resolve()
          if not p.is_relative_to(self.model.resolve()) or hashlib.sha256(p.read_bytes()).hexdigest()!=h:
            raise RuntimeError('Training lock mismatch: '+rel)
        detector=Detector(self.model/'artifacts');stream=Stream(detector)
        self.state.update(status='ready',metadata=detector.meta)
        db=sqlite3.connect(self.data.resolve().as_uri()+'?mode=ro',uri=True,timeout=10);db.row_factory=sqlite3.Row
        try:
          last=self.query('SELECT max(reading_id) id FROM predictions')[0]['id'] or 0
          # Reconstruct only recent context on process restart; persisted rows stay immutable.
          if last:
            context=list(db.execute('SELECT * FROM hardware_readings WHERE id<=? ORDER BY id DESC LIMIT ?',(last,detector.meta['window'])))
            for r in reversed(context):stream.process(dict(r))
          while not self.stop.is_set():
            rows=db.execute('SELECT * FROM hardware_readings WHERE id>? ORDER BY id LIMIT 100',(last,)).fetchall()
            for raw in rows:
              row=dict(raw);state,result=stream.process(row);done=now()
              cutoff=detector.meta['training_cutoff_id'];role='background_train_validation' if row['id']<=cutoff else 'prospective_background'
              with self.lock,self.db:
                self.db.execute('INSERT OR IGNORE INTO predictions VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',(
                    row['id'],row['device_id'],row['boot_id'],row['sequence_number'],row['temperature_c'],row['received_at'],
                    done,state,role,detector.meta['version'],result['preprocess_ms'] if result else None,
                    json.dumps(result['models']) if result else None))
              last=row['id']
            self.state['last_reading_id']=last;self.state['updated_at']=now()
            self.stop.wait(.25)
        finally:db.close()
      except Exception as exc:
        self.state.update(status='error',error=repr(exc))

    def close(self):
        self.stop.set();self.thread.join(timeout=15)
        if not self.thread.is_alive():self.db.close()

PHASES = ('background_start', 'intervention_start', 'recovery_start', 'finish')


def group_sessions(events):
    sessions = []
    active = None
    for event in events:
        kind = event['kind']
        if kind == PHASES[0]:
            # Repeated start clicks before intervention reset the baseline timestamp.
            if active and len(active['events']) == 1:
                active['events'] = [event]
                active['start'] = event['at']
                continue
            if active:
                active.update(status='incomplete', end=event['at'])
            active = dict(id=len(sessions)+1, start=event['at'], end=None,
                          status='active', events=[event])
            sessions.append(active)
        elif active and kind == 'finish':
            active['events'].append(event)
            active.update(end=event['at'], status='complete')
            active = None
        elif active and kind == PHASES[len(active['events'])]:
            active['events'].append(event)
    return sessions


def evaluate_session(session, rows):
    # Match scripts/evaluate_sht31_operator.py, including its unlabeled recovery.
    times = [datetime.fromisoformat(e['at']) for e in session['events']]
    result = dict(total=len(rows), scored=0, metrics={})
    if session['status'] != 'complete' or len(times) != 4:
        return dict(result, reason='Không có nhãn tham chiếu cho phiên này.')
    if any((b-a).total_seconds() < 30 for a,b in zip(times, times[1:])):
        return dict(result, reason='Có giai đoạn ngắn hơn 30 giây.')
    margin = timedelta(seconds=5)
    samples = []
    for row in rows:
        if row['state'] != 'ok' or not row['models_json']:
            continue
        at = datetime.fromisoformat(row['received_at'])
        models = json.loads(row['models_json'])
        if not all(models.get(m, {}).get('label') in (0, 1) for m in MODELS):
            continue
        for label in (0, 1):
            if times[label]+margin <= at < times[label+1]-margin:
                samples.append((label, models))
    result['scored'] = len(samples)
    if len({label for label, _ in samples}) < 2:
        return dict(result, reason='Thiếu dự đoán hợp lệ ở pha nền hoặc pha tác động.')
    for name in MODELS:
        counts = [0]*4
        for label, models in samples:
            counts[2*label + models[name]['label']] += 1
        tn, fp, fn, tp = counts
        result['metrics'][name] = dict(
            tn=tn, fp=fp, fn=fn, tp=tp, precision=tp/(tp+fp) if tp+fp else 0,
            recall=tp/(tp+fn), f1=2*tp/(2*tp+fp+fn))
    return result


def create_app(model=MODEL,data=DATA):
    @asynccontextmanager
    async def lifespan(app):
        worker=Worker(model,data);app.state.worker=worker;worker.thread.start()
        try:yield
        finally:worker.close()
    app=FastAPI(title='SHT31 experimental inference',lifespan=lifespan)
    @app.get('/')
    def index():return FileResponse(ROOT/'static/sht31_inference.html')
    @app.get('/capture', include_in_schema=False)
    def capture_page():
        return FileResponse(ROOT / 'static/capture.html')

    @app.get('/api/model/health')
    def health():
        w=app.state.worker
        rows=w.query('SELECT * FROM predictions ORDER BY reading_id DESC LIMIT 1')
        total=w.query('SELECT count(*) n FROM predictions')[0]['n']
        with sqlite3.connect(Path(data).resolve().as_uri()+'?mode=ro',uri=True) as db:
          latest=db.execute('SELECT max(id) FROM hardware_readings').fetchone()[0] or 0
          raw=db.execute('SELECT received_at,sample_interval_ms,sensor_status FROM hardware_readings ORDER BY id DESC LIMIT 1').fetchone()
        device=device_connection_state(dict(zip(('received_at','sample_interval_ms','sensor_status'),raw)) if raw else None,now())
        return {**w.state,'processed':total,'latest':rows[0] if rows else None,
          'backlog_records':max(0,latest-(rows[0]['reading_id'] if rows else 0)),
          'server_time':now(),**device,
          'interpretation':'experimental, no physical anomaly labels or sensor-failure claim'}
    @app.get('/api/model/predictions')
    def predictions(limit:int=Query(100,ge=1,le=10000)):
        rows=app.state.worker.query('SELECT * FROM predictions ORDER BY reading_id DESC LIMIT ?',(limit,))
        for r in rows:r['models']=json.loads(r.pop('models_json')) if r['models_json'] else None
        return rows
    @app.get('/api/model/export')
    def export(device_id: str | None = None, boot_id: str | None = None):
        if (device_id is None) != (boot_id is None):
            raise HTTPException(422, 'Both device_id and boot_id are required for a capture')
        if device_id is None:
            rows = app.state.worker.query('SELECT * FROM predictions ORDER BY reading_id')
            filename = 'sht31_experimental_predictions.csv'
        else:
            rows = app.state.worker.query(
                'SELECT * FROM predictions WHERE device_id=? AND boot_id=? ORDER BY reading_id',
                (device_id, boot_id))
            filename = f'sht31_predictions_{boot_id}.csv'
        if not rows:raise HTTPException(404,'No predictions')
        for row in rows:
            payload = row.pop("models_json")
            row.update(prediction_columns(json.loads(payload) if payload else None))
        buffer=io.StringIO();writer=csv.DictWriter(buffer,fieldnames=list(rows[0]))
        writer.writeheader();writer.writerows(rows)
        return Response('\ufeff'+buffer.getvalue(),media_type='text/csv; charset=utf-8',
          headers={'Content-Disposition':f'attachment; filename="{filename}"'})
    @app.get('/api/model/journal')
    def journal():
        path=Path(model)/'operator_journal.jsonl'
        with app.state.worker.lock:
            return [json.loads(s) for s in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []
    # Keep the original operator journal immutable for reproducible offline reports.
    removed = Path(model) / 'removed_sessions.jsonl'

    def visible_sessions():
        with app.state.worker.lock:
            hidden = {json.loads(line)['start'] for line in removed.read_text(encoding='utf8').splitlines()} if removed.exists() else set()
            return [s for s in group_sessions(journal()) if s['start'] not in hidden]

    def find_session(session_id):
        for item in visible_sessions():
            if item['id'] == session_id:
                return item
        raise HTTPException(404, 'Không tìm thấy phiên.')

    @app.get('/api/model/sessions')
    def sessions():
        return [dict(id=item['id'], start=item['start'], status=item['status'],
                     phase=item['events'][-1]['kind'])
                for item in reversed(visible_sessions())]

    def report(item, condition, params):
        rows = app.state.worker.query(
            'SELECT received_at,state,models_json FROM predictions WHERE '+condition, params)
        counts = {name: dict(total=0, alarms=0) for name in MODELS}
        for row in rows:
            if row['state'] == 'ok' and row['models_json']:
                for name, pred in json.loads(row['models_json']).items():
                    if name in counts and pred.get('label') in (0, 1):
                        counts[name]['total'] += 1
                        counts[name]['alarms'] += pred['label']
        return {**item, 'counts': counts, **evaluate_session(item, rows)}

    @app.get('/api/model/sessions/{session_id}')
    def session_detail(session_id: int):
        item = find_session(session_id)
        return report(item, 'received_at>=? AND received_at<=?', (item['start'], item['end'] or now()))

    @app.get('/api/model/comparison')
    def comparison(device_id: str | None = None, boot_id: str | None = None):
        if (device_id is None) != (boot_id is None):
            raise HTTPException(422, 'Both device_id and boot_id are required')
        condition = ' WHERE device_id=? AND boot_id=?' if device_id is not None else ''
        rows = app.state.worker.query(
            'SELECT device_id,boot_id,received_at,state,models_json FROM predictions'
            + condition + ' ORDER BY reading_id', (device_id,boot_id) if condition else ())
        groups = {}
        for row in rows:
            groups.setdefault((row['device_id'],row['boot_id']), []).append(row)
        evaluations = []
        # Archived annotations remain evidence for the original reported evaluation.
        for session in group_sessions(journal()):
            if len(session['events']) != 4 or session['status'] != 'complete':
                continue
            start, end = session['start'], session['end']
            for (device,boot), samples in groups.items():
                if samples[0]['received_at'] > start or samples[-1]['received_at'] < end:
                    continue
                result = evaluate_session(session, [r for r in samples if start <= r['received_at'] <= end])
                if result['metrics']:
                    evaluations.append(dict(device_id=device,boot_id=boot,start=start,end=end,**result))
        return {'evaluations': evaluations}

    @app.get('/api/model/boot')
    def boot_report(device_id: str, boot_id: str):
        with sqlite3.connect(Path(data).resolve().as_uri()+'?mode=ro', uri=True) as db:
            first, last = db.execute(
                'SELECT min(received_at),max(received_at) FROM hardware_readings WHERE device_id=? AND boot_id=?',
                (device_id,boot_id)).fetchone()
        if not first:
            raise HTTPException(404, 'Không tìm thấy lượt thu.')
        item = dict(status='boot', events=[dict(at=first, kind='first'), dict(at=last, kind='last')])
        return report(item, 'device_id=? AND boot_id=?', (device_id, boot_id))

    return app

def main():
    import uvicorn
    p=argparse.ArgumentParser();p.add_argument('--port',type=int,default=8770);a=p.parse_args()
    uvicorn.run(create_app(),host='127.0.0.1',port=a.port)

if __name__=='__main__':main()
