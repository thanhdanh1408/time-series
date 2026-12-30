"""Compare frozen alerts with operator-declared environmental phases, never sensor-failure truth."""
import json
from pathlib import Path
import sqlite3
from datetime import datetime,timedelta,timezone
import numpy as np
import pandas as pd
from scripts.evaluate_sht31 import metrics

ROOT=Path(__file__).resolve().parents[1];MODEL=ROOT/'experiments/sht31_model_20261109'

def main():
    out=MODEL/'operator_evaluation';out.mkdir(exist_ok=False)
    protocol={'declared_at':datetime.now(timezone.utc).isoformat(),
      'target':'operator-declared hand-near intervention phase vs preceding background phase; not a sensor fault',
      'boundary_exclusion_seconds':5,'recovery':'reported separately, no automatic normal label',
      'time_alignment':'PC received_at to PC button journal; boundary uncertainty excluded by 5s margin',
      'thresholds':'frozen before operator experiment; no tuning on these labels',
      'minimum_seconds_per_phase':30,'uncertainty':'operator declaration does not independently verify exact physical action or abnormality'}
    (out/'protocol.json').write_text(json.dumps(protocol,indent=2),encoding='utf-8')
    journal=[json.loads(s) for s in (MODEL/'operator_journal.jsonl').read_text(encoding='utf-8').splitlines()]
    sequence=['background_start','intervention_start','recovery_start','finish'];session=[]
    for event in journal:
      if event['kind']=='background_start':session=[event]
      elif session and len(session)<4 and event['kind']==sequence[len(session)]:session.append(event)
      if len(session)==4:break
    assert len(session)==4,'Need complete ordered operator journal'
    times=[datetime.fromisoformat(e['at']) for e in session]
    assert all((b-a).total_seconds()>=30 for a,b in zip(times,times[1:])),'Operator phases too short'
    (out/'operator_journal.json').write_text(json.dumps(session,indent=2),encoding='utf-8')
    with sqlite3.connect((ROOT/'experiments/sht31_live/sht31.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
      db.row_factory=sqlite3.Row
      rows=[dict(r) for r in db.execute('SELECT * FROM hardware_readings WHERE received_at>=? AND received_at<=? ORDER BY id',(times[0].isoformat(),times[-1].isoformat()))]
    with sqlite3.connect(MODEL/'inference.sqlite3') as db:
      db.row_factory=sqlite3.Row
      preds={r['reading_id']:dict(r) for r in db.execute('SELECT * FROM predictions WHERE received_at>=? AND received_at<=?',(times[0].isoformat(),times[-1].isoformat()))}
    records=[]
    for row in rows:
      at=datetime.fromisoformat(row['received_at']);label=None;phase='boundary_or_recovery'
      if times[0]+timedelta(seconds=5)<=at<times[1]-timedelta(seconds=5):label=0;phase='operator_background'
      elif times[1]+timedelta(seconds=5)<=at<times[2]-timedelta(seconds=5):label=1;phase='operator_hand_near'
      elif times[2]+timedelta(seconds=5)<=at<times[3]-timedelta(seconds=5):phase='recovery_unlabelled'
      pred=preds.get(row['id']);model=json.loads(pred['models_json']) if pred and pred['models_json'] else {}
      record={'reading_id':row['id'],'received_at':row['received_at'],'temperature_c':row['temperature_c'],
        'humidity_pct':row['humidity_pct'],'operator_phase':phase,'phase_label':label,'model_state':pred['state'] if pred else 'not_yet_processed'}
      for name,m in model.items():record[name+'_label']=m['label'];record[name+'_score']=m['score']
      records.append(record)
    frame=pd.DataFrame(records);frame.to_csv(out/'operator_phases_and_predictions.csv',index=False)
    scored=frame[(frame.phase_label.notna()) & (frame.model_state=='ok')]
    assert set(scored.phase_label)=={0.,1.},'Both operator phases need scored records'
    result={'status':'completed','target':protocol['target'],'samples_total':len(frame),'samples_scored':len(scored),
      'phase_durations_seconds':[(b-a).total_seconds() for a,b in zip(times,times[1:])],
      'phase_agreement_metrics':{name:metrics(scored.phase_label.to_numpy(int),scored[name+'_label'].to_numpy(int)) for name in ['isolation_forest','lstm_autoencoder']},
      'phase_measurements':{phase:{'n':len(group),'temperature_median_c':float(group.temperature_c.median()),
           'temperature_min_c':float(group.temperature_c.min()),'temperature_max_c':float(group.temperature_c.max()),
           'humidity_median_pct':float(group.humidity_pct.median())} for phase,group in frame.groupby('operator_phase')},
      'physical_sensor_fault_accuracy':None,'limitations':protocol['uncertainty']}
    (out/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))

if __name__=='__main__':main()
