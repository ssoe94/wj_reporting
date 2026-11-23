'use strict';
const labels = {
  EMPTY: '대기 / 等待产品', WAIT_WORK: '작업하세요 / 请操作', OK: 'OK / 合格',
  ALARM: 'NG·확인 필요 / 不合格·请确认', CAMERA_LOST: '카메라 연결 끊김 / 相机断开',
  SETUP: '검사 설정 필요 / 请完成设置'
};
let state, displayed, sequence, monitorKey;
const monitorLanguage = el('monitor-language');
function renderMonitor(monitor, language) {
  const key = JSON.stringify([monitor, language]);
  if (monitorKey === key) return;
  const items = monitorRows(monitor, language).flatMap(([label, value]) => {
    const title = document.createElement('dt');
    const text = document.createElement('dd');
    title.textContent = label;
    text.textContent = value;
    return [title, text];
  });
  const panel = el('monitor-rows');
  panel.lang = language === 'zh' ? 'zh-CN' : 'ko';
  panel.dataset.fault = monitor.camera === 'fault' || monitor.signal === 'fault' ? 'true' : 'false';
  panel.replaceChildren(...items);
  monitorKey = key;
}

monitorLanguage.onchange = async () => {
  monitorLanguage.disabled = true;
  try {
    const saved = await post('/api/language', {language: monitorLanguage.value});
    if (state?.monitor) renderMonitor(state.monitor, saved.language);
  } catch (error) {
    if (state?.language) monitorLanguage.value = state.language;
    message(error.message);
  } finally {
    monitorLanguage.disabled = false;
  }
};
const notice = (id, text) => {
  el(id).textContent = text;
  el(id).hidden = !text;
};
const voice = createVoicePlayer(text => notice('sound-notice', text));
const updateAlarm = createAlarmDialog(el('alarm-dialog'), el('alarm-return'), el('alarm-error'),
                                      () => post('/api/ack'));
poll(async () => {
  const previous = state;
  state = await (await fetch('/api/state', {cache: 'no-store'})).json();
  voice.configure(state.sound_enabled === true, state.sound_volume ?? 70);
  voice.play(voiceTransition(previous, state), ['ALARM', 'CAMERA_LOST'].includes(state.state));
  el('state').dataset.state = state.state;
  el('state').textContent = state.state === 'WAIT_WORK' && state.needs_reopen
    ? '지그를 들었다가 다시 덮어 주세요 / 请提起夹具后重新盖上' : labels[state.state];
  el('settling').hidden = !state.settling;
  notice('light-notice', state.light_warning
    ? '조명을 확인하세요. 노출을 유지합니다. / 请检查照明，曝光保持不变。' : '');
  el('counts').replaceChildren(...['OK', 'NG', 'INCOMPLETE'].map((key, i) => {
    const item = document.createElement('span');
    item.textContent = [`오늘 OK / 合格`, '오늘 NG / 不合格', '오늘 미확인 / 未确认'][i] + '  ' + state.counts[key];
    return item;
  }));
  if (state.monitor && !monitorLanguage.disabled) {
    monitorLanguage.value = state.language;
    renderMonitor(state.monitor, state.language);
  }
  updateAlarm(state.state);
  el('record').disabled = state.state === 'SETUP';
  el('record').textContent = state.recording ? '녹화 종료 / 停止录像' : '시험 녹화 / 测试录像';
  const port = state.signal.auto_reconnected_port;
  const reconnected = port ? `신호등 USB 포트가 바뀌어 ${port}로 자동 연결했습니다 / 信号灯已自动连接到 ${port}` : '';
  const reopened = state.signal.reopened ? '신호등 연결을 다시 열었습니다 / 已重新连接信号灯' : '';
  message(state.signal.io_error || state.signal.error || state.judgment_error || state.source_error || reconnected || reopened);
}, 500);
poll(async () => {
  const response = await fetch('/api/frame', {cache: 'no-store'});
  const key = ['X-Frame-Sequence', 'X-Frame-State', 'X-Display-Rotate-180']
    .map(header => response.headers.get(header)).join(':');
  if (response.status !== 200 || key === sequence) return;
  const url = URL.createObjectURL(await response.blob());
  const image = new Image();
  image.src = url;
  try { await image.decode(); }
  catch (error) { URL.revokeObjectURL(url); throw error; }
  el('video').src = url;
  if (displayed) URL.revokeObjectURL(displayed);
  displayed = url;
  sequence = key;
}, 250);
el('record').onclick = () => post('/api/recording', {enabled: !state?.recording})
  .catch(error => message(error.message));

const windowMode = el('window-mode');
function windowLabel(fullscreen) {
  windowMode.textContent = fullscreen ? '원래 화면 / 退出全屏' : '전체 화면 / 全屏';
}
function detectFullscreen() {
  windowLabel(Math.abs(window.innerHeight - screen.height) <= 2 &&
              Math.abs(window.innerWidth - screen.width) <= 2);
}
window.addEventListener('resize', detectFullscreen);
detectFullscreen();
windowMode.onclick = async () => {
  windowMode.disabled = true;
  try {
    windowLabel((await post('/api/window')).fullscreen);
    notice('window-notice', '');
  } catch (error) {
    notice('window-notice', error.message);
  } finally {
    windowMode.disabled = false;
  }
};
