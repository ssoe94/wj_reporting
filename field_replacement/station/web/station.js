'use strict';

const words = {
  brand: ['생산 검사 스테이션', '生产检测工作站'],
  vendorVision: ['업체 비전', '设备视觉'], vision_running: ['실행 중', '运行中'],
  vision_stalled: ['응답 없음 · 촬영 이후 로그 정지', '无响应 · 拍照后日志停止'],
  vision_hung: ['창 응답 없음', '窗口无响应'], vision_stopped: ['종료됨', '未运行'],
  vision_unknown: ['상태 확인 중', '确认状态中'], visionSyncing: ['오늘 로그 읽는 중', '正在读取当日日志'],
  visionMissing: ['동반 모니터 상태 확인', '请检查伴随监控'], visionTodayNg: ['오늘 NG 신호 / 촬영', '今日 NG 信号 / 拍照'],
  visionTime: ['처리 시간', '处理时间'], visionIndex: ['목록 500 오류', '列表 500 错误'],
  browser: ['브라우저', '浏览器'], browserMissing: ['Edge 또는 Chrome 109 이상 필요', '需要 Edge 或 Chrome 109 以上版本'],
  work: ['작업 화면', '作业界面'], setup: ['설정', '设置'],
  language: ['표시 언어', '显示语言'], station: ['스테이션', '工作站'],
  process: ['생산 공정', '生产工序'], injection: ['사출', '注塑'], assembly: ['조립', '组装'],
  unmapped: ['호기 미연결', '未关联机台'], noLine: ['라인 미연결', '未关联产线'], noProcess: ['공정 미연결', '未关联工序'],
  plan: ['WJ 생산계획', 'WJ 生产计划'], cached: ['마지막 수신 계획', '上次收到的计划'],
  emptyPlan: ['현재 계획 없음', '当前无计划'], skippedPlan: ['조회하지 않음', '未查询'],
  no_assembly_plan: ['당일 조립 계획 없음', '当天无组装计划'],
  assemblyPlan: ['조립 계획 · 가동 미확인', '组装计划 · 未确认开工'],
  injectionSource: ['MES 가동 기준', '基于 MES 运行数据'],
  no_verified_current_run: ['현재 확인된 작업 없음', '当前无已确认作业'],
  ambiguous_current_part: ['현재 품번 확인 필요', '当前料号待确认'],
  unavailable: ['확인 불가', '无法确认'], planMismatch: ['사출 호기 연결을 확인해 주세요', '请核对注塑机台关联'],
  lineMismatch: ['조립 라인 연결을 확인해 주세요', '请核对组装产线关联'],
  processMismatch: ['생산 공정 연결을 확인해 주세요', '请核对生产工序关联'],
  scannedPartMismatch: ['스캔 품번이 WJ 계획과 다릅니다', '扫码料号与 WJ 计划不符'],
  centralSource: ['WJ 관리 설정', 'WJ 管理设置'], localSource: ['PC 로컬 설정', '电脑本地设置'],
  state_unavailable: ['스테이션과의 연결을 확인해 주세요.', '请检查工作站连接。'],
  invalid_body: ['입력값을 확인해 주세요.', '请检查填写内容。'],
  invalid_action: ['입력값을 저장하지 못했습니다.', '未能保存填写内容。'],
  action_unavailable: ['작업을 완료하지 못했습니다. 상태를 다시 확인해 주세요.', '未能完成操作，请重新检查状态。'],
  local_only: ['이 PC에서만 처리할 수 있습니다.', '只能在本机操作。'],
  action_denied: ['이 작업을 수행할 수 없습니다.', '无法执行此操作。'],
  invalid_text: ['필수 입력과 길이를 확인해 주세요.', '请检查必填内容和长度。'],
  invalid_station: ['스테이션 ID는 영문·숫자·밑줄·붙임표를 쓸 수 있습니다.', '工作站 ID 只支持字母、数字、下划线和连字符。'],
  invalid_com: ['COM 번호는 COM1 같은 형식으로 입력해 주세요.', '请按 COM1 的格式填写端口。'],
  duplicate_com: ['같은 COM을 두 장치에 지정할 수 없습니다.', '同一 COM 端口不能分配给两台设备。'],
  invalid_mapping: ['레인에 연결한 카메라 자리를 확인해 주세요.', '请检查扫描通道对应的相机位置。'],
  invalid_slots: ['카메라 자리와 시리얼을 확인해 주세요. 같은 값을 중복으로 쓸 수 없습니다.', '请检查相机位置和序列号，不能重复。'],
  module_stopped_by_native_guard: ['기존 작업창의 활성화 상태를 확인해 주세요.', '请检查原作业窗口的启用状态。'],
  stale_setup: ['다른 설정이 먼저 저장됐습니다. 설정 화면을 다시 열어 주세요.', '其他设置已先保存，请重新打开设置页面。'],
  station_fixed: ['설치된 스테이션 ID는 이 화면에서 바꿀 수 없습니다.', '已安装的工作站 ID 无法在此页面更改。'],
  modules_unavailable: ['설치된 모듈과 선택한 기능 묶음을 확인해 주세요.', '请检查已安装的模块和所选功能组合。'],
  installed: ['설치됨', '已安装'], missing: ['미설치', '未安装'],
  tokenOn: ['전송 연결 등록됨', '传送连接已登记'], tokenOff: ['전송 연결 미등록', '传送连接未登记'],
  pending: ['전송 대기', '待传送'], records: ['부품별 기록', '按部件查看记录'],
  part: ['품번·부품', '料号与部件'], lanes: ['레인·카메라', '通道与相机'],
  progress: ['검사 과정', '检测过程'], verdict: ['판정', '判定'],
  none: ['—', '—'], noRecords: ['아직 수집한 부품 기록이 없습니다.', '尚未收到部件记录。'],
  noModule: ['기능 묶음과 장치를 설정해 주세요.', '请设置功能组合和设备。'],
  noResult: ['최근 판정 없음', '暂无近期判定'],
  linked: ['연결 완료', '已关联'], unlinked: ['연결 보류', '暂缓关联'],
  ambiguous: ['연결 보류', '暂缓关联'], held: ['연결 보류', '暂缓关联'],
  incomplete: ['기록 대기', '等待记录'], complete: ['완료', '完成'],
  ready: ['준비됨', '已就绪'], running: ['실행 중', '运行中'],
  stopped: ['중지됨', '已停止'], starting: ['시작 중', '正在启动'],
  stopping: ['종료 중', '正在关闭'], not_installed: ['미설치', '未安装'],
  failed: ['실행 오류', '运行错误'], fault: ['장치 이상', '设备异常'],
  hung: ['응답 지연', '响应延迟'], exited: ['종료됨', '已退出'],
  offline: ['연결 끊김', '连接中断'], online: ['연결됨', '已连接'],
  unknown: ['확인 대기', '等待确认'], disabled: ['꺼짐', '已关闭'],
  waiting: ['대기', '等待'], manual: ['수동 확인', '人工确认'],
  ok: ['정상', '正常'], ng: ['오류', '异常'], fail: ['실패', '失败'],
  warn: ['주의', '注意'], warning: ['주의', '注意'], error: ['오류', '错误'],
  skipped: ['확인 생략', '已跳过检查'], notes: ['사유', '原因'],
  barcode: ['바코드 리딩', '条码扫描'], vision: ['비전 검사', '视觉检测'],
  weigh: ['계량·인쇄·리딩', '称重·打印·复扫'], companion: ['비전 동반 모니터', '视觉伴随监控'],
  vision_barcode: ['비전 + 바코드', '视觉 + 条码'], vision_weigh: ['비전 + 계량·인쇄·리딩', '视觉 + 称重·打印·复扫'],
  custom: ['직접 선택', '自选组合'], native: ['원본 작업창', '原作业窗口'],
  nativePrimary: ['계량·인쇄·재리딩은 기존 작업창에서 합니다.', '称重、打印和复扫在原作业窗口进行。'],
  nativeWaiting: ['기존 작업창에서 시작할 준비를 해 주세요.', '请在原作业窗口准备开始。'],
  moduleRunning: ['작업창 실행 중', '作业窗口正在运行'],
  startModule: ['작업창 시작', '打开作业窗口'], startRequested: ['모듈 시작을 요청했습니다.', '已发送模块启动请求。'],
  stopModule: ['종료 요청', '请求关闭'], stopRequested: ['모듈 종료를 요청했습니다.', '已发送模块关闭请求。'],
  stopConfirm: ['이 모듈의 작업이 끝났습니까? 작업을 마친 뒤 종료해 주세요.', '此模块的作业已完成吗？请完成作业后关闭。'],
  visionNote: ['저장 사진 판정·그림자 비교', '存图判定与影子比对'],
  companionNote: ['업체 프로그램 상태 읽기', '读取原检测程序状态'],
  scan: ['스캔', '扫码'], weighResult: ['계량', '称重'], label: ['라벨', '标签'],
  print: ['인쇄', '打印'], reread: ['재리딩', '复扫'], inspect: ['비전 판정', '视觉判定'],
  scan_match: ['바코드 일치', '条码匹配'], scan_duplicate: ['중복 바코드', '条码重复'],
  scan_invalid: ['유효하지 않은 바코드', '无效条码'], scan_wrong_device: ['다른 레인에서 스캔', '从其他通道扫描'],
  weight_within_limit: ['허용 중량', '重量合格'], weight_outside_limit: ['허용 중량 초과', '超出重量范围'],
  print_submitted: ['인쇄 요청 수락', '打印请求已受理'], reread_match: ['재리딩 일치', '复扫匹配'],
  print_uncertain: ['인쇄 결과 미확인', '打印结果未确认'],
  retake: ['재촬영', '重拍'], model_mismatch: ['형상이 다릅니다', '外形不符'],
  model_unverified: ['형상 확인 필요', '外形待确认'],
  no_matching_part: ['맞는 부품 기록 없음', '没有匹配的部件记录'],
  no_confirmed_link: ['대응하는 부품 기록을 확인하지 못했습니다', '未确认对应的部件记录'],
  ambiguous_link: ['연결 후보가 여러 개입니다', '存在多个关联候选'],
  multiple_candidates: ['연결 후보가 여러 개입니다', '存在多个关联候选'],
  out_of_order: ['기록 순서 확인', '请检查记录顺序'],
  settings: ['스테이션 설정', '工作站设置'], identity: ['스테이션 이름과 기본 언어', '工作站名称与默认语言'],
  identityHelp: ['중앙에서 설정을 받기 전에는 로컬 값을 사용합니다.', '收到中央设置前使用本机设置。'],
  centralHelp: ['이름·공정 및 설비·기능 묶음은 WJ에서 관리합니다. 이 PC의 연결 장치만 설정하세요.', '名称、工序和设备及功能组合由 WJ 管理。请设置本机连接的设备。'],
  stationId: ['스테이션 ID', '工作站 ID'], displayName: ['표시 이름', '显示名称'],
  languageDefault: ['기본 언어', '默认语言'], preset: ['기능 묶음', '功能组合'],
  choosePreset: ['이 PC에서 사용할 작업을 골라 주세요.', '请选择此电脑执行的作业。'],
  pairMonitor: ['동반 모니터도 사용', '同时使用伴随监控'], pickModules: ['사용할 모듈', '使用的模块'],
  devices: ['연결 장치', '连接设备'], adjustDevices: ['장치 설정', '设备设置'],
  preflight: ['장치 찾기·연결 시험', '检测设备并测试连接'], detecting: ['장치를 확인하는 중입니다.', '正在检查设备。'],
  checkResult: ['연결 시험', '连接测试'], noDetection: ['감지된 장치 정보가 없습니다.', '未检测到设备信息。'],
  deviceNotVerified: ['장치 통신은 현장에서 확인하세요.', '请在现场确认设备通信。'],
  detected: ['감지됨', '已检测到'], device_detected: ['포트 목록에 있음', '出现在端口列表中'],
  device_not_detected: ['포트 목록에 없음', '未出现在端口列表中'],
  camera_verify_in_vision_module: ['비전 앱에서 카메라 연결 확인', '请在视觉程序中确认相机连接'],
  printer_verify_in_weigh_module: ['계량 앱에서 프린터 연결 확인', '请在称重程序中确认打印机连接'],
  scanner_a: ['A 리더 COM', 'A 通道扫码枪 COM'], scanner_b: ['B 리더 COM', 'B 通道扫码枪 COM'],
  reader: ['재리딩 장치', '复扫设备'], printer: ['라벨 프린터', '标签打印机'], scale: ['저울', '电子秤'],
  slots: ['카메라 자리', '相机位置'], slot: ['이름', '名称'], side: ['방향', '侧别'], serial: ['시리얼', '序列号'],
  addSlot: ['카메라 추가', '添加相机'], removeSlot: ['빼기', '移除'],
  mapping: ['레인–카메라 연결', '通道与相机关联'], noneMapped: ['연결 안 함', '不关联'],
  mappingHelp: ['같은 부품을 읽고 찍는 실제 순서에 맞춰 지정하세요.', '请按照同一部件扫码和拍照的实际流程设置。'],
  confirm: ['설정 확인', '检查设置'], reason: ['변경 사유', '变更原因'],
  forward: ['다음', '下一步'], back: ['이전', '上一步'], save: ['설정 저장', '保存设置'],
  saved: ['설정을 저장했습니다.', '已保存设置。'], history: ['설정 변경 이력', '设置变更记录'],
  showHistory: ['이력 보기', '查看记录'], noHistory: ['저장된 설정 이력이 없습니다.', '没有已保存的设置记录。'],
  version: ['버전', '版本'], time: ['시각', '时间'], restore: ['이 설정 복원', '恢复此设置'],
  restored: ['이전 설정을 새 버전으로 복원했습니다.', '已将之前的设置恢复为新版本。'],
  restoreConfirm: ['이 버전으로 장치 설정을 복원합니까?', '是否恢复此版本的设备设置？'],
  chooseInstalled: ['설치된 모듈을 하나 이상 골라 주세요.', '请至少选择一个已安装的模块。'],
};
const presetDefaults = { barcode: ['barcode'], vision: ['vision'], vision_barcode: ['vision','barcode'], weigh: ['weigh'], vision_weigh: ['vision','weigh'], custom: [] };
const moduleOrder = ['barcode', 'vision', 'weigh', 'companion'];
const physicalFields = ['scanner_a', 'scanner_b', 'reader', 'printer', 'scale'];
const stageNames = {
  'scan.recorded':'scan', 'weigh.result':'weighResult', 'label.reserved':'label',
  'label.dispatched':'print', 'label.reread':'reread', 'vision.cycle':'inspect',
  barcode:'scan', scan:'scan', weigh:'weighResult', weight:'weighResult', print:'print',
  reread:'reread', label:'label', vision:'inspect',
};
let current = null;
let language = 'ko';
let page = 'operator';
let draft = null;
let step = 0;
let detections = null;
let history = [];
let historyVisible = false;
let busy = false;
let hasInitialized = false;
let notice = null;
let stateLost = false;
const rendered = new WeakMap();

const el = id => document.getElementById(id);
const clone = object => JSON.parse(JSON.stringify(object));
const text = (ko, zh) => language === 'zh' ? zh : ko;
const message = (key, fallback) => words[key] ? text(...words[key]) : (fallback ?? key);
const safe = value => String(value ?? '').replace(/[&<>"']/g, char => ({
  '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;',
})[char]);
const label = (key, fallback) => safe(message(key, fallback));
const lower = value => typeof value === 'string' ? value.toLowerCase() : '';
const values = object => object && typeof object === 'object' ? object : {};
const asArray = value => Array.isArray(value) ? value : [];
const config = () => values(current?.config);
const moduleStates = () => asArray(current?.modules);
const moduleById = id => moduleStates().find(item => item.id === id) ?? {};
const chosen = () => asArray(config().modules);
const presets = () => ({ ...presetDefaults, ...values(current?.presets) });
const machineNumber = binding => {
  const number = binding.machine_number ?? binding.injection_machine_number;
  return Number.isInteger(number) && number >= 1 && number <= 17 ? number : null;
};
function productionBinding(binding) {
  const number = machineNumber(binding);
  const process = binding.production_process === undefined && number !== null ? 'injection' : binding.production_process;
  if (process === 'injection') return { process, target: number,
    name: [message(process), number === null ? message('unmapped') : text(`${number}호기`, `${number}号机`)].join(' · ') };
  if (process === 'assembly') {
    const line = ['A', 'B', 'C', 'D'].includes(binding.assembly_line) ? binding.assembly_line : null;
    return { process, target: line,
      name: [message(process), line === null ? message('noLine') : text(`${line} 라인`, `${line} 线`)].join(' · ') };
  }
  return { process: null, target: null, name: message('noProcess') };
}
const isCentral = () => Boolean(config().central);
function available() {
  return new Set(Array.isArray(current?.available_modules) ? current.available_modules :
    Array.isArray(current?.installed_modules) ? current.installed_modules : moduleOrder);
}
function tone(status) {
  status = lower(status);
  if (['ok','linked','complete','running','ready','pass','passed','online','connected'].includes(status)) return 'ok';
  if (['ng','error','failed','fail','fault','exited','crashed','model_mismatch'].includes(status)) return 'bad';
  if (['warn','warning','held','unlinked','ambiguous','hung','offline','stale','unavailable','incomplete','blocked',
    'not_installed','retake','model_unverified'].includes(status)) return 'warn';
  return 'neutral';
}
function statusBadge(status, fallback) {
  const key = lower(status) || 'unknown';
  return `<span class="status" data-tone="${tone(key)}">${label(key, fallback ?? status)}</span>`;
}
function renderStable(id, markup) {
  const target = el(id);
  if (rendered.get(target) !== markup) {
    target.innerHTML = markup;
    rendered.set(target, markup);
  }
}
function noticeText(key, kind = 'ok') {
  notice = key ? { key, kind } : null;
  renderNotice();
}
function renderNotice() {
  const target = el('notice');
  const what = notice ?? (stateLost ? { key: 'state_unavailable', kind: 'bad' } : null);
  target.hidden = !what;
  target.dataset.tone = what?.kind ?? '';
  target.textContent = what ? message(what.key) : '';
}
async function request(path, payload) {
  const init = payload ? {
    method: 'POST', headers: {'Content-Type': 'application/json', 'X-WJ-Station': '1'}, body: JSON.stringify(payload),
  } : {};
  const response = await fetch(path, { ...init, cache: 'no-store' });
  const data = await response.json();
  if (!response.ok) throw new Error(words[data.detail] ? data.detail : data.error || 'action_unavailable');
  return data;
}
const action = (name, fields = {}) => request('/api/action', { action: name, ...fields });

function planStatus(plan) {
  const status = lower(plan.status);
  const parts = asArray(plan.parts).filter(part => typeof part === 'string' && part);
  if (status === 'skipped' || status === 'disabled' || ['not_requested','not_configured','disabled','station_unmapped'].includes(plan.reason) ||
    (current && !current.token_configured && status === 'unavailable' && plan.reason === 'wj_unavailable')) return ['skippedPlan', 'neutral'];
  if (status === 'cached') return ['cached', 'warn', parts];
  if (plan.reason === 'no_assembly_plan') return [plan.reason, 'neutral'];
  if (status === 'empty' || status === 'no_plan' || plan.reason === 'no_production_plan' || (status === 'current' && parts.length === 0)) return ['emptyPlan', 'neutral'];
  if (status === 'planned') return ['assemblyPlan', 'neutral', parts];
  if (status === 'current') return ['plan', 'ok', parts];
  if (plan.reason === 'no_verified_current_run') return [plan.reason, 'neutral'];
  if (plan.reason === 'ambiguous_current_part') return [plan.reason, 'warn'];
  return ['unavailable', 'warn'];
}
function renderVisionStatus() {
  const row = el('vision-monitor');
  row.hidden = config().preset !== 'vision_weigh' || !chosen().includes('companion');
  if (row.hidden) return;
  const summary = values(current?.vision_status);
  const state = ['running', 'stalled', 'hung', 'stopped', 'unknown'].includes(summary.state)
    ? `vision_${summary.state}` : 'visionMissing';
  const status = ['stalled', 'hung'].includes(summary.state) ? 'bad' : summary.state === 'running' ? 'ok' : 'warn';
  const number = value => Number.isFinite(value) ? value : '—';
  const rate = Number.isFinite(summary.ng_rate_percent) ? ` · ${summary.ng_rate_percent.toFixed(1)}%` : '';
  const statistics = summary.coverage === 'ready'
    ? `<span>${label('visionTodayNg')} ${number(summary.ng_signals)}/${number(summary.triggers)}${rate}</span>
       <span>${label('visionTime')} p50 ${number(summary.p50_ms)} · p95 ${number(summary.p95_ms)} ms</span>
       <span>${label('visionIndex')} ${number(summary.index_500_errors)}</span>`
    : (summary.coverage === 'syncing' ? `<span>${label('visionSyncing')}</span>` : '');
  renderStable('vision-monitor', `<span class="wj-context-label">${label('vendorVision')}</span>
    <span class="status" data-tone="${status}">${label(state)}</span>${statistics}`);
}

function renderIdentity() {
  renderVisionStatus();
  const cfg = config();
  const registered = Boolean(current?.token_configured);
  const linkText = `<span class="status" data-tone="${registered ? 'ok' : 'warn'}">${label(registered ? 'tokenOn' : 'tokenOff')}</span>`;
  const pending = values(current?.outbox).pending_count ?? values(current?.outbox).pending;
  renderStable('identity', `<span class="meta-item">${label('station')} <strong>${safe(cfg.display_name || cfg.station_id || '—')}</strong>
    ${cfg.display_name && cfg.station_id ? `<span class="subtle">(${safe(cfg.station_id)})</span>` : ''}</span>
    ${linkText}${Number.isInteger(pending) ? `<span class="meta-track">${label('pending')} ${pending}</span>` : ''}`);
  const plan = values(current?.wj_plan);
  const [state, level, parts] = planStatus(plan);
  const family = plan.product_family_name && plan.product_family_code && plan.product_family_name !== plan.product_family_code
    ? `${plan.product_family_name} (${plan.product_family_code})` : plan.product_family_name || plan.product_family_code;
  const specs = [plan.model_name, plan.part_spec, family]
    .filter(item => typeof item === 'string' && item.trim());
  const partModels = new Map(asArray(plan.part_details)
    .filter(item => typeof item?.part_no === 'string' && typeof item.model_name === 'string' && item.model_name.trim())
    .map(({part_no, model_name}) => [part_no, model_name]));
  const partLabels = (parts ?? []).map(part => !plan.model_name && partModels.has(part) ? `${part} (${partModels.get(part)})` : part);
  const data = [...partLabels, ...specs];
  const summary = data.length ? data.join(' · ') : (state === 'cached' ? message('emptyPlan') : '');
  const stationBinding = productionBinding(cfg);
  const planBinding = productionBinding(plan);
  let mismatch = '';
  if (stationBinding.process && planBinding.process && stationBinding.process !== planBinding.process) mismatch = 'processMismatch';
  else if (stationBinding.target !== null && planBinding.target !== null && stationBinding.target !== planBinding.target) {
    mismatch = stationBinding.process === 'assembly' ? 'lineMismatch' : 'planMismatch';
  }
  const comparison = values(plan.comparison);
  const scannedMismatch = ['plan','assemblyPlan'].includes(state) && comparison.status === 'mismatch' && comparison.part_no;
  const source = plan.source === 'injection_plan_mes_shots' && state === 'plan' ? 'injectionSource'
    : plan.source === 'assembly_line_plan' && state === 'cached' ? 'assemblyPlan' : '';
  renderStable('wj-context', `<span class="wj-context-label">${label('process')}</span>
    <strong class="wj-machine">${safe(stationBinding.name)}</strong>
    <div class="wj-plan"><span class="wj-context-label">${label('plan')}</span>
      ${state === 'plan' ? '' : `<span class="status" data-tone="${level}">${label(state)}</span>`}
      ${source ? `<small>${label(source)}</small>` : ''}
      ${plan.business_date && !['unavailable','skippedPlan'].includes(state) ? `<small>${safe(plan.business_date)}</small>` : ''}
      ${summary ? `<span class="wj-plan-data"${data.length > 4 ? ' tabindex="0"' : ''} title="${safe(summary)}">${safe(summary)}</span>` : ''}</div>
    ${mismatch ? `<span class="wj-mismatch">${label(mismatch)} · WJ ${safe(planBinding.name)}</span>` : ''}
    ${scannedMismatch ? `<span class="wj-mismatch" data-wj="scanned-part-mismatch">${label('scannedPartMismatch')} ·
      ${safe(comparison.part_no)}</span>` : ''}`);
}

function recordForModule(id) {
  for (const part of asArray(current?.parts)) {
    const stage = asArray(part.stages).find(item => item.module === id);
    if (stage) return { part_no: part.part_no, lane: part.lane, ...stage };
  }
  return {};
}
function liveStatus(latest) {
  return latest.result ?? latest.status ?? latest.verdict ?? latest.overall ?? 'unknown';
}
function displayValue(latest) {
  return latest.part_no || latest.barcode || latest.code || latest.part || latest.serial || '';
}
function reasonLine(latest) {
  return latest.reason ? `<p class="reason">${label(latest.reason)}</p>` : '';
}
function moduleReading(record) {
  const direct = record.latest;
  return direct && typeof direct === 'object' ? direct : recordForModule(record.id);
}
function laneBlock(lane, sample = {}) {
  const result = liveStatus(sample);
  const code = displayValue(sample);
  return `<section class="lane" data-tone="${tone(result)}"><div class="lane-head"><span class="lane-id">${lane}</span>
    <span>${label(lower(result) || 'unknown', result)}</span></div>
    <span class="reading" title="${safe(code)}">${code ? safe(code) : label('noResult')}</span>${reasonLine(sample)}</section>`;
}
function barcodeBody(record, latest) {
  const lanes = values(latest.lanes ?? record.lanes);
  const itemForLane = lane => lanes[lane] ?? (String(latest.lane ?? latest.scanner ?? latest.device).toUpperCase() === lane ? latest : {});
  return `<div class="lanes">${laneBlock('A', itemForLane('A'))}${laneBlock('B', itemForLane('B'))}</div>`;
}
function visionBody(latest) {
  const result = liveStatus(latest);
  const code = displayValue(latest);
  const source = latest.items ?? latest.results;
  const items = Array.isArray(source) ? source : Object.entries(values(source)).map(([key, item]) => ({ key, ...values(item) }));
  const itemLabels = items.slice(0, 6).map(item => {
    const name = typeof item.label === 'object' && item.label !== null
      ? item.label[language] : (item.label ?? item.name ?? item.key);
    const result = item.result ?? item.status;
    return name && result ? `<span>${safe(name)} ${label(lower(result), result)}</span>` : '';
  }).join('');
  return `<div class="verdict" data-tone="${tone(result)}">
    <strong>${label(lower(result) || 'unknown', result)}</strong>
    ${code ? `<span class="reading" title="${safe(code)}">${safe(code)}</span>` : (result === 'unknown' ? `<span>${label('noResult')}</span>` : '')}
    ${reasonLine(latest)}${itemLabels ? `<div class="result-items">${itemLabels}</div>` : ''}</div>`;
}
function weighBody(latest) {
  const result = liveStatus(latest);
  const completedReading = displayValue(latest);
  const measure = values(latest.measure);
  const weight = measure.value && measure.unit ? `${measure.value} ${measure.unit}` : '';
  return `<div class="compact-module"><strong>${label('native')}</strong>
    <span class="subtle">${label('nativePrimary')}</span>
    ${completedReading || weight ? `<span>${[completedReading, weight].filter(Boolean).map(safe).join(' · ')} ${statusBadge(result)}</span>` : ''}</div>`;
}
function modulePanel(id) {
  const app = { id, ...moduleById(id) };
  const state = lower(app.state ?? app.status) || 'unknown';
  const running = ['running','starting','ready','online','stopping'].includes(state);
  const latest = moduleReading(app);
  let contents = '';
  if (id === 'barcode') contents = barcodeBody(app, latest);
  if (id === 'vision') contents = visionBody(latest);
  if (id === 'weigh') contents = weighBody(latest);
  if (id === 'companion') contents = `<div class="compact-module">${label('companionNote')}${latest.reason ? ` · ${label(latest.reason)}` : ''}</div>`;
  const subtitle = words[id] ? words[id][language === 'ko' ? 1 : 0] : '';
  return `<section class="paper module-paper${id === 'weigh' ? ' launch-strip' : ''}" data-module="${safe(id)}">
    <div class="module-head"><div class="module-name"><h2 class="module-title">${label(id)}</h2>
      ${subtitle ? `<small class="subtle title-short" lang="${language === 'ko' ? 'zh' : 'ko'}">${safe(subtitle)}</small>` : ''}</div>${statusBadge(state)}</div>
    <div class="body">${contents}</div>
    <div class="launch-row">
      <span class="subtle">${id === 'vision' ? label('visionNote') : id === 'weigh' && running ? label('moduleRunning') : ''}</span>
      ${running || !app.state || state === 'not_installed' ? '' : `<button type="button" class="small-button" data-start="${safe(id)}">${label('startModule')}</button>`}
      ${state === 'running' ? `<button type="button" class="small-button" data-stop="${safe(id)}">${label('stopModule')}</button>` : ''}
    </div></section>`;
}
function recordRow(part) {
  const stages = asArray(part.stages);
  const status = part.status ?? part.link_state ?? 'unknown';
  const details = stages.map(stage => {
    const name = stage.stage ?? stage.type ?? stage.module;
    const reason = stage.reason ? `<span class="stage-reason">${label(stage.reason)}</span>` : '';
    const result = stage.status ?? stage.result;
    return `<span class="stage" data-tone="${tone(result)}">${label(stageNames[name] ?? name ?? 'unknown')}
      ${result ? ` · ${label(lower(result), result)}` : ''}${reason}</span>`;
  }).join('');
  return `<tr><td class="record-key"><strong>${safe(part.part_no ?? part.model ?? '—')}</strong>
    ${part.serial || part.key ? `<small title="${safe(part.key ?? part.serial)}">${safe(String(part.serial ?? part.key).slice(0, 28))}</small>` : ''}</td>
    <td>${safe(part.lane || part.slot || '—')}</td><td><div class="stage-list">${details || '—'}</div></td>
    <td>${statusBadge(status)}${part.reason ? reasonLine(part) : ''}</td></tr>`;
}
function renderOperator() {
  const modules = chosen();
  el('module-panels').dataset.multiple = String(modules.length > 1);
  el('operator-context').textContent = config().preset && modules.length ? message(config().preset) : '';
  renderStable('module-panels', modules.length ? modules.map(modulePanel).join('') :
    `<p class="paper module-paper record-empty">${label('noModule')}</p>`);
  const parts = asArray(current?.parts);
  el('ledger-summary').textContent = parts.length ? String(parts.length) : '';
  renderStable('records', parts.length ? `<div class="table-wrap"><table>
    <thead><tr><th scope="col">${label('part')}</th><th scope="col">${label('lanes')}</th><th scope="col">${label('progress')}</th>
    <th scope="col">${label('verdict')}</th></tr></thead><tbody>${parts.slice(0, 18).map(recordRow).join('')}</tbody></table></div>` :
    `<p class="record-empty">${label('noRecords')}</p>`);
}

function newDraft() {
  const cfg = config();
  return { revision: cfg.revision ?? 0, station_id: cfg.station_id || '', display_name: cfg.display_name || '',
    preset: cfg.preset || 'barcode', modules: [...asArray(cfg.modules)], language: cfg.default_language || cfg.language || language,
    devices: { scanner_a: '', scanner_b: '', reader: '', printer: '', scale: '', slots: [], ...clone(values(cfg.devices)) },
    mapping: clone(values(cfg.mapping)), reason: '' };
}
function wizardSteps() {
  return isCentral() ? ['devices', 'confirm'] : ['identity', 'preset', 'devices', 'confirm'];
}
function field(name, value, attributes = '') {
  return `<label>${label(name)}<input type="text" name="${name}" value="${safe(value)}" ${attributes}></label>`;
}
function identityStep() {
  return `<h2>${label('identity')}</h2><p>${label('identityHelp')}</p><div class="input-grid">
    ${field('stationId', draft.station_id,
      `maxlength="56" autocomplete="off" required pattern="[A-Za-z0-9_\\-]{1,56}" ${config().station_id ? 'readonly' : ''}`)}
    <label>${label('languageDefault')}<select name="language">
      <option lang="ko" value="ko"${draft.language === 'ko' ? ' selected' : ''}>한국어</option>
      <option lang="zh" value="zh"${draft.language === 'zh' ? ' selected' : ''}>简体中文</option>
    </select></label></div>`;
}
function presetStep() {
  const installed = available();
  const bundles = Object.entries(presets()).map(([key, list]) => {
    const supported = list.every(id => installed.has(id));
    return `<label class="preset-card"><input type="radio" name="preset" value="${safe(key)}"
      ${draft.preset === key ? 'checked' : ''} ${supported ? '' : 'disabled'}>
      <span><strong>${label(key)}</strong><small>${supported ? list.map(id => label(id)).join(' · ') : label('missing')}</small></span></label>`;
  }).join('');
  const extra = moduleOrder.filter(id => installed.has(id)).map(id =>
    `<label><input type="checkbox" name="modules" value="${id}" ${draft.modules.includes(id) ? 'checked' : ''}>${label(id)}</label>`).join('');
  const companion = installed.has('companion') && presets()[draft.preset]?.includes('vision');
  return `<h2>${label('preset')}</h2><p>${label('choosePreset')}</p><fieldset class="choice-grid"
    aria-label="${label('preset')}">${bundles}</fieldset>
    ${draft.preset === 'custom' ? `<fieldset class="choice-row" aria-label="${label('pickModules')}">${extra}</fieldset>` :
      (companion ? `<div class="choice-row"><label><input name="companion" type="checkbox"
        ${draft.modules.includes('companion') ? 'checked' : ''}>${label('pairMonitor')}</label></div>` : '')}`;
}
function detectedList(key) {
  const root = values(detections?.devices);
  const options = asArray(root[key]).map(device => {
    if (typeof device === 'string') return { value: device, label: device };
    return { value: device.id || device.serial || device.name || device.port, label: device.label };
  }).filter(item => item.value).slice(0, 30);
  return `<datalist id="detect-${key}">${options.map(item =>
    `<option value="${safe(item.value)}">${safe(item.label || '')}</option>`).join('')}</datalist>`;
}
function deviceCard(module, entries) {
  const checks = asArray(detections?.checks);
  const hint = detections?.module === module ?
    (checks.length ? checks.map(item => `<div class="preflight" data-tone="${tone(item.status)}">
      ${label(item.id || 'checkResult')} · ${label(lower(item.status) || 'unknown', item.status)}
      ${item.reason ? ` · ${label(item.reason)}` : ''}</div>`).join('')
      : `<p class="preflight">${label('deviceNotVerified')}</p>`) : '';
  return `<section class="device-card"><div class="device-head"><h3>${label(module)}</h3>
    <button type="button" class="small-button" data-preflight="${module}">${label('preflight')}</button>
    </div>${entries}${hint}</section>`;
}
function deviceStep() {
  const cards = [];
  if (draft.modules.includes('barcode')) cards.push(deviceCard('barcode', `<div class="device-grid">
    ${field('scanner_a', draft.devices.scanner_a, 'spellcheck="false" list="detect-ports" maxlength="7" placeholder="COM"')}
    ${field('scanner_b', draft.devices.scanner_b, 'spellcheck="false" list="detect-ports" maxlength="7" placeholder="COM"')}
    </div>`));
  if (draft.modules.includes('vision')) {
    const rows = draft.devices.slots.map((slot, index) =>
      `<div class="slot-row" data-slot-row><label>${label('slot')} <input type="text" name="slot_id" value="${safe(slot.id)}"
      maxlength="64" pattern="[A-Za-z0-9][A-Za-z0-9_\\-]{0,63}" required></label>
      <label>${label('side')} <input type="text" name="slot_side" value="${safe(slot.side)}" maxlength="64"></label>
      <label>${label('serial')} <input type="text" name="slot_serial" value="${safe(slot.serial)}" maxlength="64" list="detect-cameras"></label>
      <button type="button" class="small-button" data-remove-slot="${index}" aria-label="${label('removeSlot')} ${safe(slot.id || index+1)}">${label('removeSlot')}</button></div>`).join('');
    const lanes = [...(draft.modules.includes('barcode') ? ['A','B'] : []), ...(draft.modules.includes('weigh') ? ['W'] : [])];
    const names = draft.devices.slots.map(slot => slot.id).filter(Boolean);
    const related = lanes.length ? `<div class="mapping"><h3>${label('mapping')}</h3>
      <p class="subtle">${label('mappingHelp')}</p><div class="device-grid">
      ${lanes.map(lane => `<label>${lane}<select name="mapping_${lane}">
        <option value="">${label('noneMapped')}</option>
        ${names.map(id => `<option value="${safe(id)}" ${draft.mapping[lane] === id ? 'selected' : ''}>${safe(id)}</option>`).join('')}
      </select></label>`).join('')}</div></div>` : '';
    cards.push(deviceCard('vision', `<div class="slot-rows">${rows}</div><div class="choice-row">
      <button type="button" class="small-button" data-add-slot ${draft.devices.slots.length >= 12 ? 'disabled' : ''}>
        ${label('addSlot')}</button></div>${related}`));
  }
  if (draft.modules.includes('weigh')) cards.push(deviceCard('weigh', `<div class="device-grid">
    ${field('reader', draft.devices.reader, 'spellcheck="false" list="detect-ports" maxlength="120"')}
    ${field('printer', draft.devices.printer, 'list="detect-printers" maxlength="120"')}
    ${field('scale', draft.devices.scale, 'spellcheck="false" list="detect-ports" maxlength="120"')}
  </div>`));
  const browser = values(current?.browser);
  const browserName = {edge: 'Microsoft Edge', chrome: 'Google Chrome'}[browser.name];
  const browserDetail = browserName && browser.path ? `${browserName} ${safe(browser.version)} · ${safe(browser.path)}` : label('browserMissing');
  return `<h2>${label('adjustDevices')}</h2>
    <p class="subtle">${label('browser')} · ${browserDetail}</p>
    ${cards.join('') || `<p>${label(draft.modules.length ? 'companionNote' : 'chooseInstalled')}</p>`}
    ${['ports','cameras','printers'].map(detectedList).join('')}`;
}
function reviewStep() {
  const deviceLines = [...physicalFields.flatMap(key => draft.devices[key] ? [[label(key), safe(draft.devices[key])]] : []),
    ...draft.devices.slots.map(camera => [safe(camera.id), safe([camera.side, camera.serial].filter(Boolean).join(' · ') || '—')]),
    ...Object.entries(draft.mapping).map(([lane, slot]) => [safe(lane), safe(slot)])];
  const cfg = config();
  const summary = [[label('station'), safe(cfg.display_name || draft.station_id || '—')],
    [label('process'), safe(productionBinding(cfg).name)], [label('preset'), label(draft.preset)],
    [label('pickModules'), draft.modules.map(id => label(id)).join(' · ') || '—'],
    [label('languageDefault'), draft.language === 'zh' ? '简体中文' : '한국어'], ...deviceLines];
  return `<h2>${label('confirm')}</h2><dl class="review-list">
    ${summary.map(([key, val]) => `<dt>${key}</dt><dd>${val}</dd>`).join('')}</dl>
    <div class="input-grid">${field('reason', draft.reason, 'maxlength="240" required')}</div>`;
}
function renderWizard() {
  if (!draft) draft = newDraft();
  const steps = wizardSteps();
  step = Math.min(step, steps.length - 1);
  const screen = steps[step];
  const content = { identity: identityStep, preset: presetStep, devices: deviceStep, confirm: reviewStep };
  const cfg = config();
  const source = isCentral() ?
    `<p class="setup-origin"><strong>${label('centralSource')}</strong> · ${safe(cfg.display_name || cfg.station_id || '—')}
      · ${safe(productionBinding(cfg).name)} · ${label(cfg.preset || 'custom')} ·
      ${(cfg.default_language || cfg.language) === 'zh' ? '简体中文' : '한국어'}<br>${label('centralHelp')}</p>` :
    `<p class="setup-origin">${label('localSource')}${cfg.revision ? ` · ${label('version')} ${cfg.revision}` : ''}</p>`;
  renderStable('wizard', `${source}<ol class="step-list">
    ${steps.map((name, index) => `<li><button type="button" data-step="${index}"
      ${index === step ? 'aria-current="step"' : ''} ${index > step ? 'disabled' : ''}>
      ${index+1}. ${label(name)}</button></li>`).join('')}</ol>
    <form class="wizard-step" id="setup-form">${content[screen]()}
      <div class="wizard-foot">
        <button type="button" id="show-history" class="secondary">${label('showHistory')}</button>
        ${step ? `<button type="button" class="secondary" data-step="${step-1}">${label('back')}</button>` : ''}
        <button type="submit" class="primary" ${busy ? 'disabled' : ''}>${label(step === steps.length-1 ? 'save' : 'forward')}</button>
      </div></form>`);
}
function readDraft() {
  const form = el('setup-form');
  if (!form || !draft || page !== 'setup') return;
  const controls = form.elements;
  if (controls.stationId) draft.station_id = controls.stationId.value;
  if (controls.language) draft.language = controls.language.value;
  if (controls.reason) draft.reason = controls.reason.value;
  for (const name of physicalFields) {
    if (controls[name]) draft.devices[name] = controls[name].value.trim();
  }
  if (wizardSteps()[step] === 'devices') {
    const rows = [...form.querySelectorAll('[data-slot-row]')];
    if (draft.modules.includes('vision')) draft.devices.slots = rows.map(row => ({
      id: row.querySelector('[name="slot_id"]').value.trim(),
      side: row.querySelector('[name="slot_side"]').value.trim(),
      serial: row.querySelector('[name="slot_serial"]').value.trim(),
    }));
    for (const lane of ['A','B','W']) {
      const control = controls[`mapping_${lane}`];
      if (control?.value) draft.mapping[lane] = control.value;
      else delete draft.mapping[lane];
    }
  }
}
function renderHistory() {
  el('revision-history').hidden = !historyVisible;
  if (!historyVisible) return;
  renderStable('history-rows', history.length ? `<div class="table-wrap"><table>
    <thead><tr><th scope="col">${label('version')}</th><th scope="col">${label('time')}</th><th scope="col">${label('preset')}</th>
    <th scope="col">${label('reason')}</th><th scope="col"><span class="subtle">${label('restore')}</span></th></tr></thead>
    <tbody>${history.map(item => `<tr><td>${safe(item.revision)}</td><td>${safe(item.at || '')}</td>
      <td>${label(item.preset || 'custom')}</td><td>${safe(item.reason || '—')}</td>
      <td>${item.revision !== config().revision ? `<button type="button" class="small-button"
        data-restore="${safe(item.revision)}" aria-label="${label('restore')} ${safe(item.revision)}">${label('restore')}</button>` : '—'}</td></tr>`).join('')}
    </tbody></table><label class="restore-reason">${label('reason')}
      <input type="text" id="restore-reason" maxlength="240"></label></div>` :
    `<p class="record-empty">${label('noHistory')}</p>`);
}
function render(full = false) {
  document.documentElement.lang = language;
  document.title = 'WJ ' + message('brand');
  el('brand-title').textContent = message('brand');
  const alternate = language === 'ko' ? 'zh' : 'ko';
  el('brand-secondary').lang = alternate;
  el('brand-secondary').textContent = words.brand[alternate === 'zh' ? 1 : 0];
  el('shell-nav').setAttribute('aria-label', message('brand'));
  el('language-options').setAttribute('aria-label', message('language'));
  for (const id of ['ko','zh']) el('lang-' + id).setAttribute('aria-pressed', String(language === id));
  el('operator-tab').textContent = message('work');
  el('setup-tab').textContent = message('setup');
  el('operator-tab').classList.toggle('selected', page === 'operator');
  el('setup-tab').classList.toggle('selected', page === 'setup');
  el('operator-tab').setAttribute('aria-pressed', String(page === 'operator'));
  el('setup-tab').setAttribute('aria-pressed', String(page === 'setup'));
  el('operator-title').textContent = message('work');
  el('setup-title').textContent = message('settings');
  el('history-title').textContent = message('history');
  el('ledger-title').textContent = message('records');
  el('operator').hidden = page !== 'operator';
  el('setup').hidden = page !== 'setup';
  renderNotice();
  renderIdentity();
  if (page === 'operator') renderOperator();
  else if (full) {
    renderWizard();
    renderHistory();
  }
}
async function refresh(full = false) {
  try {
    current = await request('/api/state');
    if (!hasInitialized) {
      if (['ko','zh'].includes(current.ui_language || config().language)) language = current.ui_language || config().language;
      if (current.setup_required) page = 'setup';
      hasInitialized = true;
      full = true;
    }
    stateLost = false;
  } catch {
    stateLost = true;
  }
  render(full);
}
function openPage(target) {
  if (page === target && (target !== 'setup' || !stateLost)) return;
  if (page === 'setup') readDraft();
  if (target === 'setup') {
    draft = newDraft();
    step = 0;
    detections = null;
    historyVisible = false;
  }
  page = target;
  noticeText(null);
  render(true);
  el(target === 'setup' ? 'setup-title' : 'operator-title').scrollIntoView({ block: 'nearest' });
}
function setupFields() {
  const fields = { devices: draft.devices, mapping: draft.mapping, expected_revision: draft.revision,
    reason: draft.reason.trim() };
  if (!isCentral()) Object.assign(fields, { station_id: draft.station_id.trim(), preset: draft.preset,
    modules: draft.modules, language: draft.language });
  return fields;
}
async function doAction(name, fields, { full = true, reload = true } = {}) {
  try {
    const result = await action(name, fields);
    if (reload) await refresh(full);
    return result;
  } catch (error) {
    noticeText(words[error.message] ? error.message : 'action_unavailable', 'bad');
    return null;
  }
}

el('operator-tab').addEventListener('click', () => openPage('operator'));
el('setup-tab').addEventListener('click', () => openPage('setup'));
for (const choice of ['ko','zh']) el('lang-' + choice).addEventListener('click', async () => {
  if (language === choice) return;
  readDraft();
  const result = await doAction('language', { language: choice }, { full: false });
  if (result !== null) {
    language = choice;
    render(true);
  }
});
document.addEventListener('submit', async event => {
  if (event.target.id !== 'setup-form') return;
  event.preventDefault();
  readDraft();
  if (!draft.modules.length && wizardSteps()[step] === 'preset') {
    noticeText('chooseInstalled', 'bad');
    return;
  }
  if (step < wizardSteps().length - 1) {
    if (wizardSteps()[step] === 'identity' && !draft.modules.length) draft.modules = [...(presets()[draft.preset] || [])];
    step += 1;
    noticeText(null);
    render(true);
    return;
  }
  if (busy) return;
  busy = true;
  const result = await doAction('save_config', setupFields(), { full: false });
  busy = false;
  if (result !== null) {
    draft = newDraft();
    noticeText('saved');
  }
  render(true);
});
el('wizard').addEventListener('change', event => {
  const target = event.target;
  readDraft();
  if (target.name === 'preset') {
    draft.preset = target.value;
    draft.modules = [...(presets()[target.value] || [])];
    renderWizard();
  } else if (target.name === 'modules' || target.name === 'companion') {
    const id = target.name === 'companion' ? 'companion' : target.value;
    const set = new Set(draft.modules);
    if (target.checked) set.add(id);
    else set.delete(id);
    draft.modules = [...set];
  } else if (target.name === 'slot_id') {
    renderWizard();
  }
});
document.addEventListener('click', async event => {
  const button = event.target.closest('button');
  if (!button || button.disabled) return;
  if (button.dataset.start) {
    button.disabled = true;
    const result = await doAction('start', { module: button.dataset.start });
    if (result !== null) noticeText('startRequested');
    button.disabled = false;
  }
  if (button.dataset.stop && window.confirm(message('stopConfirm'))) {
    button.disabled = true;
    const result = await doAction('stop', { module: button.dataset.stop });
    if (result !== null) noticeText('stopRequested');
    button.disabled = false;
  }
  if (button.hasAttribute('data-step')) {
    readDraft();
    step = Number(button.dataset.step);
    noticeText(null);
    render(true);
  }
  if (button.hasAttribute('data-add-slot')) {
    readDraft();
    draft.devices.slots.push({ id: '', side: '', serial: '' });
    renderWizard();
    const rows = el('wizard').querySelectorAll('[name="slot_id"]');
    rows[rows.length-1]?.focus();
  }
  if (button.hasAttribute('data-remove-slot')) {
    readDraft();
    const [removed] = draft.devices.slots.splice(Number(button.dataset.removeSlot), 1);
    for (const lane of Object.keys(draft.mapping)) {
      if (draft.mapping[lane] === removed?.id) delete draft.mapping[lane];
    }
    renderWizard();
  }
  if (button.dataset.preflight) {
    readDraft();
    button.disabled = true;
    noticeText('detecting');
    const module = button.dataset.preflight;
    const result = await doAction('preflight', { module, devices: draft.devices, mapping: draft.mapping }, { reload: false });
    readDraft();
    button.disabled = false;
    if (result !== null) {
      detections = { ...result, module };
      noticeText(null);
      renderWizard();
    }
  }
  if (button.id === 'show-history') {
    const result = await doAction('history', {}, { reload: false });
    if (result !== null) {
      history = asArray(Array.isArray(result) ? result : result.history);
      historyVisible = true;
      renderHistory();
    }
  }
  if (button.dataset.restore) {
    const reason = el('restore-reason')?.value.trim();
    if (!reason) {
      noticeText('invalid_text', 'bad');
      el('restore-reason')?.focus();
      return;
    }
    if (!window.confirm(message('restoreConfirm'))) return;
    const result = await doAction('restore_config', { revision: Number(button.dataset.restore),
      expected_revision: config().revision, reason }, { full: false });
    if (result !== null) {
      draft = newDraft();
      const rows = await doAction('history', {}, { reload: false });
      history = asArray(Array.isArray(rows) ? rows : rows?.history);
      noticeText('restored');
      render(true);
    }
  }
});

void (async function poll() {
  await refresh();
  window.setTimeout(poll, 1800);
})();

window.wjBrowserReady = true;
