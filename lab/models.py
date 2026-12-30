"""Shared offline/online transforms; thresholds are selected only on validation."""
from collections import deque
from time import perf_counter
import joblib
import numpy as np
from sklearn.metrics import precision_recall_fscore_support, confusion_matrix

from .common import CONFIG, ROOT, load_json, tensorflow


def windows(values, width):
    x=np.asarray(values,dtype=np.float32)
    if len(x)<width:
        return np.empty((0,width,1),dtype=np.float32)
    return np.lib.stride_tricks.sliding_window_view(x,width).copy()[...,None]


def if_features(w):
    a=np.asarray(w)[...,0]
    return np.column_stack([a[:,-1],a.mean(1),a.std(1),a.min(1),a.max(1),
                            a[:,-1]-a[:,-2],a[:,-1]-a[:,0]])


def metrics(y,pred):
    p,r,f,_=precision_recall_fscore_support(y,pred,average="binary",zero_division=0)
    tn,fp,fn,tp=confusion_matrix(y,pred,labels=[0,1]).ravel()
    return {"precision":float(p),"recall":float(r),"f1":float(f),"tp":int(tp),
            "tn":int(tn),"fp":int(fp),"fn":int(fn),"n":len(y)}


def choose_threshold(background,scores,labels):
    candidates=np.unique(np.concatenate([np.quantile(background,np.linspace(.90,.999,80)),
                                          np.quantile(scores,np.linspace(.50,.999,120))]))
    best=None
    for threshold in candidates:
        false_rate=float(np.mean(background>threshold))
        if false_rate>CONFIG["threshold_max_normal_fpr"]:
            continue
        m=metrics(labels,scores>threshold)
        rank=(m["f1"],m["recall"],m["precision"],-false_rate)
        if best is None or rank>best[0]:
            best=(rank,float(threshold),m,false_rate)
    if best is None:
        threshold=float(np.nextafter(max(background.max(),scores.max()),np.inf))
        return threshold, metrics(labels,scores>threshold),0.
    return best[1],best[2],best[3]


def ae_scores(model,w,batch=512,mode="window_mse"):
    if not len(w):return np.array([],dtype=float)
    if mode not in ["window_mse", "last_point_mse"]:
        raise ValueError("Unknown reconstruction score mode")
    chunks=[]
    for i in range(0,len(w),batch):
        error=np.square(model(w[i:i+batch],training=False).numpy()-w[i:i+batch])
        chunks.append(error.mean(axis=(1,2)) if mode=="window_mse" else error[:,-1,:].mean(axis=1))
    return np.concatenate(chunks).astype(float)


def build_ae(width):
    tf=tensorflow()
    a,b=CONFIG["lstm_units"]
    inputs=tf.keras.Input((width,1))
    x=tf.keras.layers.LSTM(a,return_sequences=True)(inputs)
    x=tf.keras.layers.LSTM(b)(x)
    x=tf.keras.layers.RepeatVector(width)(x)
    x=tf.keras.layers.LSTM(b,return_sequences=True)(x)
    x=tf.keras.layers.LSTM(a,return_sequences=True)(x)
    outputs=tf.keras.layers.Dense(1)(x)
    return tf.keras.Model(inputs,outputs,name=f"lstm_autoencoder_w{width}")


def fit_ae(model,train,validation,seed):
    """Explicit batches avoid hidden tf.data worker pools and record real epoch losses."""
    tf=tensorflow(); optimizer=tf.keras.optimizers.Adam(.001)
    @tf.function(reduce_retracing=True)
    def step(batch):
        with tf.GradientTape() as tape:
            estimate=model(batch,training=True)
            loss=tf.reduce_mean(tf.square(estimate-batch))
        gradients=tape.gradient(loss,model.trainable_weights)
        optimizer.apply_gradients(zip(gradients,model.trainable_weights))
        return loss
    rng=np.random.default_rng(seed); best=float("inf"); weights=None; stale=0; history=[]
    for epoch in range(CONFIG["epochs"]):
        order=rng.permutation(len(train)); total=0.; count=0
        for a in range(0,len(order),CONFIG["batch_size"]):
            batch=train[order[a:a+CONFIG["batch_size"]]]
            total+=float(step(batch).numpy())*len(batch); count+=len(batch)
        val=float(ae_scores(model,validation).mean())
        history.append({"epoch":epoch+1,"loss":total/count,"val_loss":val})
        print(f"    epoch {epoch+1}: loss={total/count:.6f}, val={val:.6f}",flush=True)
        if val<best-1e-7:
            best=val; weights=model.get_weights(); stale=0
        else:
            stale+=1
        if stale>=CONFIG["patience"]:break
    model.set_weights(weights)
    return history


class Detector:
    def __init__(self,device):
        folder=ROOT/"artifacts"/device
        self.meta=load_json(folder/"metadata.json")
        self.scaler=joblib.load(folder/"scaler.joblib")
        self.forest=joblib.load(folder/"isolation_forest.joblib")
        self.autoencoder=tensorflow().keras.models.load_model(folder/"lstm_autoencoder.keras",compile=False)
        tf=tensorflow()
        width=self.meta['lstm_autoencoder']['window']
        self.reconstruct=tf.function(lambda x:self.autoencoder(x,training=False),
                                     input_signature=[tf.TensorSpec([None,width,1],tf.float32)])

    def score(self,values):
        scaled=self.scaler.transform(np.asarray(values).reshape(-1,1))[:,0]
        out={}
        for name in ["isolation_forest","lstm_autoencoder"]:
            cfg=self.meta[name]; w=windows(scaled[-cfg["window"]:],cfg["window"])
            if not len(w):continue
            start=perf_counter()
            if name=="isolation_forest":
                score=float(-self.forest.score_samples(if_features(w))[0])
            else:
                error=np.square(self.reconstruct(w).numpy()-w)
                mode=cfg.get("score_mode","window_mse")
                if mode not in ["window_mse","last_point_mse"]:raise ValueError("Unknown reconstruction score mode")
                score=float(error.mean() if mode=="window_mse" else error[:,-1,:].mean())
            out[name]={"score":score,"threshold":cfg["threshold"],"label":int(score>cfg["threshold"]),
                       "inference_ms":(perf_counter()-start)*1000,"model_version":self.meta["version"]}
        return out


class StreamEngine:
    def __init__(self,detectors):
        self.detectors=detectors; self.buffers={}; self.last={}
        self.context=max(CONFIG["window_candidates"])

    def process(self,run,device,event_time,value):
        key=(run,device)
        last=self.last.get(key)
        if last is not None and event_time<=last:
            return "late",{}
        if key not in self.buffers:self.buffers[key]=deque(maxlen=self.context)
        if last is not None and (event_time-last).total_seconds()!=CONFIG["sample_minutes"]*60:
            self.buffers[key].clear()
        self.last[key]=event_time; self.buffers[key].append(value)
        if len(self.buffers[key])<self.context:return "warming_up",{}
        return "ok",self.detectors[device].score(list(self.buffers[key]))

