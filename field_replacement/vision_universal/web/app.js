"use strict";

const COPY = {
  field: ["현장 PC", "现场电脑"], fieldConfirmation: ["이름은 작업 확인용으로 기록됩니다. 계정 인증 정보가 아닙니다.", "姓名用于现场操作确认，不作为账号认证信息。"],
  confirmedName: ["확인자 이름", "确认人姓名"], pcName: ["현장 PC", "现场电脑"], fieldCriteria: ["불량 검출 100% · 양품 오판 0건 · 촬영 무효 시 재촬영 · p95 20 ms 이하", "不良检出 100% · 良品误判 0 件 · 无效图像重拍 · p95 不超过 20 ms"],
  barcodeCurrent: ["바코드 현재 품번", "扫码当前料号"], reportingPart: ["WJ 품번", "WJ 料号"], wjMatch: ["WJ 품번 일치", "WJ 料号一致"],
  wjMismatch: ["WJ 품번과 다릅니다. 확인하세요.", "与 WJ 料号不一致，请确认。"], acknowledge: ["확인", "确认"],
  wjUnavailable: ["WJ 확인 불가", "无法核对 WJ 料号"], noBarcode: ["바코드 앱에서 품번을 선택해 주세요.", "请在扫码程序中选择料号。"],
  planTitle: ["WJ 현재 계획", "WJ 当前计划"], processStation: ["연결 공정·설비", "关联工序和设备"],
  injection: ["사출", "注塑"], assembly: ["조립", "装配"], machine: ["호기", "号机"], line: ["라인", "产线"],
  noInspection: ["등록된 검사 없음", "暂无已登记检测"],
  planAmbiguous: ["현재 계획에서 검사할 부품을 확정할 수 없습니다.", "无法从当前计划确定要检测的部件。"],
  planPending: ["품번과 레시피의 연결을 확인해 주세요.", "请确认料号与配方的绑定。"],
  newPlanPart: ["새 품번 감지 – 기존 레시피를 적용할까요?", "发现新料号，是否应用现有配方？"],
  recordPlanModel: ["현재 WJ 모델과 레시피의 연결을 기록할까요?", "是否记录当前 WJ 型号与配方的绑定？"],
  linkPart: ["품번 연결 확인", "确认料号绑定"], slotForPart: ["이 품번을 촬영하는 카메라·측", "拍摄此料号的相机与侧别"],
  planChanged: ["계획이 바뀌었거나 측을 선택하지 않았습니다. 현재 계획을 확인해 주세요.", "计划已变更或未选择侧别，请检查当前计划。"],
  planAlreadyLinked: ["이미 다른 레시피에 연결되었습니다. 적용 이력을 확인해 주세요.", "已绑定到其他配方，请查阅应用记录。"],
  plan_part_link: ["WJ 품번 연결", "WJ 料号绑定"],
  noBarcodeRecipe: ["바코드 품번의 적용 레시피가 없습니다.", "当前扫码料号没有生效配方。"],
  model_unverified: ["형상 확인 필요", "请确认型号外形"], shapeHeld: ["영상 형상을 확인하지 못했습니다. 판정을 보류합니다.", "无法确认图像外形，检测判定暂停。"],
  shapeMismatch: ["영상 형상이 바코드 레시피와 다릅니다. 판정을 보류합니다.", "图像外形与扫码配方不符，检测判定暂停。"],
  shadowHelp: ["저장 사진으로만 시험합니다. 카메라와 PLC 출력은 꺼져 있습니다.", "仅用保存图像试检。相机和 PLC 输出已关闭。"],
  picpathTitle: ["업체 원본", "原检验程序原图"], loadPicpath: ["업체 원본 불러오기", "读取原检验程序原图"],
  noPicpath: ["읽을 수 있는 최근 원본이 없습니다.", "没有可读取的近期原图。"], picpathOrFile: ["업체 원본 또는 저장 파일 하나를 선택해 주세요.", "请选择一张原检验程序原图或本地文件。"],
  localeSaveError: ["이 PC에 표시 언어를 저장하지 못했습니다.", "未能在此电脑上保存显示语言。"],
  compareLogUnavailable: ["WJ 대조 이력을 기록할 수 없습니다.", "无法记录 WJ 核对历史。"],
  workflowTitle: ["레시피 등록", "配方登记"], operatorTitle: ["작업자 검사", "操作员检测"],
  loginTitle: ["사내 비전 검사", "厂内视觉检测"], loginIntro: ["배정된 사내 계정으로 로그인합니다.", "请使用已分配的厂内账号登录。"],
  username: ["계정", "账号"], password: ["비밀번호", "密码"], signin: ["로그인", "登录"], signout: ["로그아웃", "退出"],
  loading: ["불러오는 중", "正在加载"], idle: ["검사 대기", "等待检测"], done: ["저장했습니다.", "已保存。"],
  saved: ["저장 완료", "保存完成"], next: ["다음 단계", "下一步"], close: ["닫기", "关闭"], retry: ["다시 시도", "重试"],
  model: ["모델", "型号"], part: ["부품", "部件"], revision: ["버전", "版本"], slot: ["카메라", "相机"], side: ["측", "侧"], reason: ["사유", "原因"],
  active: ["적용 중", "生效中"], details: ["상세 결과", "详细结果"], none: ["기록 없음", "无记录"], choose: ["선택", "请选择"],
  register: ["모델 등록", "型号登记"], plan: ["샘플 계획", "样本计划"], samples: ["샘플 투입", "导入样本"], regions: ["검사 부위 지정", "设置检测区域"],
  teach: ["기준 제안", "阈值建议"], blind: ["블라인드 검증", "盲测验证"], approve: ["승인", "批准"], apply: ["버전 적용", "版本应用"],
  registerHelp: ["모델과 부품, 카메라별 검사 항목을 등록합니다.", "登记型号、部件以及各相机的检测项目。"],
  planHelp: ["카메라와 불량 유형별로 기준용·블라인드용 목표를 확인합니다.", "查看各相机和缺陷类型的标定与盲测目标。"],
  samplesHelp: ["저장된 이미지를 가져오고 품질에서 확인한 실제 상태와 실물 ID를 기록합니다.", "导入已保存的图片，记录质量人员确认的真实状态与实物编号。"],
  regionsHelp: ["기준 사진의 앵커와 검사 영역을 지정합니다. 검사 영역은 앵커에 대한 상대 좌표로 저장됩니다.", "在基准图片上设置锚点和检测区域。检测区域按相对锚点的坐标保存。"],
  teachHelp: ["기준용 샘플의 점수 분포를 보고 제안 임계값을 검토합니다.", "查看标定样本的分数分布并审核建议阈值。"],
  blindHelp: ["분리된 블라인드 표본으로 판정과 처리 시간을 검증합니다.", "用独立的盲测样本验证判定结果与处理耗时。"],
  approveHelp: ["검증을 통과한 레시피 버전을 품질 담당자가 승인합니다.", "质量负责人批准已通过验证的配方版本。"],
  fieldApproveHelp: ["블라인드 검증을 통과한 버전을 현장 PC에서 승인할 수 있습니다.", "现场电脑可批准已通过盲测验证的版本。"],
  applyHelp: ["승인된 버전을 적용하거나 이전 승인 버전으로 되돌립니다.", "应用已批准的版本，或回退到已批准的旧版本。"],
  operatorHelp: ["현재 적용된 레시피로 저장 이미지의 판정을 확인합니다.", "使用当前生效的配方检测已保存的图片。"],
  modelPart: ["모델 · 부품", "型号 · 部件"], codes: ["코드", "代码"],
  comparison: ["회귀 비교용 레시피", "回归对比配方"], comparisonOnly: ["읽기 전용 · 작업자 검사에 적용되지 않음", "只读 · 不用于操作员检测"],
  newRecipe: ["새 레시피", "新建配方"], newVersion: ["새 버전으로 복제", "复制为新版本"], copyReason: ["버전 변경 사유", "版本变更原因"],
  modelKoName: ["모델 한국어 이름", "型号韩文名称"], modelZhName: ["모델 중국어 이름", "型号中文名称"],
  partKoName: ["부품 한국어 이름", "部件韩文名称"], partZhName: ["부품 중국어 이름", "部件中文名称"],
  modelCode: ["모델 코드", "型号代码"], partCode: ["부품 코드", "部件代码"], koName: ["한국어 이름", "韩文名称"], zhName: ["중국어 이름", "中文名称"],
  newModel: ["모델 추가", "添加型号"], addSlot: ["카메라 추가", "添加相机"], addItem: ["항목 추가", "添加检测项"], remove: ["제거", "移除"],
  slotId: ["카메라 슬롯", "相机槽位"], width: ["기준 폭", "基准宽度"], height: ["기준 높이", "基准高度"], itemId: ["항목 코드", "项目代码"],
  inspectionType: ["검사 유형", "检测类型"], criteria: ["검사 기준 / 근거", "检测标准 / 依据"], critical: ["필수", "必检"],
  capture: ["촬영 유효성", "拍摄有效性"], presence: ["부착 여부", "装配有无"], shape: ["형상 구분", "形状识别"], direction: ["방향", "方向"],
  framing: ["촬영 유효성", "拍摄有效性"], expectedClass: ["기대 형상 코드", "预期形状代码"], partNumbers: ["품번 연결", "料号绑定"],
  partNumber: ["품번", "料号"], addBinding: ["품번 추가", "添加料号"], criteriaTitle: ["검증 합격 조건", "验证通过条件"],
  measuredRecall: ["불량 검출률", "缺陷检出率"], measuredRejects: ["양품 오판", "良品误判"], expectedOutcome: ["기대 판정", "预期判定"],
  recall: ["불량 최소 검출률", "最低缺陷检出率"], rejects: ["양품 오판 허용 건수", "允许良品误判数"], retakeRequired: ["촬영 무효 재촬영 필수", "无效拍摄须重拍"],
  p95: ["처리 p95 (ms)", "检测 p95 (ms)"], missedRetakes: ["재촬영 누락", "漏判重拍"], saveRecipe: ["모델·부품 등록", "登记型号与部件"], selectExisting: ["등록된 모델·부품", "已登记型号与部件"],
  noModel: ["모델과 부품을 먼저 등록해 주세요.", "请先登记型号与部件。"], generate: ["샘플 계획 생성", "生成样本计划"],
  case: ["시험 구분", "试验情况"], calibration: ["기준용", "标定"], evaluation: ["블라인드용", "盲测"], target: ["목표", "目标"], current: ["현재", "已录入"],
  lot: ["로트", "批次"], shift: ["교대", "班次"],
  specimen: ["실물 ID", "实物编号"], sampleId: ["샘플 ID", "样本编号"], evidenceSource: ["원본 / 상태 확인 근거", "原图 / 状态确认依据"],
  file: ["저장 이미지", "已保存图片"], chooseFile: ["파일 선택", "选择文件"], noFile: ["선택한 파일 없음", "未选择文件"], elapsed: ["처리 시간", "处理耗时"], addSample: ["샘플 저장", "保存样本"], planFirst: ["먼저 샘플 계획을 생성해 주세요.", "请先生成样本计划。"],
  specimenHelp: ["같은 부품을 재촬영할 때 동일한 실물 ID를 사용합니다.", "重复拍摄同一个部件时，请使用相同的实物编号。"],
  teachingSample: ["기준 사진", "基准图片"], region: ["그릴 영역", "绘制区域"], anchor: ["앵커", "锚点"], search: ["앵커 탐색 범위", "锚点搜索范围"],
  fixed: ["고정 위치", "固定位置"], translation: ["앵커 이동 보정", "锚点平移补偿"], alignment: ["위치 보정", "位置补偿"],
  addAnchor: ["앵커 추가", "添加锚点"], useAnchor: ["기준 앵커", "基准锚点"], drag: ["사진에 사각형을 그리거나 아래 좌표를 입력합니다.", "在图片上绘制矩形，或在下方输入坐标。"],
  saveRegions: ["영역 저장", "保存区域"], applyCoords: ["좌표 반영", "应用坐标"], coordinates: ["좌표 (x · y · 폭 · 높이)", "坐标（x · y · 宽 · 高）"],
  sampleFirst: ["먼저 기준용 양품을 가져오세요.", "请先导入标定良品。"],
  imageUnavailable: ["기준 사진을 불러올 수 없습니다.", "无法加载基准图片。"], propose: ["기준 제안 실행", "生成阈值建议"],
  generateBlind: ["블라인드 검증 실행", "开始盲测验证"], pass: ["통과", "通过"], fail: ["미통과", "未通过"], insufficient: ["근거 부족", "依据不足"],
  distributions: ["점수 분포", "分数分布"], threshold: ["제안 임계값", "建议阈值"], trainFirst: ["기준 제안부터 진행해 주세요.", "请先生成阈值建议。"],
  outcome: ["판정", "判定"], approvedOnly: ["품질 담당자 계정으로 승인합니다.", "请使用质量负责人的账号批准。"], approveVersion: ["이 버전 승인", "批准此版本"],
  applyVersion: ["이 버전 적용", "应用此版本"], rollback: ["이전 승인 버전으로 되돌리기", "回退至已批准的版本"], history: ["변경 이력", "变更历史"],
  actor: ["담당자", "人员"], at: ["시각", "时间"], action: ["작업", "操作"], waiting: ["대기", "待处理"],
  noActive: ["적용된 레시피를 먼저 선택해 주세요.", "请先选择已应用的配方。"], run: ["검사 실행", "开始检测"], feedback: ["불일치 제보", "提交不一致反馈"],
  feedbackHelp: ["품질 확인이 필요한 판정에 사유를 남깁니다.", "为需要质量确认的判定记录原因。"], send: ["제보 기록", "保存反馈"],
  OK: ["OK", "OK"], NG: ["NG", "NG"], retake: ["재촬영", "重新拍摄"], undetermined: ["판단 보류", "待确认"], model_mismatch: ["모델 불일치", "型号不一致"],
  not_inspected: ["미검사", "未检测"], isolation: ["오프라인 작업", "离线作业"], operator: ["작업자", "操作员"], engineer: ["엔지니어", "工程师"], quality: ["품질", "质量负责人"],
  draft: ["작성 중", "草稿"], planned: ["계획 완료", "已规划"], collecting: ["수집 중", "收集中"], defined: ["영역 지정 완료", "区域已设置"],
  taught: ["기준 제안 완료", "阈值建议完成"], validated: ["검증 완료", "已验证"], approved: ["승인됨", "已批准"],
  good: ["양품", "良品"], valid: ["유효 촬영", "有效拍摄"], invalid: ["촬영 무효", "无效拍摄"], defect: ["의도 불량", "预设缺陷"],
  copied: ["새 버전을 만들었습니다.", "已创建新版本。"], readonly: ["승인된 버전의 변경은 새 버전에서 시작합니다.", "修改已批准的配方时，请先创建新版本。"],
};
const steps = ["register", "plan", "samples", "regions", "teach", "blind", "approve", "apply"];
let lang = "ko";
let user = null;
let data = null;
let selected = { model_id: "", part_id: "", version: "" };
let view = "register";
let draft = null;
let editor = null;
let decision = null;
let pending = false;
let editingSelection = { ...selected };
let station = null;
let originalImages = [];
let localeWrites = Promise.resolve();
let ready = false;

const $ = (selector, root = document) => root.querySelector(selector);
const tr = (key) => COPY[key]?.[lang === "ko" ? 0 : 1] || key;
const paired = (key) => COPY[key]?.[lang === "ko" ? 1 : 0] || "";
const h = (value) => String(value ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
const modelKey = (row) => String(row.model_id) + "/" + String(row.part_id);
const localized = (labels, fallback) => labels?.[lang] || labels?.ko || fallback || "";
const name = (row) => (localized(row.labels, row.model_id) + " " + localized(row.part_labels, row.part_id)).trim();
const clone = (value) => JSON.parse(JSON.stringify(value));
const number = (value, digits = 2) => typeof value === "number" ? value.toFixed(digits) : "—";
const itemLabel = (item) => localized(item?.labels, item?.id);
const statusPill = (status) => '<span class="pill ' + (["OK","approved","active","pass"].includes(status) ? "safe" : ["NG","fail"].includes(status) ? "danger" : ["retake","undetermined"].includes(status) ? "warning" : "") + '">' + h(tr(status || "waiting")) + "</span>";
const input = (label, field, value = "", attrs = "") => '<label><span>' + h(tr(label)) + '</span><input name="' + h(field) + '" value="' + h(value) + '" ' + attrs + "></label>";
const select = (label, field, options, current = "") => '<label><span>' + h(tr(label)) + '</span><select name="' + h(field) + '">' + options.map(([key, title]) => '<option value="' + h(key) + '"' + (String(key) === String(current) ? " selected" : "") + ">" + h(title) + "</option>").join("") + "</select></label>";
const button = (label, id, style = "primary", options = "") => '<button class="' + style + '" id="' + id + '" ' + options + ' type="button">' + h(tr(label)) + "</button>";
const fileInput = (required = true) => '<label><span>' + h(tr("file")) + '</span><span class="pick-file"><span class="pick-button">' +
  h(tr("chooseFile")) + '</span><span class="file-name" data-file-name>' + h(tr("noFile")) +
  '</span><input type="file" name="image" aria-label="' + h(tr("file")) + '" accept=".bmp,.png,.jpg,.jpeg"' + (required ? " required" : "") + '></span></label>';
const table = (headers, body) => '<div class="table-scroll"><table><thead><tr>' + headers.map((x) => "<th>" + h(tr(x)) + "</th>").join("") + "</tr></thead><tbody>" +
  (body || '<tr><td class="muted" colspan="' + headers.length + '">' + h(tr("none")) + "</td></tr>") + "</tbody></table></div>";
const card = (title, body, classes = "") => '<section class="card ' + classes + '">' + (title ? "<h2>" + h(tr(title)) + "</h2>" : "") + body + "</section>";
const asRow = (values) => "<tr>" + values.map((value) => "<td>" + value + "</td>").join("") + "</tr>";
const formData = (form) => Object.fromEntries(new FormData(form));
const versionData = () => ({ model_id: selected.model_id, part_id: selected.part_id, version: Number(selected.version) });
const inHouse = () => user && user.role !== "operator";
const isQuality = () => user?.role === "quality";
const inField = () => user?.role === "field";
const canApprove = () => isQuality() || inField();
const editable = () => inHouse() && !["approved","active","archived"].includes(String(data?.revision?.status));
const recipeData = () => data?.revision?.recipe || null;

function localizeShell() {
  document.documentElement.lang = lang;
  document.body.classList.toggle("operator-view", Boolean(user) && view === "operator");
  document.title = tr("loginTitle") + " · " + paired("loginTitle");
  for (const node of document.querySelectorAll("[data-text]")) node.textContent = tr(node.dataset.text);
  for (const node of document.querySelectorAll("[data-language]")) node.setAttribute("aria-pressed", String(node.dataset.language === lang));
  $("#actor").textContent = user ? (inField() ? user.pc_name : user.actor) + " · " + tr(user.role) : "";
  $("#signout").hidden = !user || inField();
  $("#signin-screen").hidden = !ready || !!user;
  $("#workbench").hidden = !user;
  $("#sidebar").hidden = !inHouse();
}

function notify(message, error = false) {
  const element = $("#notice");
  element.textContent = message;
  element.hidden = !message;
  element.dataset.error = String(error);
}

async function api(path, payload) {
  const response = await fetch(path, { credentials: "same-origin", ...(payload === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(payload),
  }) });
  const body = await response.json();
  if (!response.ok) {
    if (response.status === 401 && path !== "/api/login") {
      user = null;
      localizeShell();
    }
    const messages = {
      "Sign in with a local account": ["현장 계정으로 로그인해 주세요.", "请使用本地账号登录。"],
      "Invalid local account or password": ["계정이나 비밀번호가 맞지 않습니다.", "账号或密码不正确。"],
      "This operation requires a different role": ["이 계정에는 해당 권한이 없습니다.", "此账号无此权限。"],
      "Enter the operator name in 1–64 characters": ["확인자 이름을 1~64자로 입력해 주세요.", "请输入 1 至 64 个字符的确认人姓名。"],
      "Record a reason in 1–300 characters": ["사유를 1~300자로 입력해 주세요.", "请输入 1 至 300 个字符的原因。"],
      "Field recipes must use the fixed acceptance criteria": ["현장 레시피의 합격 기준은 고정입니다.", "现场配方必须使用固定的合格标准。"],
      "Draft changed during computation. Refresh and try again.": ["계산 중 초안이 바뀌었습니다. 새로고침 후 다시 실행하세요.", "计算过程中草稿已变更，请刷新后重试。"],
      "This recipe has not passed blind validation": ["블라인드 검증을 통과해야 승인할 수 있습니다.", "须通过盲测验证后才能批准。"],
      "Only intact approved recipes can be applied": ["검증·승인된 레시피만 적용할 수 있습니다.", "仅能应用已验证且获准的配方。"],
      "Choose an earlier approved version": ["승인된 이전 버전을 선택해 주세요.", "请选择之前已获准的版本。"],
      "No active recipe for the current barcode": COPY.noBarcodeRecipe,
      "No registered inspection for the current model": COPY.noInspection,
      "The current WJ plan changed or the side was not selected": COPY.planChanged,
      "Applied recipe changed. Refresh the current plan": COPY.planChanged,
      "Choose the matching side of the approved recipe": COPY.planChanged,
      "The part already has a different confirmed link": COPY.planAlreadyLinked,
      "Barcode selection changed. Refresh the current recipe": ["바코드 품번이 바뀌었습니다. 적용 레시피를 다시 불러오세요.", "扫码料号已切换，请重新读取生效配方。"],
      "Applied recipe changed. Reload the current version before inspection": ["적용 버전이 바뀌었습니다. 새로고침 후 검사해 주세요.", "生效版本已变更，请刷新后重新检测。"],
      "Choose one original image": COPY.picpathOrFile,
      "No WJ alert to acknowledge": ["확인할 WJ 알림이 없습니다.", "没有待确认的 WJ 提示。"],
      "Reload original sample list": ["업체 원본 목록을 다시 불러와 주세요.", "请重新读取原图列表。"],
      "The original belongs to a different camera slot": ["선택한 카메라의 원본을 사용해 주세요.", "请选择对应相机的原图。"],
      "Original changed since it was listed": ["목록을 연 뒤 원본이 바뀌었습니다. 다시 불러와 주세요.", "列表打开后原图已变化，请重新读取。"],
      "Original changed during read": ["읽는 동안 원본이 바뀌었습니다. 다시 불러와 주세요.", "读取时原图已变化，请重新读取。"],
      "Original is incomplete or changed during read": ["원본 저장이 끝난 뒤 다시 불러와 주세요.", "请在原图保存完成后重新读取。"],
      "Invalid local language preference": COPY.localeSaveError,
      "This sample or image is already recorded": ["이미 등록한 샘플이나 사진입니다.", "此样本或图片已登记。"],
      "Calibration thresholds have not separated": ["기준용 점수 분포를 먼저 분리해 주세요.", "请先确认标定分数分布已分离。"],
      "Save inspection areas before proposing criteria": ["검사 영역을 저장한 뒤 기준을 제안해 주세요.", "请先保存检测区域，再生成阈值建议。"],
    };
    throw Error(messages[body.error]?.[lang === "ko" ? 0 : 1] || body.error || response.status);
  }
  return body;
}

async function refresh(change = {}) {
  const request = { ...selected, ...change };
  const nextData = await api("/api/state?" + new URLSearchParams({ ...request, view }));
  const nextSelection = nextData.selected || request;
  if (modelKey(nextSelection) !== modelKey(selected) || Number(nextSelection.version) !== Number(selected.version)) {
    editor = null;
    decision = null;
  }
  data = nextData;
  selected = nextSelection;
  if (nextData.station_context) station = nextData.station_context;
  if (inField() && view !== "operator") editingSelection = { ...selected };
  render();
}

async function perform(task) {
  if (pending) return;
  pending = true;
  notify("");
  try { await task(); }
  catch (error) { notify(error.message, true); }
  finally { pending = false; }
}

function nextView(name) {
  notify("");
  const prior = view;
  view = name;
  editor = null;
  if (inField() && (view === "operator" || prior === "operator")) {
    decision = null;
    perform(() => refresh(view === "operator" ? {} : editingSelection));
    return;
  }
  const active = name === "operator" && data?.versions?.find((version) => version.active);
  if (active && Number(selected.version) !== Number(active.version)) {
    decision = null;
    perform(() => refresh({ version: active.version }));
  } else render();
}

async function mutate(action, extra = {}, next = null) {
  const payload = { action, ...versionData(), ...extra };
  const result = await api("/api/action", payload);
  if (next) view = next;
  if (result.selected) selected = result.selected;
  editor = null;
  await refresh();
  notify(tr("saved"));
  return result;
}

function selectors() {
  if (inField() && view === "operator" && !station?.manual_selection) return "";
  const models = [["", tr("choose")], ...(data.catalog || []).map((row) => [modelKey(row), name(row)])];
  const revisions = (data.versions || []).filter((row) => view !== "operator" || row.active).map((row) => [String(row.version), "v" + row.version + (row.active ? " · " + tr("active") : "")]);
  return '<div class="select-recipe">' + select("selectExisting", "lookup", models, selected.model_id ? modelKey(selected) : "") +
    (revisions.length ? select("revision", "pick-version", revisions, selected.version) : "") + "</div>";
}

function form(label, id, content, footer = "") {
  return '<form id="' + id + '" class="stacked" aria-label="' + h(tr(label)) + '">' + content + footer + "</form>";
}

function describe() {
  const recipe = recipeData();
  const help = Object.hasOwn(COPY, view + "Help") ? tr(view + "Help") : "";
  const title = view === "operator" ? "operatorTitle" : view;
  return '<div class="headline"><div><div class="paired-heading"><h1>' + h(tr(title)) + '</h1><span aria-hidden="true">' + h(paired(title)) + '</span></div><p>' +
    h(recipe && view !== "register" ? name(recipe) + " · v" + recipe.version : help) +
    '</p></div>' + selectors() + '</div>';
}

function wireSelectors() {
  $('[name=lookup]', $("#workspace"))?.addEventListener("change", (event) => {
    const [model_id = "", part_id = ""] = event.target.value.split("/");
    decision = null; editor = null;
    if (!model_id && inHouse()) view = "register";
    perform(() => refresh({ model_id, part_id, version: "" }));
  });
  $('[name=pick-version]', $("#workspace"))?.addEventListener("change", (event) => {
    editor = null; decision = null;
    perform(() => refresh({ version: event.target.value }));
  });
}

function objectWithLabels() { return { ko: "", zh: "" }; }

function newSlot() {
  return { id: "", side: "", frame_size: [1224, 1024], items: [
    { id: "capture", type: "capture", labels: { ko: "촬영 유효성", zh: "拍摄有效性" }, criteria: "", critical: true, expected_class: "" }
  ] };
}

function newItem() {
  return { id: "", type: "presence", labels: objectWithLabels(), criteria: "", critical: true, expected_class: "" };
}

function defaultDraft() {
  return { model_id: "", part_id: "", labels: objectWithLabels(), part_labels: objectWithLabels(), slots: [newSlot()], parts: [],
    acceptance: { min_defect_recall: 1, max_good_rejects: 0, require_invalid_retake: true, p95_ms: 20 } };
}

const formGrid = (content, variant = "") => '<div class="grid ' + variant + '">' + content + "</div>";

function renderRegister() {
  draft ||= defaultDraft();
  const recipe = recipeData();
  const ro = data.revision;
  const info = recipe ? card("selectExisting", '<div class="pill-row"><strong>' + h(name(recipe)) + "</strong>" +
    statusPill(ro.status) + '<span class="muted">' + h(recipe.model_id) + " / " + h(recipe.part_id) + " · v" + recipe.version + "</span></div>" +
    (inHouse() ? form("newVersion", "copy-version", formGrid(input("copyReason", "reason", "", "required maxlength=300")), '<div class="actions"><button class="secondary" data-text="newVersion">' + h(tr("newVersion")) + "</button></div>") : "")) : "";
  const index = draft.slots.map((s, i) => {
    const f = (key) => "s" + i + "-" + key;
    const items = s.items.map((item, j) => {
      const p = f("i" + j + "-");
      const spec = [
        input("itemId", p + "id", item.id, "required"),
        select("inspectionType", p + "type", ["capture","presence","shape","direction"].map((type) => [type, tr(type)]), item.type),
        input("koName", p + "ko", item.labels.ko, "required"),
        input("zhName", p + "zh", item.labels.zh, "required"),
        input("criteria", p + "criteria", item.criteria, "required maxlength=1000"),
        input("expectedClass", p + "expected_class", item.expected_class),
        '<label class="is-checkbox"><input name="' + p + 'critical" type="checkbox" ' + (item.critical ? "checked" : "") + '>' + h(tr("critical")) + "</label>",
      ].join("");
      return card("", formGrid(spec, "four") + (s.items.length > 1 ? '<div class="actions">' + button("remove", "remove-item-" + i + "-" + j, "secondary small") + "</div>" : ""), "soft");
    }).join("");
    return card("slot", formGrid(input("slotId", f("id"), s.id, "required") +
      input("side", f("side"), s.side, "required") +
      input("width", f("width"), s.frame_size[0], "required type=number min=16 max=4096") +
      input("height", f("height"), s.frame_size[1], "required type=number min=16 max=4096"), "four") +
      '<div class="actions">' + button("addItem", "add-item-" + i, "secondary small") +
      (draft.slots.length > 1 ? button("remove", "remove-slot-" + i, "secondary small") : "") + '</div><div class="actions"></div>' + items);
  }).join("");
  const bindings = draft.parts.map((binding, i) => formGrid(input("partNumber", "binding-p-" + i, binding.number, "required") +
    input("side", "binding-s-" + i, binding.side, "required") + button("remove", "remove-binding-" + i, "secondary small"), "three")).join("");
  const main = form("newRecipe", "register-form", card("newRecipe",
    formGrid(input("modelCode", "model_id", draft.model_id, "required maxlength=64") +
      input("partCode", "part_id", draft.part_id, "required maxlength=64") +
      input("modelKoName", "labelko", draft.labels.ko, "required maxlength=100") +
      input("modelZhName", "labelzh", draft.labels.zh, "required maxlength=100") +
      input("partKoName", "partko", draft.part_labels.ko, "required maxlength=100") +
      input("partZhName", "partzh", draft.part_labels.zh, "required maxlength=100"))) +
    index + '<div class="actions">' + button("addSlot", "add-slot", "secondary small") + '</div>' +
    card("partNumbers", bindings + '<div class="actions">' + button("addBinding", "add-binding", "secondary small") + "</div>") +
    card("criteriaTitle", inField() ? "<p>" + h(tr("fieldCriteria")) + "</p>" : formGrid(input("recall", "recall", draft.acceptance.min_defect_recall, "type=number min=0.01 max=1 step=0.01 required") +
      input("rejects", "rejects", draft.acceptance.max_good_rejects, "type=number min=0 step=1 required") +
      input("p95", "p95", draft.acceptance.p95_ms, "type=number min=0.1 max=10000 step=0.1 required") +
      '<label class="is-checkbox"><input name="retake" type="checkbox" ' + (draft.acceptance.require_invalid_retake ? "checked" : "") + ">" + h(tr("retakeRequired")) + "</label>", "four")),
    '<div class="actions"><button class="primary" type="submit">' + h(tr("saveRecipe")) + "</button></div>");
  const comparisons = data.comparisons || [];
  const comparison = comparisons.length ? card("comparison", '<p class="muted">' + h(tr("comparisonOnly")) + '</p>' +
    table(["modelPart","codes","revision","slot"], comparisons.map((row) => asRow([
      "<strong>" + h(name(row)) + "</strong>", h(row.model_id) + " / " + h(row.part_id), "v" + h(row.version), h(row.slots.join(" / ")),
    ])).join(""))) : "";
  return info + comparison + main;
}

function readDraft(formElement) {
  const v = formData(formElement);
  draft.model_id = v.model_id.trim();
  draft.part_id = v.part_id.trim();
  draft.labels = { ko: v.labelko.trim(), zh: v.labelzh.trim() };
  draft.part_labels = { ko: v.partko.trim(), zh: v.partzh.trim() };
  if (!inField()) {
    draft.acceptance = { min_defect_recall: Number(v.recall), max_good_rejects: Number(v.rejects),
      p95_ms: Number(v.p95), require_invalid_retake: v.retake === "on" };
  }
  draft.slots.forEach((slot, i) => {
    const p = "s" + i + "-";
    slot.id = v[p + "id"].trim(); slot.side = v[p + "side"].trim();
    slot.frame_size = [Number(v[p + "width"]), Number(v[p + "height"])];
    slot.items.forEach((item, j) => {
      const k = p + "i" + j + "-";
      item.id = v[k + "id"].trim(); item.type = v[k + "type"];
      item.labels = { ko: v[k + "ko"].trim(), zh: v[k + "zh"].trim() };
      item.criteria = v[k + "criteria"].trim();
      item.expected_class = v[k + "expected_class"].trim();
      item.critical = item.type === "capture" || v[k + "critical"] === "on";
    });
  });
  draft.parts = draft.parts.map((_, i) => ({ number: v["binding-p-" + i].trim(), side: v["binding-s-" + i].trim() }));
}

function buildRecipe() {
  const slots = {};
  for (const s of draft.slots) {
    const [width,height] = s.frame_size;
    if (Object.hasOwn(slots, s.id)) throw Error(s.id + " · duplicate");
    slots[s.id] = { side: s.side, frame_size: s.frame_size,
      alignment: { method: "fixed", anchors: [{ id: "origin", box: [0,0,2,2] }] },
      items: s.items.map((item) => ({
        id: item.id, type: item.type, labels: item.labels, anchor: "origin",
        roi: [0,0,width,height], critical: item.critical, criteria: item.criteria,
        params: item.expected_class ? { expected_class: item.expected_class } : {},
      })),
    };
  }
  return { schema_version: 1, version: 1, model_id: draft.model_id, part_id: draft.part_id,
    labels: draft.labels, part_labels: draft.part_labels, parts: draft.parts, slots, acceptance: draft.acceptance };
}

function wireRegister() {
  const form = $("#register-form");
  if (!form) return;
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    readDraft(form);
    perform(async () => {
      await mutate("register", { recipe: buildRecipe() }, "plan");
      draft = null;
    });
  });
  const copy = $("#copy-version");
  copy?.addEventListener("submit", (event) => {
    event.preventDefault();
    perform(() => mutate("clone", formData(copy), "plan"));
  });
  for (const element of form.querySelectorAll("button[id]")) {
    element.addEventListener("click", () => {
      readDraft(form);
      const ids = element.id.split("-");
      if (element.id === "add-slot") draft.slots.push(newSlot());
      else if (element.id === "add-binding") draft.parts.push({ number: "", side: "" });
      else if (element.id.startsWith("remove-binding-")) draft.parts.splice(Number(ids[2]), 1);
      else if (element.id.startsWith("remove-slot-")) draft.slots.splice(Number(ids[2]), 1);
      else if (element.id.startsWith("add-item-")) draft.slots[Number(ids[2])].items.push(newItem());
      else if (element.id.startsWith("remove-item-")) draft.slots[Number(ids[2])].items.splice(Number(ids[3]), 1);
      render();
    });
  }
}

function planRows() { return data?.revision?.plan?.cases || data?.revision?.plan || []; }
function samples() { return data?.revision?.samples || []; }
const valueFor = (row, ...keys) => keys.map((key) => row?.[key]).find((value) => value !== undefined);
const caseName = (row) => localized(row.labels, "") || tr(valueFor(row, "kind", "case", "id", "case_id") || "");
const caseId = (row) => valueFor(row, "case_id", "id", "case");
const sampleSplit = (row) => ["teach","calibration","training"].includes(row.split) ? "calibration" : "evaluation";
const sampleId = (row) => valueFor(row, "sample_id", "id");

function commonEmpty() {
  return card("", '<p class="muted">' + h(tr("noModel")) + "</p>" + button("register", "go-register", "secondary"));
}

function renderPlan() {
  const recipe = recipeData();
  if (!recipe) return commonEmpty();
  const plan = planRows();
  const body = plan.map((row) => {
    const taught = row.collected_calibration || 0;
    const blind = row.collected_evaluation || 0;
    return asRow([h(row.slot), h(caseName(row)), h(taught) + " / " + h(valueFor(row, "calibration","teach","min_teach") ?? "—"),
      h(blind) + " / " + h(valueFor(row, "evaluation","blind","min_blind") ?? "—")]);
  }).join("");
  const footer = '<div class="actions">' + (editable() ? button("generate", "generate-plan", plan.length ? "secondary" : "primary") : "") +
    (plan.length ? button("next", "to-samples", "primary") : "") + "</div>";
  return card("plan", "<p class=muted>" + h(tr("planHelp")) + "</p>" + table(["slot","case","calibration","evaluation"], body) + footer);
}

function slotOptions(recipe) {
  const context = inField() && view === "operator" ? station : null;
  const planSlots = context?.slot_parts || {};
  return Object.entries(recipe.slots).filter(([key, row]) => (!context?.side || row.side === context.side) &&
    (!Object.keys(planSlots).length || Object.hasOwn(planSlots, key)))
    .map(([key, row]) => [key, [key, row.side, planSlots[key]].filter(Boolean).join(" · ")]);
}

function originalControl() {
  if (!data.picpath) return "";
  const choices = [[ "", tr("choose") ], ...originalImages.map((row) => [row.id, row.label])];
  return '<div class="pick-original">' + select("picpathTitle", "picpath_id", choices) +
    button("loadPicpath", "load-original", "secondary small") + '<span class="small-text muted" aria-live="polite" data-picpath-note></span></div>';
}

function wireOriginal(formElement) {
  if (!formElement || !data.picpath) return;
  const control = formElement.elements.picpath_id;
  const upload = formElement.elements.image;
  const load = $("#load-original", formElement);
  load.addEventListener("click", async () => {
    const selectedId = control.value;
    load.disabled = true;
    try {
      const result = await api("/api/picpath");
      originalImages = result.images || [];
      const current = document.getElementById(formElement.id);
      if (!current) return;
      const picker = current.elements.picpath_id;
      picker.replaceChildren(new Option(tr("choose"), ""), ...originalImages.map((row) => new Option(row.label,row.id)));
      if (originalImages.some((row) => row.id === selectedId)) picker.value = selectedId;
      $("[data-picpath-note]",current).textContent = originalImages.length ? "" : tr("noPicpath");
    } catch (error) {
      notify(error.message, true);
    } finally {
      load.disabled = false;
    }
  });
  control.addEventListener("change", () => {
    if (control.value) {
      upload.value = "";
      upload.dispatchEvent(new Event("change"));
    }
  });
  upload.addEventListener("change", () => {
    if (upload.files.length) control.value = "";
  });
}

async function imagePayload(values) {
  const file = values.image;
  const original = values.picpath_id;
  if (original && !file?.size) return {picpath_id: original};
  if (!original && file?.size) return {filename: file.name, image_b64: await encodeFile(file)};
  throw Error(tr("picpathOrFile"));
}

function renderSamples() {
  const recipe = recipeData();
  if (!recipe) return commonEmpty();
  const cases = planRows();
  const list = samples();
  if (!cases.length) return card("", '<p class="muted">' + h(tr("planFirst")) + "</p>" + button("plan","to-plan","secondary"));
  const slot = $("#sample-form [name=slot]")?.value || Object.keys(recipe.slots)[0];
  const importForm = editable() ? form("addSample", "sample-form",
    formGrid(select("slot", "slot", slotOptions(recipe), slot) +
      select("case", "case_id", casesForSlot(cases, slot)) +
      input("specimen", "physical_id", "", "required maxlength=64") +
      input("sampleId", "sample_id", "", "required maxlength=64") +
      fileInput(!data.picpath) +
      input("evidenceSource", "reason", "", "required maxlength=300") +
      input("lot", "lot", "", "maxlength=64") +
      input("shift", "shift", "", "maxlength=64")) + originalControl() +
      (inField() ? '<p class="muted small-text">' + h(tr("shadowHelp")) + "</p>" : "") +
      '<p class="muted small-text">' + h(tr("specimenHelp")) + "</p>",
    '<div class="actions"><button class="primary" type="submit">' + h(tr("addSample")) + "</button></div>") : "";
  const body = list.map((row) => asRow([h(sampleId(row)), h(row.slot), h(valueFor(row,"physical_id","specimen_id") ?? ""),
    h(valueFor(row,"lot") || "—"), h(valueFor(row,"shift") || "—"),
    h(tr(sampleSplit(row))), sampleSplit(row) === "evaluation" ? "—" : h(caseName(row))])).join("");
  return (importForm ? card("addSample", importForm) : "") +
    card("samples", table(["sampleId","slot","specimen","lot","shift","case","outcome"], body) +
      '<div class="actions">' + button("next", "to-regions", "secondary") + "</div>");
}

function casesForSlot(cases, slot) {
  return cases.filter((row) => row.slot === slot).map((row) => [caseId(row), caseName(row)]);
}

async function encodeFile(file) {
  if (!file || !file.size) throw Error(tr("file"));
  if (file.size > 12 * 1024 * 1024) throw Error(lang === "ko" ? "이미지는 12MB 이하여야 합니다." : "图片不能超过 12MB。");
  const bytes = new Uint8Array(await file.arrayBuffer());
  const blocks = [];
  for (let start = 0; start < bytes.length; start += 16384) blocks.push(String.fromCharCode(...bytes.subarray(start, start + 16384)));
  return btoa(blocks.join(""));
}

function wireSamples() {
  const f = $("#sample-form");
  wireOriginal(f);
  f?.querySelector("[name=slot]")?.addEventListener("change", (event) => {
    const options = casesForSlot(planRows(), event.target.value);
    f.elements.case_id.replaceChildren(...options.map(([k,v]) => new Option(v, k)));
  });
  f?.addEventListener("submit", (event) => {
    event.preventDefault();
    perform(async () => {
      const obj = formData(f);
      const image = await imagePayload(obj);
      delete obj.image;
      delete obj.picpath_id;
      await mutate("add_sample", { ...obj, ...image });
    });
  });
  $("#to-regions")?.addEventListener("click", () => nextView("regions"));
  $("#to-plan")?.addEventListener("click", () => nextView("plan"));
}

function itemBox(item, slot) {
  const anchor = slot.alignment.anchors.find((a) => a.id === item.anchor);
  const [x,y,w,h] = item.roi;
  return [x + anchor.box[0], y + anchor.box[1], w, h];
}

function absoluteRegion(st, target) {
  const slot = st.recipe.slots[st.slot];
  const [mode,id] = target.split("/");
  if (mode === "item") return itemBox(slot.items.find((r) => r.id === id), slot);
  const a = slot.alignment.anchors.find((x) => x.id === id);
  return mode === "search" ? a?.search : a?.box;
}

function renderRegions() {
  const recipe = recipeData();
  if (!recipe) return commonEmpty();
  const available = Object.keys(recipe.slots);
  const normal = samples().filter((r) => sampleSplit(r) === "calibration" && r.case_id === "good");
  const inSlot = (s) => normal.filter((r) => r.slot === s);
  if (!editor) {
    const first = available.find((s) => inSlot(s).length) || available[0];
    const refs = {};
    for (const key of available) {
      const ref = data.revision.references?.[key] || sampleId(inSlot(key)[0] || {});
      if (ref) refs[key] = ref;
    }
    editor = { recipe: clone(recipe), slot: first, refs, ref: refs[first], target: "", image: null, dragging: null };
  }
  const slot = editor.recipe.slots[editor.slot];
  const references = inSlot(editor.slot).map((r) => [sampleId(r), sampleId(r)]);
  if (!editor.ref || !references.some(([id]) => id === editor.ref)) editor.ref = references[0]?.[0] || "";
  if (editor.ref) editor.refs[editor.slot] = editor.ref;
  const anchors = slot.alignment.anchors;
  const targets = anchors.flatMap((a) => [["anchor/" + a.id, tr("anchor") + " · " + a.id],
    ...(slot.alignment.method === "translation" ? [["search/" + a.id, tr("search") + " · " + a.id]] : [])])
    .concat(slot.items.map((item) => ["item/" + item.id, itemLabel(item)]));
  if (!targets.some(([key]) => key === editor.target)) editor.target = targets[0][0];
  const coordinates = absoluteRegion(editor, editor.target) || [0,0,2,2];
  const toolbar = '<div class="editor-toolbar">' +
    select("slot", "draw-slot", slotOptions(editor.recipe), editor.slot) +
    select("teachingSample", "draw-ref", references.length ? references : [["",tr("sampleFirst")]], editor.ref) +
    select("alignment", "align-mode", ["fixed","translation"].map((key) => [key, tr(key)]), slot.alignment.method) +
    select("region", "draw-target", targets, editor.target) + "</div>";
  const selectedItem = editor.target.startsWith("item/") ? slot.items.find((x) => x.id === editor.target.split("/")[1]) : null;
  const attrs = editable() ? "type=number step=1 required" : "type=number step=1 disabled";
  const form = '<form id="edit-coordinates" class="stacked"><span class="control-title">' + h(tr("coordinates")) + "</span>" +
    formGrid(coordinates.map((v, i) => input(["x","y","width","height"][i], "n" + i, v, attrs)).join("")) +
    (editable() ? '<button type="submit" class="secondary small">' + h(tr("applyCoords")) + "</button>" : "") + "</form>";
  const info = anchors.map((r) => '<div><span>' + h(tr("anchor") + " " + r.id) + "</span><code>" + h(r.box.join(",")) + "</code></div>").join("") +
    slot.items.map((r) => '<div><span>' + h(itemLabel(r)) + "</span><code>" + h(itemBox(r,slot).join(",")) + "</code></div>").join("");
  return card("regions", toolbar + '<p class="muted small-text">' + h(editable() ? tr("drag") : tr("readonly")) + "</p>" +
    '<div class="region-editor"><div class="canvas-stage"><canvas id="drawing" width="' + slot.frame_size[0] +
    '" height="' + slot.frame_size[1] + '" aria-label="' + h(tr("regions")) + '"></canvas></div><div>' +
    (selectedItem ? select("useAnchor", "change-item-anchor", anchors.map((r) => [r.id,r.id]), selectedItem.anchor) : "") +
    form + '<div class="region-summary" id="region-summary">' + info + "</div></div></div>" +
    '<div class="actions">' + (editable() ? button("addAnchor","add-anchor","secondary") + button("saveRegions","save-regions") : "") +
    button("next","to-teach","secondary") + "</div>");
}

function mutateRegion(key, box) {
  const slot = editor.recipe.slots[editor.slot];
  const [mode,id] = key.split("/");
  const [x,y,w,h] = box;
  if (w < 2 || h < 2 || x < 0 || y < 0 || x+w > slot.frame_size[0] || y+h > slot.frame_size[1]) throw Error(tr("coordinates"));
  if (mode === "item") {
    const item = slot.items.find((row) => row.id === id);
    const a = slot.alignment.anchors.find((row) => row.id === item.anchor);
    item.roi = [x-a.box[0], y-a.box[1], w,h];
  } else {
    const a = slot.alignment.anchors.find((row) => row.id === id);
    if (mode === "search") a.search = box;
    else {
      for (const item of slot.items) if (item.anchor === a.id) {
        item.roi[0] += a.box[0]-x;
        item.roi[1] += a.box[1]-y;
      }
      a.box = box;
      delete a.template;
    }
  }
}

function paint() {
  const canvas = $("#drawing");
  if (!editor || !canvas) return;
  const ctx = canvas.getContext("2d");
  const slot = editor.recipe.slots[editor.slot];
  const zoom = Math.max(1, canvas.width / Math.max(1,canvas.clientWidth));
  ctx.fillStyle = "#233345";
  ctx.fillRect(0,0,canvas.width,canvas.height);
  if (editor.image?.complete && editor.image.naturalWidth) ctx.drawImage(editor.image,0,0,canvas.width,canvas.height);
  const items = slot.alignment.anchors.flatMap((row) => [
    ["anchor/" + row.id,row.box,"#63d8ff"],
    ...(slot.alignment.method === "translation" && row.search ? [["search/" + row.id,row.search,"#86b7cd"]] : [])
  ]).concat(slot.items.map((row) => ["item/" + row.id,itemBox(row,slot),row.type === "capture" ? "#f0dfb0" : "#8ae5bd"]));
  for (const [key,r,color] of items) {
    ctx.strokeStyle = key === editor.target ? "#ffbd59" : color;
    ctx.lineWidth = (key === editor.target ? 3 : 1.4)*zoom;
    ctx.setLineDash(key.startsWith("search/") ? [5*zoom,4*zoom] : []);
    ctx.strokeRect(...r);
  }
  ctx.setLineDash([]);
  if (editor.dragging) {
    ctx.strokeStyle = "#ffbd59"; ctx.lineWidth = 3*zoom;
    ctx.strokeRect(...rectangle(editor.dragging.first,editor.dragging.last));
  }
}

const rectangle = ([x,y],[x2,y2]) => [Math.min(x,x2),Math.min(y,y2),Math.abs(x-x2),Math.abs(y-y2)];
function point(canvas, event) {
  const r = canvas.getBoundingClientRect();
  return [Math.min(canvas.width, Math.max(0,Math.round((event.clientX-r.left)*canvas.width/r.width))),
    Math.min(canvas.height, Math.max(0,Math.round((event.clientY-r.top)*canvas.height/r.height)))];
}

function wireRegions() {
  const canvas = $("#drawing");
  if (!canvas || !editor) return;
  const slot = editor.recipe.slots[editor.slot];
  if (editor.ref && editor.imageId !== editor.ref) {
    const image = new Image();
    editor.image = image; editor.imageId = editor.ref;
    const query = new URLSearchParams({ ...versionData(), sample_id: editor.ref });
    image.onload = () => {
      if (view === "regions" && editor?.image === image) paint();
    };
    image.onerror = () => {
      if (view === "regions" && editor?.image === image) notify(tr("imageUnavailable"), true);
    };
    image.src = "/api/sample-image?" + query;
  }
  paint();
  $('[name=draw-slot]').addEventListener("change",(event) => { editor.slot = event.target.value; editor.ref = editor.refs[editor.slot]; editor.image = null; editor.imageId = ""; editor.target = ""; render(); });
  $('[name=draw-ref]').addEventListener("change",(event) => { editor.ref = event.target.value; render(); });
  $('[name=draw-target]').addEventListener("change",(event) => { editor.target = event.target.value; render(); });
  $('[name=align-mode]').addEventListener("change", (event) => {
    if (!editable()) { event.target.value = slot.alignment.method; return; }
    slot.alignment.method = event.target.value;
    for (const a of slot.alignment.anchors) if (slot.alignment.method === "translation" && !a.search) a.search = [0,0,...slot.frame_size];
    render();
  });
  $('[name=change-item-anchor]')?.addEventListener("change", (event) => {
    if (!editable()) { render(); return; }
    const key = editor.target.split("/")[1];
    const item = slot.items.find((r) => r.id === key);
    const oldRegion = itemBox(item,slot);
    item.anchor = event.target.value;
    mutateRegion(editor.target,oldRegion);
    render();
  });
  if (editable()) {
    canvas.addEventListener("pointerdown",(event) => {
      if (!editor.image?.naturalWidth || event.button !== 0) return;
      const p = point(canvas,event);
      editor.dragging = { first: p, last:p };
      canvas.setPointerCapture(event.pointerId);
      paint();
    });
    canvas.addEventListener("pointermove",(event) => {
      if (editor.dragging) { editor.dragging.last = point(canvas,event); paint(); }
    });
    canvas.addEventListener("pointerup",(event) => {
      if (!editor.dragging) return;
      const r = rectangle(editor.dragging.first,point(canvas,event));
      editor.dragging = null;
      if (r[2] >= 2 && r[3] >= 2) mutateRegion(editor.target,r);
      render();
    });
    canvas.addEventListener("pointercancel", () => { editor.dragging = null; paint(); });
  }
  $("#edit-coordinates").addEventListener("submit",(event) => {
    event.preventDefault();
    if (!editable()) return;
    const values = formData(event.target);
    try { mutateRegion(editor.target,[0,1,2,3].map((i) => Number(values["n" + i]))); render(); }
    catch (error) { notify(error.message,true); }
  });
  $("#add-anchor")?.addEventListener("click",() => {
    let i = 1;
    while (slot.alignment.anchors.some((r) => r.id === "anchor-" + i)) i++;
    if (i > 12 || slot.alignment.anchors.length >= 12) return;
    const next = { id: "anchor-" + i, box: [0,0,2,2] };
    if (slot.alignment.method === "translation") next.search = [0,0,...slot.frame_size];
    slot.alignment.anchors.push(next);
    editor.target = "anchor/" + next.id;
    render();
  });
  $("#save-regions")?.addEventListener("click",() => {
    perform(() => mutate("save_regions",{ recipe: editor.recipe, references: editor.refs }));
  });
  $("#to-teach")?.addEventListener("click",() => nextView("teach"));
}

function proposalRows(proposal, recipe) {
  if (!proposal) return [];
  if (Array.isArray(proposal.items)) return proposal.items;
  const slots = proposal.slots || proposal.items || proposal;
  const result = [];
  for (const [key, definitions] of Object.entries(recipe.slots)) {
    const values = slots[key];
    if (!values) continue;
    for (const item of definitions.items) {
      const info = values.items?.[item.id] || values[item.id] || values.items?.find?.((i) => i.id === item.id);
      if (info) result.push({ slot: key, item_id: item.id, ...info });
    }
  }
  return result;
}

function chart(row, recipe) {
  const item = recipe.slots[row.slot]?.items?.find((candidate) => candidate.id === (row.item_id || row.id));
  const points = row.stats?.samples || row.distribution || [];
  const limited = points.slice(0,250);
  const threshold = row.params?.min_score ?? row.threshold;
  const scorePlacement = (score) => Number.isFinite(score) ? Math.round(Math.max(0, Math.min(1,score))*1000)/10 : 0;
  const show = (value) => typeof value === "number" ? String(scorePlacement(value)) + "%" : "0%";
  const marks = limited.map((point,i) => {
    const pos = i % 5;
    return '<i class="plot-own" title="' + h(point.class) + ' ' + h(number(point.own_score,3)) + '" style="left:' + show(point.own_score) + ';--row:' + pos + '"></i>' +
      '<i class="plot-rival" title="' + h(point.class) + ' ' + h(number(point.rival_score,3)) + '" style="left:' + show(point.rival_score) + ';--row:' + pos + '"></i>';
  }).join("");
  const label = item ? itemLabel(item) : row.item_id || row.id;
  const gap = row.stats?.gap;
  return '<div class="chart"><h3>' + h(label) + ' <span class="muted small-text">' + h(row.slot) + "</span></h3>" +
    '<div class="split">' + statusPill(row.separated ? "pass" : "insufficient") +
    '<span class="small-text muted">' + h(tr("threshold")) + " " + number(threshold, 3) + "</span></div>" +
    (marks ? '<div class="score-plot" role="img" aria-label="' + h(tr("distributions")) + '">' + marks +
      (Number.isFinite(threshold) ? '<i class="plot-threshold" style="left:' + show(threshold) + '"></i>' : "") +
      '</div><div class="plot-axis"><span>0</span><span>0.5</span><span>1</span></div>' : "") +
    '<p class="small-text muted">' + h(reasonLabel(row.reason || "")) + (Number.isFinite(gap) ? " · Δ " + number(gap,3) : "") + "</p></div>";
}

function reasonLabel(code) {
  const reasons = {
    insufficient_calibration_classes: ["기준용 분류별 표본 부족", "各类标定样本不足"],
    overlapping_score_distributions: ["기준 점수 분포가 겹칩니다", "标定分数分布重叠"],
    separated_calibration_scores: ["기준 점수 분포가 분리됩니다", "标定分数分布可分离"],
    invalid_training_crop: ["기준 사진 영역을 확인해 주세요", "请检查标定图片的检测区域"],
    invalid_training_label: ["실제 상태 라벨을 확인해 주세요", "请检查真实状态标签"],
    expected_class_matched: ["기대 상태와 일치", "与预期状态一致"],
    different_class_matched: ["다른 상태로 판정", "检测到其他状态"],
    missing_capture: ["촬영 유효성 판정 없음", "无拍摄有效性判定"],
    capture_invalid: ["촬영 무효", "拍摄无效"],
    insufficient_match: ["기준 형상 확인 부족", "基准形状依据不足"],
    ambiguous_class: ["비슷한 형상 점수", "多个形状分数接近"],
    reference_similarity_below_threshold: ["기준 유사도 미달", "未达到基准相似度"],
    competing_reference_scores: ["분류 점수 차이 부족", "类别分数差距不足"],
    calibration_pose_unavailable: ["기준 사진의 기준점이 확인되지 않습니다.", "未能确认基准图片的锚点。"],
    invalid_reference_parameters: ["레시피 기준 확인 필요", "请确认配方基准"],
    expected_class_missing: ["기대 형상 기준 누락", "缺少预期外形基准"],
    invalid_inspection_crop: ["검사 영역 확인 필요", "请检查检测区域"],
    "Unsupported grayscale frame": ["이미지 형식을 다시 확인해 주세요.", "请确认图像格式。"],
    "Frame aspect ratio differs from the recipe": ["이미지 비율이 레시피와 다릅니다.", "图像宽高比与配方不一致。"],
    "Untaught alignment anchor": ["기준점을 다시 지정해 주세요.", "请重新设置锚点。"],
    "Anchor was not confirmed": ["기준점을 확인하지 못했습니다.", "未能确认锚点。"],
    "Multiple placements match the same anchor": ["기준점 위치가 둘 이상입니다.", "锚点匹配到多个位置。"],
    "Anchors disagree on the translation": ["기준점 간 위치 차이가 큽니다.", "锚点间位置偏差过大。"],
    "An inspection region is outside the frame": ["검사 영역이 화면 밖입니다.", "检测区域超出图像。"],
  };
  return reasons[code]?.[lang === "ko" ? 0 : 1] || code;
}

function renderTeach() {
  const recipe = recipeData();
  if (!recipe) return commonEmpty();
  const proposal = data.revision.proposal;
  const plots = proposalRows(proposal, recipe).map((row) => chart(row,recipe)).join("");
  const detail = proposal && !plots ? '<details><summary>' + h(tr("details")) + '</summary><pre>' +
    h(JSON.stringify(proposal,null,2)) + "</pre></details>" : "";
  return card("teach", "<p class=muted>" + h(tr("teachHelp")) + "</p>" +
    (plots ? '<div class="small-text plot-info"><span class="key own"></span> ' +
      h(lang === "ko" ? "같은 유형과의 유사도" : "与同类的相似度") + ' <span class="key rival"></span> ' +
      h(lang === "ko" ? "다른 유형과의 유사도" : "与其他类别的相似度") + '</div><div class="distribution">' + plots + "</div>" : detail) +
    '<div class="actions">' + (editable() ? button("propose","teach-action") : "") +
    (proposal ? button("next","to-blind","secondary") : "") + "</div>");
}

function renderBlind() {
  const recipe = recipeData();
  if (!recipe) return commonEmpty();
  const report = data.revision.report;
  const stats = report?.metrics || report?.summary || report || {};
  const results = report?.results || [];
  const conditions = new Map(planRows().map((row) => [row.slot + "/" + caseId(row), caseName(row)]));
  const recall = stats.defect_recall;
  const recallText = Number.isFinite(recall) ? new Intl.NumberFormat(lang, {style: "percent", maximumFractionDigits: 2}).format(recall) : "—";
  const run = editable() ? button("generateBlind", "blind-action") : "";
  const summary = report ? '<div class="pill-row">' + statusPill(report.passed === true ? "pass" : "fail") +
    '<span class="small-text">' + h(tr("p95")) + " " + h(number(valueFor(stats,"p95_ms","latency_p95_ms"))) + "</span>" +
    '<span class="small-text">' + h(tr("measuredRecall")) + " " + h(recallText) + "</span>" +
    '<span class="small-text">' + h(tr("measuredRejects")) + " " + h(stats.good_rejects ?? "—") + "</span>" +
    '<span class="small-text">' + h(tr("missedRetakes")) + " " + h(stats.missed_retakes ?? "—") + "</span></div>" : "";
  const body = results.length ? table(["sampleId","slot","case","expectedOutcome","outcome"],
    results.map((r) => asRow([h(sampleId(r)),h(r.slot),h(conditions.get(r.slot + "/" + r.case_id) || r.case_id),
      statusPill(r.expected),statusPill(r.overall)])).join("")) : "";
  const details = report ? '<details><summary>' + h(tr("details")) + '</summary><pre class="evidence">' + h(JSON.stringify(report,null,2)) + "</pre></details>" : "";
  return card("blind", "<p class=muted>" + h(tr("blindHelp")) + "</p>" + summary + body + details +
    '<div class="actions">' + run + (report ? button("next","to-approve","secondary") : "") + "</div>");
}

function reasonForm(id, label, choices = "", disabled = false) {
  const attrs = disabled ? " disabled" : "";
  const confirmed = inField() && ["approval-form", "activate-form", "rollback-form"].includes(id)
    ? input("confirmedName", "confirmed_name", "", "required maxlength=64 autocomplete=off" + attrs) : "";
  return form(label, id, (choices || "") +
    formGrid(confirmed + input("reason","reason","","required maxlength=300" + attrs)),
    '<div class="actions"><button type="submit" class="primary" ' + (disabled ? "disabled" : "") + ">" + h(tr(label)) + "</button></div>");
}

function renderApproval() {
  const recipe = recipeData();
  if (!recipe) return commonEmpty();
  const report = data.revision.report;
  return card("approve", "<p>" + h(tr(inField() ? "fieldApproveHelp" : "approveHelp")) + "</p>" +
    '<div class="pill-row">' + statusPill(data.revision.status) + (report ? statusPill(report.passed === true ? "pass" : "fail") : "") +
    '<span>v' + h(recipe.version) + "</span></div>" +
    (inField() ? '<p class="small-text muted">' + h(tr("fieldConfirmation")) + "</p>" : "") +
    (!canApprove() ? '<p class="muted small-text">' + h(tr("approvedOnly")) + "</p>" :
      reasonForm("approval-form","approveVersion","",report?.passed !== true || !editable())) +
    '<div class="actions">' + button("next","to-apply","secondary") + "</div>");
}

function renderApply() {
  const recipe = recipeData();
  if (!recipe) return commonEmpty();
  const approved = (data.versions || []).filter((r) => r.status === "approved" || r.active)
    .map((r) => [r.version,"v" + r.version + (r.active ? " · " + tr("active") : "")]);
  const revisions = (data.versions || []);
  const active = revisions.find((r) => r.active);
  const earlier = approved.filter(([version]) => active && version < active.version);
  const history = data.revision.history || data.history || [];
  const actionLabel = {clone:"newVersion", add_sample:"addSample", save_regions:"saveRegions", validate:"blind"};
  const recordedReasons = {
    register: "Register model and component", plan: "Generate sample plan",
    save_regions: "Define anchor-relative inspection areas", teach: "Propose from calibration samples", validate: "Validate held-out samples",
  };
  const rows = history.map((r) => asRow([h(valueFor(r,"at","created_at","timestamp") || ""),
    h(r.confirmed_name || r.actor || ""), ...(inField() ? [h(r.pc_name || "—")] : []),
    h(tr(actionLabel[r.action] || valueFor(r,"action","event") || "none")), h(r.version ?? ""),
    h(recordedReasons[r.action] === r.reason ? tr(actionLabel[r.action] || r.action) : valueFor(r,"reason","detail") || "")])).join("");
  const switchForms = canApprove() ?
    reasonForm("activate-form","applyVersion",select("revision","target_version",approved,recipe.version),!approved.length) +
    (earlier.length ? reasonForm("rollback-form","rollback",select("revision","target_version",earlier),false) : "") : "";
  return card("apply", "<p>" + h(tr("applyHelp")) + "</p>" +
    (inField() ? '<p class="small-text muted">' + h(tr("fieldConfirmation")) + "</p>" : "") +
    '<div class="pill-row">' + (active ? statusPill("active") + "v" + h(active.version) : statusPill("waiting")) + "</div>" +
    switchForms) + card("history",table(["at","actor",...(inField() ? ["pcName"] : []),"action","revision","reason"],rows));
}

function planLinkForms(rows) {
  return rows.map((row, index) => {
    const bySide = new Map();
    row.side_options.forEach(({slot, side}) => bySide.set(side, [...(bySide.get(side) || []), slot]));
    const options = [["", tr("choose")], ...Array.from(bySide, ([side, slots]) => [side, slots.join(" / ") + " · " + side])];
    return '<form class="wj-warning plan-link" data-plan-index="' + index + '"><div><strong>' +
      h(tr(row.anchor ? "recordPlanModel" : "newPlanPart")) + '</strong><div>' +
      h([row.model_name, row.part_no, row.model_id + " / " + row.part_id + " v" + row.version].join(" · ")) +
      '</div></div>' + select("slotForPart", "side", options).replace("<select ", "<select required ") +
      input("confirmedName", "confirmed_name", "", "required maxlength=64") +
      '<button type="submit" class="secondary small">' + h(tr("linkPart")) + '</button></form>';
  }).join("");
}

function stationNotice() {
  if (!inField()) return "";
  const status = station?.status || "unselected";
  const alert = station?.alert;
  let message = "";
  if (alert || (status === "mismatch" && station?.error)) {
    const local = alert?.barcode_part || station?.barcode_part;
    const reporting = alert?.wj_part || station?.wj_part;
    message = '<div class="wj-warning" role="alert"><div><strong>' + h(tr("wjMismatch")) + '</strong><div>' +
      h(tr("barcodeCurrent") + " " + (local || "—") + " · " + tr("reportingPart") + " " + (reporting || "—")) +
      '</div></div>' + (alert ? button("acknowledge", "ack-wj", "secondary small") : "") + "</div>";
  }
  let comparison = status === "match" ? tr("wjMatch") : "";
  if (status === "unavailable") comparison = tr("wjUnavailable");
  if (station?.error) comparison = [comparison, tr("compareLogUnavailable")].filter(Boolean).join(" · ");
  const barcode = station?.barcode_part || "—";
  const process = station?.production_process;
  const equipment = process === "injection" && station.machine_number ? station.machine_number + " " + tr("machine") :
    process === "assembly" && station.assembly_line ? station.assembly_line + " " + tr("line") : "";
  const planParts = station?.wj_parts || [];
  const details = station?.wj_components || [];
  const plan = station?.wj_model_name ? [station.wj_model_name, ...planParts] :
    planParts.map((part) => [details.find((row) => row.part_no === part)?.model_name, part].filter(Boolean).join(" / "));
  return '<div class="station-meta"><strong>' + h(tr("barcodeCurrent") + " " + barcode) + '</strong>' +
    (comparison ? '<span class="small-text muted">' + h(comparison) + "</span>" : "") + "</div>" +
    '<div class="station-meta plan-meta"><span>' + h(tr("processStation") + " · " +
    ([process ? tr(process) : "", equipment].filter(Boolean).join(" ") || "—")) + '</span><span>' +
    h(tr("planTitle") + " · " + (plan.length ? plan.join(" · ") : "—")) + '</span></div>' + message +
    planLinkForms(station?.binding_suggestions || []);
}

function showStationNotice() {
  const section = $("#station-status");
  if (!section) return;
  const markup = stationNotice();
  if (markup === section.dataset.markup) return;
  section.dataset.markup = markup;
  section.innerHTML = markup;
  $("#ack-wj", section)?.addEventListener("click", () => perform(async () => {
    station = await api("/api/action", {action: "acknowledge_wj", alert_id: String(station.alert.id)});
    showStationNotice();
  }));
  section.querySelectorAll("[data-plan-index]").forEach((form) => form.addEventListener("submit", (event) => {
    event.preventDefault();
    const values = formData(form);
    const row = station.binding_suggestions[Number(form.dataset.planIndex)];
    if (!row) return;
    const {model_name, part_no, model_id, part_id, version} = row;
    perform(async () => {
      await api("/api/action", {action: "confirm_plan_binding", model_name, part_no, model_id, part_id, version, ...values});
      decision = null;
      await refresh();
      notify(tr("saved"));
    });
  }));
}

function stationKey(value) {
  return JSON.stringify([value?.barcode_part, value?.model_id, value?.part_id, value?.recipe_version, value?.side,
    value?.inspection_status, value?.selected_wj_model, value?.slot_parts]);
}

async function pollStation() {
  if (pending || !inField() || view !== "operator" || document.hidden) return;
  try {
    const updated = await api("/api/station-context");
    if (pending || view !== "operator") return;
    const changed = stationKey(updated) !== stationKey(station);
    station = updated;
    if (changed) {
      decision = null;
      await refresh();
    } else showStationNotice();
  } catch {
    if (view !== "operator") return;
    station = {...station, status: "unavailable"};
    showStationNotice();
  }
}

function renderOperator() {
  const recipe = recipeData();
  const active = data.versions?.find((row) => row.active);
  const result = decision?.result || decision;
  const stateLabels = {unregistered: "noInspection", ambiguous: "planAmbiguous", pending: "planPending", waiting: "noBarcode", plan_unavailable: "wjUnavailable"};
  const held = inField() && !active ? stateLabels[station?.inspection_status] : null;
  const status = result?.overall || held || "idle";
  const heading = inField() ? '<div id="station-status" aria-live="polite"></div><p class="muted small-text">' + h(tr("shadowHelp")) + "</p>" : "";
  const other = paired(status);
  const current = heading + '<div class="operator-result" data-status="' + h(status) + '"><div><strong>' + h(tr(status)) + "</strong>" +
    (other && tr(status) !== other ? '<span class="paired-result" aria-hidden="true">' + h(other) + '</span>' : "") + "<p>" +
    h(recipe ? name(recipe) : held ? "" : tr("noActive")) + (active ? " · v" + active.version : "") + "</p></div>" +
    (result ? '<div class="small-text"><span>' + h(tr("elapsed")) + "</span><p><strong style=\"font-size:20px\">" +
      h(number(result.elapsed_ms)) + " ms</strong></p></div>" : "") + "</div>";
  if (!active || !recipe) return current + (inField() && !station?.manual_selection
    && !held ? '<p>' + h(tr(station?.barcode_part ? "noBarcodeRecipe" : "noBarcode")) + "</p>" : "");
  const inspect = form("run","inspect-form",formGrid(select("slot","slot",slotOptions(recipe)) +
    (inField() ? "" : input("partNumber","part_number","", "maxlength=64")) +
    fileInput(!data.picpath), inField() ? "" : "three") + originalControl(),
    '<div class="actions"><button type="submit" class="primary">' + h(tr("run")) + "</button></div>");
  let outcome = "";
  if (result?.items) {
    const rows = Object.entries(result.items).map(([id,r]) => {
      const item = recipe.slots[result.slot]?.items?.find((i) => i.id === id);
      return asRow([h(item ? itemLabel(item) : id),statusPill(r.status),h(number(r.score,3)),h(reasonLabel(r.reason))]);
    }).join("");
    outcome = card("details",table(["inspectionType","outcome",lang === "ko" ? "점수" : "分数","reason"],rows));
  }
  if (status === "model_mismatch" || status === "model_unverified")
    outcome = card("", '<p>' + h(tr(status === "model_mismatch" ? "shapeMismatch" : "shapeHeld")) + "</p>");
  const feedback = result?.record_id || decision?.record_id ?
    card("", '<details><summary>' + h(tr("feedback")) + '</summary><p class="muted small-text">' +
      h(tr("feedbackHelp")) + "</p>" + reasonForm("feedback-form","send") + "</details>") : "";
  return current + card("", inspect) + outcome + feedback;
}

function wireReasonForm(id, action, extras = (values) => values) {
  const f = $("#" + id);
  f?.addEventListener("submit",(event) => {
    event.preventDefault();
    perform(() => mutate(action, extras(formData(f))));
  });
}

function wireOperator() {
  showStationNotice();
  const f = $("#inspect-form");
  wireOriginal(f);
  f?.addEventListener("submit",(event) => {
    event.preventDefault();
    perform(async () => {
      const values = formData(f);
      const image = await imagePayload(values);
      decision = await api("/api/action",{ action: "inspect", ...versionData(), slot: values.slot,
        part_number: (values.part_number || "").trim(), ...image });
      render();
    });
  });
  wireReasonForm("feedback-form","feedback",(values) => ({ ...values, record_id: decision.record_id || decision.result.record_id }));
}

const renderers = { register:renderRegister, plan:renderPlan, samples:renderSamples, regions:renderRegions,
  teach:renderTeach, blind:renderBlind, approve:renderApproval, apply:renderApply, operator:renderOperator };

function render() {
  localizeShell();
  if (!user || !data) return;
  if (!inHouse()) view = "operator";
  const target = $("#workspace");
  const state = data.revision || {};
  const completion = { register: !!state.recipe, plan: planRows()?.length,
    samples: samples().length, regions: !!state.regions_defined,
    teach: state.proposal?.passed || state.proposal?.separated, blind: state.report?.passed, approve: state.status === "approved", apply: data.versions?.some((v) => v.active) };
  $("#steps").innerHTML = steps.map((step,i) => '<button type="button" data-view="' + step + '" class="step" data-complete="' +
    String(!!completion[step]) + '"' + (view === step ? ' aria-current="step"' : '') + '><span class="indicator">' +
    (completion[step] ? "✓" : i+1) + "</span>" + h(tr(step)) + "</button>").join("");
  $("#operator-tab").setAttribute("aria-current", view === "operator" ? "page" : "false");
  target.innerHTML = describe() + renderers[view]();
  wireSelectors();
  for (const file of target.querySelectorAll("input[type=file]")) {
    file.addEventListener("change", () => {
      $("[data-file-name]", file.parentElement).textContent = file.files[0]?.name || tr("noFile");
    });
  }
  $("#go-register")?.addEventListener("click", () => nextView("register"));
  if (view === "register") wireRegister();
  else if (view === "plan") {
    $("#generate-plan")?.addEventListener("click", () => perform(() => mutate("plan")));
    $("#to-samples")?.addEventListener("click", () => nextView("samples"));
  } else if (view === "samples") wireSamples();
  else if (view === "regions") wireRegions();
  else if (view === "teach") {
    $("#teach-action")?.addEventListener("click", () => perform(() => mutate("teach")));
    $("#to-blind")?.addEventListener("click", () => nextView("blind"));
  } else if (view === "blind") {
    $("#blind-action")?.addEventListener("click", () => perform(() => mutate("validate")));
    $("#to-approve")?.addEventListener("click", () => nextView("approve"));
  } else if (view === "approve") {
    wireReasonForm("approval-form","approve");
    $("#to-apply")?.addEventListener("click", () => nextView("apply"));
  } else if (view === "apply") {
    wireReasonForm("activate-form","apply");
    wireReasonForm("rollback-form","rollback");
  } else if (view === "operator") wireOperator();
}

function preservedControls() {
  return [...document.querySelectorAll("#workspace form[id]")].flatMap((f) =>
    [...f.elements].filter((field) => field.name && field.type !== "submit" && field.type !== "button")
      .map((field) => [f.id, field.name, field.type, field.type === "file" ? [...field.files] :
        field.type === "checkbox" ? field.checked : field.value]));
}

function restoreControls(snapshot) {
  for (const [id, name, type, value] of snapshot) {
    const field = document.getElementById(id)?.elements.namedItem(name);
    if (!field || field.disabled) continue;
    if (type === "file") {
      if (!value.length) continue;
      const files = new DataTransfer();
      value.forEach((file) => files.items.add(file));
      field.files = files.files;
      field.dispatchEvent(new Event("change"));
    } else if (type === "checkbox") field.checked = value;
    else {
      const prior = field.value;
      field.value = value;
      if (name === "slot" && prior !== field.value && id === "sample-form")
        field.dispatchEvent(new Event("change"));
    }
  }
}

for (const element of document.querySelectorAll("[data-language]")) {
  element.addEventListener("click",() => {
    if (lang === element.dataset.language) return;
    const snapshot = preservedControls();
    lang = element.dataset.language;
    const preference = {language: lang};
    notify("");
    render();
    restoreControls(snapshot);
    localeWrites = localeWrites.then(() => api("/api/preferences", preference)).catch(() => {
      notify(tr("localeSaveError"), true);
    });
  });
}
$("#sidebar").addEventListener("click", (event) => {
  const tab = event.target.closest("[data-view]");
  if (tab) nextView(tab.dataset.view);
});
$("#signin").addEventListener("submit",(event) => {
  event.preventDefault();
  perform(async () => {
    const f = event.currentTarget;
    user = await api("/api/login",formData(f));
    f.reset();
    view = inHouse() ? "register" : "operator";
    await refresh();
  });
});
$("#signout").addEventListener("click", () => perform(async () => {
  await api("/api/logout",{});
  user = null; data = null; draft = null; editor = null; decision = null;
  selected = { model_id:"",part_id:"",version:"" };
  localizeShell();
}));

async function start() {
  localizeShell();
  try {
    const preference = await api("/api/preferences");
    if (preference.language === "zh") lang = "zh";
    user = await api("/api/session");
    const requested = location.hash.slice(1);
    view = inHouse() && steps.concat("operator").includes(requested) ? requested : inField() || !inHouse() ? "operator" : "register";
    ready = true;
    await refresh();
    if (inField()) window.setInterval(pollStation, 2500);
  } catch {
    user = null;
    ready = true;
    localizeShell();
  }
}
start();

window.wjBrowserReady = true;
