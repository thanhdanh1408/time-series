"""Predeclared extension to unseen node indices, not an independent physical dataset."""
import json
import os
from pathlib import Path
import subprocess
import sys
from datetime import datetime,timezone
from lab.workspace import create_experiment

ROOT=Path(__file__).resolve().parents[1];ID='confirmation_nodes_003_005_20261109'

def main():
    target=create_experiment(ID,overrides={'node_indices':[3,4,5],'seed':42,
        'window_candidates':[24],'if_trees':[100],'lstm_score':'last_point_mse','epochs':12})
    (target/'confirmation_protocol.json').write_text(json.dumps({
      'declared_at':datetime.now(timezone.utc).isoformat(),'nodes':[3,4,5],
      'preparation':'node indices fixed before loading their arrays or inspecting their metrics',
      'config':'W24, IF100, LSTM32/16 last_point_mse, training seed42; baseline split60/20/20',
      'threshold':'chosen only on validation mixed, background alarm <=5%',
      'interpretation':'unseen-node extension within the same PeMS04 archive and dates; spatial dependence possible, not an independent dataset or physical-fault confirmation',
      'no_selection_on_this_test':True},indent=2),encoding='utf-8')
    env={**os.environ,'LAB_EXPERIMENT':ID}
    for command in ['prepare','train','evaluate']:
      subprocess.run([sys.executable,'-m','lab.cli',command,'--experiment',ID],cwd=ROOT,env=env,check=True)

if __name__=='__main__':main()
