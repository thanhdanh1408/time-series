from datetime import datetime,timedelta,timezone
import numpy as np
import pytest
from pydantic import ValidationError

from lab.data import inject
from lab.models import StreamEngine,windows,if_features,choose_threshold
from lab.mqtt_runtime import Telemetry
from lab.store import Store


def payload():
    return {"schema_version":"1.0","run_id":"unit","message_id":"unit:1","device_id":"pems04_node_000",
            "sequence_number":1,"timestamp":"2018-01-01T00:00:00+00:00","sent_at":"2026-10-18T00:00:00+00:00",
            "source":"pems04_replay","measurements":{"flow":10},"unit":"vehicles/5min"}


def test_injection_repeatability_and_actual_change_labels():
    x=np.arange(500,dtype=float)%80
    a=inject(x,10,42);b=inject(x,10,42)
    np.testing.assert_array_equal(a[0],b[0])
    np.testing.assert_array_equal(a[1],~np.isclose(a[0],x,rtol=0,atol=1e-10))
    np.testing.assert_array_equal(x,np.arange(500,dtype=float)%80)
    assert not a[1][:48].any()


def test_baseline_remains_untouched():
    x=np.arange(100,dtype=float)
    y,label,_=inject(x,5,1,"baseline")
    np.testing.assert_array_equal(y,x);assert label.sum()==0


def test_clipped_negative_spike_not_labeled_if_unchanged():
    y,label,_=inject(np.zeros(100),5,1,"negative_spike",strength=3,fraction=.1)
    assert np.all(y==0) and not label.any()


def test_window_end_and_past_only_features():
    w=windows([1,2,3,10],3)
    assert w.shape==(2,3,1)
    np.testing.assert_array_equal(w[-1,:,0],[2,3,10])
    features=if_features(w)
    assert features[-1,0]==10 and features[-1,-2]==7


def test_threshold_respects_background_constraint():
    normal=np.linspace(0,1,100)
    scores=np.r_[normal,np.ones(10)*2]
    threshold,m,fpr=choose_threshold(normal,scores,np.r_[np.zeros(100),np.ones(10)])
    assert fpr<=.05 and m['recall']==1 and threshold<2


@pytest.mark.parametrize('mutate',[lambda p:p.update(y_true=1),lambda p:p.update(timestamp='2018-01-01T00:00:00'),
    lambda p:p.update(measurements={'flow':float('nan')}),lambda p:p.update(measurements={'flow':-1}),
    lambda p:p.update(measurements={'flow':1,'label':1})])
def test_payload_rejects_leakage_invalid_time_and_numbers(mutate):
    p=payload();mutate(p)
    with pytest.raises(ValidationError):Telemetry.model_validate(p)


def test_duplicate_storage_does_not_mutate_stream(tmp_path):
    store=Store(tmp_path/'test.sqlite3');store.create_run('unit','baseline','none',{})
    p=payload();first=store.ingest(p,p['sent_at']);second=store.ingest(p,p['sent_at'])
    assert first is not None and second is None
    assert store.query('SELECT count(*) n FROM readings')[0]['n']==1
    assert store.query('SELECT duplicates FROM runs')[0]['duplicates']==1
    store.finish(first,'ok',{'test_model':{'score':.5,'threshold':.4,'label':1,'inference_ms':1.,'model_version':'unit'}},p['sent_at'],p['sent_at'])
    assert store.query('SELECT count(*) n FROM predictions')[0]['n']==1
    assert store.query('SELECT state FROM readings')[0]['state']=='ok'
    store.close()


def test_stream_device_isolation_gap_reset_and_late_data():
    class Fake:
        def score(self,values):return {'fake':{'count':len(values)}}
    e=StreamEngine({'a':Fake(),'b':Fake()});start=datetime(2020,1,1,tzinfo=timezone.utc)
    for k in range(48):
        result=e.process('r','a',start+timedelta(minutes=5*k),k)
    assert result[0]=='ok'
    assert e.process('r','b',start,1)[0]=='warming_up'
    assert e.process('r','a',start+timedelta(minutes=5*47),1)[0]=='late'
    assert e.process('r','a',start+timedelta(minutes=5*50),1)[0]=='warming_up'
    assert len(e.buffers[('r','a')])==1

