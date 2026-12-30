"""Export publication-style PNG/PDF from recorded evidence only."""
import json
import os
from pathlib import Path
import numpy as np
import pandas as pd
os.environ.setdefault('MPLCONFIGDIR',str(Path(__file__).resolve().parents[1]/'.cache/matplotlib'))
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT.parent/'output/hoan_thien_chuong_3_20261109/hinh'
MODEL=ROOT/'experiments/sht31_model_20261109'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':9,'axes.spines.top':False,'axes.spines.right':False})

def save(fig,name):
    fig.savefig(OUT/(name+'.png'),dpi=240,bbox_inches='tight')
    fig.savefig(OUT/(name+'.pdf'),bbox_inches='tight');plt.close(fig)

def main():
    global OUT
    extended=(ROOT/'experiments/confirmation_pems08_calendar_20261109/result.json').exists()
    if extended:OUT=OUT.parent/'hinh_bo_sung'
    OUT.mkdir(parents=True,exist_ok=True)
    study=ROOT/'experiments/pems_controlled_20261109'
    d=pd.read_csv(study/'micro_metrics.csv');methods=['isolation_forest','window_mse','last_point_mse']
    names=['IF','LSTM\nwindow MSE','LSTM\nlast-point MSE'];colors=['#32777a','#9aaab5','#cc8743']
    fig,axes=plt.subplots(1,2,figsize=(8,3.7),layout='constrained')
    one=d[(d.source=='frozen_baseline')&(d.injection_seed==2026)].set_index('method')
    bars=axes[0].bar(names,[one.loc[m,'f1'] for m in methods],color=colors,width=.6)
    for bar in bars:axes[0].text(bar.get_x()+bar.get_width()/2,bar.get_height()+.006,f'{bar.get_height():.3f}',ha='center')
    axes[0].set(title='(a) Frozen baseline weights, original test',ylabel='Micro F1',ylim=(0,.30))
    grouped=d[d.source=='retrained_w24'].groupby(['method','training_seed']).f1.mean()
    for i,m in enumerate(methods):
      v=grouped.loc[m].to_numpy();axes[1].scatter(np.full(len(v),i)+np.linspace(-.08,.08,len(v)),v,color=colors[i],s=38)
      axes[1].hlines(np.mean(v),i-.25,i+.25,color=colors[i],lw=2)
    axes[1].set(xticks=range(3),xticklabels=names,ylim=(0,.30),title='(b) W24, three training seeds',ylabel='F1 averaged over four injection seeds')
    for ax in axes:ax.grid(axis='y',alpha=.2);ax.set_axisbelow(True)
    save(fig,'Hinh_3_4_PeMS_ablation_va_seed')
    if extended:
      seasonal=pd.read_csv(ROOT/'experiments/pems_seasonal_20261109/micro_metrics.csv')
      raw08=pd.read_csv(ROOT/'experiments/confirmation_pems08_20261109/micro_metrics.csv')
      calendar08=pd.read_csv(ROOT/'experiments/confirmation_pems08_calendar_20261109/micro_metrics.csv')
      fig,axes=plt.subplots(1,2,figsize=(8,3.8),layout='constrained')
      for ax,left,right,title,name_map in [
        (axes[0],d[d.source=='retrained_w24'],seasonal,'PeMS04: observed test, exploratory',{'isolation_forest':'isolation_forest','last_point_mse':'LSTM last-point'}),
        (axes[1],raw08[raw08.scenario=='mixed'],calendar08[calendar08.scenario=='mixed'],'PeMS08: separate archive, retrained',{'isolation_forest':'isolation_forest','lstm_autoencoder':'LSTM last-point'})]:
        for method,color in zip(name_map,['#32777a','#cc8743']):
          a=left[left.method==method].groupby('training_seed').f1.mean()
          b=right[right.method==method].groupby('training_seed').f1.mean()
          for seed in [42,43,44]:ax.plot([0,1],[a[seed],b[seed]],color=color,alpha=.35,marker='o',ms=3)
          ax.plot([0,1],[a.mean(),b.mean()],color=color,lw=2.5,marker='o',label='IF' if method=='isolation_forest' else 'LSTM last-point')
        ax.set(xticks=[0,1],xticklabels=['Raw flow','Calendar residual'],ylabel='Mixed micro F1',ylim=(0,1),title=title)
        ax.grid(alpha=.2);ax.legend(fontsize=7,loc='upper left')
      save(fig,'Hinh_3_5_Tien_xu_ly_va_xac_nhan_PeMS08')
    distributions=pd.read_csv(study/'validation_score_distributions.csv')
    node=study/'artifacts/pems04_node_000_frozen_baseline_42'
    errors=np.load(node/'window_mse_validation_reconstruction.npz')['point_squared_error']
    y=pd.read_csv(ROOT/'experiments/baseline_replay/data/processed/pems04_node_000_validation_mixed_truth.csv').y_true.to_numpy()[47:]
    cal=json.loads((node/'calibration.json').read_text())
    fig,axes=plt.subplots(1,2,figsize=(8,3.3),layout='constrained')
    for ax,method,values in zip(axes,['window_mse','last_point_mse'],[errors.mean((1,2)),errors[:,-1,0]]):
      threshold=next(m['threshold'] for m in cal['methods'] if m['method']==method)
      for cls,color,label in [(0,'#32777a','Background (injection label 0)'),(1,'#cc8743','Injected modification')]:
        vals=np.sort(values[y==cls]);ax.plot(vals,np.arange(1,len(vals)+1)/len(vals),color=color,label=label)
      ax.axvline(threshold,color='#9b3544',ls='--',label='Validation threshold');ax.set_xscale('symlog',linthresh=1e-5)
      ax.set(title=method,xlabel='Reconstruction score',ylabel='Empirical CDF',ylim=(0,1.03));ax.grid(alpha=.2)
    axes[0].legend(fontsize=7,loc='lower right');save(fig,'Hinh_3_6_Validation_score_CDF' if extended else 'Hinh_3_5_Validation_score_CDF')
    phasepath=MODEL/'operator_evaluation/operator_phases_and_predictions.csv'
    if phasepath.exists():
      phase=pd.read_csv(phasepath);journal=json.loads((MODEL/'operator_evaluation/operator_journal.json').read_text())
      t=pd.to_datetime(phase.received_at,utc=True);start=pd.Timestamp(journal[0]['at']);x=(t-start).dt.total_seconds()
      marks=[(pd.Timestamp(j['at'])-start).total_seconds() for j in journal]
      meta=json.loads((MODEL/'artifacts/metadata.json').read_text())
      fig,axes=plt.subplots(4,1,figsize=(7.2,7.1),sharex=True,layout='constrained')
      axes[0].plot(x,phase.temperature_c,color='#cc8743');axes[0].set_ylabel('Temperature (°C)')
      axes[1].plot(x,phase.humidity_pct,color='#32777a');axes[1].set_ylabel('Humidity (%RH)')
      for ax,method,color in zip(axes[2:],['isolation_forest','lstm_autoencoder'],['#cc8743','#32777a']):
        ax.plot(x,phase[method+'_score']/meta['thresholds'][method],color=color)
        ax.axhline(1,color='#9b3544',ls='--',lw=1);ax.set_ylabel(('IF' if method=='isolation_forest' else 'LSTM')+' score / threshold')
      for ax in axes:
        ax.axvspan(marks[1],marks[2],color='#f0c77e',alpha=.3,label='Hand-near phase')
        ax.axvspan(marks[2],marks[3],color='#b5d4d7',alpha=.25);ax.grid(alpha=.15)
      axes[0].set_title('One operator-declared intervention, frozen sensor models')
      axes[0].legend(loc='upper left',fontsize=7);axes[-1].set_xlabel('Seconds after background-start button')
      save(fig,'Hinh_3_7_Thao_tac_SHT31_thuc' if extended else 'Hinh_3_6_Thao_tac_SHT31_thuc')
    soak=ROOT.parent/'output/kiem_tra_ESP32_SHT31/soak_20261109_2120'
    if (soak/'resource_polls.csv').exists():
      r=pd.read_csv(soak/'resource_polls.csv');fig,axes=plt.subplots(3,1,figsize=(7.2,5.4),sharex=True,layout='constrained')
      axes[0].plot(r.elapsed_s/60,r.server_cpu_pct,color='#32777a',lw=.8);axes[0].set_ylabel('Collector CPU (%)')
      axes[1].plot(r.elapsed_s/60,r.server_rss_mb,color='#32777a');axes[1].set_ylabel('Collector RSS (MiB)')
      if (soak/'model_resource_polls.csv').exists():
        m=pd.read_csv(soak/'model_resource_polls.csv');t0=pd.to_datetime(r['at'].iloc[0],utc=True)
        xx=(pd.to_datetime(m['at'],utc=True)-t0).dt.total_seconds()/60
        axes[2].step(xx,m.backlog_records,color='#cc8743',where='post');axes[2].set_ylabel('Inference backlog')
      axes[0].set_title('Prospective monitoring; PC also ran research workloads')
      for ax in axes:ax.grid(alpha=.2)
      axes[-1].set_xlabel('Minutes after soak start');save(fig,'Hinh_3_8_Tai_nguyen_va_backlog' if extended else 'Hinh_3_7_Tai_nguyen_va_backlog')
    print(str(OUT))

if __name__=='__main__':main()
