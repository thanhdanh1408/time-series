import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from .common import ROOT,CONFIG,load_json


def generate():
    manifest=load_json(ROOT/"data/manifest.json")
    metrics=pd.read_csv(ROOT/"reports/test_metrics.csv")
    folder=ROOT/"reports/figures"
    plt.rcParams.update({"font.size":10,"axes.spines.top":False,"axes.spines.right":False})
    for profile in manifest["profiles"]:
        device=profile["device_id"]; meta=load_json(ROOT/f"artifacts/{device}/metadata.json")
        data=pd.read_csv(ROOT/f"reports/{device}_test_mixed_predictions.csv")
        time=pd.to_datetime(data.timestamp)
        fig,axes=plt.subplots(3,1,figsize=(13,8),sharex=True)
        truth=pd.read_csv(ROOT/f"data/processed/{device}_test_mixed_truth.csv")
        axes[0].plot(time,truth.original_value,label="Measured background",alpha=.7,lw=.8)
        axes[0].plot(time,data.value,label="Injected stream",lw=.8,color="#168c86")
        mask=data.y_true==1
        axes[0].scatter(time[mask],data.value[mask],s=8,color="#e35b56",label="Injected points")
        axes[0].set_ylabel("Vehicles / 5 min");axes[0].legend(loc="upper right",ncol=3)
        for ax,name in zip(axes[1:],["isolation_forest","lstm_autoencoder"]):
            ax.plot(time,data[name+"_score"],lw=.8,label=name)
            ax.axhline(meta[name]["threshold"],color="#e35b56",ls="--",label="Validation threshold")
            ax.set_ylabel("Anomaly score");ax.legend(loc="upper right")
        fig.suptitle(f"{device} | held-out test | injected-corruption labels")
        fig.autofmt_xdate();fig.tight_layout();fig.savefig(folder/f"{device}_scores.png",dpi=170);plt.close(fig)
        fig,ax=plt.subplots(figsize=(8,4))
        for path in (ROOT/f"artifacts/{device}").glob("history_w*.csv"):
            h=pd.read_csv(path);ax.plot(h.epoch,h.loss,label=path.stem+" train")
            ax.plot(h.epoch,h.val_loss,ls="--",label=path.stem+" validation")
        ax.set(xlabel="Epoch",ylabel="Reconstruction MSE",title=device+" learning curves");ax.legend()
        fig.tight_layout();fig.savefig(folder/f"{device}_loss.png",dpi=170);plt.close(fig)
        fig,axes=plt.subplots(1,2,figsize=(8,3.7))
        sub=metrics[(metrics.device_id==device)&(metrics.scenario=="mixed")]
        for ax,(_,row) in zip(axes,sub.iterrows()):
            arr=np.array([[row.tn,row.fp],[row.fn,row.tp]],dtype=int)
            ax.imshow(arr,cmap="Blues")
            for i in range(2):
                for j in range(2):ax.text(j,i,str(arr[i,j]),ha="center",va="center",color="white" if arr[i,j]>arr.max()/2 else "black")
            ax.set_xticks([0,1],["Background","Injected"]);ax.set_yticks([0,1],["Background","Injected"])
            ax.set(xlabel="Predicted",ylabel="Ground truth",title=row.model)
        fig.tight_layout();fig.savefig(folder/f"{device}_confusion.png",dpi=170);plt.close(fig)
    sub=metrics[metrics.scenario=="mixed"]
    lines=["# Kết quả thực nghiệm PeMS04", "", 
           "Dữ liệu đo thực: kênh flow PeMS04, lấy từ kho nghiên cứu ASTGNN. Đây là cùng nguồn PeMS với một nhánh của paper 43, chưa xác minh cùng tập con. Không phải tái lập thuật toán gốc.",
           "",f"SHA256 tệp gốc: `{manifest['raw_sha256']}`", "",
           f"Đợt {ROOT.name}: chia thời gian {CONFIG['split_ratios']}; thống kê/scaler chỉ fit train. Node {CONFIG['node_indices']}, seed model {CONFIG['seed']}, validation injection 123+node, test injection 2026+node. Score LSTM: {CONFIG.get('lstm_score','window_mse')}. Cấu hình khóa trước lệnh evaluate.","",
           "Đánh giá khám phá trên phần PeMS04 test đã được quan sát; chưa phải xác nhận độc lập hoặc kết quả thiết bị thật.","",
           "Nhãn là tác động injection. Background chưa được chuyên gia xác nhận bình thường; không diễn giải chỉ số thành phát hiện sự cố giao thông thực.","",
           "| Thiết bị | Mô hình | Precision | Recall | F1 | FP | FN |",
           "|---|---|---:|---:|---:|---:|---:|"]
    for _,row in sub.iterrows():
        lines.append(f"| {row.device_id} | {row.model} | {row.precision:.4f} | {row.recall:.4f} | {row.f1:.4f} | {row.fp} | {row.fn} |")
    lines += ["","## Tệp minh chứng", "", "- test_metrics.csv: tất cả kịch bản test và ma trận nhầm lẫn dạng số.",
              "- validation_candidates.csv: căn cứ chọn mô hình/ngưỡng, độc lập test.",
              "- *_predictions.csv: timestamp, giá trị, nhãn injection và dự đoán của hai mô hình.",
              "- figures/: đường loss, score theo thời gian và confusion matrix.",
              "- artifacts/*/metadata.json: cấu hình và mô hình được chọn từ validation.",
              "- artifacts/*/latency.json: 30 phép đo single-window sau warmup, CPU.",
              "","## Giới hạn", "", "Mỗi experiment hiện dùng một seed model. Chưa có tổng hợp nhiều seed, kiểm chứng phần cứng, nhãn lỗi thực hoặc tải công nghiệp. Giữ nguyên FP/FN; không sửa ngưỡng theo test."]
    (ROOT/"reports/EXPERIMENT_RESULTS.md").write_text("\n".join(lines),encoding="utf-8")


if __name__=="__main__":generate()
