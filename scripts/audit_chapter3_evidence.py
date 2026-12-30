"""Independent count/hash/split audit of saved evidence; no training or publishing."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import joblib
import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]

def check_counts(labels,prediction,record):
    y=np.asarray(labels,dtype=int);p=np.asarray(prediction,dtype=int)
    actual={'tp':int(((y==1)&(p==1)).sum()),'fp':int(((y==0)&(p==1)).sum()),
      'fn':int(((y==1)&(p==0)).sum()),'tn':int(((y==0)&(p==0)).sum()),'n':len(y)}
    for k,v in actual.items():assert int(record[k])==v,(k,v,record[k])

def main():
    checked=0;hashes=0;paired=0;scalers=0
    for name in ['confirmation_pems08_20261109','confirmation_pems08_calendar_20261109']:
      folder=ROOT/'experiments'/name;lock=json.loads((folder/'training_lock.json').read_text())
      for rel,h in lock['files'].items():assert hashlib.sha256((folder/rel).read_bytes()).hexdigest()==h;hashes+=1
      metrics=pd.read_csv(folder/'test_metrics.csv')
      with np.load(folder/'PEMS08.npz',allow_pickle=False) as z:raw=z['data']
      cut=int(len(raw)*.6);cut2=cut+int(len(raw)*.2)
      for node in [0,1,2]:
        train=raw[:cut,node,0].astype(float)
        for seed in [42,43,44]:
          art=folder/f'node{node}_seed{seed}';scaler=joblib.load(art/'scaler.joblib')
          if (art/'seasonal_reference.npy').exists():
            reference=np.load(art/'seasonal_reference.npy')
            t=pd.date_range('2016-07-01',periods=cut,freq='5min')
            keys=np.asarray(t.dayofweek>=5,int)*288+t.hour*12+t.minute//5
            fitted=train-reference[keys]
          else:fitted=train
          assert np.isclose(scaler.data_min_[0],fitted.min()) and np.isclose(scaler.data_max_[0],fitted.max())
          scalers+=1
          for scenario in metrics.scenario.unique():
            frame=pd.read_csv(folder/f'node{node}_seed{seed}_{scenario}_test.csv')
            assert np.array_equal(frame.injected_label.to_numpy(int),(np.abs(frame.input_value-frame.original_value)>1e-9).to_numpy(int))
            assert frame.sample_index.min()==cut2 and frame.sample_index.max()==len(raw)-1
            for model in ['isolation_forest','lstm_autoencoder']:
              row=metrics[(metrics.node==node)&(metrics.training_seed==seed)&(metrics.scenario==scenario)&(metrics.method==model)].iloc[0]
              assert frame[model+'_prediction'].iloc[:47].isna().all()
              check_counts(frame.injected_label.iloc[47:],frame[model+'_prediction'].iloc[47:],row);checked+=1
    left=ROOT/'experiments/confirmation_pems08_20261109';right=ROOT/'experiments/confirmation_pems08_calendar_20261109'
    assert hashlib.sha256((left/'PEMS08.npz').read_bytes()).digest()==hashlib.sha256((right/'PEMS08.npz').read_bytes()).digest()
    for node in [0,1,2]:
      for scenario in ['baseline','mixed','positive_spike','negative_spike','level_shift','drift','stuck_at']:
        a=pd.read_csv(left/f'node{node}_seed42_{scenario}_test.csv');b=pd.read_csv(right/f'node{node}_seed42_{scenario}_test.csv')
        for field in ['sample_index','original_value','input_value','injected_label']:assert np.allclose(a[field],b[field],rtol=1e-12,atol=1e-9)
        paired+=1
    model=ROOT/'experiments/sht31_model_20261109';lock=json.loads((model/'training_lock.json').read_text())
    for rel,h in lock['files'].items():assert hashlib.sha256((model/rel).read_bytes()).hexdigest()==h;hashes+=1
    frame=pd.read_csv(model/'background_snapshot.csv');train=frame[frame.split=='train'];valid=frame[frame.split=='validation']
    assert train.id.max()<valid.id.min() and len(train)==613 and len(valid)==154
    scaler=joblib.load(model/'artifacts/scaler.joblib');assert scaler.data_min_[0]==train.temperature_c.min() and scaler.data_max_[0]==train.temperature_c.max()
    phase=pd.read_csv(model/'operator_evaluation/operator_phases_and_predictions.csv');evaluation=json.loads((model/'operator_evaluation/result.json').read_text())
    phase=phase[phase.phase_label.notna() & (phase.model_state=='ok')]
    for name in ['isolation_forest','lstm_autoencoder']:
      check_counts(phase.phase_label,phase[name+'_label'],evaluation['phase_agreement_metrics'][name]);checked+=1
    future=model/'evaluation_final'
    if (future/'metrics.csv').exists():
      future_metrics=pd.read_csv(future/'metrics.csv')
      for _,m in future_metrics.iterrows():
        frame=pd.read_csv(future/f'block{int(m.block)}_seed{int(m.seed)}_{m.scenario}_corruption_copy.csv')
        actual=(np.abs(frame.input_temperature_c-frame.original_temperature_c)>1e-9).to_numpy(int)
        assert np.array_equal(actual,frame.injected_label.to_numpy(int))
        assert frame.source_reading_id.min()>767
        assert frame[m.method+'_score'].iloc[:15].isna().all()
        check_counts(frame.injected_label.iloc[15:],frame[m.method+'_label'].iloc[15:],m);checked+=1
    with sqlite3.connect((ROOT/'experiments/sht31_live/sht31.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
      devices=[r[0] for r in db.execute('SELECT DISTINCT device_id FROM hardware_readings')]
    assert devices==['esp32_sht31_01'],'Unexpected fixture or device in the physical database'
    result={'status':'passed','checked_at':datetime.now(timezone.utc).isoformat(),'metric_rows_recounted':checked,
      'training_lock_files_verified':hashes,'train_only_scalers_checked':scalers+1,'paired_input_scenarios_checked':paired,
      'physical_database_device_ids':devices,'scope':'integrity of saved files/counts/splits, not proof of physical anomaly ground truth or G1'}
    (ROOT/'verification/chapter3_evidence_audit.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))

if __name__=='__main__':main()
