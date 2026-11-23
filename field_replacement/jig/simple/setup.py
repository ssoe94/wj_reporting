"""Station registration from an exact frozen frame and later aligned samples."""
from pathlib import Path
import tempfile

import cv2
import numpy as np

from . import station
from .cycle import Cycle
from .exposure import FixedExposure
from .vision import TPL_RANGE, Vision, WORK_H, WORK_W, prep


def box(value):
    if not isinstance(value, list) or len(value) != 4 or any(type(v) is not int for v in value):
        raise ValueError('영역을 드래그해 주세요.')
    x, y, w, h = value
    if min(x, y) < 0 or min(w, h) < 12 or x+w > WORK_W or y+h > WORK_H:
        raise ValueError('영상 안에 가로·세로 12px 이상의 영역을 그려 주세요.')
    return tuple(value)


def validate_boxes(anchor, recess):
    ax, ay, aw, ah = box(anchor)
    x, y, w, h = box(recess)
    if ax < x+2*w and ax+aw > x and ay < y+h and ay+ah > y-h:
        raise ValueError('기준점이 홈 또는 지그판 여백(오른쪽·위쪽)과 겹칩니다. 홈 왼쪽의 I/O 패널과 주변 제품면을 선택하세요.')


def load_ready(path):
    if not path.exists() and path.with_name(path.name + '.previous').exists():
        path.with_name(path.name + '.previous').rename(path)
    if not path.exists():
        return None
    result = station.load(path)
    images = [a.tpl for a in result.anchors] + result.open_refs + result.cover_refs
    if not result.anchors or not result.open_refs or not result.cover_refs or any(img is None for img in images):
        raise ValueError(f'Incomplete station: {path}')
    return result


def save_station(result, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    previous = path.with_name(path.name + '.previous')
    with tempfile.TemporaryDirectory(dir=path.parent) as folder:
        staged = Path(folder) / 'station'
        station.save(result, staged)
        load_ready(staged)
        if path.exists():
            # Use a temporary rollback directory until the new station is installed.
            if previous.exists():
                import shutil
                if previous.resolve().parent != path.parent.resolve():
                    raise OSError('Station backup is outside the station directory')
                shutil.rmtree(previous)
            path.rename(previous)
        try:
            staged.rename(path)
        except OSError:
            if previous.exists() and not path.exists():
                previous.rename(path)
            raise


class Setup:
    def __init__(self, live, path):
        self.live, self.path = live, path
        self.frozen = None
        self.draft = None
        self.empty = self.original_exposure = None
        self.manual_change = False
        self.last_sample = 0
        self.step = 0

    def run(self, action, body, packet):
        if action == 'begin':
            with self.live.lock:
                if (self.live.cycle.state != 'EMPTY' or self.live.recording or self.live.adjusting
                        or self.live.resume_after_exposure
                        or (self.live.obs is not None and self.live.obs.present != 'no')):
                    raise ValueError('제품을 반출하고 알람 확인 및 녹화 종료 후 설정하세요.')
                self.live.paused = True
            self.frozen = self.draft = None
            self.empty = self.original_exposure = None
            self.manual_change = False
            if packet and packet.exposure is not None and packet.gain is not None:
                try:
                    self.original_exposure = FixedExposure.read({'exposure_us': packet.exposure, 'gain_db': packet.gain})
                except ValueError:
                    pass
            self.step = 1
        elif not self.live.paused:
            raise ValueError('설정을 먼저 시작하세요.')
        elif action == 'cancel':
            if self.live.adjusting:
                raise ValueError('노출 적용이 끝난 뒤 취소하세요. / 请在曝光应用后取消。')
            restore = self.original_exposure if self.manual_change else None
            self.finish(self.live.vision.st if self.live.vision else None, restore=restore)
        elif action == 'exposure' and self.step == 1:
            if self.original_exposure is None:
                raise ValueError('카메라 초기 노출을 확인하세요. / 请确认相机初始曝光。')
            try:
                self.live.set_setup_exposure(body)
            except ValueError as exc:
                raise ValueError('빈 작업대를 확인하고 노출·게인을 다시 입력하세요. / 请确认工作台为空并重新输入曝光及增益。') from exc
            self.manual_change = True
            self.empty = None
        elif action == 'empty' and self.step == 1:
            self.check_exposure(packet)
            if packet.exposure is None or packet.gain is None:
                raise ValueError('노출 정보를 확인할 수 없습니다. / 无法确认曝光参数。')
            self.empty = packet
        elif action == 'capture' and self.step in (1, 2):
            self.check_exposure(packet)
            self.frozen = packet
            self.last_sample = packet.seq
            self.step = 2
        elif action == 'boxes' and self.step == 2:
            if body.get('frame_sequence') != self.frozen.seq:
                raise ValueError('촬영한 사진이 바뀌었습니다. 현재 사진에 영역을 다시 그려 주세요.')
            anchor, recess = body.get('anchor'), body.get('recess')
            validate_boxes(anchor, recess)
            draft = station.register(prep(self.frozen.frame), [anchor], recess)
            template = draft.anchors[0].tpl
            if not TPL_RANGE[0] <= float(np.median(template)) <= TPL_RANGE[1]:
                raise ValueError('기준점이 너무 어둡거나 밝습니다. 몇 초 기다려 밝기가 맞춰진 뒤 다시 촬영하세요. / 基准点过暗或过亮，请稍候几秒待亮度调整后重新拍摄。')
            if np.std(template) < 1:
                raise ValueError('기준점에서 제품 특징을 찾을 수 없습니다. I/O 패널을 포함해 주세요.')
            if self.frozen.exposure is not None and self.frozen.gain is not None:
                values = {'exposure_us': self.frozen.exposure, 'gain_db': self.frozen.gain}
                meter_box = body.get('meter')
                if meter_box is not None:
                    meter_box = box(meter_box)
                    if not self.empty or self.empty.epoch != self.frozen.epoch:
                        raise ValueError('같은 노출로 빈 지그를 다시 촬영하세요. / 请用相同曝光重新拍摄空夹具。')
                    x, y, width, height = meter_box
                    pixels = prep(self.empty.frame)[y:y + height, x:x + width]
                    values.update(meter_box=meter_box, meter_level=float(np.median(pixels)))
                    if (pixels >= 250).mean() >= .05:
                        raise ValueError('반사가 없는 지그 고정면을 선택하세요. / 请选择无反光的夹具固定表面。')
                try:
                    draft.exposure = FixedExposure.read(values)
                except ValueError as exc:
                    raise ValueError('노출 설정과 지그 측광 영역을 확인하세요. / 请检查曝光参数和夹具测光区域。') from exc
            self.draft = draft
            self.step = 3
        elif action in ('open', 'cover') and self.step == (3 if action == 'open' else 4):
            self.check_exposure(packet)
            if self.draft.exposure and packet.epoch != self.frozen.epoch:
                raise ValueError('카메라 설정이 바뀌었습니다. 처음부터 다시 촬영하세요. / 相机设置已改变，请重新拍摄。')
            if packet.seq <= self.last_sample:
                raise ValueError('새 영상이 들어온 뒤 촬영해 주세요.')
            refs = self.draft.open_refs if action == 'open' else self.draft.cover_refs
            if len(refs) >= 8:
                raise ValueError('기준 사진은 종류마다 최대 8장입니다.')
            refs.append(self.sample(packet))
            self.last_sample = packet.seq
        elif action == 'next' and self.step == 3:
            self.step = 4
        elif action == 'save' and self.step == 4 and self.draft.cover_refs:
            save_station(self.draft, self.path)
            self.finish(self.draft)
        else:
            raise ValueError('현재 단계의 작업을 완료해 주세요.')
        return dict(step=self.step, open_count=len(self.draft.open_refs) if self.draft else 0,
                    cover_count=len(self.draft.cover_refs) if self.draft else 0,
                    frame_sequence=self.frozen.seq if self.frozen else None,
                    empty_ready=self.empty is not None)

    def check_exposure(self, packet):
        with self.live.lock:
            if self.live.adjusting or self.live.exposure_request is not None:
                raise ValueError('노출 적용 후 새 영상에서 촬영하세요. / 请等待曝光设置后的新画面。')
            if self.live.exposure_change and packet.t <= self.live.exposure_change[0]:
                raise ValueError('새 노출로 찍힌 화면을 기다려 주세요. / 请等待新曝光画面。')

    def sample(self, packet):
        gray = prep(packet.frame)
        vision = Vision(self.draft)
        hit = vision._find(gray, 0)
        if hit.score < self.draft.thresholds['anchor_min']:
            raise ValueError('기준점이 보이지 않습니다. I/O 패널을 드러내고 다시 촬영하세요.')
        ox, oy = self.draft.recess_offset(self.draft.anchors[0])
        w, h = self.draft.recess_size
        x, y = round(hit.x + ox*hit.s), round(hit.y + oy*hit.s)
        right, bottom = x+round(w*hit.s), y+round(h*hit.s)
        if x < 0 or y < 0 or right > WORK_W or bottom > WORK_H:
            raise ValueError('홈 전체가 영상에 들어오게 제품을 놓아 주세요.')
        return cv2.resize(gray[y:bottom, x:right], (w, h), interpolation=cv2.INTER_AREA)

    def finish(self, station_data, *, restore=None):
        with self.live.lock:
            self.live.vision = Vision(station_data) if station_data else None
            previous = self.live.cycle.cycle_id
            self.live.cycle = Cycle()
            self.live.cycle.cycle_id = previous
            self.live.boxes = []
            self.live.preview_packet = None
            self.live.obs = None
            self.live.exposure_request = restore
            self.live.update_exposure_profile(station_data.exposure if station_data else None)
            self.live.resume_after_exposure = self.live.paused = restore is not None
        self.step = 0
        self.frozen = self.draft = None
