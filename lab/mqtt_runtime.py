import asyncio
from datetime import datetime,timezone
import json
import logging
import queue
import threading
from typing import Literal

from amqtt.broker import Broker
import paho.mqtt.client as mqtt
from pydantic import BaseModel,ConfigDict,Field,field_validator

from .common import CONFIG,utcnow


class Measurement(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)
    flow:float=Field(ge=0)


class Telemetry(BaseModel):
    model_config=ConfigDict(extra="forbid",allow_inf_nan=False)
    schema_version:Literal["1.0"]
    run_id:str=Field(min_length=1,max_length=80)
    message_id:str=Field(min_length=1,max_length=200)
    device_id:str=Field(pattern=r"^pems04_node_\d{3}$")
    sequence_number:int=Field(ge=1)
    timestamp:datetime
    sent_at:datetime
    source:Literal["pems04_replay"]
    measurements:Measurement
    unit:Literal["vehicles/5min"]

    @field_validator("timestamp","sent_at")
    @classmethod
    def aware(cls,value):
        if value.tzinfo is None:raise ValueError("Timezone is required")
        return value.astimezone(timezone.utc)


class MQTTService:
    def __init__(self,store,engine):
        self.store=store; self.engine=engine; self.connected=threading.Event()
        self.subscribed=threading.Event();self.work=queue.Queue(maxsize=10000)
        self.stop=threading.Event();self.broker=None;self.errors=0
        self.worker=threading.Thread(target=self._worker,daemon=True)
        self.client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id="iot-lab-backend",clean_session=False,manual_ack=True)
        self.client.on_connect=self._connect
        self.client.on_subscribe=lambda *a:self.subscribed.set()
        self.client.on_disconnect=lambda *a:(self.connected.clear(),self.subscribed.clear())
        self.client.on_message=self._message
        self.client.reconnect_delay_set(1,5)

    async def start(self):
        logging.getLogger("amqtt").setLevel(logging.WARNING)
        self.broker=Broker({"listeners":{"default":{"type":"tcp","bind":f"{CONFIG['mqtt_host']}:{CONFIG['mqtt_port']}"}},
                            "plugins":{"amqtt.plugins.authentication.AnonymousAuthPlugin":{"allow_anonymous":True}}})
        await self.broker.start()
        self.worker.start()
        self.client.connect_async(CONFIG["mqtt_host"],CONFIG["mqtt_port"],30)
        self.client.loop_start()

    async def close(self):
        self.stop.set();self.client.disconnect();self.client.loop_stop()
        await asyncio.to_thread(self.worker.join,5)
        if self.broker:await self.broker.shutdown()

    def _connect(self,client,userdata,flags,reason,properties):
        if reason==0:self.connected.set();client.subscribe("iot/+/telemetry",qos=1)

    def _message(self,client,userdata,msg):
        try:self.work.put_nowait((msg.topic,bytes(msg.payload),msg.mid,msg.qos,utcnow()))
        except queue.Full:
            self.errors+=1
            # Do not ACK a discarded QoS1 message; the publisher/broker must retry.

    def _worker(self):
        while not self.stop.is_set():
            try:item=self.work.get(timeout=.2)
            except queue.Empty:continue
            topic,raw,mid,qos,received=item
            run=None;reading=None
            try:
                if len(raw)>16384:raise ValueError("Payload exceeds limit")
                payload=Telemetry.model_validate_json(raw)
                run=payload.run_id
                if topic!=f"iot/{payload.device_id}/telemetry":raise ValueError("Topic/device mismatch")
                if payload.device_id not in self.engine.detectors:raise ValueError("Unknown device")
                p=payload.model_dump(mode="json")
                reading=self.store.ingest(p,received)
                if reading is not None:
                    state,outputs=self.engine.process(run,payload.device_id,payload.timestamp,payload.measurements.flow)
                    self.store.finish(reading,state,outputs,p["sent_at"],received)
            except Exception as exc:
                self.errors+=1;self.store.event(run,"invalid_payload" if reading is None else "inference_error",str(exc))
                if run:self.store.execute("UPDATE runs SET errors=errors+1 WHERE id=?",(run,))
                if reading is not None:self.store.finish(reading,"inference_error",{},p["sent_at"],received,str(exc))
            finally:
                # ACK only after raw record and processing/error outcome are committed.
                if qos:self.client.ack(mid,qos)
                self.work.task_done()

