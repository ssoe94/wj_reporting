'use strict';
const canvas = el('canvas'), ctx = canvas.getContext('2d');
const rotation = el('rotate-display');
const soundEnabled = el('sound-enabled'), soundVolume = el('sound-volume');
let savedSound;
let step = 0, busy = false, bitmap, anchor, recess, meter, target = 'anchor', start, draft;
let displayReady = false, displayVersion = 0;
const instructions = [
  '빈 작업대에서 설정을 시작하세요. / 请在空工作台上开始设置。',
  '고정 노출을 확인한 뒤 제품을 놓고 열린 홈을 촬영하세요. 미세 보정을 쓰려면 빈 지그부터 촬영하세요. / 确认固定曝光后放好产品并拍摄敞开凹槽。如需微调，请先拍摄空夹具。',
  '홈 왼쪽의 I/O 패널과 주변 제품면을 기준점으로 그린 뒤 홈을 그리세요. 스티커와 지그판 영역은 피하세요。 / 先框选左侧接口及周围，再框选凹槽。避开贴纸和夹具。',
  '첫 정지 사진의 열린 홈은 등록됐습니다. 제품 위치를 조금 옮겨 열림 사진을 추가할 수 있습니다。 / 已保存首张敞开参考，可移动产品再补拍。',
  '지그로 홈 전체를 덮어 촬영하세요. 서로 다른 위치에서 2장 이상 권장합니다. 저장 전 제품과 지그를 치우세요. / 完全盖住凹槽后拍照，建议至少两处位置。保存前请移走产品和夹具。'
];
async function action(name, body) {
  busy = true;
  render();
  try {
    const result = await post('/api/setup/' + name, body);
    step = result.step;
    if (name === 'capture') {
      anchor = recess = meter = null;
      target = 'anchor';
      if (bitmap) bitmap.close();
      bitmap = null;
      key = null;
      ctx.clearRect(0, 0, 640, 400);
    }
    render(result);
    message('');
    if (name === 'save' || name === 'cancel') location.href = '/';
  } catch (error) { message(error.message); }
  finally { busy = false; render(); }
}
let counts = {};
function render(result) {
  if (result) counts = result;
  rotation.disabled = !displayReady || busy || step >= 2;
  el('step').textContent = step ? `단계 ${step} / 4` : '설정 시작 / 开始设置';
  el('help').textContent = instructions[step];
  const bar = el('actions');
  bar.replaceChildren();
  const button = (label, fn, disabled = false) => {
    const node = document.createElement('button');
    node.textContent = label;
    node.disabled = busy || disabled;
    node.onclick = fn;
    bar.append(node);
  };
  if (step === 0) button('시작 / 开始', () => action('begin'));
  el('exposure-controls').hidden = step !== 1;
  el('apply-exposure').disabled = busy;
  if (step === 1) {
    button(counts.empty_ready ? '빈 지그 다시 촬영 / 重拍空夹具' : '빈 지그 촬영(선택) / 拍摄空夹具（可选）',
      () => action('empty'));
    button('제품 정지 사진 / 拍摄产品', () => action('capture'));
  }
  if (step === 2) {
    button('기준점 그리기 / 框选基准', () => { target = 'anchor'; });
    button('홈 그리기 / 框选凹槽', () => { target = 'recess'; });
    if (counts.empty_ready) button('지그 측광면 그리기(선택) / 框选夹具测光面（可选）', () => { target = 'meter'; });
    if (meter) button('미세 보정 끄기 / 关闭微调', () => { meter = null; draw(); render(); });
    button('영역 확인 / 确认区域', () => action('boxes', {anchor, recess, meter, frame_sequence: counts.frame_sequence}),
      !anchor || !recess);
    button('다시 촬영 / 重拍', () => action('capture'));
  }
  if (step === 3) {
    button(`열림 사진 추가 / 添加敞开 (${counts.open_count || 1})`, () => action('open'));
    button('다음 / 下一步', () => action('next'));
  }
  if (step === 4) {
    button(`가림 사진 추가 / 添加覆盖 (${counts.cover_count || 0})`, () => action('cover'));
    button('저장 및 검사 / 保存并检查', () => action('save'), !counts.cover_count);
  }
  if (step) button('설정 취소 / 取消', () => action('cancel'));
}
function draw() {
  if (!bitmap) return;
  ctx.drawImage(bitmap, 0, 0, 640, 400);
  if (step !== 2) return;
  ctx.lineWidth = 2;
  for (const [rect, color] of [[anchor, '#4fd4ff'], [recess, '#ffe15a'], [meter, '#5afa95'], [draft, '#fff']]) {
    if (!rect) continue;
    ctx.strokeStyle = color;
    ctx.strokeRect(...rect.map(v => v*4/3));
  }
}
function point(event) {
  const b = canvas.getBoundingClientRect();
  return [Math.min(480, Math.max(0, Math.round((event.clientX-b.left)*480/b.width))),
          Math.min(300, Math.max(0, Math.round((event.clientY-b.top)*300/b.height)))];
}
canvas.onpointerdown = event => {
  if (step !== 2 || busy || !bitmap) return;
  canvas.setPointerCapture(event.pointerId);
  start = point(event);
};
canvas.onpointermove = event => {
  if (!start) return;
  const [x, y] = point(event);
  draft = [Math.min(start[0],x), Math.min(start[1],y), Math.abs(x-start[0]), Math.abs(y-start[1])];
  draw();
};
canvas.onpointerup = event => {
  if (!start) return;
  canvas.onpointermove(event);
  if (target === 'anchor') { anchor = draft; target = 'recess'; }
  else if (target === 'recess') recess = draft;
  else meter = draft;
  start = draft = null;
  draw();
  render();
};
canvas.onpointercancel = () => { start = draft = null; draw(); };
el('back').onclick = event => {
  if (step) { event.preventDefault(); if (!busy) action('cancel'); }
};
let key;
function showSound(settings) {
  soundEnabled.checked = settings.enabled;
  soundVolume.value = settings.volume;
  el('sound-value').textContent = settings.volume + '%';
}
async function saveSound() {
  soundEnabled.disabled = soundVolume.disabled = true;
  try {
    savedSound = await post('/api/sound', {enabled: soundEnabled.checked, volume: Number(soundVolume.value)});
    message('');
  } catch (error) {
    message(error.message);
  } finally {
    showSound(savedSound);
    soundEnabled.disabled = soundVolume.disabled = false;
  }
}
soundEnabled.onchange = soundVolume.onchange = saveSound;
soundVolume.oninput = () => { el('sound-value').textContent = soundVolume.value + '%'; };
rotation.onchange = async () => {
  const checked = rotation.checked;
  busy = true;
  render();
  try {
    const result = await post('/api/display', {rotate_180: checked});
    rotation.checked = result.rotate_180;
    displayVersion++;
    key = null;
    if (bitmap) bitmap.close();
    bitmap = null;
    ctx.clearRect(0, 0, 640, 400);
    message('');
  } catch (error) {
    rotation.checked = !checked;
    message(error.message);
  } finally {
    busy = false;
    render();
  }
};
fetch('/api/state', {cache: 'no-store'}).then(response => response.json()).then(state => {
  for (const [id, value] of [['fixed-exposure', state.exposure], ['fixed-gain', state.gain]]) {
    if (Number.isFinite(value)) el(id).value = value;
  }
  savedSound = {enabled: state.sound_enabled === true, volume: state.sound_volume ?? 70};
  showSound(savedSound);
  soundEnabled.disabled = soundVolume.disabled = false;
  if (displayReady) return;
  rotation.checked = state.display_rotate_180 === true;
  displayReady = true;
  render();
}).catch(error => message(error.message));
el('apply-exposure').onclick = () => {
  if (!el('fixed-exposure').reportValidity() || !el('fixed-gain').reportValidity()) return;
  action('exposure', {exposure_us: Number(el('fixed-exposure').value), gain_db: Number(el('fixed-gain').value)});
};
poll(async () => {
  if (busy) return;
  const version = displayVersion;
  const mode = step === 2 ? 'frozen' : 'setup';
  const response = await fetch('/api/frame?mode=' + mode, {cache: 'no-store'});
  const sequence = response.headers.get('X-Frame-Sequence');
  const rotated = response.headers.get('X-Display-Rotate-180') === '1';
  const id = mode + sequence + ':' + rotated;
  if (response.status !== 200 || key === id) return;
  const image = await createImageBitmap(await response.blob());
  if (busy || version !== displayVersion || (step === 2) !== (mode === 'frozen') ||
      (mode === 'frozen' && Number(sequence) !== counts.frame_sequence)) { image.close(); return; }
  if (bitmap) bitmap.close();
  bitmap = image;
  key = id;
  rotation.checked = rotated;
  if (!displayReady) { displayReady = true; render(); }
  draw();
}, 250);
render();
