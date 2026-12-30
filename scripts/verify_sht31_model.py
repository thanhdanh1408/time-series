"""Real background offline/stream parity and visible UI verification, no fake physical readings."""
import csv
from datetime import datetime,timezone
import json
import math
from pathlib import Path
import sqlite3
import sys
import time
import urllib.request
import numpy as np
from lab.sht31_models import Detector

ROOT=Path(__file__).resolve().parents[1];OUT=ROOT/'experiments/sht31_model_20261109'
sys.path.insert(0,str(ROOT.parent/'tmp/wiring3d_tools'))
from playwright.sync_api import sync_playwright

def get(path):
    with urllib.request.urlopen('http://127.0.0.1:8770'+path,timeout=5) as r:return json.load(r)

def main():
    health=get('/api/model/health');assert health['status']=='ready',health
    assert health['backlog_records']<3,health
    with sqlite3.connect(OUT/'inference.sqlite3') as db:
      db.row_factory=sqlite3.Row
      predictions=[dict(r) for r in db.execute("SELECT * FROM predictions WHERE state='ok' AND evaluation_role='prospective_background' ORDER BY reading_id LIMIT 80")]
    assert len(predictions)>=10,'wait for >=10 prospective predictions'
    with sqlite3.connect((ROOT/'experiments/sht31_live/sht31.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
      db.row_factory=sqlite3.Row
      samples=[dict(r) for r in db.execute('SELECT * FROM hardware_readings WHERE id<=? ORDER BY id',(predictions[-1]['reading_id'],))]
    detector=Detector(OUT/'artifacts');offline=detector.batch([r['temperature_c'] for r in samples])
    errors={name:[] for name in offline};labels_match=True
    offset=detector.meta['window']-1;positions={r['id']:i for i,r in enumerate(samples)}
    for pred in predictions:
      ix=positions[pred['reading_id']]-offset;models=json.loads(pred['models_json'])
      for name,scores in offline.items():
        errors[name].append(abs(models[name]['score']-float(scores[ix])))
        labels_match &= models[name]['label']==int(scores[ix]>models[name]['threshold'])
    assert all(max(v)<1e-5 for v in errors.values()),errors
    assert labels_match
    measured=[];page_errors=[];displayed_rows=[]
    with sync_playwright() as p:
      browser=p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe',headless=False)
      try:
        page=browser.new_page(viewport={'width':1366,'height':1000})
        page.on('pageerror',lambda e:page_errors.append(str(e)))
        page.goto('http://127.0.0.1:8770');page.wait_for_function("document.querySelectorAll('#rows tr').length>=10")
        assert '°C' in page.locator('#temperature').inner_text()
        assert 'thử nghiệm' in page.locator('.note').inner_text()
        assert page.locator('#ifScore').inner_text() and page.locator('#aeScore').inner_text()
        with page.expect_download() as download:
          page.locator('a[href="/api/model/export"]').click()
        download.value.save_as(MODEL_EXPORT:=OUT/'inference_export_verification.csv')
        page.screenshot(path=str(OUT/'dashboard_model.png'),full_page=True)
        # Date.now and processed_at/received_at are all on the same PC clock.
        page.evaluate("""() => {window.renderObservations=[];let last='';new MutationObserver(()=>{
          let row=document.querySelector('#rows tr'),id=row?.dataset.readingId;
          if(id&&id!==last){last=id;window.renderObservations.push({reading_id:Number(id),browser_ms:Date.now()})}
        }).observe(document.getElementById('rows'),{childList:true,subtree:true})}""")
        for _ in range(12):page.wait_for_timeout(1000)
        measured=page.evaluate('window.renderObservations')
        displayed_rows=page.evaluate("[...document.querySelectorAll('#rows tr')].map(tr=>({reading_id:Number(tr.dataset.readingId),boot_id:tr.dataset.bootId,cells:[...tr.querySelectorAll('td')].map(td=>td.textContent)}))")
        page.set_viewport_size({'width':390,'height':844});page.wait_for_timeout(200)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth')
        assert not page_errors,page_errors
      finally:browser.close()
    latest=get('/api/model/predictions?limit=10000')
    indexed={r['reading_id']:r for r in latest}
    browser_latencies=[]
    calibration_path=ROOT.parent/'output/hoan_thien_chuong_3_20261109/physical_recovery.json'
    calibration=json.loads(calibration_path.read_text(encoding='utf-8')).get('clock_calibration') if calibration_path.exists() else None
    with sqlite3.connect((ROOT/'experiments/sht31_live/sht31.sqlite3').resolve().as_uri()+'?mode=ro',uri=True) as db:
      source_times={r[0]:{'boot_id':r[1],'timestamp':r[2],'time_quality':r[3]} for r in db.execute('SELECT id,boot_id,timestamp,time_quality FROM hardware_readings')}
    for observation in measured:
      row=indexed.get(observation['reading_id'])
      if row:
        timing={'reading_id':row['reading_id'],'boot_id':row['boot_id'],'sequence':row['sequence_number'],
          'pc_received_to_dom_ms':observation['browser_ms']-datetime.fromisoformat(row['received_at']).timestamp()*1000,
          'processed_to_dom_ms':observation['browser_ms']-datetime.fromisoformat(row['processed_at']).timestamp()*1000,
          'estimated_esp_timestamp_to_dom_ms':None,'estimate_lower_ms':None,'estimate_upper_ms':None,'calibration_age_seconds':None}
        src=source_times[row['reading_id']]
        if calibration and calibration['status']=='passed' and calibration['boot_id']==row['boot_id'] and src['time_quality']=='ntp':
          age=(observation['browser_ms']-calibration['pc_last_ms'])/1000
          if 0<=age<=120:
            raw=observation['browser_ms']-datetime.fromisoformat(src['timestamp']).timestamp()*1000
            low=raw+calibration['offset_esp_minus_pc_ms_lower'];high=raw+calibration['offset_esp_minus_pc_ms_upper']
            timing.update(estimated_esp_timestamp_to_dom_ms=(low+high)/2,estimate_lower_ms=low,estimate_upper_ms=high,calibration_age_seconds=age)
        browser_latencies.append(timing)
    with (OUT/'browser_latency.csv').open('w',newline='') as f:
      w=csv.DictWriter(f,fieldnames=['reading_id','boot_id','sequence','pc_received_to_dom_ms','processed_to_dom_ms',
         'estimated_esp_timestamp_to_dom_ms','estimate_lower_ms','estimate_upper_ms','calibration_age_seconds']);w.writeheader();w.writerows(browser_latencies)
    with MODEL_EXPORT.open(encoding='utf-8-sig') as f:exported=list(csv.DictReader(f))
    cutoff=max(int(r['reading_id']) for r in exported)
    with sqlite3.connect(OUT/'inference.sqlite3') as db:
      db.row_factory=sqlite3.Row
      stored=[dict(r) for r in db.execute('SELECT * FROM predictions WHERE reading_id<=? ORDER BY reading_id',(cutoff,))]
    assert len(stored)==len(exported)
    for saved,row in zip(stored,exported):
      assert saved['reading_id']==int(row['reading_id']) and saved['boot_id']==row['boot_id']
      models=json.loads(saved['models_json']) if saved['models_json'] else None
      assert saved['state']==row['state'] and indexed[saved['reading_id']]['models']==models
      for method in ('isolation_forest','lstm_autoencoder'):
        for field in ('label','score','threshold','inference_ms'):
          assert row[f'{method}_{field}']==(str(models[method][field]) if models else '')
    for rendered in displayed_rows:
      saved=indexed[rendered['reading_id']];cells=rendered['cells']
      assert rendered['boot_id']==saved['boot_id'] and int(cells[0])==saved['sequence_number']
      assert cells[2]==saved['state'] and cells[3]==saved['evaluation_role']
      for i,method in enumerate(['isolation_forest','lstm_autoencoder']):
        if saved['models']:
          assert int(cells[4+i])==saved['models'][method]['label']
          score,threshold=map(float,cells[6+i].split(' / '))
          assert math.isclose(score,saved['models'][method]['score'],rel_tol=1e-4,abs_tol=1e-8)
          assert math.isclose(threshold,saved['models'][method]['threshold'],rel_tol=1e-4,abs_tol=1e-8)
        else:
          assert cells[4+i]==cells[6+i]=='\u2014'
    result={'status':'passed','checked_at':datetime.now(timezone.utc).isoformat(),'physical_prospective_predictions_compared':len(predictions),
       'max_score_absolute_error':{k:max(v) for k,v in errors.items()},'labels_match':labels_match,
       'browser_updated':len(browser_latencies)>0,'page_errors':page_errors,'mobile_width_ok':True,
       'csv_database_api_rows_matched':len(exported),'dom_rows_matched_by_reading_id_and_boot':len(displayed_rows),
       'browser_latency_samples':browser_latencies,'latency_scope':'PC received/processed to DOM rendered; excludes sensor measurement and Wi-Fi travel',
       'esp_latency_estimate_scope':'ESP timestamp created after readBoth to DOM, corrected with same-boot UART clock interval <=120s old; assumes constant clock offset/no NTP jump since calibration; serial bounds do not guarantee later drift error or calibrate physical thermal response',
       'not_model_accuracy':'offline-online parity does not validate detection quality or physical fault labels'}
    assert result['browser_updated']
    (OUT/'verification.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result))

if __name__=='__main__':main()
