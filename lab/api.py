import asyncio
from contextlib import asynccontextmanager
import json
from math import isclose
from pathlib import Path
import time

import numpy as np
import pandas as pd
from fastapi import FastAPI,HTTPException,Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel,Field
from typing import Literal

from .excel_export import export_response
import plotly

from .common import CONFIG,ROOT,CODE_ROOT,load_json,utcnow
from .data import TYPES,read_truth
from .label_csv import LABEL_COLUMNS, read_labeled_rows, sample_key
from .models import Detector,StreamEngine,metrics
from .store import Store
from .mqtt_runtime import MQTTService
from .replay import ReplayController

state={}


@asynccontextmanager
async def lifespan(app):
    status=ROOT/"artifacts/training_status.json"
    if not status.exists() or load_json(status)["status"]!="complete":
        raise RuntimeError("Run python -m lab.data and python -m lab.train first")
    manifest=load_json(ROOT/"data/manifest.json")
    detectors={p["device_id"]:Detector(p["device_id"]) for p in manifest["profiles"]}
    # Warm TensorFlow calls before accepting replay requests.
    for device,detector in detectors.items():
        frame=pd.read_csv(ROOT/f"data/processed/{device}_train_base.csv")
        detector.score(frame.value.to_numpy()[-max(CONFIG["window_candidates"]):])
    store=Store();service=MQTTService(store,StreamEngine(detectors));controller=ReplayController(store,service)
    state.update(store=store,service=service,controller=controller,detectors=detectors,started=utcnow())
    await service.start()
    try:yield
    finally:
        controller.stop()
        if controller.thread:await asyncio.to_thread(controller.thread.join,5)
        await service.close();store.close()


app=FastAPI(title="IoT Outlier Lab",version="0.1.0",lifespan=lifespan)
app.mount("/static",StaticFiles(directory=str(CODE_ROOT/"static")),name="static")
app.mount("/figures",StaticFiles(directory=str(ROOT/"reports/figures")),name="figures")


@app.get("/")
def index():return FileResponse(CODE_ROOT/"static/index.html")


@app.get("/static-plotly.js",include_in_schema=False)
def plotly_js():return FileResponse(Path(plotly.__file__).parent/"package_data/plotly.min.js",media_type="text/javascript")


@app.get("/api/health")
def health():
    service=state["service"]
    return {"status":"ready" if service.subscribed.is_set() else "connecting","mqtt_connected":service.connected.is_set(),
            "mqtt_port":CONFIG["mqtt_port"],"queue_depth":service.work.qsize(),"ingestion_errors":service.errors,
            "started_at":state["started"],"devices":list(state["detectors"]),
            "experiment_id":ROOT.name,"code_root":str(CODE_ROOT)}


@app.get("/api/catalog")
def catalog():
    return {"manifest":load_json(ROOT/"data/manifest.json"),"config":CONFIG,
            "models":{d:x.meta for d,x in state["detectors"].items()},
            "scenarios":["baseline","mixed"]+TYPES,"faults":["none","duplicate","missing","reconnect"],
            "experiment":load_json(ROOT/"experiment.json")}


@app.get("/api/experiments")
def experiments():
    return {"validation":pd.read_csv(ROOT/"reports/validation_candidates.csv").fillna("").to_dict("records"),
            "test":pd.read_csv(ROOT/"reports/test_metrics.csv").fillna("").to_dict("records") if (ROOT/"reports/test_metrics.csv").exists() else [],
            "latency":{d:load_json(ROOT/f"artifacts/{d}/latency.json") for d in state["detectors"]}}


class ReplayRequest(BaseModel):
    scenario:Literal["baseline","mixed","positive_spike","negative_spike","level_shift","drift","stuck_at"]="mixed"
    fault:Literal["none","duplicate","missing","reconnect"]="none"
    ticks:int=Field(default=360,ge=60,le=3399)
    interval:float=Field(default=.1,ge=.01,le=5)


@app.post("/api/replay")
def start_replay(req:ReplayRequest):
    if not (ROOT/"reports/test_metrics.csv").exists():
        raise HTTPException(409,"Evaluate the locked experiment before replaying its test data")
    try:run=state["controller"].start(**req.model_dump())
    except ValueError as exc:raise HTTPException(409,str(exc))
    return {"run_id":run}


@app.post("/api/replay/stop")
def stop_replay():state["controller"].stop();return {"status":"stop_requested"}


@app.get("/api/runs")
def runs():
    return state["store"].query("""SELECT runs.*, (SELECT count(*) FROM readings r WHERE r.run_id=runs.id) stored,
        (SELECT count(*) FROM readings r WHERE r.run_id=runs.id AND r.state='pending') pending
        FROM runs ORDER BY created_at DESC LIMIT 50""")


def get_run(run):
    result=state["store"].query("SELECT * FROM runs WHERE id=?",(run,))
    if not result:raise HTTPException(404,"Run not found")
    return result[0]


REFERENCE_FIELDS = ("sample_index", "original_value", "injected_value", *LABEL_COLUMNS)
MODEL_NAMES = ("isolation_forest", "lstm_autoencoder")
MODEL_FIELDS = ("label", "score", "threshold", "model_version", "inference_ms",
                "end_to_end_ms", "detected_at")
READING_FIELDS = ("run_id", "message_id", "device_id", "timestamp", "sequence_number",
                  "value", "state", "sent_at", "received_at")


def attach_reference(rows, scenario):
    references = {}
    for device in {row["device_id"] for row in rows} & state["detectors"].keys():
        path = ROOT / f"data/processed/{device}_test_{scenario}_truth.csv"
        references.update(read_labeled_rows(path))
    for row in rows:
        reference = references.get(sample_key(row))
        if reference and isclose(float(reference["injected_value"]), row["value"],
                                 rel_tol=1e-12, abs_tol=1e-12):
            row.update({
                "sample_index": int(reference["sample_index"]),
                "original_value": float(reference["original_value"]),
                "injected_value": float(reference["injected_value"]),
                **{field: reference[field] for field in LABEL_COLUMNS},
            })
        else:
            row.update(dict.fromkeys(REFERENCE_FIELDS))
    return rows


@app.get("/api/series")
def series(run_id:str,device_id:str,limit:int=Query(2000,ge=1,le=15000)):
    run=get_run(run_id)
    if device_id not in state["detectors"]:raise HTTPException(404,"Device not found")
    rows=state["store"].query("""SELECT r.id,r.device_id,r.timestamp,r.value,r.state,r.sequence_number,
          p.model,p.score,p.threshold,p.label,p.inference_ms,p.end_to_end_ms
          FROM (SELECT * FROM readings WHERE run_id=? AND device_id=? ORDER BY timestamp DESC LIMIT ?) r
          LEFT JOIN predictions p ON p.reading_id=r.id ORDER BY r.timestamp""",(run_id,device_id,limit))
    return attach_reference(rows, run["scenario"])


@app.get("/api/alerts")
def alerts(run_id:str,device_id:str="",limit:int=Query(100,ge=1,le=1000)):
    get_run(run_id)
    return state["store"].query("""SELECT r.timestamp,r.device_id,r.value,p.model,p.score,p.threshold,
         p.model_version,p.detected_at FROM predictions p JOIN readings r ON r.id=p.reading_id
         WHERE r.run_id=? AND p.label=1 AND (?='' OR r.device_id=?)
         ORDER BY r.timestamp DESC LIMIT ?""",(run_id,device_id,device_id,limit))


@app.get("/api/events")
def events(run_id:str):
    get_run(run_id)
    return state["store"].query("SELECT * FROM events WHERE run_id=? OR run_id IS NULL ORDER BY id DESC LIMIT 100",(run_id,))


@app.get("/api/evaluate/{run_id}")
def evaluate(run_id:str):
    run=get_run(run_id);store=state["store"]
    rows=store.query("""SELECT r.device_id,r.timestamp,r.value,r.state,p.* FROM readings r
                        JOIN predictions p ON p.reading_id=r.id WHERE r.run_id=? ORDER BY r.timestamp""",(run_id,))
    out=[]
    for device in state["detectors"]:
        truth=read_truth(device,"test",run["scenario"])
        truth["timestamp"]=pd.to_datetime(truth.timestamp,utc=True)
        offline=pd.read_csv(ROOT/f"reports/{device}_test_{run['scenario']}_predictions.csv")
        offline["timestamp"]=pd.to_datetime(offline.timestamp,utc=True)
        for model in ["isolation_forest","lstm_autoencoder"]:
            subset=[r for r in rows if r["device_id"]==device and r["model"]==model]
            if not subset:continue
            frame=pd.DataFrame(subset);frame["timestamp"]=pd.to_datetime(frame.timestamp,utc=True)
            merged=frame.merge(truth[["timestamp","y_true","anomaly_type"]],on="timestamp",validate="one_to_one")
            m=metrics(merged.y_true,merged.label)
            parity=merged.merge(offline[["timestamp",model+"_score",model+"_label"]],on="timestamp")
            delta=np.abs(parity.score-parity[model+"_score"])
            out.append({"device_id":device,"model":model,**m,
                        "latency_median_ms":float(frame.inference_ms.median()),"latency_p95_ms":float(frame.inference_ms.quantile(.95)),
                        "e2e_p95_ms":float(frame.end_to_end_ms.quantile(.95)),
                        "offline_label_agreement":float(np.mean(parity.label==parity[model+"_label"])),
                        "max_score_difference":float(delta.max()),
                        "parity_expected":run["fault"]!="missing"})
    counts=store.query("SELECT state,count(*) n FROM readings WHERE run_id=? GROUP BY state",(run_id,))
    return {"run":run,"states":counts,"metrics":out,"label_policy":"Injected corruptions; background not expert-certified normal."}


@app.get("/api/export/{run_id}")
def export(run_id: str, format: Literal["csv", "xlsx"] = "csv"):
    run=get_run(run_id)
    rows=state["store"].query("""SELECT r.id,r.run_id,r.message_id,r.device_id,r.timestamp,r.sequence_number,
         r.value,r.state,r.sent_at,r.received_at,
         p.model,p.model_version,p.score,p.threshold,p.label,p.inference_ms,p.end_to_end_ms,p.detected_at
         FROM readings r LEFT JOIN predictions p ON r.id=p.reading_id WHERE r.run_id=? ORDER BY r.timestamp,r.device_id,p.model""",(run_id,))
    samples = {}
    for row in rows:
        sample = samples.get(row["id"])
        if sample is None:
            sample = {field: row[field] for field in READING_FIELDS}
            sample["scenario"] = run["scenario"]
            samples[row["id"]] = sample
        if row["model"] in MODEL_NAMES:
            sample.update({f'{row["model"]}_{field}': row[field] for field in MODEL_FIELDS})
    samples = attach_reference(list(samples.values()), run["scenario"])
    fields = (*READING_FIELDS, "scenario", *REFERENCE_FIELDS,
              *(f"{model}_{field}" for model in MODEL_NAMES for field in MODEL_FIELDS))
    return export_response(samples, fields, format=format, filename=run_id, sheet_name="PeMS")


if __name__=="__main__":
    import uvicorn
    uvicorn.run("lab.api:app",host=CONFIG["api_host"],port=CONFIG["api_port"],log_level="info")
