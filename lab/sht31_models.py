"""Temperature-only experimental detector. No dependence on PeMS scalers/models."""
import json
import os
from pathlib import Path
from time import perf_counter
import joblib
import numpy as np

def tensorflow():
    os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL','2')
    os.environ.setdefault('TF_ENABLE_ONEDNN_OPTS','0')
    os.environ.setdefault('OMP_NUM_THREADS','2')
    import tensorflow as tf
    try:
        tf.config.threading.set_inter_op_parallelism_threads(1)
        tf.config.threading.set_intra_op_parallelism_threads(2)
    except RuntimeError:pass
    return tf

def windows(values,width):
    v=np.asarray(values,dtype=np.float32)
    if len(v)<width:return np.empty((0,width,1),dtype=np.float32)
    return np.lib.stride_tricks.sliding_window_view(v,width).copy()[...,None]

def features(w):
    a=w[...,0]
    return np.column_stack([a[:,-1],a.mean(1),a.std(1),a.min(1),a.max(1),a[:,-1]-a[:,-2],a[:,-1]-a[:,0]])

def ae_scores(model,w):
    if not len(w):return np.array([],dtype=float)
    result=[]
    for begin in range(0,len(w),256):
        x=w[begin:begin+256];err=np.square(model(x,training=False).numpy()-x)
        result.append(err[:,-1,0])
    return np.concatenate(result).astype(float)

def continuous(previous,row):
    return (previous is not None and previous['device_id']==row['device_id']
      and previous['boot_id']==row['boot_id']
      and row['sequence_number']==previous['sequence_number']+1
      and 0<row['uptime_ms']-previous['uptime_ms']<=row['sample_interval_ms']*3)

class Detector:
    def __init__(self,folder):
        folder=Path(folder);self.meta=json.loads((folder/'metadata.json').read_text(encoding='utf-8'))
        self.scaler=joblib.load(folder/'scaler.joblib');self.forest=joblib.load(folder/'isolation_forest.joblib')
        self.ae=tensorflow().keras.models.load_model(folder/'lstm_autoencoder.keras',compile=False)
        tf=tensorflow();w=self.meta['window']
        self.reconstruct=tf.function(lambda x:self.ae(x,training=False),input_signature=[tf.TensorSpec([None,w,1],tf.float32)])
        self.reconstruct(np.zeros((1,w,1),np.float32))

    def batch(self,values):
        scaled=self.scaler.transform(np.asarray(values).reshape(-1,1))[:,0]
        w=windows(scaled,self.meta['window'])
        return {'isolation_forest':-self.forest.score_samples(features(w)) if len(w) else np.array([]),
                'lstm_autoencoder':ae_scores(self.ae,w)}

    def one(self,values):
        begin=perf_counter();scaled=self.scaler.transform(np.asarray(values).reshape(-1,1))[:,0]
        w=windows(scaled[-self.meta['window']:],self.meta['window'])
        if not len(w):return None
        preprocess_ms=(perf_counter()-begin)*1000;out={}
        for method in ['isolation_forest','lstm_autoencoder']:
            begin=perf_counter()
            if method=='isolation_forest':score=float(-self.forest.score_samples(features(w))[0])
            else:score=float(np.square(self.reconstruct(w).numpy()-w)[0,-1,0])
            out[method]={'score':score,'threshold':self.meta['thresholds'][method],
                 'label':int(score>self.meta['thresholds'][method]),'inference_ms':(perf_counter()-begin)*1000}
        return {'models':out,'preprocess_ms':preprocess_ms,'model_version':self.meta['version']}

class Stream:
    def __init__(self,detector):self.detector=detector;self.buffers={};self.last={}
    def process(self,row):
        from collections import deque
        key=row['device_id'];previous=self.last.get(key)
        if key not in self.buffers:self.buffers[key]=deque(maxlen=self.detector.meta['window'])
        if not continuous(previous,row):self.buffers[key].clear()
        self.last[key]=row
        if row['sensor_status']!='ok' or row['temperature_c'] is None:
            self.buffers[key].clear();return 'sensor_error',None
        self.buffers[key].append(row['temperature_c'])
        if len(self.buffers[key])<self.detector.meta['window']:return 'warming_up',None
        return 'ok',self.detector.one(list(self.buffers[key]))
