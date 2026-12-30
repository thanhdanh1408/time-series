"""Predeclared method replication on a previously unused public archive, injected labels only."""
from datetime import datetime,timezone
import argparse
import hashlib
import json
import shutil
from pathlib import Path
import joblib
import numpy as np
import pandas as pd
import requests
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import MinMaxScaler
from lab.models import windows,if_features,ae_scores,choose_threshold,metrics,build_ae,fit_ae
from lab.data import inject,TYPES
from lab.common import tensorflow

ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'experiments/confirmation_pems08_20261109'
URL='https://raw.githubusercontent.com/guoshnBJTU/ASTGNN/main/data/PEMS08/PEMS08.npz'

def now():return datetime.now(timezone.utc).isoformat()
def save(path,data):path.write_text(json.dumps(data,indent=2),encoding='utf-8')

def main():
    global OUT
    parser=argparse.ArgumentParser();parser.add_argument('--calendar',action='store_true');args=parser.parse_args()
    if args.calendar:OUT=ROOT/'experiments/confirmation_pems08_calendar_20261109'
    OUT.mkdir(exist_ok=False)
    save(OUT/'protocol.json',{'declared_at':now(),'dataset':'PEMS08, previously unused in this workspace',
      'source_url':URL,'source_documentation':['https://github.com/guoshnBJTU/ASTGCN-2019-pytorch','https://github.com/Davidham3/ASTGCN-2019-mxnet'],
      'expected_shape':[17856,170,3],'node_indices':[0,1,2],'channel':0,'units':'vehicles/5min',
      'time_axis':'ordered sample_index only; no invented original station timestamps',
      'split':[.6,.2,.2],'window':24,'common_warmup':47,'training_seeds':[42,43,44],
      'IF':'100 trees, max_samples256, standard seven window features',
      'LSTM':'32/16, last_point_mse only, max12 epochs patience3, stride6, batch128',
      'preprocessing':('train-only weekday/weekend slot medians, 13-slot cyclic smoothing, then residual MinMaxScaler' if args.calendar else 'raw flow, train-only MinMaxScaler'),
      'calendar_assumption':('regular 5-minute ordering anchored at 2016-07-01 00:00 local; published July1-Aug31 range, not authoritative station timestamps' if args.calendar else None),
      'candidate_policy':'raw control plus calendar method specified from PeMS04 work before inspecting any PeMS08 test outputs; no PeMS08 test-based selection',
      'threshold':'validation mixed F1, unmodified validation background alarm <=5%',
      'injection':'five types and mixed, fraction5%, strength3 times train mean 24-point segment sample std',
      'injection_seeds':{'validation':123,'test':4091},
      'selection_policy':'architectures/features/scoring frozen before archive download, model weights/calibration fitted only on this dataset train/validation',
      'scope':'separate public data archive and measurement period; tests method replication after retraining, NOT transfer of frozen PeMS04 weights or physically verified incident detection',
      'no_test_tuning':True})
    raw=OUT/'PEMS08.npz'
    if args.calendar:
      shutil.copyfile(ROOT/'experiments/confirmation_pems08_20261109/PEMS08.npz',raw)
    else:
      with requests.get(URL,stream=True,timeout=(20,120)) as response:
        response.raise_for_status();size=0
        with raw.open('wb') as f:
          for chunk in response.iter_content(1048576):
            size+=len(chunk)
            if size>100*1048576:raise ValueError('Unexpectedly large archive')
            f.write(chunk)
    with np.load(raw,allow_pickle=False) as z:data=z['data']
    assert data.shape==(17856,170,3) and np.isfinite(data).all(),data.shape
    n=len(data);cut=int(.6*n);cut2=cut+int(.2*n);profiles=[]
    calendar=pd.date_range('2016-07-01',periods=n,freq='5min')
    calendar_keys=np.asarray((calendar.dayofweek>=5),int)*288+calendar.hour*12+calendar.minute//5
    save(OUT/'data_manifest.json',{'downloaded_at':now(),'sha256':hashlib.sha256(raw.read_bytes()).hexdigest(),
      'bytes':raw.stat().st_size,'shape':list(data.shape),'split_counts':[cut,cut2-cut,n-cut2],
      'data_source':URL,'ground_truth':'injected modifications only; no authoritative incident labels or missingness flags; zeros retained',
      'raw_input_file_unchanged':True})
    tf=tensorflow();entries=[]
    for node in [0,1,2]:
      tr=data[:cut,node,0].astype(float);vb=data[cut:cut2,node,0].astype(float)
      scale=float(np.mean([np.std(tr[i:i+24],ddof=1) for i in range(0,len(tr)-23,24)]))
      vm,labels,types=inject(vb,scale,123+node,'mixed');profiles.append({'node':node,'scale':scale})
      if args.calendar:
        medians=np.array([np.median(tr[calendar_keys[:cut]==k]) for k in range(576)]).reshape(2,288)
        reference=np.mean([np.roll(medians,offset,axis=1) for offset in range(-6,7)],axis=0).ravel()
      else:reference=np.zeros(576)
      assert np.isfinite(reference).all()
      pd.DataFrame({'sample_index':range(cut),'value':tr}).to_csv(OUT/f'node{node}_train.csv',index=False)
      pd.DataFrame({'sample_index':range(cut,cut2),'value':vb,'mixed_value':vm,'injection_label':labels}).to_csv(OUT/f'node{node}_validation.csv',index=False)
      for seed in [42,43,44]:
        print('Training PeMS08',node,seed,flush=True);tf.keras.backend.clear_session();tf.keras.utils.set_random_seed(seed)
        dest=OUT/f'node{node}_seed{seed}';dest.mkdir()
        np.save(dest/'seasonal_reference.npy',reference)
        scaler=MinMaxScaler().fit((tr-reference[calendar_keys[:cut]]).reshape(-1,1))
        def scaled(v,start):return windows(scaler.transform((v-reference[calendar_keys[start:start+len(v)]]).reshape(-1,1))[:,0],24)
        train_w,base_w,mix_w=scaled(tr,0),scaled(vb,cut),scaled(vm,cut)
        forest=IsolationForest(n_estimators=100,max_samples=256,contamination='auto',random_state=seed,n_jobs=1).fit(if_features(train_w))
        ae=build_ae(24);hist=fit_ae(ae,train_w[::6],base_w[::6],seed)
        pd.DataFrame(hist).to_csv(dest/'history.csv',index=False);ae.save(dest/'ae.keras')
        joblib.dump(scaler,dest/'scaler.joblib');joblib.dump(forest,dest/'if.joblib')
        settings=[]
        for name in ['isolation_forest','lstm_autoencoder']:
          bg=(-forest.score_samples(if_features(base_w)) if name=='isolation_forest' else ae_scores(ae,base_w,mode='last_point_mse'))[24:]
          score=(-forest.score_samples(if_features(mix_w)) if name=='isolation_forest' else ae_scores(ae,mix_w,mode='last_point_mse'))[24:]
          threshold,m,fpr=choose_threshold(bg,score,labels[47:]);settings.append({'method':name,'threshold':threshold,'validation_metrics':m,'baseline_alarm_rate':fpr})
        entry={'node':node,'seed':seed,'folder':dest.name,'methods':settings};save(dest/'calibration.json',entry);entries.append(entry)
    hashes={p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in OUT.rglob('*') if p.is_file()}
    save(OUT/'training_lock.json',{'locked_at':now(),'files':hashes,'test_used_for_selection':False})
    result=[]
    for entry in entries:
      node=entry['node'];dest=OUT/entry['folder'];scaler=joblib.load(dest/'scaler.joblib');forest=joblib.load(dest/'if.joblib');ae=tf.keras.models.load_model(dest/'ae.keras',compile=False)
      reference=np.load(dest/'seasonal_reference.npy')
      test=data[cut2:,node,0].astype(float);scale=next(p['scale'] for p in profiles if p['node']==node)
      for scenario in ['baseline','mixed',*TYPES]:
        vals,y,types=inject(test,scale,4091+node,scenario)
        model_values=vals-reference[calendar_keys[cut2:]]
        w=windows(scaler.transform(model_values.reshape(-1,1))[:,0],24)
        frame=pd.DataFrame({'sample_index':range(cut2,n),'original_value':test,'input_value':vals,'injected_label':y,'anomaly_type':types})
        frame['model_value_before_scaler']=model_values
        for config in entry['methods']:
          name=config['method'];score=(-forest.score_samples(if_features(w)) if name=='isolation_forest' else ae_scores(ae,w,mode='last_point_mse'))[24:]
          pred=score>config['threshold'];m=metrics(y[47:],pred)
          result.append({'node':node,'training_seed':entry['seed'],'scenario':scenario,'method':name,'threshold':config['threshold'],**m})
          frame[name+'_score']=np.r_[np.full(47,np.nan),score]
          frame[name+'_prediction']=np.r_[np.full(47,np.nan),pred.astype(float)]
        frame.to_csv(OUT/f'node{node}_seed{entry["seed"]}_{scenario}_test.csv',index=False)
      print('Test scored PeMS08',node,entry['seed'],flush=True)
    df=pd.DataFrame(result);df.to_csv(OUT/'test_metrics.csv',index=False)
    micro=df.groupby(['training_seed','scenario','method'])[['tp','fp','fn','tn','n']].sum().reset_index()
    for name,nom,denom in [('precision',micro.tp,micro.tp+micro.fp),('recall',micro.tp,micro.tp+micro.fn),('f1',2*micro.tp,2*micro.tp+micro.fp+micro.fn)]:
      micro[name]=(nom/denom.replace(0,np.nan)).fillna(0)
    micro.to_csv(OUT/'micro_metrics.csv',index=False)
    save(OUT/'result.json',{'status':'completed','finished_at':now(),'dataset':'PeMS08','calendar_preprocessing':args.calendar,'metric_rows':len(result),
      'test_used_for_selection':False,'interpretation':'method replication with retraining on separate public archive; synthetic labels only; not direct model transfer or physical sensor fault confirmation'})

if __name__=='__main__':main()
