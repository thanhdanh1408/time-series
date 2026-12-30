"""Evaluate locked sensor models on future physical background and explicitly labelled corruption copies."""
import argparse
import hashlib
import json
from pathlib import Path
import sqlite3
from datetime import datetime,timezone
import numpy as np
import pandas as pd
from sklearn.metrics import confusion_matrix
from lab.sht31_models import Detector,continuous

ROOT=Path(__file__).resolve().parents[1];MODEL=ROOT/'experiments/sht31_model_20261109'
TYPES=['positive_spike','negative_spike','level_shift','drift','stuck_at']

def inject(x,amplitude,seed,kind,width=16):
    x=np.asarray(x,dtype=float);y=x.copy();types=np.full(len(x),'none',dtype=object)
    if kind=='baseline':return y,np.zeros(len(x),dtype=int),types
    rng=np.random.default_rng(seed);occupied=np.zeros(len(x),bool)
    budget=int(len(x)*.05);kinds=TYPES if kind=='mixed' else [kind]
    for k,typ in enumerate(kinds):
      count=budget//len(kinds)+(k<budget%len(kinds))
      if typ.endswith('spike'):
        pool=np.arange(width,len(x));pool=pool[~occupied[pool]]
        selected=rng.choice(pool,min(count,len(pool)),replace=False)
        y[selected]=x[selected]+(-amplitude if typ=='negative_spike' else amplitude)
        occupied[selected]=True;types[selected]=typ
      else:
        remaining=count
        for _ in range(1000):
          if remaining<=0:break
          size=min(remaining,int(rng.integers(6,19)));begin=int(rng.integers(width,len(x)-size+1));end=begin+size
          if occupied[begin:end].any():continue
          if typ=='level_shift':y[begin:end]=x[begin:end]+amplitude
          elif typ=='drift':y[begin:end]=x[begin:end]+np.linspace(amplitude/size,amplitude,size)
          else:y[begin:end]=x[begin-1]
          occupied[begin:end]=True;types[begin:end]=typ;remaining-=size
    y=np.clip(y,-40,125);labels=(np.abs(y-x)>1e-9).astype(int);types[labels==0]='none'
    return y,labels,types

def metrics(y,p):
    tn,fp,fn,tp=map(int,confusion_matrix(y,p,labels=[0,1]).ravel())
    return {'tp':tp,'fp':fp,'fn':fn,'tn':tn,'precision':tp/(tp+fp) if tp+fp else 0,
      'recall':tp/(tp+fn) if tp+fn else 0,'f1':2*tp/(2*tp+fp+fn) if 2*tp+fp+fn else 0,
      'alarm_rate':float(np.mean(p)),'n':len(y)}

def main():
    p=argparse.ArgumentParser();p.add_argument('--end-at');p.add_argument('--name',default='evaluation_final');a=p.parse_args()
    out=MODEL/a.name;out.mkdir(exist_ok=False)
    lock=json.loads((MODEL/'training_lock.json').read_text())
    assert all(hashlib.sha256((MODEL/rel).read_bytes()).hexdigest()==h for rel,h in lock['files'].items())
    detector=Detector(MODEL/'artifacts');cutoff=detector.meta['training_cutoff_id']
    end=a.end_at or datetime.now(timezone.utc).isoformat()
    with sqlite3.connect((ROOT/'experiments/sht31_live/sht31.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
      db.row_factory=sqlite3.Row
      rows=[dict(r) for r in db.execute('SELECT * FROM hardware_readings WHERE id>? AND received_at<=? ORDER BY id',(cutoff,end))]
    assert len(rows)>=600,'Need >=600 future readings for the planned sensor evaluation'
    # Preserve gaps/errors and record exclusion; score only within contiguous valid blocks.
    blocks=[];run=[]
    for row in rows:
      if row['sensor_status']!='ok':
        if run:blocks.append(run)
        run=[];continue
      if run and not continuous(run[-1],row):blocks.append(run);run=[]
      run.append(row)
    if run:blocks.append(run)
    eligible=[b for b in blocks if len(b)>=100]
    assert eligible,'No contiguous eligible future block'
    pd.DataFrame(rows).drop(columns=['raw_json','payload_sha256']).to_csv(out/'physical_future_background.csv',index=False)
    amplitude=max(.2,3*detector.meta['train_std_c']);records=[]
    for bid,block in enumerate(eligible):
      x=np.array([r['temperature_c'] for r in block]);width=detector.meta['window']
      for seed in [3101,3102,3103]:
        for scenario in ['baseline',*TYPES,'mixed']:
          vals,y,types=inject(x,amplitude,seed,scenario,width)
          scores=detector.batch(vals)
          prediction=pd.DataFrame({'source_reading_id':[r['id'] for r in block],
            'original_temperature_c':x,'input_temperature_c':vals,'injected_label':y,'injected_type':types})
          for method,score in scores.items():
            threshold=detector.meta['thresholds'][method];pred=score>threshold
            records.append({'block':bid,'seed':seed,'scenario':scenario,'method':method,
              'threshold':threshold,**metrics(y[width-1:],pred)})
            prediction[method+'_score']=np.r_[np.full(width-1,np.nan),score]
            prediction[method+'_label']=np.r_[np.full(width-1,np.nan),pred.astype(float)]
          prediction.to_csv(out/f'block{bid}_seed{seed}_{scenario}_corruption_copy.csv',index=False)
    df=pd.DataFrame(records);df.to_csv(out/'metrics.csv',index=False)
    # Aggregate counts over blocks, separately for each injection seed.
    totals=df.groupby(['seed','scenario','method'])[['tp','fp','fn','tn','n']].sum().reset_index()
    for col,num,den in [('precision',totals.tp,totals.tp+totals.fp),('recall',totals.tp,totals.tp+totals.fn),('f1',2*totals.tp,2*totals.tp+totals.fp+totals.fn)]:
      totals[col]=(num/den.replace(0,np.nan)).fillna(0)
    totals['alarm_rate']=(totals.tp+totals.fp)/totals.n
    totals.to_csv(out/'micro_metrics.csv',index=False)
    # Actual online outputs: no physical TP/FP/FN/TN without an operator-defined target and labels.
    with sqlite3.connect(MODEL/'inference.sqlite3') as db:
      db.row_factory=sqlite3.Row
      online=[dict(r) for r in db.execute('SELECT * FROM predictions WHERE reading_id>? AND received_at<=? ORDER BY reading_id',(cutoff,end))]
    measured={name:[] for name in ['isolation_forest','lstm_autoencoder']};times={k:[] for k in measured}
    for row in online:
      if row['state']!='ok':continue
      for method,m in json.loads(row['models_json']).items():measured[method].append(m['label']);times[method].append(m['inference_ms'])
    actual={name:{'scored':len(labels),'alarms':sum(labels),'observed_background_alarm_rate':float(np.mean(labels)) if labels else None,
      'inference_median_ms':float(np.median(times[name])) if labels else None,'inference_p95_ms':float(np.quantile(times[name],.95)) if labels else None} for name,labels in measured.items()}
    result={'status':'completed','evaluated_at':datetime.now(timezone.utc).isoformat(),'end_at':end,
      'future_physical_samples':len(rows),'first_id':rows[0]['id'],'last_id':rows[-1]['id'],
      'eligible_blocks':[len(b) for b in eligible],'sensor_errors':sum(r['sensor_status']!='ok' for r in rows),
      'amplitude_c':amplitude,'model_frozen_before_test':True,'actual_online_background':actual,
      'training_temperature_range_c':[float(detector.scaler.data_min_[0]),float(detector.scaler.data_max_[0])],
      'future_temperature_range_c':[min(r['temperature_c'] for r in rows if r['sensor_status']=='ok'),max(r['temperature_c'] for r in rows if r['sensor_status']=='ok')],
      'future_valid_samples_outside_training_range':sum(r['sensor_status']=='ok' and not detector.scaler.data_min_[0]<=r['temperature_c']<=detector.scaler.data_max_[0] for r in rows),
      'physical_anomaly_precision_recall_f1':None,
      'interpretation':'P/R/F1 refer ONLY to synthetic corruptions superimposed on future real temperature background; unmodified values are not certified normal. One device/session, not external physical validation.'}
    (out/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))

if __name__=='__main__':main()
