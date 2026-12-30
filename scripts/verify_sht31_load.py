"""Short isolated MQTT load, QoS1 persistence/counts/timing; explicit software fixture."""
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import urllib.request
import paho.mqtt.client as mqtt
import psutil
from scripts.verify_sht31_recovery import packet,freeport,terminate_tree

ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'verification/load_20261109'

def main():
    OUT.mkdir(exist_ok=False);port,api=freeport(),freeport();url=f'http://127.0.0.1:{api}'
    log=(OUT/'server.log').open('ab');child=None;client=None
    def health():
      with urllib.request.urlopen(url+'/api/hardware/health',timeout=3) as r:return json.load(r)
    try:
      child=subprocess.Popen([sys.executable,'-m','lab.hardware_live','--data-dir',str(OUT/'temporary_data'),
       '--broker-bind','127.0.0.1','--mqtt-port',str(port),'--api-port',str(api)],cwd=ROOT,
       stdout=log,stderr=log,stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
      for _ in range(150):
        try:
          if health()['status']=='ready':break
        except Exception:pass
        time.sleep(.1)
      else:raise RuntimeError('Temporary server did not start')
      tracked={};client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='load_fixture')
      client.max_queued_messages_set(3000);client.connect('127.0.0.1',port,15);client.loop_start()
      results=[];observations=[];sequence=0
      for rate,count in [(10,100),(100,2000)]:
        started=time.monotonic();infos=[];next_poll=started;first=sequence+1
        for i in range(count):
          due=started+i/rate
          if due>time.monotonic():time.sleep(due-time.monotonic())
          sequence+=1;p=packet(sequence)
          # Same-PC timestamp here is a fixture send clock, not physical ESP NTP.
          p['timestamp']=datetime.now(timezone.utc).isoformat();p['time_quality']='ntp';p['firmware_version']='load-fixture-not-hardware'
          info=client.publish('iot/esp32_sht31_recovery_fixture/telemetry',json.dumps(p),qos=1)
          assert info.rc==mqtt.MQTT_ERR_SUCCESS
          infos.append(info)
          if time.monotonic()>=next_poll:
            h=health();cpu=0.;rss=0;proc=psutil.Process(child.pid)
            for node in [proc]+proc.children(recursive=True):
              if node.pid not in tracked:tracked[node.pid]=node;node.cpu_percent(None)
              else:cpu+=tracked[node.pid].cpu_percent(None)
              rss+=node.memory_info().rss
            observations.append({'rate_requested_hz':rate,'elapsed_s':time.monotonic()-started,
               'published':sequence,'persisted':h['stored'],'outstanding_count_observed':sequence-h['stored'],
               'server_cpu_percent':cpu,'server_rss_mb':rss/1048576})
            next_poll=time.monotonic()+1
        for info in infos:info.wait_for_publish(timeout=10);assert info.is_published()
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
          h=health()
          if h['stored']==sequence:break
          time.sleep(.1)
        assert h['stored']==sequence and h['persistence_errors']==0,h
        results.append({'requested_rate_hz':rate,'samples':count,'first_sequence':first,
            'last_sequence':sequence,'elapsed_to_all_persisted_seconds':time.monotonic()-started,
            'achieved_end_to_end_throughput_hz':count/(time.monotonic()-started)})
      with sqlite3.connect(OUT/'temporary_data/sht31.sqlite3') as db:
        rows=list(db.execute('SELECT sequence_number,timestamp,received_at FROM hardware_readings ORDER BY sequence_number'))
      assert [r[0] for r in rows]==list(range(1,2101))
      lat=[1000*(datetime.fromisoformat(received)-datetime.fromisoformat(sent)).total_seconds() for _,sent,received in rows]
      def q(v,f):return sorted(v)[int(f*(len(v)-1))]
      result={'status':'passed','data_origin':'explicit synthetic fixture, temporary ports/database; no physical samples added',
        'samples':len(rows),'sequence_complete':True,'stages':results,'events':h['events'],'persistence_errors':h['persistence_errors'],
        'same_pc_publish_to_callback_ms':{'median':q(lat,.5),'p95':q(lat,.95),'max':max(lat)},
        'timing_scope':'publish timestamp to receiver callback before SQLite commit; excludes physical sensor, firmware, WiFi and DOM',
        'load_scope':'short load only, not multi-device long-run or hardware radio capacity',
        'max_observed_outstanding_count':max(r['outstanding_count_observed'] for r in observations)}
      with (OUT/'resources.csv').open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(observations[0]));w.writeheader();w.writerows(observations)
      (OUT/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))
    finally:
      if client:client.disconnect();client.loop_stop()
      if child:terminate_tree(child)
      log.close()

if __name__=='__main__':main()
