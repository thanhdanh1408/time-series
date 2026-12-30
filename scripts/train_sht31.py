"""Freeze real background snapshot, train and calibrate; future samples remain held out."""
import hashlib
import json
from pathlib import Path
import sqlite3
from datetime import datetime,timezone
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import MinMaxScaler
from lab.sht31_models import windows,features,ae_scores,tensorflow,continuous

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'experiments/sht31_model_20261109'

def main():
    OUT.mkdir(exist_ok=False);art=OUT/'artifacts';art.mkdir()
    dbfile=ROOT/'experiments/sht31_live/sht31.sqlite3'
    with sqlite3.connect(dbfile.as_uri()+'?mode=ro',uri=True) as db:
      db.row_factory=sqlite3.Row
      rows=[dict(r) for r in db.execute("SELECT * FROM hardware_readings WHERE device_id='esp32_sht31_01' ORDER BY id")]
    # Use the last continuous valid run, never bridge a gap or sensor error.
    run=[]
    for row in rows:
      if row['sensor_status']!='ok':run=[];continue
      if run and not continuous(run[-1],row):run=[]
      run.append(row)
    assert len(run)>=600,'Need >=600 contiguous valid physical samples'
    frame=pd.DataFrame(run).drop(columns=['raw_json','payload_sha256'])
    cut=int(len(frame)*.8);frame['split']=['train']*cut+['validation']*(len(frame)-cut)
    frame.to_csv(OUT/'background_snapshot.csv',index=False)
    protocol={'locked_before_training':datetime.now(timezone.utc).isoformat(),
      'input':'temperature_c only; humidity stored as auxiliary',
      'data_origin':'real ESP32 background, not physically certified normal',
      'train_rows':cut,'validation_rows':len(frame)-cut,'cutoff_id':int(frame.id.max()),
      'test_policy':'only physical records arriving after this cutoff; future test evaluated after training lock',
      'window':16,'sample_interval_ms':2000,'seed':42,'if_trees':100,
      'lstm_units':[8,4],'epochs_max':25,'patience':4,'batch_size':64,
      'score':'last point reconstruction MSE','threshold_policy':'99th percentile validation background, no physical labels',
      'evaluation_corruptions':{'seeds':[3101,3102,3103],'fraction':.05,
        'amplitude_c':'max(0.2, 3*std(train))','types':['positive_spike','negative_spike','level_shift','drift','stuck_at','mixed']},
      'scope':'experimental single-session model; no application-quality acceptance or G1 assertion'}
    (OUT/'protocol.json').write_text(json.dumps(protocol,indent=2),encoding='utf-8')
    values=frame.temperature_c.to_numpy();scaler=MinMaxScaler().fit(values[:cut].reshape(-1,1))
    tr=windows(scaler.transform(values[:cut].reshape(-1,1))[:,0],16)
    va=windows(scaler.transform(values[cut:].reshape(-1,1))[:,0],16)
    joblib.dump(scaler,art/'scaler.joblib')
    forest=IsolationForest(n_estimators=100,max_samples=min(256,len(tr)),random_state=42,n_jobs=1).fit(features(tr))
    joblib.dump(forest,art/'isolation_forest.joblib')
    tf=tensorflow();tf.keras.utils.set_random_seed(42)
    inputs=tf.keras.Input((16,1));x=tf.keras.layers.LSTM(8,return_sequences=True)(inputs)
    x=tf.keras.layers.LSTM(4)(x);x=tf.keras.layers.RepeatVector(16)(x)
    x=tf.keras.layers.LSTM(4,return_sequences=True)(x);x=tf.keras.layers.LSTM(8,return_sequences=True)(x)
    model=tf.keras.Model(inputs,tf.keras.layers.Dense(1)(x));optimizer=tf.keras.optimizers.Adam(.001)
    @tf.function(reduce_retracing=True)
    def step(x):
      with tf.GradientTape() as tape:loss=tf.reduce_mean(tf.square(model(x,training=True)-x))
      optimizer.apply_gradients(zip(tape.gradient(loss,model.trainable_weights),model.trainable_weights));return loss
    rng=np.random.default_rng(42);best=float('inf');weights=None;history=[];stale=0
    for epoch in range(25):
      order=rng.permutation(len(tr));total=0
      for i in range(0,len(tr),64):
        ix=order[i:i+64];total+=float(step(tr[ix]))*len(ix)
      loss=float(np.square(model(va,training=False).numpy()-va).mean())
      history.append({'epoch':epoch+1,'loss':total/len(tr),'val_loss':loss})
      print(history[-1],flush=True)
      if loss<best-1e-7:best=loss;weights=model.get_weights();stale=0
      else:stale+=1
      if stale>=4:break
    model.set_weights(weights);model.save(art/'lstm_autoencoder.keras')
    scores={'isolation_forest':-forest.score_samples(features(va)),'lstm_autoencoder':ae_scores(model,va)}
    thresholds={name:float(np.quantile(score,.99)) for name,score in scores.items()}
    meta={'version':'sht31-experimental-20261109','window':16,'input':'temperature_c','thresholds':thresholds,
      'model_status':'experimental','physical_labels_available':False,'training_cutoff_id':int(frame.id.max()),
      'training_last_received_at':frame.received_at.iloc[-1],'train_std_c':float(np.std(values[:cut],ddof=1)),
      'validation_background_alarm_rates':{name:float(np.mean(score>thresholds[name])) for name,score in scores.items()},
      'units':'degC','sample_interval_ms':2000,'single_session':True}
    (art/'metadata.json').write_text(json.dumps(meta,indent=2),encoding='utf-8')
    pd.DataFrame(history).to_csv(art/'history.csv',index=False)
    pd.DataFrame(scores).to_csv(OUT/'validation_scores.csv',index=False)
    hashes={p.relative_to(OUT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest()
      for p in [OUT/'protocol.json',OUT/'background_snapshot.csv',*sorted(art.iterdir())] if p.is_file()}
    (OUT/'training_lock.json').write_text(json.dumps({'locked_at':datetime.now(timezone.utc).isoformat(),
      'test_used_for_training_or_selection':False,'files':hashes},indent=2),encoding='utf-8')
    print(json.dumps(meta),flush=True)

if __name__=='__main__':main()
