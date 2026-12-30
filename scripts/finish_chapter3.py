"""Finish the authorized experiments after the prospective 2-hour collection window."""
from datetime import datetime,timezone,timedelta
import ctypes
import json
from pathlib import Path
import subprocess
import sys
import time

CODE=Path(__file__).resolve().parents[1];WORK=CODE.parent
OUT=WORK/'output/hoan_thien_chuong_3_20261109'
SOAK=WORK/'output/kiem_tra_ESP32_SHT31/soak_20261109_2120'
PYTHON=r'C:\Users\DELL\AppData\Local\Programs\Python\Python312\python.exe'

def main():
    if sys.platform=='win32':ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
    status={'started_at':datetime.now(timezone.utc).isoformat(),'status':'waiting_for_soak','stages':[]}
    def save():
      status['updated_at']=datetime.now(timezone.utc).isoformat()
      tmp=OUT/'execution_status.tmp';tmp.write_text(json.dumps(status,indent=2),encoding='utf-8');tmp.replace(OUT/'execution_status.json')
    save()
    while not (SOAK/'result.json').exists():
      if (OUT/'cancel.flag').exists():status['status']='cancelled_before_fault_tests';save();return
      monitor=json.loads((SOAK/'status.json').read_text())
      status['soak_elapsed_seconds']=monitor.get('elapsed_seconds');save();time.sleep(10)
    soak=json.loads((SOAK/'result.json').read_text());status['soak_result']=soak['status']
    def run(name,cmd,timeout=240):
      if (OUT/'cancel.flag').exists():raise RuntimeError('Cancelled by operator')
      entry={'stage':name,'started_at':datetime.now(timezone.utc).isoformat(),'status':'running'}
      status['stages'].append(entry);status['status']='running_'+name;save()
      try:
        with (OUT/(name+'.log')).open('w',encoding='utf-8') as log:
          result=subprocess.run(cmd,cwd=CODE,stdout=log,stderr=subprocess.STDOUT,timeout=timeout,
              creationflags=subprocess.CREATE_NO_WINDOW if sys.platform=='win32' else 0)
        entry.update(status='passed' if result.returncode==0 else 'failed',returncode=result.returncode)
      except Exception as exc:entry.update(status='failed',error=repr(exc))
      entry['finished_at']=datetime.now(timezone.utc).isoformat();save()
      return entry['status']=='passed'
    run('sensor_future_evaluation',[sys.executable,'-m','scripts.evaluate_sht31','--end-at',soak['finished_at']],timeout=240)
    if run('physical_recovery_tests',[sys.executable,'-m','scripts.verify_sht31_physical_recovery'],timeout=360):
      physical=json.loads((OUT/'physical_recovery.json').read_text(encoding='utf-8'))
      if not physical.get('all_tests_passed'):
        status['stages'][-1].update(status='failed',reason='Physical script finished with failed or incomplete checks');save()
    run('physical_browser_reconciliation',[sys.executable,'-m','scripts.verify_sht31_physical'],timeout=90)
    run('model_browser_parity',[sys.executable,'-m','scripts.verify_sht31_model'],timeout=90)
    run('evidence_integrity_audit',[sys.executable,'-m','scripts.audit_chapter3_evidence'],timeout=90)
    run('final_figures',[sys.executable,'-m','scripts.build_chapter3_figures'],timeout=90)
    run('final_word_build',[PYTHON,'-X','utf8',str(OUT/'build_report.py')],timeout=90)
    if run('final_word_pdf',['powershell','-NoProfile','-ExecutionPolicy','Bypass','-File',str(OUT/'render_word.ps1')],timeout=180):
      run('final_document_validation',[PYTHON,'-X','utf8',str(OUT/'validate_report.py')],timeout=90)
    run('final_summary',[PYTHON,'-X','utf8',str(OUT/'write_summary.py')],timeout=90)
    status['status']='execution_finished' if soak['status']=='passed' and all(x['status']=='passed' for x in status['stages']) else 'execution_finished_with_failed_stages'
    status['finished_at']=datetime.now(timezone.utc).isoformat()
    status['scope_note']='Finishing technical stages does not declare application detection quality or G1 achieved; see summary limitations.'
    save()
    # Keep the PC awake through the agent's review, then release the temporary
    # request. Hard bound avoids an indefinite request if the client disappears.
    deadline=datetime.fromisoformat(soak['started_at'])+timedelta(seconds=9000)
    while not (OUT/'review_complete.flag').exists() and datetime.now(timezone.utc)<deadline:
      if (OUT/'cancel.flag').exists():break
      time.sleep(5)
    if sys.platform=='win32':ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)

if __name__=='__main__':main()
