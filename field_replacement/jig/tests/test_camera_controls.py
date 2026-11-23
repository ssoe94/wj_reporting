from types import SimpleNamespace as NS
import pytest
from field_replacement.jig.checker.camera_controls import CameraControls,ControlApplyError,ControlFatalError

class Node:
    def __init__(self,value,minimum=0,maximum=24,enum=False):
        self.value=value;self.minimum=minimum;self.maximum=maximum;self.enum=enum;self.writes=[];self.writable=True
    def get(self):return (self.value,{0:'Off',1:'Continuous',2:'Once'}.get(self.value,str(self.value))) if self.enum else self.value
    def get_range(self):return dict(min=self.minimum,max=self.maximum,inc=0,inc_is_valid=False,unit='')
    def is_writable(self):return self.writable
    def set(self,value):self.writes.append(value);self.value=value

def device():
    events=[]
    d=NS(ExposureTime=Node(30000,10,1000000),Gain=Node(0),ExposureAuto=Node(0,enum=True),GainAuto=Node(0,enum=True),
         stream_off=lambda:events.append('off'),stream_on=lambda:events.append('on'))
    return d,events

def test_controls_readback_apply_and_restore_baseline():
    d,events=device();c=CameraControls(d)
    actual=c.apply(20000,6)
    assert actual['gain_db']==6 and actual['exposure_us']==20000
    c.apply(25000,9);c.restore_on_close()
    assert d.Gain.value==0 and d.ExposureTime.value==30000
    assert events==['off','on','off','on']

@pytest.mark.parametrize('exposure,gain',[(30000,25),(9,6),(float('nan'),6),(30000,float('inf')),(30000,True)])
def test_invalid_values_rejected_before_device_mutation(exposure,gain):
    d,events=device();c=CameraControls(d)
    with pytest.raises(ValueError):c.apply(exposure,gain)
    assert not events and not d.Gain.writes and not d.ExposureTime.writes

def test_partial_failure_rolls_back_both_parameters():
    d,events=device();c=CameraControls(d);setter=d.Gain.set
    def fail_once(v):
        setter(v)
        if v==6:raise RuntimeError('partial_usb_failure')
    d.Gain.set=fail_once
    with pytest.raises(ControlApplyError):c.apply(20000,6)
    assert d.Gain.value==0 and d.ExposureTime.value==30000 and events==['off','on']

def test_ignored_write_is_detected_and_original_values_restored():
    d,events=device();c=CameraControls(d);d.Gain.set=lambda v:None
    with pytest.raises(ControlApplyError):c.apply(20000,6)
    assert d.ExposureTime.value==30000 and d.Gain.value==0

def test_restart_failure_is_fatal():
    d,_=device();c=CameraControls(d)
    def fail():raise OSError('restart_failed')
    d.stream_on=fail
    with pytest.raises(ControlFatalError):c.apply(20000,6)

def test_auto_modes_disabled_and_restored_after_controls_use():
    d,_=device();d.ExposureAuto.value=1;d.GainAuto.value=1;c=CameraControls(d)
    c.apply(20000,6)
    assert d.ExposureAuto.value==0 and d.GainAuto.value==0
    c.restore_on_close()
    assert d.ExposureAuto.value==1 and d.GainAuto.value==1

def test_ignored_auto_off_write_is_not_accepted_as_manual():
    d,_=device();d.ExposureAuto.value=1;c=CameraControls(d)
    d.ExposureAuto.set=lambda v:None
    with pytest.raises((ControlApplyError,ControlFatalError)):c.apply(20000,6)

def test_stream_stop_failure_is_fatal_without_writing_values():
    d,_=device();c=CameraControls(d)
    def fail():raise OSError('stream_stop_failed')
    d.stream_off=fail
    with pytest.raises(ControlFatalError):c.apply(20000,6)
    assert d.Gain.value==0 and d.ExposureTime.value==30000


def test_only_auto_exposure_accepts_bounded_fractional_hardware_rounding():
    d,_=device();c=CameraControls(d)
    original=d.ExposureTime.set
    d.ExposureTime.set=lambda value:original(round(value/5)*5)
    with pytest.raises(ControlApplyError):c.apply(782.5,6)
    result=c.apply(782.5,6,allow_exposure_rounding=True)
    assert abs(result['exposure_us']-782.5)<=782.5*.005
    d.ExposureTime.set=lambda value:original(value*.9)
    with pytest.raises((ControlApplyError,ControlFatalError)):c.apply(1000,6,allow_exposure_rounding=True)


def test_flir_manual_readback_accepts_small_quantization_and_returns_actual_values():
    d,_=device();c=CameraControls(d,exposure_readback_tolerance_us=5.)
    exposure_set=d.ExposureTime.set;gain_set=d.Gain.set
    d.ExposureTime.set=lambda value:exposure_set(12002. if value==12000. else value)
    d.Gain.set=lambda value:gain_set(5.999 if value==6. else value)
    actual=c.apply(12000.,6.)
    assert actual['exposure_us']==12002.
    assert actual['gain_db']==5.999
    c.restore_on_close()
    assert d.ExposureTime.value==30000. and d.Gain.value==0.


@pytest.mark.parametrize('requested,actual',[(10000.,10020.),(100.,102.)])
def test_flir_manual_readback_still_rejects_large_or_fractionally_large_error(requested,actual):
    d,_=device();c=CameraControls(d,exposure_readback_tolerance_us=5.)
    setter=d.ExposureTime.set
    d.ExposureTime.set=lambda value:setter(actual if value==requested else value)
    with pytest.raises(ControlApplyError):c.apply(requested,6.)
    assert d.ExposureTime.value==30000. and d.Gain.value==0.


def test_flir_manual_readback_rejects_ignored_gain_write():
    d,_=device();c=CameraControls(d,exposure_readback_tolerance_us=5.)
    d.Gain.set=lambda value:None
    with pytest.raises(ControlApplyError):c.apply(10000.,6.)
    assert d.ExposureTime.value==30000. and d.Gain.value==0.
