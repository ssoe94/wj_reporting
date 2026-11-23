"""Synthetic buffer error handling, not physical camera validation."""
import ctypes as C
from types import SimpleNamespace as NS
import numpy as np
import pytest
from field_replacement.jig.checker.aravis_camera import AravisCamera
from field_replacement.jig.checker.camera_errors import CameraError,CameraTimeoutError

def camera(status=0,pixel=0x01080001,size=4,frame_id=1,available=True):
    data=C.create_string_buffer(bytes([0,50,128,255]));returned=[]
    def pixels(buffer,out):out._obj.value=size;return C.addressof(data)
    a=NS(arv_stream_timeout_pop_buffer=lambda *a:1 if available else None,
         arv_stream_try_pop_buffer=lambda *a:None,arv_stream_push_buffer=lambda *a:returned.append(a[-1]),
         arv_buffer_get_status=lambda b:status,arv_buffer_get_frame_id=lambda b:frame_id,
         arv_buffer_get_image_pixel_format=lambda b:pixel,arv_buffer_get_image_width=lambda b:2,
         arv_buffer_get_image_height=lambda b:2,arv_buffer_get_image_data=pixels)
    c=AravisCamera();c.api=NS(a=a);c.stream=123;c.running=True
    return c,returned,data

def test_mono_levels_preserved_and_buffer_returned():
    c,returned,keep=camera();frame=c.read()
    assert np.array_equal(frame[:,:,0],np.array([[0,50],[128,255]]))
    assert np.array_equal(frame[:,:,0],frame[:,:,1]) and np.array_equal(frame[:,:,1],frame[:,:,2])
    assert returned==[1]

def test_native_mono_read_owns_pixels_after_buffer_return():
    c,returned,keep=camera();frame=c.read_mono()
    C.memset(C.addressof(keep),1,4)
    assert np.array_equal(frame,np.array([[0,50],[128,255]]))
    assert frame.ndim==2 and returned==[1]

@pytest.mark.parametrize('values',[dict(status=1),dict(pixel=0),dict(size=3)])
def test_bad_frame_rejected_and_buffer_returned(values):
    c,returned,keep=camera(**values)
    with pytest.raises(CameraError):c.read()
    assert returned==[1] and c.last_id is None

def test_duplicate_id_rejected_and_buffer_returned():
    c,returned,keep=camera();c.last_id=1
    with pytest.raises(CameraError,match='not_advancing'):c.read()
    assert returned==[1]

def test_timeout_does_not_return_nonexistent_buffer():
    c,returned,keep=camera(available=False)
    with pytest.raises(CameraTimeoutError):c.read()
    assert not returned

@pytest.mark.parametrize('enabled,hz,maximum,expected',[(False,150.,150.,20.),(False,18.,18.6,18.6),(True,10.,150.,10.)])
def test_frame_rate_limit_respects_device_range_and_restores_on_close(enabled,hz,maximum,expected):
    c=AravisCamera();c.device=123
    values={b'AcquisitionFrameRateEnable':int(enabled),b'AcquisitionFrameRate':hz}
    original=values.copy()
    def call(name,device,key,*args):
        if name.endswith('_bounds'):
            args[0]._obj.value=1.;args[1]._obj.value=maximum;return
        if name.startswith('arv_device_get_'):return values[key]
        values[key]=args[0]
    c.api=NS(a=NS(arv_device_get_feature=lambda *a:1,arv_device_get_feature_access_mode=lambda *a:2),call=call)
    result=c._limit_frame_rate()
    assert result['limited_hz']==expected and values[b'AcquisitionFrameRateEnable']
    c.close()
    assert values==original
