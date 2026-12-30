"""Prospective passive soak; no MQTT publishing or hardware reconfiguration."""
import argparse
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import statistics
import time
import urllib.request
import psutil

ROOT = Path(__file__).resolve().parents[1]

def now():
    return datetime.now(timezone.utc).isoformat()

def write(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False), encoding='utf-8')
    tmp.replace(path)

def health():
    with urllib.request.urlopen('http://127.0.0.1:8766/api/hardware/health', timeout=3) as r:
        return json.load(r)

def main():
    p=argparse.ArgumentParser(); p.add_argument('--folder',type=Path,required=True)
    p.add_argument('--seconds',type=int,default=7200); a=p.parse_args()
    a.folder.mkdir(parents=True,exist_ok=False)
    initial=health(); start=now(); begin=time.monotonic()
    protocol={'started_at':start,'duration_seconds':a.seconds,'poll_seconds':5,
      'data_origin':'physical ESP32, passive monitoring; no injected packets',
      'window_policy':'received_at >= start, prospective wall clock interval',
      'checks':['full planned duration','no failed health polls','fresh sample age <=10 s each poll',
       'no boot changes','no internal sequence gaps or out-of-order','all sensor_status ok',
       'zero incremental persistence_errors'],
      'resources':'server process tree CPU percent (sum, 100% = one logical CPU), RSS; system CPU/RAM',
      'latency':'timestamp-to-received_at is an NTP-clock-dependent estimate, not calibrated sensor-to-browser latency',
      'not_measured':['receiver queue depth','instrument-calibrated sensor accuracy','inference latency while no model'],
      'initial_health':initial}
    write(a.folder/'protocol.json',protocol)
    record=json.loads((ROOT/'experiments/sht31_live/runtime/server.json').read_text())
    process=psutil.Process(record['pid']); tracked={}
    polls=[]; end=begin+a.seconds
    columns=['at','elapsed_s','health_ok','stored','latest_age_s','boot_id','server_cpu_pct',
             'server_rss_mb','system_cpu_pct','system_ram_pct','persistence_errors','error']
    with (a.folder/'resource_polls.csv').open('w',newline='',encoding='utf-8') as f:
      writer=csv.DictWriter(f,fieldnames=columns);writer.writeheader()
      while True:
        elapsed=time.monotonic()-begin
        row={'at':now(),'elapsed_s':elapsed,'health_ok':False,'error':''}
        try:
          h=health(); latest=h['latest']
          row.update(health_ok=h['status']=='ready',stored=h['stored'],
             latest_age_s=(datetime.fromisoformat(h['server_time'])-datetime.fromisoformat(latest['received_at'])).total_seconds(),
             boot_id=latest['boot_id'],persistence_errors=h['persistence_errors'])
        except Exception as exc:row['error']=repr(exc)
        try:
          tree=[process]+process.children(recursive=True)
          cpu=0.;rss=0
          for proc in tree:
            if proc.pid not in tracked:tracked[proc.pid]=proc;proc.cpu_percent(None)
            else:cpu+=tracked[proc.pid].cpu_percent(None)
            rss+=proc.memory_info().rss
          row.update(server_cpu_pct=cpu,server_rss_mb=rss/1048576,
                     system_cpu_pct=psutil.cpu_percent(None),system_ram_pct=psutil.virtual_memory().percent)
        except (psutil.NoSuchProcess,psutil.AccessDenied):pass
        polls.append(row);writer.writerow(row);f.flush()
        write(a.folder/'status.json',{'status':'running','started_at':start,'updated_at':now(),
            'elapsed_seconds':elapsed,'planned_seconds':a.seconds,'last_poll':row,
            'failed_health_polls':sum(not x['health_ok'] for x in polls)})
        if time.monotonic()>=end:break
        time.sleep(min(5,max(.01,end-time.monotonic())))
    finish=now(); dbpath=Path(initial['database'])
    with sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True) as db:
      db.row_factory=sqlite3.Row
      rows=[dict(r) for r in db.execute('SELECT * FROM hardware_readings WHERE received_at>=? AND received_at<=? ORDER BY id',(start,finish))]
    assert rows,'no physical samples received'
    for r in rows:r.pop('raw_json');r.pop('payload_sha256')
    with (a.folder/'physical_samples.csv').open('w',encoding='utf-8-sig',newline='') as f:
      w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
    gaps=[]
    for x,y in zip(rows,rows[1:]):
      if x['boot_id']==y['boot_id'] and y['sequence_number']!=x['sequence_number']+1:
        gaps.append({'after':x['sequence_number'],'before':y['sequence_number'],
                     'missing':max(0,y['sequence_number']-x['sequence_number']-1)})
    estimates=[1000*(datetime.fromisoformat(r['received_at'])-datetime.fromisoformat(r['timestamp'])).total_seconds()
               for r in rows if r['time_quality']=='ntp']
    def stats(v):
      if not v:return None
      return {'n':len(v),'min':min(v),'median':statistics.median(v),'p95':sorted(v)[int(.95*(len(v)-1))],'max':max(v)}
    checks={'full_duration':time.monotonic()-begin>=a.seconds,'health_available':all(x['health_ok'] for x in polls),
      'fresh_each_poll':all(x.get('latest_age_s',999)<=10 for x in polls),
      'single_boot':len({r['boot_id'] for r in rows})==1,'no_internal_gaps':not gaps,
      'all_valid':all(r['sensor_status']=='ok' for r in rows),
      'no_new_persistence_errors':all(x.get('persistence_errors',-1)==initial['persistence_errors'] for x in polls)}
    result={'status':'passed' if all(checks.values()) else 'completed_with_failures','started_at':start,
      'finished_at':finish,'duration_seconds':time.monotonic()-begin,'samples':len(rows),
      'first_sequence':rows[0]['sequence_number'],'last_sequence':rows[-1]['sequence_number'],
      'checks':checks,'internal_gaps':gaps,'estimated_ntp_to_ingest_ms':stats(estimates),
      'latency_limitation':protocol['latency'],
      'resources':{k:stats([x[k] for x in polls[1:] if k in x]) for k in ['server_cpu_pct','server_rss_mb','system_cpu_pct','system_ram_pct']},
      'fault_tests_performed':False,'model_quality_evaluated':False}
    write(a.folder/'result.json',result);write(a.folder/'status.json',result)
    (a.folder/'KET_QUA.md').write_text('# Kiểm thử thu dữ liệu thật liên tục\n\n'+
        f"Bắt đầu {start}; kết thúc {finish}. Thời gian {result['duration_seconds']:.1f} giây; {len(rows)} mẫu.\n\n"+
        f"Kết quả: **{result['status']}**. Chi tiết điều kiện: `{json.dumps(checks)}`.\n\n"+
        'Không chủ động gây sự cố trong ca này. Số đo timestamp→received_at phụ thuộc đồng hồ NTP, chưa bao gồm hiển thị trình duyệt; không thay thế đo độ trễ đầu cuối có hiệu chuẩn. CPU/RAM đo cả khi PC thực hiện các tác vụ nghiên cứu khác.\n',encoding='utf-8')

if __name__=='__main__':main()
