"""Paired frozen-weight score ablation and training-seed repeat study; no baseline writes."""
import hashlib
import json
import os
from pathlib import Path
import time
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import MinMaxScaler
from lab.models import windows, if_features, ae_scores, choose_threshold, metrics, build_ae, fit_ae
from lab.data import inject
from lab.common import CONFIG, tensorflow

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'experiments/baseline_replay'
OUT=ROOT/'experiments/pems_controlled_20261109'

def save(name,obj):
    p=OUT/name;p.parent.mkdir(parents=True,exist_ok=True)
    p.write_text(json.dumps(obj,indent=2,ensure_ascii=False,allow_nan=False),encoding='utf-8')

def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()

def read(device,split,scenario='base'):
    return pd.read_csv(BASE/f'data/processed/{device}_{split}_{scenario}.csv')

def main():
    OUT.mkdir(exist_ok=False)
    protocol={'created_at':pd.Timestamp.now(tz='UTC').isoformat(),
       'comparison_A':'same baseline scaler, weights and W; window_mse vs last_point_mse, thresholds separately on validation',
       'comparison_B':'three training seeds 42,43,44; fixed W24; 100 IF trees; LSTM32/16; max12 epochs, patience3, train stride6; both AE scores same weights',
       'node_indices':[0,1,2],'test':'previously observed PeMS04 test; exploratory only',
       'injection_seeds':[2026,2027,2028,2029], 'normal_validation_alarm_limit':0.05,
       'selection':'validation mixed, separate threshold per method; test not used to select variants',
       'no_claim':'seed repeats are not an independent physical dataset',
       'baseline_hashes':{str(p.relative_to(BASE)):sha(p) for p in (BASE/'artifacts').rglob('*') if p.is_file()}}
    save('protocol.json',protocol)
    tf=tensorflow();results=[];distributions=[];examples=[];histories=[];locks=[]
    profiles=json.loads((BASE/'data/manifest.json').read_text())['profiles']
    # Fit/calibrate every variant before reading/scoring any test inputs.
    for profile in profiles:
      device=profile['device_id'];folder=BASE/'artifacts'/device
      meta=json.loads((folder/'metadata.json').read_text())
      scaler=joblib.load(folder/'scaler.joblib')
      train=read(device,'train').value.to_numpy()
      vb=read(device,'validation').value.to_numpy();vm=read(device,'validation','mixed').value.to_numpy()
      truth=pd.read_csv(BASE/f'data/processed/{device}_validation_mixed_truth.csv').y_true.to_numpy()
      for source,seed in [('frozen_baseline',42)]+[('retrained_w24',s) for s in [42,43,44]]:
        print(device,source,seed,flush=True)
        dest=OUT/'artifacts'/f'{device}_{source}_{seed}';dest.mkdir(parents=True)
        if source=='frozen_baseline':
          ae=tf.keras.models.load_model(folder/'lstm_autoencoder.keras',compile=False)
          width=meta['lstm_autoencoder']['window']
          forest=joblib.load(folder/'isolation_forest.joblib');ifw=meta['isolation_forest']['window']
        else:
          tf.keras.backend.clear_session();tf.keras.utils.set_random_seed(seed)
          scaler=MinMaxScaler().fit(train.reshape(-1,1));width=ifw=24
          tr=scaler.transform(train.reshape(-1,1))[:,0]
          forest=IsolationForest(n_estimators=100,max_samples=256,contamination='auto',random_state=seed,n_jobs=1)
          forest.fit(if_features(windows(tr,width)))
          ae=build_ae(width)
          history=fit_ae(ae,windows(tr,width)[::6],windows(scaler.transform(vb.reshape(-1,1))[:,0],width)[::6],seed)
          pd.DataFrame(history).to_csv(dest/'history.csv',index=False)
        joblib.dump(scaler,dest/'scaler.joblib');joblib.dump(forest,dest/'if.joblib');ae.save(dest/'ae.keras')
        common=47  # Identical evaluation support to baseline for all W.
        fitted=[]
        for method,w in [('isolation_forest',ifw),('window_mse',width),('last_point_mse',width)]:
          def score(vals):
            wins=windows(scaler.transform(vals.reshape(-1,1))[:,0],w)
            return (-forest.score_samples(if_features(wins)) if method=='isolation_forest' else ae_scores(ae,wins,mode=method))[common-w+1:]
          bg=score(vb);scores=score(vm);labels=truth[common:]
          threshold,m,fpr=choose_threshold(bg,scores,labels)
          fitted.append({'method':method,'window':w,'threshold':threshold,'validation_metrics':m,'validation_background_alarm_rate':fpr})
          for cls in [0,1]:
            v=scores[labels==cls];distributions.append({'device_id':device,'source':source,'seed':seed,'method':method,'class':cls,
              'n':len(v),**{f'q{q}':float(np.quantile(v,q/100)) for q in [5,25,50,75,95]},'threshold':threshold})
          if source=='frozen_baseline' and method!='isolation_forest':
            wins=windows(scaler.transform(vm.reshape(-1,1))[:,0],w)
            recon=ae(wins,training=False).numpy();err=np.square(recon-wins)
            np.savez_compressed(dest/f'{method}_validation_reconstruction.npz',values=wins,reconstruction=recon,point_squared_error=err)
            pred=scores>threshold
            for kind,mask in [('FP',(labels==0)&pred),('FN',(labels==1)&~pred)]:
              for local in np.flatnonzero(mask)[:5]:
                ix=int(local+common);wi=ix-w+1
                examples.append({'device_id':device,'method':method,'error':kind,'sample_offset':ix,
                  'window':w,'score':float(scores[local]),'threshold':threshold,'window_mse':float(err[wi].mean()),
                  'last_mse':float(err[wi,-1,0]),'current':float(vm[ix]),'base_current':float(vb[ix]),
                  'window_injected_points':int(truth[ix-w+1:ix+1].sum())})
        entry={'device_id':device,'source':source,'seed':seed,'artifacts':str(dest),'methods':fitted}
        save(str(dest.relative_to(OUT)/'calibration.json'),entry);locks.append(entry)
    files={str(p.relative_to(OUT)):sha(p) for p in (OUT/'artifacts').rglob('*') if p.is_file()}
    save('training_lock.json',{'locked_at':pd.Timestamp.now(tz='UTC').isoformat(),'files':files,'test_used_for_selection':False})
    pd.DataFrame(distributions).to_csv(OUT/'validation_score_distributions.csv',index=False)
    pd.DataFrame(examples).to_csv(OUT/'validation_FP_FN_examples.csv',index=False)
    for entry in locks:
      device=entry['device_id'];dest=Path(entry['artifacts']);profile=next(x for x in profiles if x['device_id']==device)
      scaler=joblib.load(dest/'scaler.joblib');forest=joblib.load(dest/'if.joblib');ae=tf.keras.models.load_model(dest/'ae.keras',compile=False)
      base=read(device,'test').value.to_numpy();node=profile['node_index']
      for seed in [2026,2027,2028,2029]:
        vals,labels,types=inject(base,profile['injection_scale'],seed+node,'mixed')
        for config in entry['methods']:
          method=config['method'];w=config['window'];wins=windows(scaler.transform(vals.reshape(-1,1))[:,0],w)
          scores=(-forest.score_samples(if_features(wins)) if method=='isolation_forest' else ae_scores(ae,wins,mode=method))[47-w+1:]
          pred=scores>config['threshold']
          results.append({'device_id':device,'source':entry['source'],'training_seed':entry['seed'],'injection_seed':seed,
              'method':method,'window':w,'threshold':config['threshold'],**metrics(labels[47:],pred)})
      print('Test scored',device,entry['source'],entry['seed'],flush=True)
    df=pd.DataFrame(results);df.to_csv(OUT/'test_metrics.csv',index=False)
    totals=df.groupby(['source','training_seed','injection_seed','method'])[['tp','fp','fn','tn']].sum().reset_index()
    for name,num,den in [('precision',totals.tp,totals.tp+totals.fp),('recall',totals.tp,totals.tp+totals.fn),('f1',2*totals.tp,2*totals.tp+totals.fp+totals.fn)]:
      totals[name]=(num/den.replace(0,np.nan)).fillna(0)
    totals.to_csv(OUT/'micro_metrics.csv',index=False)
    totals.groupby(['source','method'])[['precision','recall','f1']].agg(['mean','std','min','max']).to_csv(OUT/'seed_summary.csv')
    assert all(sha(BASE/p)==h for p,h in protocol['baseline_hashes'].items())
    save('result.json',{'status':'completed','rows':len(results),'baseline_unchanged':True,
       'interpretation':'paired score ablation and seed repeat on observed PeMS04 background; not independent confirmation',
       'finished_at':pd.Timestamp.now(tz='UTC').isoformat()})

if __name__=='__main__':main()
