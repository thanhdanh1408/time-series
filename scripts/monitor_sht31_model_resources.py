"""Sample model process CPU/RSS and persisted-input minus output backlog during soak."""
import argparse
import csv
from datetime import datetime,timezone
import json
from pathlib import Path
import time
import urllib.request
import psutil

ROOT=Path(__file__).resolve().parents[1]

def main():
    p=argparse.ArgumentParser();p.add_argument('--soak-folder',type=Path,required=True);a=p.parse_args()
    tracked={};output=a.soak_folder/'model_resource_polls.csv'
    with output.open('w',newline='',encoding='utf-8') as f:
      cols=['at','status','processed','backlog_records','cpu_percent','rss_mb','error']
      w=csv.DictWriter(f,fieldnames=cols);w.writeheader()
      while True:
        row={'at':datetime.now(timezone.utc).isoformat(),'error':''}
        try:
          with urllib.request.urlopen('http://127.0.0.1:8770/api/model/health',timeout=3) as r:h=json.load(r)
          row.update(status=h['status'],processed=h['processed'],backlog_records=h['backlog_records'])
          rec=json.loads((ROOT/'experiments/sht31_model_20261109/server.json').read_text(encoding='utf-8-sig'))
          p=psutil.Process(rec['pid']);tree=[p]+p.children(recursive=True);cpu=0.;rss=0
          for proc in tree:
            if proc.pid not in tracked:tracked[proc.pid]=proc;proc.cpu_percent(None)
            else:cpu+=tracked[proc.pid].cpu_percent(None)
            rss+=proc.memory_info().rss
          row.update(cpu_percent=cpu,rss_mb=rss/1048576)
        except Exception as exc:row['error']=repr(exc)
        w.writerow(row);f.flush()
        state=json.loads((a.soak_folder/'status.json').read_text(encoding='utf-8'))
        if state['status']!='running':break
        time.sleep(5)

if __name__=='__main__':main()
