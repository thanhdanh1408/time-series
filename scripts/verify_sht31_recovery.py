"""Crash/restart an isolated hardware service; fixture telemetry never enters live DB."""
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import urllib.request
import paho.mqtt.client as mqtt
import psutil

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'verification/recovery_20261109'

def freeport():
    with socket.socket() as s:s.bind(('127.0.0.1',0));return s.getsockname()[1]

def packet(seq):
    device='esp32_sht31_recovery_fixture';boot='1234567890abcdef'
    return {'schema_version':'sht31.v1','source':'esp32_sht31','device_id':device,'boot_id':boot,
      'message_id':f'{device}:{boot}:{seq}','sequence_number':seq,'uptime_ms':seq*2000,
      'timestamp':None,'time_quality':'unsynced','measurements':{'temperature_c':25.0,'humidity_pct':60},
      'units':{'temperature_c':'degC','humidity_pct':'%RH'},'sensor_status':'ok','sample_interval_ms':2000,
      'wifi_rssi_dbm':-40,'firmware_version':'software-recovery-fixture'}

def terminate_tree(child):
    try:
      p=psutil.Process(child.pid);desc=p.children(recursive=True)
      for c in reversed(desc):
        try:c.kill()
        except psutil.NoSuchProcess:pass
      try:p.kill()
      except psutil.NoSuchProcess:pass
      psutil.wait_procs(desc+[p],timeout=10)
    except psutil.NoSuchProcess:pass
    child.wait(timeout=10)

def main():
    OUT.mkdir(exist_ok=False);port,api=freeport(),freeport();url=f'http://127.0.0.1:{api}'
    child=None;client=None;log=(OUT/'server.log').open('ab')
    def health():
      with urllib.request.urlopen(url+'/api/hardware/health',timeout=.5) as r:return json.load(r)
    def start():
      p=subprocess.Popen([sys.executable,'-m','lab.hardware_live','--data-dir',str(OUT/'temporary_data'),
        '--broker-bind','127.0.0.1','--mqtt-port',str(port),'--api-port',str(api)],cwd=ROOT,
        stdout=log,stderr=log,stdin=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
      deadline=time.monotonic()+15
      while time.monotonic()<deadline:
        try:
          if health()['status']=='ready':return p
        except Exception:pass
        if p.poll() is not None:raise RuntimeError('temporary server exited')
        time.sleep(.1)
      terminate_tree(p);raise RuntimeError('temporary server timeout')
    def wait_count(n):
      deadline=time.monotonic()+8
      while time.monotonic()<deadline:
        h=health()
        if h['stored']==n:return h
        time.sleep(.05)
      raise AssertionError((n,h))
    def publish(seq):
      info=client.publish('iot/esp32_sht31_recovery_fixture/telemetry',json.dumps(packet(seq)),qos=1)
      info.wait_for_publish(timeout=5);assert info.is_published()
    try:
      child=start();connected=threading.Event();disconnects=[]
      client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id='recovery_fixture',clean_session=False)
      client.on_connect=lambda *args:connected.set()
      client.on_disconnect=lambda *args:(connected.clear(),disconnects.append(datetime.now(timezone.utc).isoformat()))
      client.reconnect_delay_set(1,2);client.connect('127.0.0.1',port,5);client.loop_start();assert connected.wait(3)
      for seq in range(1,7):publish(seq)
      wait_count(6)
      crash_at=datetime.now(timezone.utc).isoformat();terminate_tree(child);child=None
      # Emulate firmware's documented absence of offline queue: attempts 7..9 skipped.
      time.sleep(2);child=start();assert connected.wait(8)
      for seq in range(10,14):publish(seq)
      recovered=wait_count(10);publish(13)
      deadline=time.monotonic()+4
      while time.monotonic()<deadline:
        recovered=health()
        if recovered['events'].get('duplicate')==1:break
        time.sleep(.05)
      assert recovered['events'].get('duplicate')==1
      assert recovered['events'].get('gap_observed')==1
      assert recovered['persistence_errors']==0
      # A distinct simulated boot must coexist and must not collide with old IDs.
      p=packet(1);p['boot_id']='fedcba0987654321';p['message_id']=f"{p['device_id']}:{p['boot_id']}:1"
      info=client.publish('iot/esp32_sht31_recovery_fixture/telemetry',json.dumps(p),qos=1)
      info.wait_for_publish(timeout=3);final=wait_count(11)
      with sqlite3.connect(OUT/'temporary_data/sht31.sqlite3') as db:
        sequences=[r[0] for r in db.execute("SELECT sequence_number FROM hardware_readings WHERE boot_id='1234567890abcdef' ORDER BY id")]
      assert sequences==[1,2,3,4,5,6,10,11,12,13]
      result={'status':'passed','data_origin':'software fixture, isolated ports/database; physical production stream untouched',
        'scope':'combined broker+backend crash and restart; not separate-process broker/backend outages or ESP32/WiFi fault test',
        'crash_at':crash_at,'recovered_at':datetime.now(timezone.utc).isoformat(),'persisted_before':6,'persisted_after':11,
        'publisher_auto_reconnected':bool(disconnects),'gap_detected':True,'duplicate_rejected':True,'boot_sessions_separate':True,
        'missing_sequences':[7,8,9],'offline_queue_emulated':False,'health':final}
      (OUT/'result.json').write_text(json.dumps(result,indent=2),encoding='utf-8');print(json.dumps(result))
    finally:
      if client:client.disconnect();client.loop_stop()
      if child:terminate_tree(child)
      log.close()

if __name__=='__main__':main()
