from lab.sht31_models import Stream

class StubDetector:
    meta={'window':3}
    def one(self,values):return {'values':values}

def row(seq,boot='a',status='ok',temperature=30):
    return {'device_id':'d','boot_id':boot,'sequence_number':seq,'uptime_ms':seq*2000,
       'sample_interval_ms':2000,'sensor_status':status,'temperature_c':temperature}

def test_gap_does_not_reuse_pre_gap_context():
    stream=Stream(StubDetector())
    for seq in [1,2]:assert stream.process(row(seq))[0]=='warming_up'
    assert stream.process(row(3))[0]=='ok'
    assert stream.process(row(5))[0]=='warming_up'
    assert stream.process(row(6))[0]=='warming_up'
    assert stream.process(row(7))[0]=='ok'

def test_sensor_error_is_not_zero_or_normal_and_resets_context():
    stream=Stream(StubDetector())
    for seq in [1,2,3]:stream.process(row(seq))
    assert stream.process(row(4,status='read_error',temperature=None))==('sensor_error',None)
    for seq in [5,6]:assert stream.process(row(seq))[0]=='warming_up'
    assert stream.process(row(7))[0]=='ok'

def test_reboot_and_out_of_order_do_not_leak_previous_windows():
    stream=Stream(StubDetector())
    for seq in [1,2,3]:stream.process(row(seq))
    assert stream.process(row(1,boot='b'))[0]=='warming_up'
    assert stream.process(row(2,boot='b'))[0]=='warming_up'
    assert stream.process(row(3,boot='b'))[0]=='ok'
    assert stream.process(row(2,boot='b'))[0]=='warming_up'
