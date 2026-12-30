import argparse
import hashlib
import json
import platform
from time import perf_counter
import joblib
import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import MinMaxScaler

from .common import CONFIG, ROOT, load_json, save_json, tensorflow, utcnow
from .data import read_series, read_truth, TYPES
from .models import windows,if_features,ae_scores,build_ae,fit_ae,choose_threshold,metrics,Detector
from .workspace import assert_development, seal_training, set_state


def align(scores,width,n):
    out=np.full(n,np.nan); out[width-1:]=scores; return out


def train():
    assert_development(ROOT)
    if (ROOT/"artifacts/training_status.json").exists():
        raise ValueError("Training already attempted; create a new experiment")
    set_state(ROOT,"training")
    manifest=load_json(ROOT/"data/manifest.json")
    version="pems04-"+utcnow().replace(":","").replace("-","")[:15]
    save_json(ROOT/"artifacts/training_status.json",{"status":"running","started_at":utcnow()})
    tf=tensorflow(); tf.keras.utils.set_random_seed(CONFIG["seed"])
    np.random.seed(CONFIG["seed"])
    all_candidates=[]
    common=max(CONFIG["window_candidates"])-1
    for profile in manifest["profiles"]:
        device=profile["device_id"]; print(f"Training {device}",flush=True)
        folder=ROOT/"artifacts"/device; folder.mkdir(exist_ok=True)
        train_values=read_series(device,"train").value.to_numpy()
        valid_base=read_series(device,"validation").value.to_numpy()
        valid_mix=read_series(device,"validation","mixed").value.to_numpy()
        labels=read_truth(device,"validation","mixed").y_true.to_numpy()[common:]
        scaler=MinMaxScaler().fit(train_values.reshape(-1,1))
        def scaled(x):return scaler.transform(x.reshape(-1,1))[:,0]
        train_scaled,base_scaled,mix_scaled=map(scaled,[train_values,valid_base,valid_mix])
        joblib.dump(scaler,folder/"scaler.joblib")
        best_if=None; best_ae=None
        metadata={"version":version,"device_id":device,"selected_on":"validation mixed (seed123+node), max baseline alarm rate 5%", "common_warmup":common,
                  "if_feature_order":["last","mean","std","min","max","last_delta","window_delta"]}
        for width in CONFIG["window_candidates"]:
            train_w=windows(train_scaled,width); base_w=windows(base_scaled,width); mix_w=windows(mix_scaled,width)
            offset=common-(width-1)
            for trees in CONFIG["if_trees"]:
                print(f"  IF window={width}, trees={trees}",flush=True)
                model=IsolationForest(n_estimators=trees,max_samples=256,contamination="auto",random_state=CONFIG["seed"],n_jobs=1)
                begin=perf_counter(); model.fit(if_features(train_w)); elapsed=perf_counter()-begin
                background=-model.score_samples(if_features(base_w))[offset:]
                scores=-model.score_samples(if_features(mix_w))[offset:]
                threshold,m,fpr=choose_threshold(background,scores,labels)
                candidate={"device_id":device,"model":"isolation_forest","window":width,"trees":trees,
                           "threshold":threshold,"baseline_alarm_rate":fpr,"training_seconds":elapsed,**m}
                all_candidates.append(candidate)
                if best_if is None or m["f1"]>best_if[0]:
                    best_if=(m["f1"],candidate); joblib.dump(model,folder/"isolation_forest.joblib")
            print(f"  LSTM Autoencoder window={width}",flush=True)
            tf.keras.utils.set_random_seed(CONFIG["seed"])
            model=build_ae(width); begin=perf_counter()
            history=fit_ae(model,train_w[::CONFIG["train_stride"]],base_w[::CONFIG["train_stride"]],CONFIG["seed"])
            elapsed=perf_counter()-begin
            pd.DataFrame(history).to_csv(folder/f"history_w{width}.csv",index=False)
            mode=CONFIG.get("lstm_score","window_mse")
            background=ae_scores(model,base_w,mode=mode)[offset:]; scores=ae_scores(model,mix_w,mode=mode)[offset:]
            threshold,m,fpr=choose_threshold(background,scores,labels)
            candidate={"device_id":device,"model":"lstm_autoencoder","window":width,
                       "score_mode":mode,
                       "threshold":threshold,"baseline_alarm_rate":fpr,"training_seconds":elapsed,
                       "best_epoch":int(np.argmin([h['val_loss'] for h in history])+1),**m}
            all_candidates.append(candidate)
            if best_ae is None or m["f1"]>best_ae[0]:
                best_ae=(m["f1"],candidate); model.save(folder/"lstm_autoencoder.keras")
        metadata["isolation_forest"]=best_if[1]; metadata["lstm_autoencoder"]=best_ae[1]
        metadata["selected_model"]="lstm_autoencoder" if best_ae[0]>best_if[0] else "isolation_forest"
        save_json(folder/"metadata.json",metadata)
        # Test scoring is a separate explicit command after all nodes are locked.
        detector=Detector(device)
        # Single-window timings, not batch throughput mislabeled as latency.
        bench_values=train_values[-max(CONFIG["window_candidates"]):]
        for _ in range(3):detector.score(bench_values)
        latencies={name:[] for name in ["isolation_forest","lstm_autoencoder"]}
        for _ in range(30):
            for name,out in detector.score(bench_values).items():latencies[name].append(out["inference_ms"])
        save_json(folder/"latency.json",{k:{"n":len(v),"mean_ms":float(np.mean(v)),"median_ms":float(np.median(v)),
                                            "p95_ms":float(np.quantile(v,.95))} for k,v in latencies.items()})
        pd.DataFrame(all_candidates).to_csv(ROOT/"reports/validation_candidates.csv",index=False)
        save_json(ROOT/"artifacts/training_status.json",{"status":"running","last_device":device,"version":version})
    save_json(ROOT/"artifacts/training_status.json",{"status":"complete","finished_at":utcnow(),"version":version,
              "python":platform.python_version(),"platform":platform.platform(),"tensorflow":tf.__version__,"config":CONFIG,
              "test_evaluated":False})
    seal_training(ROOT)
    set_state(ROOT,"trained_validation",model_version=version)
    print("Validation training complete; models locked. Test has not been scored. Run evaluate explicitly.",flush=True)


if __name__=="__main__":train()

