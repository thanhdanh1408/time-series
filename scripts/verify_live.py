"""Integration checks against the actual local MQTT/API process; outputs auditable JSON."""
import argparse
import json
import sys
import threading
import time
from pathlib import Path

CODE_ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(CODE_ROOT))
import httpx
import paho.mqtt.client as mqtt
from lab.common import CONFIG,ROOT,save_json,utcnow


def run_checks(ticks=180):
    c=httpx.Client(base_url=f"http://127.0.0.1:{CONFIG['api_port']}",timeout=60)
    health=c.get('/api/health');health.raise_for_status()
    if health.json().get('experiment_id')!=ROOT.name:
        raise RuntimeError('API belongs to another experiment; no replay was started.')
    if (ROOT/'reports/live_verification.json').exists():
        raise RuntimeError('Verification evidence already exists; use a separate replay experiment.')
    nodes=len(health.json()['devices'])
    warmup=nodes*(max(CONFIG['window_candidates'])-1)
    evidence={"started_at":utcnow(),"experiment_id":ROOT.name,"cases":[]}
    if any(r['status'] in ['publishing','draining'] for r in c.get('/api/runs').json()):
        raise RuntimeError('Wait for the current UI replay to finish before running verification.')
    for scenario,fault in [('baseline','none'),('mixed','none'),('mixed','duplicate'),('mixed','missing'),('mixed','reconnect')]:
        print(f"Running {scenario} / {fault}",flush=True)
        r=c.post('/api/replay',json={'scenario':scenario,'fault':fault,'ticks':ticks,'interval':.02});r.raise_for_status();run=r.json()['run_id']
        deadline=time.monotonic()+240
        while time.monotonic()<deadline:
            item=next(x for x in c.get('/api/runs').json() if x['id']==run)
            if item['status'] in ['complete','error','stopped']:break
            time.sleep(.5)
        else:raise RuntimeError('Live check timeout')
        result=c.get('/api/evaluate/'+run);result.raise_for_status();result=result.json()
        stored=sum(x['n'] for x in result['states'])
        expected=ticks*nodes-(max(0,min(5,ticks-120)) if fault=='missing' else 0)
        checks={'completed':item['status']=='complete','count_matches':stored==expected,'no_ingestion_errors':item['errors']==0,
                'both_models_all_nodes':len(result['metrics'])==2*nodes}
        if fault=='duplicate':checks['deduplication']=item['duplicates']>=nodes
        if fault=='missing':checks['gap_rewarmup']=sum(x['n'] for x in result['states'] if x['state']=='warming_up')>warmup
        else:
            checks['offline_labels_match']=all(x['offline_label_agreement']==1 for x in result['metrics'])
            checks['offline_scores_match']=all(x['max_score_difference']<1e-5 for x in result['metrics'])
        case={'run_id':run,'scenario':scenario,'fault':fault,'stored':stored,'duplicates':item['duplicates'],
              'checks':checks,'evaluation':result}
        evidence['cases'].append(case)
        save_json(ROOT/'reports/live_verification.json',evidence)
        print(json.dumps(checks),flush=True)
    # Invalid JSON and NaN/label leakage must be rejected without inserting readings.
    before=c.get('/api/health').json()['ingestion_errors']
    connected=threading.Event();client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='invalid-payload-check')
    client.on_connect=lambda cl,u,f,r,p:connected.set() if r==0 else None
    client.connect(CONFIG['mqtt_host'],CONFIG['mqtt_port'],30);client.loop_start()
    assert connected.wait(10)
    for payload in ['not json','{"schema_version":"1.0","y_true":1}','{"measurements":{"flow":NaN}}']:
        info=client.publish('iot/pems04_node_000/telemetry',payload,qos=1);info.wait_for_publish(10)
    client.disconnect();client.loop_stop()
    for _ in range(30):
        if c.get('/api/health').json()['ingestion_errors']>=before+3:break
        time.sleep(.1)
    evidence['invalid_payloads_rejected']=c.get('/api/health').json()['ingestion_errors']==before+3
    evidence['finished_at']=utcnow()
    evidence['all_passed']=all(all(case['checks'].values()) for case in evidence['cases']) and evidence['invalid_payloads_rejected']
    save_json(ROOT/'reports/live_verification.json',evidence)
    assert evidence['all_passed'], 'See reports/live_verification.json for failed checks'
    c.close()
    print('All live MQTT / database / inference checks passed.',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--ticks',type=int,default=180)
    run_checks(parser.parse_args().ticks)
