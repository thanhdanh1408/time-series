import json
import sqlite3
import threading
from .common import ROOT, utcnow


class Store:
    def __init__(self,path=None):
        self.lock=threading.RLock()
        self.db=sqlite3.connect(str(path or ROOT/"runtime/lab.sqlite3"),check_same_thread=False,timeout=15)
        self.db.row_factory=sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA foreign_keys=ON;
        CREATE TABLE IF NOT EXISTS runs (
            id TEXT PRIMARY KEY, scenario TEXT NOT NULL, fault TEXT NOT NULL,
            created_at TEXT NOT NULL, status TEXT NOT NULL, total_expected INTEGER DEFAULT 0,
            published INTEGER DEFAULT 0, duplicates INTEGER DEFAULT 0, errors INTEGER DEFAULT 0,
            detail TEXT DEFAULT '', config_json TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS readings (
            id INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES runs(id), message_id TEXT NOT NULL UNIQUE,
            device_id TEXT NOT NULL, timestamp TEXT NOT NULL, value REAL NOT NULL,
            sequence_number INTEGER NOT NULL, sent_at TEXT NOT NULL, received_at TEXT NOT NULL,
            state TEXT NOT NULL, reason TEXT DEFAULT '', processed_at TEXT,
            UNIQUE(run_id,device_id,timestamp)
        );
        CREATE INDEX IF NOT EXISTS ix_readings_run_device_time ON readings(run_id,device_id,timestamp);
        CREATE TABLE IF NOT EXISTS predictions (
            id INTEGER PRIMARY KEY, reading_id INTEGER NOT NULL REFERENCES readings(id),
            model TEXT NOT NULL, model_version TEXT NOT NULL, score REAL NOT NULL,
            threshold REAL NOT NULL, label INTEGER NOT NULL, inference_ms REAL NOT NULL,
            end_to_end_ms REAL NOT NULL, detected_at TEXT NOT NULL,
            UNIQUE(reading_id,model)
        );
        CREATE TABLE IF NOT EXISTS events (
            id INTEGER PRIMARY KEY, run_id TEXT, created_at TEXT NOT NULL, kind TEXT NOT NULL,
            message TEXT NOT NULL
        );
        """)
        # Only runs from an interrupted previous process are marked interrupted.
        self.db.execute("UPDATE runs SET status='interrupted' WHERE status IN ('publishing','draining')")
        self.db.execute("UPDATE readings SET state='inference_error',reason='Process interrupted before completion' WHERE state='pending'")
        self.db.commit()

    def execute(self,sql,args=()):
        with self.lock:
            cursor=self.db.execute(sql,args); self.db.commit();return cursor.lastrowid

    def query(self,sql,args=()):
        with self.lock:return [dict(row) for row in self.db.execute(sql,args).fetchall()]

    def create_run(self,run,scenario,fault,config):
        self.execute("INSERT INTO runs(id,scenario,fault,created_at,status,config_json) VALUES(?,?,?,?,?,?)",
                     (run,scenario,fault,utcnow(),"publishing",json.dumps(config)))

    def update_run(self,run,**values):
        allowed={"status","total_expected","published","detail"}
        if not set(values)<=allowed:raise ValueError("Invalid run fields")
        if values:self.execute("UPDATE runs SET "+",".join(k+"=?" for k in values)+" WHERE id=?",tuple(values.values())+(run,))

    def event(self,run,kind,message):
        self.execute("INSERT INTO events(run_id,created_at,kind,message) VALUES(?,?,?,?)",(run,utcnow(),kind,str(message)[:2000]))

    def ingest(self,payload,received):
        with self.lock:
            run=payload["run_id"]
            if not self.db.execute("SELECT 1 FROM runs WHERE id=?",(run,)).fetchone():
                raise ValueError("Unknown run_id")
            try:
                cur=self.db.execute("INSERT INTO readings(run_id,message_id,device_id,timestamp,value,sequence_number,sent_at,received_at,state) VALUES(?,?,?,?,?,?,?,?,?)",
                    (run,payload["message_id"],payload["device_id"],payload["timestamp"],payload["measurements"]["flow"],payload["sequence_number"],payload["sent_at"],received,"pending"))
            except sqlite3.IntegrityError:
                self.db.execute("UPDATE runs SET duplicates=duplicates+1 WHERE id=?",(run,))
                self.db.commit();return None
            self.db.commit();return cur.lastrowid

    def finish(self,reading,state,outputs,sent_at,received_at,reason=""):
        from datetime import datetime
        detected=utcnow()
        e2e=(datetime.fromisoformat(detected)-datetime.fromisoformat(sent_at)).total_seconds()*1000
        with self.lock:
            self.db.execute("UPDATE readings SET state=?,processed_at=?,reason=? WHERE id=?",(state,detected,reason,reading))
            for model,out in outputs.items():
                self.db.execute("INSERT INTO predictions(reading_id,model,model_version,score,threshold,label,inference_ms,end_to_end_ms,detected_at) VALUES(?,?,?,?,?,?,?,?,?)",
                                (reading,model,out["model_version"],out["score"],out["threshold"],out["label"],out["inference_ms"],e2e,detected))
            self.db.commit()

    def close(self):
        with self.lock:self.db.close()

