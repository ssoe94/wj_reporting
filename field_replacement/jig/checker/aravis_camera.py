"""USB3 Vision acquisition through Aravis. No FLIR/Spinnaker/PySpin dependency."""
import ctypes as C
import os
import math
import time
from pathlib import Path
import cv2
import numpy as np
from .camera_errors import CameraError, CameraTimeoutError
from .camera_controls import CameraControls

BIN=Path(__file__).resolve().parents[1]/'vendor/aravis/ucrt64/bin'
BIN = Path(os.environ['WJ_JIG_ARAVIS_BIN']) if os.environ.get('WJ_JIG_ARAVIS_BIN') else BIN
V=C.c_void_p; I=C.c_int; S=C.c_char_p; D=C.c_double; U=C.c_uint; Z=C.c_size_t
E=C.POINTER(V)

class GError(C.Structure):
    _fields_=[('domain',U),('code',I),('message',S)]

class Api:
    def __init__(self):
        self.handle=os.add_dll_directory(str(BIN)) if os.name=='nt' else None
        try:
            self.a=C.CDLL(str(BIN/'libaravis-0.8-0.dll'))
            self.g=C.CDLL(str(BIN/'libglib-2.0-0.dll'))
            self.o=C.CDLL(str(BIN/'libgobject-2.0-0.dll'))
        except OSError as exc:
            raise CameraError('aravis_runtime_missing / USB 촬영 구성요소를 확인하세요. / 请检查USB采集组件。',exc) from exc
        signatures={
            'arv_update_device_list':(None,[]),'arv_get_n_devices':(U,[]),
            'arv_get_device_id':(S,[U]),'arv_get_device_vendor':(S,[U]),
            'arv_get_device_serial_nbr':(S,[U]),'arv_get_device_protocol':(S,[U]),
            'arv_camera_new':(V,[S,E]),'arv_camera_get_device':(V,[V]),
            'arv_camera_get_model_name':(S,[V,E]),
            'arv_camera_get_device_serial_number':(S,[V,E]),
            'arv_camera_get_payload':(U,[V,E]),
            'arv_camera_create_stream':(V,[V,V,V,E]),
            'arv_camera_start_acquisition':(None,[V,E]),'arv_camera_stop_acquisition':(None,[V,E]),
            'arv_device_get_string_feature_value':(S,[V,S,E]),
            'arv_device_set_string_feature_value':(None,[V,S,S,E]),
            'arv_device_get_boolean_feature_value':(I,[V,S,E]),
            'arv_device_set_boolean_feature_value':(None,[V,S,I,E]),
            'arv_device_get_float_feature_value':(D,[V,S,E]),
            'arv_device_set_float_feature_value':(None,[V,S,D,E]),
            'arv_device_get_float_feature_bounds':(None,[V,S,C.POINTER(D),C.POINTER(D),E]),
            'arv_device_get_float_feature_increment':(D,[V,S,E]),
            'arv_device_get_feature_access_mode':(I,[V,S]),
            'arv_device_get_feature':(V,[V,S]),'arv_gc_float_get_unit':(S,[V]),
            'arv_buffer_new_allocate':(V,[Z]),'arv_stream_push_buffer':(None,[V,V]),
            'arv_stream_timeout_pop_buffer':(V,[V,C.c_uint64]),
            'arv_stream_try_pop_buffer':(V,[V]),'arv_buffer_get_status':(I,[V]),
            'arv_buffer_get_frame_id':(C.c_uint64,[V]),
            'arv_buffer_get_image_width':(I,[V]),'arv_buffer_get_image_height':(I,[V]),
            'arv_buffer_get_image_pixel_format':(U,[V]),
            'arv_buffer_get_image_data':(V,[V,C.POINTER(Z)]),
        }
        for name,(result,args) in signatures.items():
            fn=getattr(self.a,name);fn.restype=result;fn.argtypes=args
        self.g.g_error_free.argtypes=[V];self.g.g_error_free.restype=None
        self.o.g_object_unref.argtypes=[V];self.o.g_object_unref.restype=None
    def call(self,name,*args):
        error=V();result=getattr(self.a,name)(*args,C.byref(error))
        if error:
            try:message=C.cast(error,C.POINTER(GError)).contents.message.decode('utf-8','replace')
            finally:self.g.g_error_free(error)
            raise CameraError(name+': '+message)
        return result

class Node:
    def __init__(self,camera,name,kind):self.c=camera;self.name=name.encode();self.kind=kind
    def get(self):
        result=self.c.api.call('arv_device_get_'+self.kind+'_feature_value',self.c.device,self.name)
        return result.decode() if self.kind=='string' else result
    def set(self,value):
        if self.kind=='string':value=value.encode()
        self.c.api.call('arv_device_set_'+self.kind+'_feature_value',self.c.device,self.name,value)
    def is_writable(self):return self.c.api.a.arv_device_get_feature_access_mode(self.c.device,self.name) in (1,2)
    def get_range(self):
        lo=D();hi=D();a=self.c.api
        a.call('arv_device_get_float_feature_bounds',self.c.device,self.name,C.byref(lo),C.byref(hi))
        inc=a.call('arv_device_get_float_feature_increment',self.c.device,self.name)
        # Aravis returns G_MINDOUBLE when a GenICam float has no increment.
        if not math.isfinite(inc) or inc<1e-12:inc=0.
        feature=a.a.arv_device_get_feature(self.c.device,self.name)
        unit=(a.a.arv_gc_float_get_unit(feature) or b'').decode().replace('µ','u').replace('μ','u')
        expected='us' if self.name==b'ExposureTime' else 'dB'
        if unit.lower()!=expected.lower():raise CameraError('Camera feature unit not verified: '+repr(unit))
        return dict(min=lo.value,max=hi.value,inc=inc,unit=expected)

class Features:
    def __init__(self,c):self.c=c
    def get_enum_feature(self,name):return Node(self.c,name,'string')
    def get_float_feature(self,name):return Node(self.c,name,'float')

class AravisCamera:
    _BUFFER_COUNT=8
    # Installed arvbuffer.h: 2=TIMEOUT, 3=MISSING_PACKETS, 4=WRONG_PACKET_ID.
    # Only packet loss is eligible for bounded retry. These buffers never
    # provide pixels, a frame id, or an inspection observation.
    _RETRY_BUFFER_STATUSES = frozenset((2, 3, 4))
    _RECOVERY_SECONDS = .25
    _MAX_INCOMPLETE_BUFFERS = 3

    def __init__(self,serial=None):
        self.serial=serial;self.api=None;self.camera=None;self.device=None;self.stream=None
        self.controls=None;self.undo=[];self.running=False;self.last_id=None
        self.read_metrics = dict(usb_dropped_buffers=0, usb_recovery_ms=0.)
    def get_remote_device_feature_control(self):return Features(self)
    def open(self):
        self.api=Api();a=self.api.a
        try:
            a.arv_update_device_list();choices=[]
            for i in range(a.arv_get_n_devices()):
                vendor=(a.arv_get_device_vendor(i) or b'').decode().lower().replace(' ','')
                serial=(a.arv_get_device_serial_nbr(i) or b'').decode()
                protocol=(a.arv_get_device_protocol(i) or b'').decode()
                if protocol=='USB3Vision' and any(x in vendor for x in ('flir','pointgrey','teledyne')) and (not self.serial or self.serial==serial):
                    choices.append(a.arv_get_device_id(i))
            if len(choices)!=1:
                raise CameraError('usb3_camera_unavailable / FLIR USB 카메라의 WinUSB 드라이버와 연결을 확인하세요. / 请检查FLIR相机WinUSB驱动及连接。')
            self.camera=self.api.call('arv_camera_new',choices[0])
            self.device=a.arv_camera_get_device(self.camera)
            model=self.api.call('arv_camera_get_model_name',self.camera).decode()
            serial=self.api.call('arv_camera_get_device_serial_number',self.camera).decode()
            for name,value in [('TriggerMode','Off'),('AcquisitionMode','Continuous'),('PixelFormat','Mono8')]:
                node=Node(self,name,'string');old=node.get()
                if old!=value:self.undo.append((node,old));node.set(value)
            rate=self._limit_frame_rate()
            self.controls=CameraControls(self,exposure_readback_tolerance_us=5.)
            self.stream=self.api.call('arv_camera_create_stream',self.camera,None,None)
            if not self.stream:raise CameraError('aravis_stream_creation_failed')
            payload=self.api.call('arv_camera_get_payload',self.camera)
            for _ in range(self._BUFFER_COUNT):
                buffer=a.arv_buffer_new_allocate(payload)
                if not buffer:raise CameraError('aravis_buffer_allocation_failed')
                a.arv_stream_push_buffer(self.stream,buffer)
            self.stream_on()
            return dict(vendor='flir',model=model,serial=serial,name=f'{model} ({serial})',transport='aravis-usb3',frame_rate=rate)
        except Exception:
            self.close();raise
    def _limit_frame_rate(self):
        # Reduce traffic at the camera, before USB transfer and decoding.
        # GenICam features are checked, and all changes are restored on close.
        if not all(self.api.a.arv_device_get_feature(self.device,name.encode()) for name in
                   ('AcquisitionFrameRateEnable','AcquisitionFrameRate')):return None
        enable=Node(self,'AcquisitionFrameRateEnable','boolean')
        rate=Node(self,'AcquisitionFrameRate','float')
        original_enabled=enable.get();original_rate=rate.get()
        if not original_enabled:
            if not enable.is_writable():return None
            self.undo.append((enable,original_enabled));enable.set(True)
        low=D();high=D()
        self.api.call('arv_device_get_float_feature_bounds',self.device,rate.name,C.byref(low),C.byref(high))
        target=max(low.value,min(20.,high.value,original_rate if original_enabled else 20.))
        if not math.isfinite(target) or target<=0:raise CameraError('invalid_camera_frame_rate_range')
        if abs(original_rate-target)>.01:
            if not rate.is_writable():raise CameraError('camera_frame_rate_not_writable')
            self.undo.append((rate,original_rate));rate.set(target)
        actual=rate.get()
        if abs(actual-target)>.1:raise CameraError('camera_frame_rate_readback_mismatch')
        return dict(original_hz=original_rate,original_enabled=bool(original_enabled),limited_hz=actual)

    def stream_on(self):
        self.api.call('arv_camera_start_acquisition',self.camera);self.running=True;self.last_id=None
    def stream_off(self):
        self.api.call('arv_camera_stop_acquisition',self.camera);self.running=False
    def get_controls(self):return self.controls.snapshot()
    def apply_controls(self,exposure_us,gain_db):return self.controls.apply(exposure_us,gain_db)
    def apply_auto_exposure(self,exposure_us,gain_db):return self.controls.apply(exposure_us,gain_db,allow_exposure_rounding=True)
    def restore_controls(self):return self.controls.restore()
    def read(self,timeout_ms=1000):
        return self._read(timeout_ms,color=True)

    def read_mono(self,timeout_ms=1000):
        return self._read(timeout_ms,color=False)

    def _read(self,timeout_ms=1000,*,color=True):
        if not self.running:raise CameraError('aravis_camera_not_streaming')
        self.read_metrics = dict(usb_dropped_buffers=0, usb_recovery_ms=0.)
        a=self.api.a
        deadline=time.monotonic()+max(.001,float(timeout_ms)/1000)
        dropped=[];recovery_started=None
        while True:
            remaining=deadline-time.monotonic()
            if remaining<=0:
                raise CameraTimeoutError('usb_incomplete_recovery_timeout' if dropped else
                    'USB 카메라 영상 수신 시간 초과 / USB相机图像超时')
            buffer=a.arv_stream_timeout_pop_buffer(self.stream,max(1,int(remaining*1000000)))
            if not buffer:
                raise CameraTimeoutError('usb_incomplete_recovery_timeout' if dropped else
                    'USB 카메라 영상 수신 시간 초과 / USB相机图像超时')
            try:
                # Drop queued images before conversion; never accumulate display delay.
                for _ in range(self._BUFFER_COUNT):
                    newer=a.arv_stream_try_pop_buffer(self.stream)
                    if not newer:break
                    a.arv_stream_push_buffer(self.stream,buffer);buffer=newer
                if time.monotonic()>deadline:
                    raise CameraTimeoutError('usb_incomplete_recovery_timeout' if dropped else
                        'USB 카메라 영상 수신 시간 초과 / USB相机图像超时')
                status=a.arv_buffer_get_status(buffer)
                if status in self._RETRY_BUFFER_STATUSES:
                    dropped.append(status)
                    if len(dropped)>=self._MAX_INCOMPLETE_BUFFERS:
                        raise CameraError('Incomplete USB3 Vision buffers repeated: '+','.join(map(str,dropped)))
                    if recovery_started is None:
                        recovery_started=time.monotonic()
                        deadline=min(deadline,recovery_started+self._RECOVERY_SECONDS)
                    continue
                if status!=0:raise CameraError('Incomplete USB3 Vision buffer: '+str(status))
                frame_id=a.arv_buffer_get_frame_id(buffer)
                if self.last_id is not None and frame_id<=self.last_id:raise CameraError('camera_frame_id_not_advancing')
                if a.arv_buffer_get_image_pixel_format(buffer)!=0x01080001:raise CameraError('Expected Mono8 frame')
                w=a.arv_buffer_get_image_width(buffer);h=a.arv_buffer_get_image_height(buffer);size=Z()
                ptr=a.arv_buffer_get_image_data(buffer,C.byref(size))
                if not ptr or min(w,h)<=0 or size.value!=w*h:raise CameraError('Invalid Mono8 payload')
                array=np.frombuffer(C.string_at(ptr,size.value),np.uint8).reshape(h,w)
                result=cv2.cvtColor(array,cv2.COLOR_GRAY2BGR) if color else array
                self.last_id=frame_id
                self.read_metrics=dict(usb_dropped_buffers=len(dropped),
                    usb_recovery_ms=(time.monotonic()-recovery_started)*1000 if recovery_started is not None else 0.)
                return result
            finally:a.arv_stream_push_buffer(self.stream,buffer)
    def close(self):
        errors=[]
        def clean(fn):
            try:fn()
            except Exception as exc:errors.append(str(exc))
        if self.running:clean(self.stream_off)
        if self.controls:clean(self.controls.restore_on_close);self.controls=None
        while self.undo:
            node,old=self.undo.pop();clean(lambda:node.set(old))
        if self.stream:self.api.o.g_object_unref(self.stream);self.stream=None
        if self.camera:self.api.o.g_object_unref(self.camera);self.camera=None
        self.device=None;self.running=False
        if errors:raise CameraError('USB camera restore failed: '+'; '.join(errors))
