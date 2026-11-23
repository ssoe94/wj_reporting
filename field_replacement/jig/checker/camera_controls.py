"""Manual camera controls with readback, rollback, and connection-baseline restore."""
import math


class ControlApplyError(RuntimeError):
    pass


class ControlFatalError(RuntimeError):
    pass


class CameraControls:
    def __init__(self,device,*,exposure_readback_tolerance_us=1.):
        if not 1.<=exposure_readback_tolerance_us<=5.:raise ValueError('invalid_exposure_readback_tolerance')
        self.exposure_readback_tolerance_us=float(exposure_readback_tolerance_us)
        self.device=device
        self.nodes={}
        for name,kind in [('ExposureTime','float'),('Gain','float'),('ExposureAuto','enum'),('GainAuto','enum')]:
            node=getattr(device,name,None);modern=node is None
            if modern:
                remote=device.get_remote_device_feature_control()
                node=getattr(remote,'get_'+kind+'_feature')(name)
            self.nodes[name]=(node,modern)
        self.original=self._state()
        self.changed=False

    def _state(self):
        state={}
        for name,(node,modern) in self.nodes.items():
            value=node.get()
            if isinstance(value,tuple):
                value=value[1] if modern else value[0]
            state[name]=value
        return state

    def _label(self,name):
        raw=self.nodes[name][0].get()
        if isinstance(raw,tuple) and len(raw)>1 and str(raw[1]) in ('Off','Once','Continuous'):return str(raw[1])
        value=raw[0] if isinstance(raw,tuple) else raw
        return {0:'Off',1:'Continuous',2:'Once'}.get(value,str(value))

    def _range(self,name):
        node=self.nodes[name][0];limits=node.get_range()
        minimum,maximum=float(limits['min']),float(limits['max'])
        if not math.isfinite(minimum) or not math.isfinite(maximum) or minimum>maximum:raise ControlFatalError('invalid_camera_range')
        inc=float(limits.get('inc') or 0) if limits.get('inc_is_valid',True) else 0.
        return dict(min=minimum,max=maximum,inc=inc if math.isfinite(inc) and inc>0 else None,
                    unit=str(limits.get('unit') or ('us' if name=='ExposureTime' else 'dB')),
                    writable=bool(node.is_writable()))

    def snapshot(self):
        return dict(exposure_us=float(self.nodes['ExposureTime'][0].get()),gain_db=float(self.nodes['Gain'][0].get()),
                    exposure_auto=self._label('ExposureAuto'),gain_auto=self._label('GainAuto'),
                    ranges=dict(exposure_us=self._range('ExposureTime'),gain_db=self._range('Gain')),
                    baseline=dict(exposure_us=float(self.original['ExposureTime']),gain_db=float(self.original['Gain'])))

    def _validated(self,name,value):
        if isinstance(value,bool):raise ValueError('invalid_camera_value')
        value=float(value);limits=self._range(name)
        if not math.isfinite(value) or not limits['min']<=value<=limits['max']:
            raise ValueError(f"{name}: {limits['min']} ~ {limits['max']} {limits['unit']}")
        if limits['inc']:
            value=limits['min']+round((value-limits['min'])/limits['inc'])*limits['inc']
            value=min(limits['max'],max(limits['min'],value))
        return value

    def _set(self,name,value):
        node,modern=self.nodes[name]
        current=node.get()
        if isinstance(current,tuple):current=current[1] if modern else current[0]
        if current==value:return
        if not node.is_writable():raise ControlApplyError(name+' is not writable / 설정 불가 / 不可写')
        node.set(value)

    def _manual(self):
        for name in ('ExposureAuto','GainAuto'):
            self._set(name,'Off' if self.nodes[name][1] else 0)
            if self._label(name)!='Off':raise ControlApplyError(name+' manual readback failed')

    def _write_state(self,state):
        self._manual()
        for name in ('ExposureTime','Gain'):self._set(name,state[name])
        for name in ('ExposureAuto','GainAuto'):self._set(name,state[name])

    def _matches(self,state,exposure_relative_tolerance=0.):
        actual=self._state()
        for name,value in state.items():
            if name in ('ExposureTime','Gain'):
                limits=self._range(name)
                # FLIR can quantize exposure without advertising a node increment.
                # Keep this opt-in allowance bounded in both microseconds and percent.
                base=max(1.,min(self.exposure_readback_tolerance_us,abs(float(value))*.005)) if name=='ExposureTime' else .051
                tol=max(base,(limits['inc'] or 0)*.51,abs(float(value))*exposure_relative_tolerance if name=='ExposureTime' else 0.)
                if not math.isclose(float(actual[name]),float(value),rel_tol=1e-6,abs_tol=tol):return False
            elif actual[name]!=value:return False
        return True

    def _transaction(self,operation):
        previous=self._state()
        try:self.device.stream_off()
        except Exception as exc:raise ControlFatalError('camera_stream_stop_failed: '+str(exc)) from exc
        failure=None
        self.changed=True
        try:
            operation()
        except Exception as exc:
            try:
                self._write_state(previous)
                if not self._matches(previous):raise ControlFatalError('camera_setting_rollback_readback_failed')
            except Exception as rollback:
                failure=ControlFatalError('카메라 설정 복원 실패 · 재연결 필요 / 相机设置恢复失败: '+str(rollback))
            else:failure=ControlApplyError('설정 실패 · 이전 값 복원 / 设置失败，已恢复原值: '+str(exc))
        finally:
            try:self.device.stream_on()
            except Exception as exc:raise ControlFatalError('카메라 재시작 실패 / 相机重启失败: '+str(exc)) from exc
        self.changed=not self._matches(self.original)
        if failure:raise failure
        return self.snapshot()

    def apply(self,exposure_us,gain_db,*,allow_exposure_rounding=False):
        exposure_us=self._validated('ExposureTime',exposure_us)
        gain_db=self._validated('Gain',gain_db)
        def write():
            self._manual()
            # Auto-off may alter the advertised ranges; validate again.
            values={'ExposureTime':self._validated('ExposureTime',exposure_us),'Gain':self._validated('Gain',gain_db)}
            for name,value in values.items():self._set(name,value)
            expected=self._state()|values
            if not self._matches(expected,exposure_relative_tolerance=.005 if allow_exposure_rounding else 0.):raise ControlApplyError('camera_setting_readback_mismatch: expected='+str(values)+' actual='+str(self._state()))
        return self._transaction(write)

    def restore(self):
        def write():
            self._write_state(self.original)
            if not self._matches(self.original):raise ControlApplyError('camera_baseline_readback_mismatch')
        return self._transaction(write)

    def restore_on_close(self):
        if self.changed:
            self._write_state(self.original)
            if not self._matches(self.original):raise ControlFatalError('camera_close_baseline_restore_failed')
            self.changed=False
