"""Inspect all phase FP/FN windows and first response; no model/threshold changes."""
import json
from pathlib import Path
import sqlite3
import numpy as np
import pandas as pd
from lab.sht31_models import Detector,windows,features

ROOT=Path(__file__).resolve().parents[1];MODEL=ROOT/'experiments/sht31_model_20261109'

def main():
    out=MODEL/'operator_evaluation';phase=pd.read_csv(out/'operator_phases_and_predictions.csv')
    journal=json.loads((out/'operator_journal.json').read_text());start=pd.Timestamp(journal[1]['at'])
    detector=Detector(MODEL/'artifacts');errors=[];responses={};abs_errors=[]
    with sqlite3.connect((ROOT/'experiments/sht31_live/sht31.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
      db.row_factory=sqlite3.Row
      for method in ['isolation_forest','lstm_autoencoder']:
        action=phase[phase.operator_phase=='operator_hand_near'];alarms=action[action[method+'_label']==1]
        responses[method]=None if alarms.empty else (pd.Timestamp(alarms.iloc[0].received_at)-start).total_seconds()
        scored=phase[phase.phase_label.notna()]
        wrong=scored[scored.phase_label!=scored[method+'_label']]
        for _,row in wrong.iterrows():
          samples=[dict(r) for r in db.execute('SELECT * FROM hardware_readings WHERE id<=? ORDER BY id DESC LIMIT 16',(int(row.reading_id),))][::-1]
          assert len(samples)==16 and len({r['boot_id'] for r in samples})==1
          values=np.array([r['temperature_c'] for r in samples]);scaled=detector.scaler.transform(values.reshape(-1,1))[:,0]
          w=windows(scaled,16);reconstruction=detector.ae(w,training=False).numpy()
          one=detector.one(values)['models'][method];difference=abs(one['score']-row[method+'_score']);abs_errors.append(difference)
          assert difference<1e-5
          errors.append({'reading_id':int(row.reading_id),'method':method,'error':'FN' if row.phase_label==1 else 'FP',
             'seconds_after_hand_button':(pd.Timestamp(row.received_at)-start).total_seconds(),
             'temperature_c':row.temperature_c,'humidity_pct':row.humidity_pct,
             'score':row[method+'_score'],'threshold':detector.meta['thresholds'][method],
             'last_scaled_temperature':float(scaled[-1]),'reconstructed_last_scaled':float(reconstruction[0,-1,0]),
             'last_delta_c':float(values[-1]-values[-2]),'window_values_c':json.dumps(values.tolist()),
             'phase_target':'operator-reported intervention, not measured-temperature threshold or sensor-fault truth'})
    pd.DataFrame(errors).to_csv(out/'FP_FN_windows.csv',index=False)
    result={'status':'completed','error_windows':len(errors),'first_alarm_seconds_after_operator_hand_button':responses,
       'score_recomputation_max_absolute_error':max(abs_errors) if abs_errors else 0,
       'interpretation':'first-alarm interval includes environmental/sensor response and human button timing; not isolated pipeline latency. Early hand-phase FN may still resemble training background.'}
    (out/'error_analysis.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))

if __name__=='__main__':main()
