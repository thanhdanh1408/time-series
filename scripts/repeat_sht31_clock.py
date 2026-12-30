"""Repeat only the noninvasive UART clock comparison with precise Windows UTC."""
from datetime import datetime,timezone
import json
import shutil
from scripts.verify_sht31_physical_recovery import OUT,serial,health

def main():
    path=OUT/'physical_recovery.json';result=json.loads(path.read_text(encoding='utf-8'))
    archive=OUT/'physical_recovery_initial.json'
    if not archive.exists():
      shutil.copy2(path,archive);shutil.copy2(OUT/'serial_clock.txt',OUT/'serial_clock_initial_coarse.txt')
    text=serial('Clock',0)
    pairs=[json.loads(line.split('CLOCK_PAIR ',1)[1]) for line in text.splitlines() if 'CLOCK_PAIR ' in line]
    valid=[p for p in pairs if p['ntp']==1];assert len(valid)>=10
    assert all(p['clock_api']=='GetSystemTimePreciseAsFileTime' for p in valid)
    rtt=[p['pc_received_ms']-p['pc_sent_ms'] for p in valid]
    assert min(rtt)>0,'Precise host clock must resolve nonzero serial round trips'
    lower=max(p['esp_unix_us']/1000-(p['pc_received_ms']+1) for p in valid)
    upper=min(p['esp_unix_us']/1000-p['pc_sent_ms'] for p in valid)
    cal={'status':'passed' if lower<=upper else 'inconsistent_offset_intervals','boot_id':health()['latest']['boot_id'],
      'pairs':len(valid),'pc_last_ms':valid[-1]['pc_received_ms'],'offset_esp_minus_pc_ms_lower':lower,
      'offset_esp_minus_pc_ms_upper':upper,'minimum_round_trip_ms':min(rtt),'maximum_round_trip_ms':max(rtt),
      'clock_api':'GetSystemTimePreciseAsFileTime','monotonic_crosscheck':'Stopwatch, raw pair log',
      'pc_timestamp_guard_ms':1,'assumptions':'nonnegative UART delays, fixed offset during comparison; later latency use assumes no subsequent clock jump/drift',
      'measurement_method_correction':'initial DateTimeOffset UTC showed zero millisecond RTT and incompatible intervals; preserved initial evidence and repeated using precise Windows UTC API',
      'log':'serial_clock.txt','initial_log':'serial_clock_initial_coarse.txt'}
    result['clock_calibration']=cal;result['tests']['uart_clock_comparison']={'status':cal['status'],'pairs':len(valid),'method':'precise Windows UTC with monotonic crosscheck'}
    result.setdefault('measurement_retests',[]).append({'at':datetime.now(timezone.utc).isoformat(),
       'scope':'clock comparison only; no repeat of soak, model training, service outage, WiFi or reboot',
       'reason':'insufficient resolution of initial host clock measurement','initial_evidence':archive.name,'result':cal['status']})
    result['all_tests_passed']=all(t['status'].startswith('passed') for t in result['tests'].values())
    result['status']='passed' if result['all_tests_passed'] else 'completed_with_failures_or_missing_tests'
    result['finished_at']=datetime.now(timezone.utc).isoformat()
    path.write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(cal))
    assert cal['status']=='passed','Host/ESP clock offset was not constant over this comparison'

if __name__=='__main__':main()
