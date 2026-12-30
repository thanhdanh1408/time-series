"""Actual ESP32 recovery tests, gated on completed prospective soak. Own services only."""
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import time
import urllib.request
from lab import hardware_launcher

CODE=Path(__file__).resolve().parents[1];WORK=CODE.parent
OUT=WORK/'output/hoan_thien_chuong_3_20261109'
SOAK=WORK/'output/kiem_tra_ESP32_SHT31/soak_20261109_2120'
DB=CODE/'experiments/sht31_live/sht31.sqlite3'

def now():return datetime.now(timezone.utc).isoformat()
def health():
    with urllib.request.urlopen('http://127.0.0.1:8766/api/hardware/health',timeout=3) as r:return json.load(r)
def rows(sql,args=()):
    with sqlite3.connect(DB.resolve().as_uri()+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row;return [dict(r) for r in db.execute(sql,args)]
def wait_new(cutoff,timeout=45,new_boot=None):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
      try:
        h=health();latest=h['latest']
        if latest and latest['id']>cutoff and h['status']=='ready' and latest['sensor_status']=='ok':
          if new_boot is None or latest['boot_id']!=new_boot:return h
      except Exception:pass
      time.sleep(.5)
    raise RuntimeError('No fresh physical samples in recovery window')
def missing(window):
    return [{'after':a['sequence_number'],'before':b['sequence_number'],
             'missing_count':b['sequence_number']-a['sequence_number']-1}
       for a,b in zip(window,window[1:]) if a['boot_id']==b['boot_id'] and b['sequence_number']>a['sequence_number']+1]
def max_receive_gap(window):
    return max(((datetime.fromisoformat(b['received_at'])-datetime.fromisoformat(a['received_at'])).total_seconds()
       for a,b in zip(window,window[1:])),default=None)
def wait_inference_recovery(cutoff,boot,timeout=50):
    deadline=time.monotonic()+timeout
    while time.monotonic()<deadline:
      with sqlite3.connect(CODE/'experiments/sht31_model_20261109/inference.sqlite3') as db:
        states=dict(db.execute('SELECT state,count(*) FROM predictions WHERE reading_id>? AND boot_id=? GROUP BY state',(cutoff,boot)))
        latest=db.execute('SELECT state FROM predictions WHERE reading_id>? AND boot_id=? ORDER BY reading_id DESC LIMIT 1',(cutoff,boot)).fetchone()
      if states.get('warming_up',0)>=15 and latest and latest[0]=='ok':return states
      time.sleep(.5)
    raise RuntimeError(f'Inference context did not recover: {states}')
def serial(action,seconds):
    path=OUT/f'serial_{action.lower()}.txt'
    subprocess.run(['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(OUT/'serial_diagnostics.ps1'),
      '-Action',action,'-Seconds',str(seconds),'-Port','COM4','-LogFile',str(path)],check=True,timeout=90 if action=='Clock' else seconds+15,
      stdout=subprocess.DEVNULL)
    return path.read_text(encoding='utf-8-sig')

def main():
    soak=json.loads((SOAK/'result.json').read_text());assert soak['duration_seconds']>=7200,'Do not interrupt soak'
    assert not (OUT/'physical_recovery.json').exists(),'Preserve previous physical evidence'
    result={'started_at':now(),'scope':'physical ESP32; combined service outage, diagnostic radio-off and software reboot; not separate broker/backend processes or a power-cycle test',
      'tests':{},'summary':{},'soak_already_closed':True}
    def save():
      (OUT/'physical_recovery.json').write_text(json.dumps(result,indent=2,ensure_ascii=False),encoding='utf-8')
    before=health();cutoff=before['latest']['id']
    old_hashes=rows('SELECT id,payload_sha256 FROM hardware_readings WHERE id<=? ORDER BY id',(cutoff,))
    with sqlite3.connect(DB.resolve().as_uri()+'?mode=ro',uri=True) as source:
      with sqlite3.connect(OUT/'sht31_before_fault_tests.sqlite3') as backup:source.backup(backup)
    try:
      assert hardware_launcher.status()['running'],'Refuse to stop an unowned server'
      hardware_launcher.stop()
      outage=now();time.sleep(10)
      try:hardware_launcher.start()
      finally:
        if not hardware_launcher.status()['running']:hardware_launcher.start()
      h=wait_new(cutoff);time.sleep(3)
      after=health();observed=rows('SELECT * FROM hardware_readings WHERE id>=? ORDER BY id',(cutoff,))
      unchanged=rows('SELECT id,payload_sha256 FROM hardware_readings WHERE id<=? ORDER BY id',(cutoff,))==old_hashes
      assert unchanged and after['latest']['boot_id']==before['latest']['boot_id']
      result['tests']['combined_service_outage']={'status':'passed','stopped_at':outage,'recovered_at':now(),
        'old_records_unchanged':unchanged,'same_device_boot':True,'internal_gaps':missing(observed),
        'max_receive_gap_seconds':max_receive_gap(observed),
        'stored_before':before['stored'],'stored_after':after['stored'],'firmware':after['latest']['firmware_version']}
      result['summary']['combined_service_outage']='passed; old data preserved, ESP32 reconnected; any missing samples recorded'
      save()
    except Exception as exc:
      result['tests']['combined_service_outage']={'status':'failed','error':repr(exc)}
      result['summary']['combined_service_outage']='failed; see diagnostic details'
      try:hardware_launcher.start()
      except Exception:pass
      save()
    # Firmware already compiled; never display or parse the private credential header.
    try:
      cli=Path(r'C:\Users\DELL\AppData\Local\Programs\Arduino IDE\resources\app\lib\backend\resources\arduino-cli.exe')
      build=WORK/'tmp/sht31_diag_build_20261109'
      assert (build/'ESP32_SHT31_MQTT.ino.bin').is_file()
      h=health();initial_id=h['latest']['id']
      with (OUT/'upload_diagnostic.log').open('w',encoding='utf-8') as log:
        upload=subprocess.run([str(cli),'upload','--fqbn','esp32:esp32:esp32','--port','COM4',
           '--config-file',r'C:\Users\DELL\.arduinoIDE\arduino-cli.yaml','--input-dir',str(build),
           str(CODE/'firmware/ESP32_SHT31_MQTT')],stdout=log,stderr=subprocess.STDOUT,timeout=90)
      assert upload.returncode==0,'Diagnostic firmware upload failed; see upload log'
      uploaded=wait_new(initial_id,timeout=50,new_boot=h['latest']['boot_id'])
      assert uploaded['latest']['firmware_version']=='sht31-mqtt-v1.2-diag'
      result['tests']['diagnostic_firmware_upload']={'status':'passed','firmware':uploaded['latest']['firmware_version'],
          'sha256':hashlib.sha256((build/'ESP32_SHT31_MQTT.ino.bin').read_bytes()).hexdigest()};save()
      before=health();cut=before['latest']['id'];text=serial('WifiOff',40)
      after=wait_new(cut);assert before['latest']['boot_id']==after['latest']['boot_id']
      assert all(mark in text for mark in ['[DIAG_WIFI_OFF]','[DIAG_WIFI_RESUME]','[WIFI_CONNECTED]','[MQTT_CONNECTED]'])
      observed=rows('SELECT * FROM hardware_readings WHERE id>=? ORDER BY id',(cut,));gaps=missing(observed)
      assert gaps,'Expected sequence gaps without offline queue'
      result['tests']['wifi_radio_off']={'status':'passed_reconnected_with_sample_loss','radio_off_requested_ms':15000,
          'same_boot':True,'observed_internal_gaps':gaps,'max_receive_gap_seconds':max_receive_gap(observed),
          'offline_queue':False,'uart_log':'serial_wifioff.txt'}
      result['summary']['wifi_radio_off']='radio disabled for 15 seconds and reconnected; sample loss observed and quantified'
      save()
      states=wait_inference_recovery(cut,after['latest']['boot_id'])
      result['tests']['inference_reset_after_real_wifi_loss']={'status':'passed','states':states};save()
      before=health();cut=before['latest']['id'];text=serial('Reboot',40)
      after=wait_new(cut,new_boot=before['latest']['boot_id'])
      assert '[DIAG_REBOOT]' in text and '[BOOT_ID]' in text
      old_boot=before['latest']['boot_id'];new_boot=after['latest']['boot_id']
      session=rows('SELECT * FROM hardware_readings WHERE boot_id=? ORDER BY id',(new_boot,))
      result['tests']['esp32_software_reboot']={'status':'passed','old_boot':old_boot,'new_boot':new_boot,
          'first_received_sequence':session[0]['sequence_number'],'initial_unreceived_attempts':session[0]['sequence_number']-1,
          'uart_log':'serial_reboot.txt','power_cycle_test':False}
      result['summary']['esp32_software_reboot']='new boot identified, physical measurements resumed; not a power-cycle test'
      # Let context refill, then check that the actual inference worker warmed up.
      states=wait_inference_recovery(cut,new_boot)
      assert states.get('warming_up')==15 and states.get('ok',0)>0,states
      result['tests']['inference_reset_after_real_reboot']={'status':'passed','states':states}
      save()
      clock=serial('Clock',0)
      pairs=[json.loads(line.split('CLOCK_PAIR ',1)[1]) for line in clock.splitlines() if 'CLOCK_PAIR ' in line]
      valid=[p for p in pairs if p['ntp']==1]
      assert len(valid)>=10,'Need >=10 NTP-synchronized UART clock pairs'
      # With no symmetric-delay assumption: send <= response instant <= receive.
      # Received millisecond clock is floored, so allow its upper 1 ms endpoint.
      lows=[p['esp_unix_us']/1000-(p['pc_received_ms']+1) for p in valid]
      highs=[p['esp_unix_us']/1000-p['pc_sent_ms'] for p in valid]
      lower,upper=max(lows),min(highs)
      calibration={'status':'passed' if lower<=upper else 'inconsistent_offset_intervals',
        'boot_id':health()['latest']['boot_id'],'pairs':len(valid),'pc_last_ms':valid[-1]['pc_received_ms'],
        'offset_esp_minus_pc_ms_lower':lower,'offset_esp_minus_pc_ms_upper':upper,
        'minimum_round_trip_ms':min(p['pc_received_ms']-p['pc_sent_ms'] for p in valid),
        'assumptions':'nonnegative serial path delays; fixed clock offset during pairs. Bound applies to calibration window; later use is an estimate assuming no clock jump/drift.',
        'log':'serial_clock.txt'}
      result['clock_calibration']=calibration
      result['tests']['uart_clock_comparison']={'status':calibration['status'],'pairs':len(valid)}
      result['summary']['uart_clock_comparison']='short-window clock comparison over UART, with delay bounds and explicit clock-stability assumption'
      save()
    except Exception as exc:
      result['tests']['diagnostic_sequence_incomplete']={'status':'not_completed','error':repr(exc),
           'note':'Do not infer Wi-Fi/reboot success without their individual records'}
      result['summary']['diagnostic_sequence']='see individual completed tests and remaining failure';save()
    result['finished_at']=now()
    result['all_tests_passed']=all(t['status'].startswith('passed') for t in result['tests'].values())
    result['status']='passed' if result['all_tests_passed'] else 'completed_with_failures_or_missing_tests'
    save();print(json.dumps(result,ensure_ascii=True))

if __name__=='__main__':main()
