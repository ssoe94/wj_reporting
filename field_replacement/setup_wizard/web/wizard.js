'use strict';

const copy = {
  station: ['스테이션', '工位'],
  server: ['WJ 서버', 'WJ 服务器'],
  status: ['상태 확인', '状态检查'],
  connection: ['WJ 연결', '连接 WJ'],
  transition: ['전환', '交接'],
  activation: ['활성화', '启用'],
  rollback: ['되돌리기', '恢复'],
  steps: ['설정 단계', '设置步骤'],
  statusIntro: ['설치 파일, 연결 장치, 원래 앱 상태를 확인합니다.', '检查安装文件、设备连接和原程序状态。'],
  verify: ['상태 다시 확인', '重新检查'],
  next: ['다음', '下一步'],
  activationComplete: ['활성화 완료됨', '启用已完成'],
  newConnection: ['토큰을 입력해 연결을 시험하세요.', '请输入令牌并测试连接。'],
  noReadableConnection: ['사용할 수 있는 기존 연결을 찾지 못했습니다.', '未找到可用的现有连接。'],
  newEncryptionUnavailable: ['이 PC에는 새 연결을 저장할 수 없습니다. 기존 연결은 사용할 수 있습니다.', '本机无法保存新连接。仍可使用现有连接。'],
  savedConnection: ['이 PC에 저장된 연결을 감지했습니다. 기존 설정을 그대로 시험할 수 있습니다.', '已检测到本机保存的连接。可直接测试现有设置。'],
  connectIntro: ['WJ에서 [토큰 복사]를 누른 뒤 아래 칸에 붙여 넣으세요.', '点击 WJ 的【复制令牌】，然后粘贴到下方。'],
  token: ['스테이션 토큰', '工位令牌'],
  tokenHelp: ['연결 시험은 WJ에 상태 신호를 한 번 보냅니다.', '连接测试会向 WJ 发送一次心跳。'],
  testConnection: ['연결 시험', '测试连接'],
  testSaved: ['기존 연결 시험', '测试现有连接'],
  showNewToken: ['새 토큰 입력', '输入新令牌'],
  hideNewToken: ['새 토큰 입력 닫기', '关闭新令牌输入'],
  storageTitle: ['이 PC의 연결 설정', '本机连接设置'],
  primaryConnection: ['스테이션', '工位'],
  companionConnection: ['비전 동반 모니터', '视觉伴随监控'],
  efsTitle: ['연결 복구 안내', '连接恢复说明'],
  efsAccount: ['EFS는 Windows 작업자 계정의 인증서를 사용합니다. 프로필을 다시 만들거나 관리자가 로컬 계정 암호를 재설정하면 읽지 못할 수 있습니다. 다른 계정이나 SYSTEM에서도 읽지 못할 수 있습니다.', 'EFS 使用 Windows 操作员账户的证书。重建用户配置文件、管理员重置本地账户密码，或改用其他账户或 SYSTEM 时，可能无法读取。'],
  efsRecovery: ['원래 작업자 계정으로 다시 확인하세요. 계속 읽지 못하면 WJ에서 해당 스테이션 토큰을 재발급하고, 승인된 연결 설정 절차로 다시 입력하세요.', '请先使用原操作员账户重新检查。如果仍无法读取，请在 WJ 为该工位重新发放令牌，再按已批准的连接流程录入。'],
  efsHome: ['Windows 10 Home은 EFS를 지원하지 않습니다. 기존 연결은 그대로 쓸 수 있습니다. Home에서 새 연결을 설정하려면 DPAPI 저장을 지원하는 승인된 앱이 필요합니다.', 'Windows 10 家庭版不支持 EFS。可继续使用现有连接。在家庭版新增连接需要经批准并支持 DPAPI 保存的程序。'],
  checkTransition: ['전환 조건 확인', '检查交接条件'],
  undoHelp: ['되돌리기에서 원래 앱으로 돌아갈 수 있습니다.', '需要恢复时，请在【恢复】返回原程序。'],
  confirmActivation: ['전환 후에는 새 앱이 사용됩니다. 지금 적용할까요?', '交接后将使用新程序。现在启用吗？'],
  confirmEnable: ['확인하고 활성화', '确认启用'],
  cancel: ['취소', '取消'],
  restore: ['원래 앱으로 돌아가기', '恢复原程序'],
  startNew: ['스테이션 열기', '打开工位'],
  startLegacy: ['원래 앱 열기', '打开原程序'],
  active: ['새 앱을 사용할 수 있도록 활성화했습니다.', '已完成新程序的启用设置。'],
  inactive: ['이 스테이션을 새 앱으로 전환합니다. 먼저 원래 앱을 정상 종료하세요.', '将此工位切换到新程序。请先正常退出原程序。'],
  rollbackIntro: ['새 앱을 중지하고 원래 앱으로 돌아갑니다. 검사 기록은 보존합니다.', '停止新程序并恢复原程序。检查记录会保留。'],
  legacyRestored: ['원래 앱으로 돌아감', '已恢复原程序'],
  manualLegacyReady: ['원래 프로그램({app})을 열어 주세요.', '请打开原程序（{app}）。'],
  unknownApp: ['담당자에게 원래 앱의 이름을 확인해 주세요.', '请向负责人确认原程序名称。'],
  confirmRestore: ['현재 작업을 마쳤고 원래 앱으로 되돌리는 데 동의합니까?', '是否已结束当前工作，并确认恢复旧程序？'],
  no: ['아니요', '否'],
  noRollback: ['되돌릴 활성 상태가 없습니다.', '没有可恢复的启用状态。'],
  loading: ['마법사 상태를 불러오는 중입니다.', '正在读取设置状态。'],
  working: ['처리 중입니다. 잠시 기다려 주세요.', '正在处理，请稍候。'],
  unavailable: ['마법사에 연결할 수 없습니다. 바탕화면 아이콘으로 다시 열어 주세요.', '无法连接设置程序。请从桌面图标重新打开。'],
  green: ['정상', '正常'],
  amber: ['주의', '注意'],
  red: ['중단', '停止'],
  greenReason: ['확인했습니다.', '已确认。'],
  amberReason: ['이 항목은 현장에서 확인해 주세요.', '请在现场确认此项。'],
  redReason: ['이 항목을 확인한 뒤 상태 확인을 다시 실행하세요.', '请检查此项后重新运行状态检查。'],
  installVersion: ['설치 버전', '安装版本'],
  transition11: ['발급 인수는 승인된 품번 한 개부터 시작합니다.', '先交接一个已获批准的料号。'],
  legacy11: ['기존 앱 전체를 정상 종료합니다. 같은 시리얼을 두 앱에서 발급하면 안 됩니다.', '正常退出原程序。禁止两个程序同时发放同一序列号。'],
  bounds11: ['승인된 1차 품번의 라벨, 인쇄·재리딩 원장과 마지막 발급 번호, WJ 발급 배정을 확인합니다.', '核对首批已批准料号的标签、打印与复扫台账、最后一个序列号和 WJ 发放授权。'],
  pending11: ['추가 검토 품번의 라벨 생산 전환은 별도 승인까지 보류합니다.', '待进一步确认料号的贴标生产暂缓交接，等待单独批准。'],
  semi11: ['무라벨 반제품은 중량·수량 기록 전용입니다. 이 품번을 생산 중이면 라벨 발급 전환을 중단합니다.', '无标签半成品只记录重量和数量。生产此类料号时停止标签发放交接。'],
  firstLabel11: ['미완료 인쇄를 정리하고, 전환 후 첫 라벨 인쇄와 재리딩을 담당자가 현장에서 확인합니다.', '清理未完成的打印任务。交接后由现场负责人确认首张标签的打印与复扫。'],
  transition55: ['조립 B라인에 교대·휴식 시간 25분을 확보한 뒤 한 번에 인계합니다.', '在组装 B 线交接班或休息时预留 25 分钟，一次完成交接。'],
  legacy55: ['원래 앱을 정상 종료한 뒤 스캔 원본의 해시와 스캔 기록 사본을 확인합니다.', '正常退出原程序，再核对扫描源记录的哈希和记录副本。'],
  source55: ['활성 직전에 실제 작업자, 조립 B라인의 WJ 계획과 실물 A/B 품번을 다시 확인합니다.', '启用前再次核对实际操作员、组装 B 线的 WJ 计划与实物 A/B 料号。'],
  block55: ['원본이 바뀌거나 미이관 스캔이 있거나 검증에 실패하면 중단하고 원래 앱으로 돌아갑니다.', '源记录有变动、有待交接的扫描记录或检查失败时，停止交接并恢复原程序。'],
  installed: ['설치 확인', '安装检查'],
  devices: ['장치', '设备'],
  camera: ['카메라', '相机'],
  barcode: ['바코드 리더', '条码扫描器'],
  scale: ['저울', '称重仪'],
  printer: ['프린터', '打印机'],
  signal: ['신호등', '信号灯'],
  legacy: ['원래 앱', '原程序'],
  shortcut: ['바로가기', '快捷方式'],
  audit_pending: ['결과 전송', '结果上传'],
  check_failed: ['검증 실행', '运行检查'],
  not_checked: ['설치 및 장치', '安装及设备'],
  native_payload: ['설치 확인', '安装检查'],
  shell_payload: ['스테이션 프로그램 설치 확인', '工位程序安装检查'],
  legacy_stopped: ['원래 앱 실행 상태', '原程序运行状态'],
  replacement_stopped: ['새 앱 실행 상태', '新程序运行状态'],
  device_scanner: ['바코드 리더', '条码扫描器'],
  device_scale: ['저울', '称重仪'],
  device_printer: ['프린터', '打印机'],
  device_camera: ['카메라', '相机'],
  device_signal: ['신호등', '信号灯'],
  issuer_source: ['기존 라벨·저울 교정·발급 원장', '原标签、称重校准与发放台账'],
  issuer_policy: ['WJ의 독점 발급 배정', 'WJ 独家发放授权'],
  issuer_import: ['발급 정책 개정과 시작 번호', '发放规则版本与起始编号'],
  issuer_transfer: ['마지막 발급 번호 인계', '最后一个发放编号交接'],
  current_plan: ['WJ 현재 생산계획', 'WJ 当前生产计划'],
  handoff_snapshot: ['스캔 원본과 기록 사본', '扫描源记录与副本'],
  rollback_review: ['되돌리기 전 기록 확인', '恢复前记录核对'],
  jig_trial_pending: ['지그 실물 시험', '治具实物测试'],
  otherCheck: ['전환 확인', '交接检查'],
};

const message = {
  checked: ['상태 확인을 마쳤습니다.', '状态检查完成。', 'green'],
  connected: ['WJ 연결 시험이 성공했습니다.', 'WJ 连接测试成功。', 'green'],
  connected_blocked: ['WJ 연결 시험을 통과했습니다. 전환 전에 빨간 항목을 확인하세요.', '已通过 WJ 连接测试。交接前请检查红色项目。', 'red'],
  connection_failed: ['WJ 연결 시험에 실패했습니다. 네트워크와 토큰을 확인하세요.', 'WJ 连接测试失败。请检查网络和令牌。', 'red'],
  token_invalid: ['복사한 토큰을 다시 붙여 넣으세요.', '请重新粘贴复制的令牌。', 'red'],
  activate_ready: ['활성화 내용을 확인하고 한 번 더 적용을 승인하세요.', '请再次确认是否启用。', 'amber'],
  activated: ['새 앱 활성화 설정을 마쳤습니다.', '已完成新程序的启用设置。', 'green'],
  rolled_back: ['되돌리기 확인을 마쳤습니다.', '恢复检查已完成。', 'green'],
  audit_pending: ['현장 기록을 남겼습니다. WJ 전송 상태를 확인하세요.', '已保存现场记录。请检查 WJ 上传状态。', 'amber'],
  check_blocked: ['빨간 항목을 해결한 뒤 상태를 다시 확인하세요.', '请解决红色项目后重新检查。', 'red'],
  connection_required: ['먼저 WJ 연결 시험을 통과해야 합니다.', '请先通过 WJ 连接测试。', 'red'],
  confirmation_expired: ['확인 시간이 지났습니다. 활성화를 다시 누르세요.', '确认已过期。请重新点击启用。', 'red'],
  action_failed: ['작업에 실패했습니다. 상태 확인을 다시 실행하세요.', '操作失败。请重新运行状态检查。', 'red'],
  app_running: ['실행 중인 앱을 정상 종료한 뒤 다시 확인하세요.', '正常退出运行中的程序后重新检查。', 'red'],
  encryption_unavailable: ['이 PC에서 토큰 암호화에 실패했습니다. 관리자에게 알려 주세요.', '无法在此电脑上加密令牌。请联系管理员。', 'red'],
  new_encryption_required: ['새 연결을 저장할 수 없습니다. 기존 연결을 유지하고 담당자에게 확인해 주세요.', '无法保存新连接。请保留现有连接并联系负责人。', 'red'],
  saved_connection_differ: ['저장된 연결 설정이 서로 다릅니다. 스테이션 등록과 기존 연결을 관리자에게 확인해 주세요.', '已保存的连接设置不一致。请管理员核对工位登记及现有连接。', 'red'],
  existing_connection_required: ['사용할 수 있는 기존 연결이 없습니다. 스테이션 등록과 작업자 계정을 확인하세요.', '没有可用的现有连接。请检查工位登记和操作员账户。', 'red'],
  maintenance_only: ['이 스테이션에서는 상태 확인과 되돌리기를 할 수 있습니다.', '此工位可进行状态检查和恢复操作。', 'amber'],
  invalid_data_root: ['현장 데이터 경로를 확인해야 합니다. 관리자에게 알려 주세요.', '现场数据路径需要核对。请联系管理员。', 'red'],
  credential_roots_missing: ['설치된 앱의 연결 설정 위치를 찾지 못했습니다. 설치 상태를 확인하세요.', '未找到已安装程序的连接设置。请检查安装状态。', 'red'],
  connection_identity_unknown: ['WJ에서 스테이션 정보를 확인하지 못했습니다. 등록 상태를 확인하세요.', '无法从 WJ 确认工位信息。请检查登记状态。', 'red'],
  connection_identity_mismatch: ['WJ에서 확인한 스테이션이 이 PC의 설정과 다릅니다.', 'WJ 返回的工位与此电脑的设置不一致。', 'red'],
  connection_readback_failed: ['암호화한 연결 설정을 다시 읽지 못했습니다. 관리자에게 알려 주세요.', '无法重新读取加密连接设置。请联系管理员。', 'red'],
  transition_state_mismatch: ['전환 상태가 마지막 확인과 다릅니다. 조건을 다시 확인하세요.', '交接状态与上次检查不一致。请重新核对交接条件。', 'red'],
  app_opened: ['앱을 여는 요청을 보냈습니다. 작업 화면을 확인하세요.', '已发送打开程序的请求。请查看操作画面。', 'green'],
  app_open_failed: ['앱을 열지 못했습니다. 다시 시도하거나 관리자에게 알려 주세요.', '无法打开程序。请重试或联系管理员。', 'red'],
  active: ['새 앱을 사용할 수 있도록 활성화했습니다.', '已完成新程序的启用设置。', 'green'],
  inactive: ['상태 확인부터 시작하세요.', '请先检查状态。', ''],
};

const byId = (id) => document.getElementById(id);
const pageNames = ['status', 'connection', 'transition', 'activation', 'rollback'];
const transitionChecks = new Set(['issuer_source', 'issuer_policy', 'issuer_import', 'issuer_transfer', 'current_plan', 'handoff_snapshot']);
const navigation = document.querySelectorAll('[data-step]');
const nonce = document.querySelector('meta[name="wj-wizard"]').content;
const tokenInput = byId('token');
let language = 'ko';
let state = null;
let page = 'status';
let busy = false;
let challenge = null;
let requestError = false;
let transitionChecked = false;
let showNewToken = false;

function phrase(key) {
  return copy[key][language === 'zh' ? 1 : 0];
}

function localized(value) {
  return value && value[language === 'zh' ? 1 : 0];
}

function safeText(value, allowed) {
  return typeof value === 'string' && allowed.test(value) ? value : '';
}

function statusOkay() {
  return state && !state.blocked && state.checks.length > 0 &&
    state.checks.every((item) => item.level === 'green' || item.level === 'amber');
}

function needsTransition() {
  return state && !maintenance() && (state.profile === 'imm11' || state.profile === '55');
}

function maintenance() {
  return state?.maintenance_only === true;
}

function canReuse() {
  return state?.can_reuse_connection === true;
}

function canEnterToken() {
  return state?.new_connection_encryption !== 'unsupported';
}

function canRollback() {
  return state && (state.can_rollback ?? state.active);
}

function enabled(step) {
  if (step === 'status') return true;
  if (!state) return false;
  if (step === 'rollback') return canRollback() || state.can_start === 'legacy' || state.legacy_ready === true;
  if (maintenance()) return false;
  if (step === 'activation' && state.active) return true;
  if (!statusOkay()) return false;
  if (step === 'connection') return true;
  if (step === 'transition' && !needsTransition()) return false;
  if (step === 'activation' && needsTransition() && !transitionChecked) return false;
  return state.connection === 'connected';
}

function go(step) {
  if (!enabled(step) || busy) return;
  if (step !== 'activation') challenge = null;
  if (step !== 'connection') {
    tokenInput.value = '';
    showNewToken = false;
  }
  page = step;
  render();
  byId(`${step}-title`).focus();
}

function appendConditions(list, keys) {
  list.replaceChildren(...keys.map((key) => {
    const row = document.createElement('li');
    row.textContent = phrase(key);
    return row;
  }));
}

function appendChecks(list, checks) {
  list.replaceChildren(...checks.map((check) => {
    const {code} = check;
    const level = ['green', 'amber', 'red'].includes(check.level) ? check.level : 'red';
    const line = document.createElement('li');
    const head = document.createElement('div');
    const name = document.createElement('strong');
    const badge = document.createElement('span');
    const detail = document.createElement('p');
    const version = ['installed', 'native_payload', 'shell_payload'].includes(code) &&
      safeText(check.version || check.detail, /^v?\d+(?:\.\d+){1,3}[a-z]?(?:\s*[/·,]\s*v?\d+(?:\.\d+){1,3}[a-z]?)*$/i);
    const reason = localized(checkReasons[check.detail]) || localized(
      level === 'green' ? passedReasons[code] : checkReasons[code]
    );
    head.className = 'check-head';
    name.textContent = phrase(Object.hasOwn(copy, code) ? code : 'otherCheck');
    badge.className = 'badge';
    badge.dataset.level = level;
    badge.textContent = phrase(level);
    detail.textContent = version ? `${phrase('installVersion')} ${version}` : reason || phrase(`${level}Reason`);
    head.append(name, badge);
    line.append(head, detail);
    return line;
  }));
}

const storageCopy = {
  legacy: ['기존 설정', '原有设置', 'green', '이 PC에서 기존 연결을 읽을 수 있습니다.', '本机可读取已有连接。'],
  encrypted: ['저장됨', '已保存', 'green', '연결 정보는 이 작업자 계정에만 저장됨', '连接信息仅保存在本操作员账户'],
  missing: ['미등록', '未登记', 'amber', '저장된 연결을 찾지 못했습니다.', '未找到已保存的连接。'],
  unreadable: ['읽기 실패', '读取失败', 'red', '원래 작업자 계정과 파일 접근 권한을 확인하세요.', '请核对原操作员账户和文件访问权限。'],
  mismatch: ['불일치', '不一致', 'red', '저장된 서버 또는 스테이션 정보를 확인하세요.', '请核对已保存的服务器或工位信息。'],
};

function renderStorage() {
  const rows = Array.isArray(state?.connection_storage) ? state.connection_storage : [];
  const items = [];
  for (const row of rows) {
    if (!row || !Object.hasOwn(storageCopy, row.state)) continue;
    const id = safeText(row.station_id, /^[A-Za-z0-9._-]{1,100}$/);
    if (!id || !['primary', 'companion'].includes(row.role)) continue;
    const [ko, zh, level, helpKo, helpZh] = storageCopy[row.state];
    const item = document.createElement('li');
    const head = document.createElement('div');
    head.className = 'check-head';
    const name = document.createElement('strong');
    name.textContent = `${phrase(row.role === 'primary' ? 'primaryConnection' : 'companionConnection')} · ${id}`;
    const badge = document.createElement('span');
    badge.className = 'badge';
    badge.dataset.level = level;
    badge.textContent = localized([ko, zh]);
    head.append(name, badge);
    const detail = document.createElement('p');
    detail.textContent = localized([helpKo, helpZh]);
    item.append(head, detail);
    items.push(item);
  }
  byId('storage-rows').replaceChildren(...items);
  byId('stored-connections').hidden = !(page === 'connection' || page === 'status' && items.length);
}

const checkReasons = {
  not_checked: ['상태 다시 확인을 눌러 설치와 장치를 검사하세요.', '请点击重新检查，检查安装和设备。'],
  check_failed: ['설치 파일이나 장치 확인을 완료하지 못했습니다.', '安装或设备检查未完成。'],
  audit_pending: ['WJ 결과 전송을 다시 확인하세요.', '请重新确认 WJ 结果上传。'],
  native_payload: ['현장 앱 설치와 바로가기를 확인하세요.', '请检查现场程序及其快捷方式。'],
  shell_payload: ['스테이션 프로그램과 브라우저 설치를 확인하세요.', '请检查工位程序和浏览器的安装。'],
  legacy_stopped: ['원래 앱을 정상 종료한 뒤 다시 확인하세요.', '正常退出原程序后重新检查。'],
  replacement_stopped: ['새 앱을 종료한 뒤 다시 확인하세요.', '退出新程序后重新检查。'],
  device_scanner: ['바코드 리더 연결과 실물 리딩을 확인하세요.', '请检查扫描器连接，并用实物试扫。'],
  device_scale: ['저울 연결과 표준 분동을 확인하세요.', '请检查称重仪连接，并用标准砝码核对。'],
  device_printer: ['프린터 연결과 미완료 인쇄를 확인하세요.', '请检查打印机连接与未完成的打印任务。'],
  device_camera: ['카메라 연결과 실제 영상을 확인하세요.', '请检查相机连接和实际画面。'],
  device_signal: ['신호등 연결과 점등을 확인하세요.', '请检查信号灯连接与亮灯状态。'],
  issuer_source: ['승인 라벨, 교정, 마지막 발급 원장을 모두 확인하세요.', '请核对已批准标签、校准和最后一次发放记录。'],
  issuer_policy: ['WJ에 승인 품번의 독점 발급 배정이 등록됐는지 확인하세요.', '请确认 WJ 已登记批准料号的独家发放授权。'],
  issuer_import: ['새 앱의 WJ 정책 개정과 시작 번호 확인을 마쳐야 합니다.', '请先核对新程序中的 WJ 规则版本与起始编号。'],
  issuer_transfer: ['오너가 실제 마지막 발급 번호를 확인해야 합니다.', '负责人须确认实际最后一个发放编号。'],
  current_plan: ['WJ 현재 계획의 라인과 품번이 승인된 생산과 일치해야 합니다.', 'WJ 当前计划的产线与料号须与已批准的生产一致。'],
  handoff_snapshot: ['원본 종료 후 원본 해시, 기록 사본과 미이관 스캔을 다시 확인하세요.', '退出原程序后重新核对源记录哈希、副本和待交接的扫描记录。'],
  rollback_review: ['원래 앱을 시작하기 전에 새 기록과 발급 번호를 대조해야 합니다.', '启动原程序前，须核对新记录和已发放编号。'],
  jig_trial_pending: ['현장에서 카메라, 점등, 검사 사이클 시험을 마쳐야 합니다.', '请先完成现场相机、信号灯和检测节拍测试。'],
};

const passedReasons = {
  legacy_stopped: ['원래 앱이 종료되어 있습니다.', '原程序已退出。'],
  replacement_stopped: ['새 앱이 종료되어 있습니다.', '新程序已退出。'],
};

function render() {
  document.documentElement.lang = language === 'zh' ? 'zh-CN' : 'ko';
  document.querySelectorAll('[data-copy]').forEach((node) => { node.textContent = phrase(node.dataset.copy); });
  byId('steps').setAttribute('aria-label', phrase('steps'));
  for (const choice of ['ko', 'zh']) {
    byId(choice).setAttribute('aria-pressed', String(choice === language));
    byId(choice).disabled = busy || !state;
  }

  byId('station').textContent = (state && safeText(state.station_id, /^[A-Za-z0-9._-]{1,100}$/)) || '—';
  byId('server').textContent = (state && safeText(state.server, /^https?:\/\/[\w.:[\]-]+\/?$/i)) || '—';
  const notice = byId('notice');
  let result = state && state.last_result;
  if (result === 'checked' && !statusOkay()) result = 'check_blocked';
  if (result === 'connected' && !statusOkay()) result = 'connected_blocked';
  let entry = null;
  if (result) {
    entry = Object.hasOwn(message, result) ? message[result] : message.action_failed;
    if (Object.hasOwn(checkReasons, result)) entry = [...checkReasons[result], 'red'];
  }
  notice.hidden = Boolean(state && !requestError && !busy && !entry);
  notice.textContent = requestError ? phrase('unavailable') : busy ? phrase('working') : localized(entry) || phrase(state ? 'statusIntro' : 'loading');
  notice.dataset.tone = requestError ? 'red' : busy || !entry ? '' : entry[2];

  for (const name of pageNames) byId(name).hidden = name !== page;
  navigation.forEach((button) => {
    const step = button.dataset.step;
    button.closest('li').hidden = (maintenance() && !['status', 'rollback'].includes(step)) ||
      (step === 'transition' && !needsTransition());
    button.disabled = busy || !enabled(step);
    if (step === page) button.setAttribute('aria-current', 'step');
    else button.removeAttribute('aria-current');
  });
  const checks = state ? state.checks : [];
  appendChecks(byId('checks'), checks);
  renderStorage();
  if (needsTransition()) {
    const weigh = state.profile === 'imm11';
    byId('transition-intro').textContent = phrase(weigh ? 'transition11' : 'transition55');
    appendConditions(byId('transition-conditions'), weigh ? ['legacy11', 'bounds11', 'pending11', 'semi11', 'firstLabel11'] : ['legacy55', 'source55', 'block55']);
    appendChecks(byId('transition-checks'), checks.filter((check) => check.level === 'red' || transitionChecks.has(check.code)));
  }

  byId('activation-intro').textContent = phrase(state && state.active ? 'active' : 'inactive');
  byId('activation-complete').textContent = phrase(state?.legacy_ready ? 'legacyRestored' : 'activationComplete');
  byId('activation-complete').hidden = !state?.active && !state?.legacy_ready;
  let rollbackIntro = phrase(canRollback() ? 'rollbackIntro' : 'noRollback');
  if (state?.legacy_ready) {
    const app = state.legacy_app_name;
    rollbackIntro = maintenance()
      ? (app ? phrase('manualLegacyReady').replace('{app}', app) : phrase('unknownApp'))
      : [phrase('legacyRestored'), app].filter(Boolean).join(' · ');
  }
  byId('rollback-intro').textContent = rollbackIntro;
  byId('verify').disabled = busy;
  byId('verify').textContent = phrase(checks.some(({code}) => code === 'not_checked') ? 'status' : 'verify');
  byId('to-connect').disabled = busy || !enabled('connection');
  byId('to-connect').hidden = maintenance();
  byId('connect-intro').textContent = phrase(canReuse() ? 'savedConnection' : canEnterToken() ? 'newConnection' : 'noReadableConnection');
  byId('new-encryption-unavailable').hidden = canEnterToken();
  byId('saved-actions').hidden = !canReuse();
  byId('connect-saved').disabled = busy || !enabled('connection');
  byId('show-token').disabled = busy || !enabled('connection');
  byId('show-token').hidden = !canEnterToken();
  byId('show-token').setAttribute('aria-expanded', String(showNewToken));
  byId('show-token').textContent = phrase(showNewToken ? 'hideNewToken' : 'showNewToken');
  byId('connect-form').hidden = !canEnterToken() || (canReuse() && !showNewToken);
  byId('connect').disabled = busy || !enabled('connection');
  tokenInput.disabled = busy || !enabled('connection');
  byId('to-ready').disabled = busy || !enabled(needsTransition() ? 'transition' : 'activation');
  byId('check-transition').disabled = busy || !state;
  byId('to-activate').disabled = busy || !enabled('activation');
  byId('activate').disabled = busy || !enabled('activation') || state.active;
  byId('activate').hidden = Boolean(state && state.active);
  byId('activate').textContent = phrase(challenge ? 'confirmEnable' : 'activation');
  byId('confirmation-text').hidden = !challenge;
  byId('cancel-activation').hidden = !challenge;
  byId('cancel-activation').disabled = busy;
  byId('rollback-button').disabled = busy || !canRollback();
  byId('rollback-button').hidden = !canRollback() && !state?.legacy_ready;
  for (const type of ['new', 'legacy']) {
    const button = byId(`start-${type}`);
    button.hidden = !state || state.can_start !== type;
    button.disabled = busy;
  }
}

async function request(action, fields = {}) {
  if (busy) return false;
  busy = true;
  requestError = false;
  render();
  try {
    const options = {cache: 'no-store', credentials: 'same-origin', headers: {'X-WJ-Wizard': nonce}};
    if (action) {
      options.method = 'POST';
      options.headers['Content-Type'] = 'application/json';
      options.body = JSON.stringify({action, ...fields});
    }
    const response = await fetch(action ? '/api/action' : '/api/state', options);
    const data = await response.json();
    if (!data.state || !Array.isArray(data.state.checks)) throw new Error('state unavailable');
    state = data.state;
    language = state.language === 'zh' ? 'zh' : 'ko';
    if (maintenance() && !['status', 'rollback'].includes(page)) {
      page = 'status';
      challenge = null;
      showNewToken = false;
      tokenInput.value = '';
    }
    if (action === 'check') transitionChecked = page === 'transition' && data.ok && statusOkay();
    const testingConnection = action === 'connect' || action === 'connect_saved';
    if (testingConnection || !statusOkay()) transitionChecked = false;
    if (testingConnection && data.ok && !statusOkay()) page = 'status';
    if (action === 'prepare_activate') challenge = data.ok && state.challenge;
    if (action === 'activate') challenge = null;
    if (action === 'rollback' && data.ok && !enabled('rollback')) page = 'status';
    return data.ok;
  } catch {
    requestError = true;
    challenge = null;
    return false;
  } finally {
    busy = false;
    render();
  }
}

navigation.forEach((button) => button.addEventListener('click', () => go(button.dataset.step)));
for (const choice of ['ko', 'zh']) {
  byId(choice).addEventListener('click', () => request('language', {language: choice}));
}
byId('verify').addEventListener('click', () => request('check'));
byId('to-connect').addEventListener('click', () => go('connection'));
byId('to-ready').addEventListener('click', () => go(needsTransition() ? 'transition' : 'activation'));
byId('check-transition').addEventListener('click', () => request('check'));
byId('to-activate').addEventListener('click', () => go('activation'));
byId('connect-saved').addEventListener('click', async () => {
  if (busy || !canReuse() || !enabled('connection')) return;
  tokenInput.value = '';
  const ok = await request('connect_saved');
  if (page === 'status') byId('status-title').focus();
  else if (ok) byId('to-ready').focus();
});
byId('show-token').addEventListener('click', () => {
  if (busy || !canEnterToken() || !canReuse() || !enabled('connection')) return;
  showNewToken = !showNewToken;
  tokenInput.value = '';
  render();
  if (showNewToken) tokenInput.focus();
});
byId('connect-form').addEventListener('submit', async (event) => {
  event.preventDefault();
  if (busy || !enabled('connection') || byId('connect-form').hidden) return;
  const token = tokenInput.value.trim();
  tokenInput.value = '';
  const ok = await request('connect', {token});
  if (page === 'status') byId('status-title').focus();
  else byId(ok ? 'to-ready' : 'token').focus();
});
byId('activate').addEventListener('click', async () => {
  if (challenge) await request('activate', {confirm: challenge});
  else if (await request('prepare_activate')) byId('confirmation-text').focus();
});
byId('cancel-activation').addEventListener('click', () => {
  challenge = null;
  render();
  byId('activate').focus();
});
const rollbackDialog = byId('rollback-confirm');
byId('rollback-button').addEventListener('click', () => {
  if (canRollback() && !busy) {
    rollbackDialog.showModal();
    byId('rollback-no').focus();
  }
});
byId('rollback-no').addEventListener('click', () => rollbackDialog.close());
byId('rollback-yes').addEventListener('click', async () => {
  rollbackDialog.close();
  if (canRollback() && await request('rollback')) byId(`${page}-title`).focus();
});
byId('start-new').addEventListener('click', () => request('launch'));
byId('start-legacy').addEventListener('click', () => request('launch'));
window.addEventListener('pagehide', () => { tokenInput.value = ''; });
request();
