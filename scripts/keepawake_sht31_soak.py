"""Temporary Windows execution request; no permanent power-plan changes."""
import ctypes
import argparse
from datetime import datetime,timedelta,timezone
import json
from pathlib import Path
import time

ROOT=Path(__file__).resolve().parents[2]
STATUS=ROOT/'output/kiem_tra_ESP32_SHT31/soak_20261109_2120/status.json'

def main():
    p=argparse.ArgumentParser();p.add_argument('--through-finalization',action='store_true');args=p.parse_args()
    protocol=json.loads((STATUS.parent/'protocol.json').read_text(encoding='utf-8'))
    deadline=datetime.fromisoformat(protocol['started_at'])+timedelta(seconds=protocol['duration_seconds']+1800)
    try:
      ctypes.windll.kernel32.SetThreadExecutionState(0x80000001)
      while datetime.now(timezone.utc)<deadline:
        if args.through_finalization:
          state=json.loads((ROOT/'output/hoan_thien_chuong_3_20261109/execution_status.json').read_text(encoding='utf-8'))['status']
          if state.startswith('execution_finished') or state.startswith('cancelled'):break
        elif json.loads(STATUS.read_text(encoding='utf-8'))['status']!='running':break
        time.sleep(20)
    finally:ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)

if __name__=='__main__':main()
