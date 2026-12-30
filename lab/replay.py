from collections import defaultdict
from datetime import datetime,timezone
import threading
import time
import uuid
import json
import pandas as pd
import paho.mqtt.client as mqtt

from .common import CONFIG,ROOT,load_json,utcnow,save_json
from .data import read_series


class ReplayController:
    # QoS1 is acknowledged after inference. Bound outstanding work so slow
    # consumers do not exceed the broker's PUBACK timeout during fast replays.
    MAX_PENDING = 24

    def __init__(self,store,service):
        self.store=store;self.service=service;self.thread=None;self.stop_flag=threading.Event();self.active=None
        self.lock=threading.Lock()

    def start(self,scenario="mixed",ticks=360,interval=.1,fault="none"):
        with self.lock:
            if self.thread and self.thread.is_alive():raise ValueError("A replay is already active")
            if not self.service.subscribed.is_set():raise ValueError("MQTT subscriber is not ready")
            run=uuid.uuid4().hex
            cfg={"ticks":ticks,"interval":interval,"split":"test","source":"pems04","injection_scenario":scenario,"fault":fault}
            self.store.create_run(run,scenario,fault,cfg)
            self.stop_flag.clear();self.active=run
            self.thread=threading.Thread(target=self._replay,args=(run,scenario,ticks,interval,fault),daemon=True)
            self.thread.start();return run

    def stop(self):self.stop_flag.set()

    def _wait_for_capacity(self):
        while self.service.work.unfinished_tasks >= self.MAX_PENDING:
            if self.stop_flag.wait(.01):return False
        return not self.stop_flag.is_set()

    def _replay(self,run,scenario,ticks,interval,fault):
        client=None; published=0
        try:
            manifest=load_json(ROOT/"data/manifest.json")
            frames=[read_series(p["device_id"],"test",scenario).head(ticks) for p in manifest["profiles"]]
            frame=pd.concat(frames).sort_values(["sample_index","device_id"])
            connected=threading.Event()
            client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id="replay-"+run[:12])
            def on_connect(c,u,f,r,p):
                if r==0:connected.set()
            client.on_connect=on_connect
            client.connect(CONFIG["mqtt_host"],CONFIG["mqtt_port"],30);client.loop_start()
            if not connected.wait(10):raise RuntimeError("Publisher connection timeout")
            total=len(frame)
            if fault=="missing":
                frame=frame[~((frame.device_id==manifest["profiles"][0]["device_id"]) & frame.sample_index.isin(frames[0].sample_index.iloc[120:125]))]
            self.store.update_run(run,total_expected=len(frame))
            seq=defaultdict(int)
            for tick,(_,group) in enumerate(frame.groupby("sample_index",sort=True)):
                if self.stop_flag.is_set():break
                for row in group.itertuples():
                    if not self._wait_for_capacity():break
                    device=row.device_id;seq[device]+=1
                    payload={"schema_version":"1.0","run_id":run,"message_id":f"{run}:{device}:{seq[device]}",
                             "device_id":device,"sequence_number":seq[device],"timestamp":row.timestamp,
                             "sent_at":utcnow(),"source":"pems04_replay","measurements":{"flow":float(row.value)},"unit":"vehicles/5min"}
                    text=json.dumps(payload,allow_nan=False)
                    result=client.publish(f"iot/{device}/telemetry",text,qos=1,retain=False)
                    result.wait_for_publish(15)
                    if not result.is_published():raise RuntimeError("Publish acknowledgement timeout")
                    published+=1
                    if fault=="duplicate" and tick%30==0:
                        result=client.publish(f"iot/{device}/telemetry",text,qos=1);result.wait_for_publish(15)
                        if not result.is_published():raise RuntimeError("Duplicate publish timeout")
                self.store.update_run(run,published=published)
                if fault=="reconnect" and tick==120:
                    client.disconnect();client.loop_stop();connected.clear()
                    self.stop_flag.wait(1)
                    client.reconnect();client.loop_start()
                    if not connected.wait(10):raise RuntimeError("Reconnect timeout")
                    self.store.event(run,"reconnect","Publisher deliberately disconnected and reconnected; broker remained running")
                if self.stop_flag.wait(interval):break
            self.store.update_run(run,status="draining",total_expected=published)
            deadline=time.monotonic()+180
            while time.monotonic()<deadline:
                n=self.store.query("SELECT count(*) n FROM readings WHERE run_id=? AND state!='pending'",(run,))[0]["n"]
                if n>=published and self.service.work.unfinished_tasks==0:break
                time.sleep(.1)
            else:raise RuntimeError("Subscriber processing did not drain in 180s")
            self.store.update_run(run,status="stopped" if self.stop_flag.is_set() else "complete")
            self.store.event(run,"replay_finished",f"Published {published} unique logical messages; source rows {total}")
        except Exception as exc:
            self.store.update_run(run,status="error",detail=str(exc));self.store.event(run,"replay_error",str(exc))
        finally:
            if client:
                client.disconnect();client.loop_stop()
            self.active=None

