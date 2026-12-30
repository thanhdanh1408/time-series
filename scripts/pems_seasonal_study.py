"""Controlled calendar-residual preprocessing; train-only reference curve, observed test exploratory."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import MinMaxScaler
from lab.models import windows,if_features,ae_scores,choose_threshold,metrics,build_ae,fit_ae
from lab.data import inject
from lab.common import tensorflow

ROOT=Path(__file__).resolve().parents[1];BASE=ROOT/'experiments/baseline_replay'
OUT=ROOT/'experiments/pems_seasonal_20261109'

def now():return datetime.now(timezone.utc).isoformat()
def save(path,obj):path.write_text(json.dumps(obj,indent=2),encoding='utf-8')
def keys(frame):
    t=pd.to_datetime(frame.timestamp,utc=True)-pd.Timedelta(hours=8)
    return ((t.dt.dayofweek>=5).to_numpy(int)*288+(t.dt.hour*12+t.dt.minute//5).to_numpy())
def curve(frame):
    key=keys(frame);means=np.array([np.median(frame.value.to_numpy()[key==k]) for k in range(576)])
    assert np.isfinite(means).all()
    values=means.reshape(2,288)
    # Fixed 13-slot cyclic smoothing (~65 minutes), derived solely from train.
    return np.mean([np.roll(values,offset,axis=1) for offset in range(-6,7)],axis=0).ravel()
def read(device,split,scenario='base'):return pd.read_csv(BASE/f'data/processed/{device}_{split}_{scenario}.csv')

def main():
    OUT.mkdir(exist_ok=False)
    save(OUT/'protocol.json',{'declared_at':now(),'comparison':'raw W24 previous seed study vs train-only calendar residual W24',
      'calendar':'fixed UTC-08; weekday/weekend x 288 five-minute slots; train medians, cyclic smoothing13 slots',
      'seeds':[42,43,44],'window':24,'common_warmup':47,'IF':'100 trees, max_samples256',
      'LSTM':'32/16, train stride6, max12 epochs patience3; window and last-point scores from same weights',
      'threshold':'separate validation mixed F1, validation background alarm <=5%',
      'test_injection_seeds':[2026,2027,2028,2029],'scope':'previously observed test, exploratory; no future values or test labels fit seasonal curves/scaler/weights/thresholds',
      'raw_comparator':'pems_controlled_20261109 retrained_w24; same architecture/seeds/train/validation/injections'})
    tf=tensorflow();profiles=json.loads((BASE/'data/manifest.json').read_text())['profiles'];locks=[]
    for profile in profiles:
      device=profile['device_id'];tr=read(device,'train');vb=read(device,'validation');vm=read(device,'validation','mixed')
      truth=pd.read_csv(BASE/f'data/processed/{device}_validation_mixed_truth.csv').y_true.to_numpy()[47:]
      reference=curve(tr)
      for seed in [42,43,44]:
        print(device,seed,flush=True);tf.keras.backend.clear_session();tf.keras.utils.set_random_seed(seed)
        dest=OUT/f'{device}_seed{seed}';dest.mkdir()
        np.save(dest/'seasonal_reference.npy',reference)
        resid=tr.value.to_numpy()-reference[keys(tr)];scaler=MinMaxScaler().fit(resid.reshape(-1,1))
        def wins(frame):
          values=frame.value.to_numpy()-reference[keys(frame)]
          return windows(scaler.transform(values.reshape(-1,1))[:,0],24)
        train_w,base_w,mix_w=wins(tr),wins(vb),wins(vm)
        forest=IsolationForest(n_estimators=100,max_samples=256,contamination='auto',random_state=seed,n_jobs=1).fit(if_features(train_w))
        ae=build_ae(24);history=fit_ae(ae,train_w[::6],base_w[::6],seed)
        pd.DataFrame(history).to_csv(dest/'history.csv',index=False);joblib.dump(scaler,dest/'scaler.joblib')
        joblib.dump(forest,dest/'if.joblib');ae.save(dest/'ae.keras')
        methods=[]
        for method in ['isolation_forest','window_mse','last_point_mse']:
          bg=(-forest.score_samples(if_features(base_w)) if method=='isolation_forest' else ae_scores(ae,base_w,mode=method))[24:]
          score=(-forest.score_samples(if_features(mix_w)) if method=='isolation_forest' else ae_scores(ae,mix_w,mode=method))[24:]
          threshold,m,fpr=choose_threshold(bg,score,truth)
          methods.append({'method':method,'threshold':threshold,'validation_metrics':m,'validation_background_alarm_rate':fpr})
        entry={'device_id':device,'seed':seed,'folder':dest.name,'methods':methods};save(dest/'calibration.json',entry);locks.append(entry)
    hashes={p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.rglob('*') if p.is_file()}
    save(OUT/'training_lock.json',{'locked_at':now(),'test_used_for_selection':False,'files':hashes})
    results=[]
    for entry in locks:
      device=entry['device_id'];dest=OUT/entry['folder'];scaler=joblib.load(dest/'scaler.joblib')
      reference=np.load(dest/'seasonal_reference.npy');forest=joblib.load(dest/'if.joblib');ae=tf.keras.models.load_model(dest/'ae.keras',compile=False)
      frame=read(device,'test');profile=next(p for p in profiles if p['device_id']==device);ref=reference[keys(frame)]
      for seed in [2026,2027,2028,2029]:
        vals,y,types=inject(frame.value.to_numpy(),profile['injection_scale'],seed+profile['node_index'],'mixed')
        w=windows(scaler.transform((vals-ref).reshape(-1,1))[:,0],24)
        for config in entry['methods']:
          method=config['method'];scores=(-forest.score_samples(if_features(w)) if method=='isolation_forest' else ae_scores(ae,w,mode=method))[24:]
          results.append({'device_id':device,'training_seed':entry['seed'],'injection_seed':seed,'method':method,
            'threshold':config['threshold'],**metrics(y[47:],scores>config['threshold'])})
      print('Test scored',entry['folder'],flush=True)
    d=pd.DataFrame(results);d.to_csv(OUT/'test_metrics.csv',index=False)
    total=d.groupby(['training_seed','injection_seed','method'])[['tp','fp','fn','tn']].sum().reset_index()
    for key,numerator,denominator in [('precision',total.tp,total.tp+total.fp),('recall',total.tp,total.tp+total.fn),('f1',2*total.tp,2*total.tp+total.fp+total.fn)]:
      total[key]=(numerator/denominator.replace(0,np.nan)).fillna(0)
    total.to_csv(OUT/'micro_metrics.csv',index=False)
    save(OUT/'result.json',{'status':'completed','finished_at':now(),'metric_rows':len(results),'scope':'train-only calendar preprocessing, observed PeMS04 test exploratory'})

if __name__=='__main__':main()
