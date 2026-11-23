"use strict";

const T = {
  begin:["무엇을 등록할까요?","要登记什么？"], intro:["질문에 답하면 필요한 사진과 순서를 정해 드립니다.","回答问题后会得到所需照片及拍摄顺序。"],
  new:["새 부품 등록","登记新部件"], resume:["이어서 하기","继续登记"], history:["저장된 작업","已保存的工作"],
  similar:["비슷한 기존 레시피에서 시작","从相似配方开始"],
  chooseTemplate:["어떤 레시피를 참고할까요?","要参考哪个配方？"],
  noTemplate:["선택할 수 있는 기존 레시피가 없습니다.","没有可选的相似配方。"],
  similarCheck:["이 검사 구성을 가져올까요?","要沿用这些检测项目吗？"],
  similarHint:["검사 구성을 가져온 뒤 새 사진을 찍고 위치를 확인하세요. 블라인드 검증과 승인을 거칩니다.","沿用检测项目后，请拍摄新样本、确认区域，再完成盲测与批准。"],
  similarUse:["이 검사 구성 사용","沿用这些检测项目"],
  imported:["참고 레시피","参考配方"], archiveTemplate:["비교용 레시피","对照配方"],
  scaledHint:["새 기준 사진의 브래킷 길이 비율로 제안했습니다. 위치가 맞는지 확인하세요.","按新基准图中的支架长度比例建议位置。请确认是否准确。"],
  scaledMissing:["브래킷 길이가 확실하지 않습니다. 새 사진에 위치를 그려 주세요.","支架长度无法确认。请在新图上绘制检测区域。"],
  manual:["직접 입력하기","手动输入"], edit:["관리 화면","管理页面"], work:["작업자 검사 화면","操作检测页面"],
  later:["저장하고 나가기","保存并退出"], back:["이전 질문","上一个问题"], next:["다음","下一步"], again:["계속하기","继续"],
  fresh:["새 모델 추가","新增型号"], catalog:["WJ 생산계획에서 어떤 품번을 고를까요?","从 WJ 生产计划选择哪个料号？"],
  historicalPlan:["이전 WJ 계획","历史 WJ 计划"],
  catalogHint:["WJ 계획이 먼저 표시됩니다. 필요한 품번이 없으면 직접 넣으세요.","先显示 WJ 计划。找不到料号时可手动输入。"],
  mismatch:["바코드의 모델과 다릅니다","与扫码目录的型号不一致"], barcodeModel:["바코드 모델","扫码型号"], confirmSku:["바코드 목록에서 품번을 확인하세요.","请从扫码目录确认料号。"],
  model:["어떤 모델인가요?","是什么型号？"], newModel:["새 모델 코드는 무엇인가요?","新型号代码是什么？"],
  modelAliases:["WJ 모델명 별칭","WJ 型号别名"], wjModel:["WJ 모델명","WJ 型号名称"], modelCode:["모델 코드","型号代码"],
  aliasHelp:["별칭은 등록할 모델 코드를 제안합니다. 모델은 등록자가 확인합니다.","别名用于建议型号代码，由登记人员确认。"],
  aliasUpdate:["별칭 저장","保存别名"], aliasNew:["새 별칭 추가","添加别名"], aliasRemove:["별칭 삭제","删除别名"],
  aliasRemovePrompt:["이 별칭을 삭제할까요?","删除此别名吗？"],
  aliasNameInvalid:["WJ 모델명을 1~150자로 입력하세요.","请输入 1～150 个字符的 WJ 型号名称。"],
  aliasCodeInvalid:["영문·숫자로 시작하는 64자 이하의 모델 코드를 입력하세요. 하이픈과 밑줄을 쓸 수 있습니다.","请输入以字母或数字开头且不超过 64 个字符的型号代码，可使用连字符和下划线。"],
  aliasChanged:["별칭이 바뀌었습니다. 별칭 표를 다시 여세요.","别名已更改，请重新打开别名表。"],
  modelProposal:["모델 코드 제안","建议型号代码"], confirmModel:["모델 코드를 확인하고 직접 선택하세요.","请核对并手动选择型号代码。"],
  unknownModel:["별칭이 없습니다. 모델 코드를 직접 확인하세요.","未找到别名，请手动核对型号代码。"],
  part:["부품 이름은 무엇인가요?","部件名称是什么？"], split:["이 부품은 좌우(A/B)로 나뉘나요?","这个部件分左／右（A/B）吗？"],
  side:["이 카메라에서는 어느 쪽을 보나요?","这个相机检测哪一侧？"], sku:["이쪽의 품번은 무엇인가요?","这一侧的料号是什么？"],
  skuHint:["목록에서 선택하거나 품번을 넣으세요. 아직 정해지지 않았으면 건너뛸 수 있습니다.","请从目录选择或填写料号。未确定时可以跳过。"],
  skip:["지금은 건너뛰기","暂时跳过"], usePlan:["WJ 계획 품번 사용","使用 WJ 计划料号"],
  flip:["앞뒤가 뒤집혀 들어갈 수 있나요?","部件可能正反放反吗？"], rotate:["위아래가 바뀌어 들어갈 수 있나요?","部件可能上下放反吗？"],
  count:["붙이는 부품은 몇 개인가요?","有几个需要装配的小件？"], item:["번째 부착품은 무엇인가요?","个小件是什么？"],
  itemName:["이 부착품을 어떻게 부를까요?","这个小件叫什么？"],
  itemCheck:["무엇을 확인할까요?","要检查什么？"], tolerance:["위치와 기울기를 얼마나 엄격하게 볼까요?","位置和倾角的要求有多严格？"],
  toleranceHint:["선택한 허용 범위 안의 양품과 범위를 벗어난 불량 사례를 각각 준비하세요.","请分别准备在所选允许范围内的良品，以及超出范围的不良样本。"],
  extra:["그 밖에 확인할 것이 있나요?","还要检查其他内容吗？"], extraInfo:["글자 읽기와 치수 측정은 다음 버전에 있습니다","识字和尺寸测量将在后续版本提供"],
  extraHint:["현재 쓸 수 있는 검사만 이 흐름으로 계속합니다.","继续设置当前可用的检测项。"],
  archiveChoice:["검증한 65의 기준을 불러올까요?","要读取已经核验的 65 参考配方吗？"],
  archiveHint:["기존 업체 사진은 비교 자료입니다. 새 운영 승인을 받으려면 별도 실물 사진을 준비해야 합니다.","原设备照片仅用于对照。新配方投用需要另行准备实物样本。"],
  archive:["비교용 기준 불러오기","读取对照用参考配方"], newRecipe:["새 실물로 등록","用新实物登记"],
  prepare:["이 답으로 사진 준비를 시작할까요?","根据这些答案开始准备照片吗？"],
  take:["사진 준비 시작","开始准备照片"], photo:["사진을 올릴까요?","上传照片吗？"],
  normalCase:["정상 부품을 올려 주세요","请放入正常部件"], invalidCase:["부품이 없는 빈 화면을 준비해 주세요","请准备未放部件的空画面"],
  missingCase:["뺀 부품을 올려 주세요","取下后放入部件"], wrongSide:["반대쪽 형태의 부품을 올려 주세요","请放入相反侧的部件"],
  flipped:["앞뒤를 뒤집은 부품을 올려 주세요","请正反翻转部件后放入"], rotated:["위아래를 바꾼 부품을 올려 주세요","请上下倒转部件后放入"],
  moved:["위치나 기울기가 허용 범위를 벗어난 부품을 올려 주세요","请放入位置或倾角超出允许范围的部件"],
  photoHint:["지금 화면이 요청한 상태가 사진에 자동으로 기록됩니다.","此照片会自动记录为屏幕所示的情况。"],
  photoSource:["저장 사진을 선택하세요. 직접 촬영과 PLC 출력은 이 버전에서 꺼져 있습니다.","请选择已保存的照片。此版本关闭直接拍摄和 PLC 输出。"],
  picHint:["업체 앱에서 저장한 원본(PicPath), 또는 로컬 사진을 선택할 수 있습니다.","可选择原检验程序保存的原图（PicPath）或本地照片。"],
  originHint:["원본 저장이 꺼져 있으면 오너가 현장 승인한 방법으로 원본을 별도 저장한 후 불러오세요.",
              "如未开启原图保存，请按现场负责人批准的方法另存原图后导入。"],
  choosePic:["업체 원본 선택","选择设备原图"], localFile:["사진 파일 선택","选择照片文件"],
  physical:["같은 실물을 다시 쓰나요?","是否重复使用同一实物？"], physicalFresh:["다른 실물","不同实物"],
  confirmPhysical:["앞서 올린 것과 다른 실물입니다.","这个实物与之前上传的不同。"], savePhoto:["사진 추가","加入照片"],
  noPic:["읽을 수 있는 원본이 없습니다.","没有可读取的原图。"], existingPhysical:["이전 실물","之前的实物"],
  locate:["사진에서 검사 위치를 확인해 주세요","请确认照片中的检测位置"],
  locateShape:["A와 B를 구분하는 곳을 사진에서 표시해 주세요","请在照片中标出区分 A 与 B 的位置"],
  locationHint:["제안한 네모를 확인하세요. 바꾸려면 사진 위를 끌어 다시 그립니다.","请确认建议的方框。如需调整，可在照片上拖动重画。"],
  manualBoxHint:["사진 위에 네모를 그려 주세요. 위치가 다르게 보이는 부분을 모두 포함하세요.","请在照片上画方框，包含所有外观有区别的区域。"],
  acceptBox:["맞아요","正确"], draw:["다시 그릴게요","手动画"], saveBox:["그린 위치 저장","保存所画位置"],
  propose:["사진 차이로 다시 찾기","重新比对照片定位"], prevBox:["이전 위치 다시 보기","返回上一位置"],
  teach:["양품과 불량이 잘 구분되나요?","能否清楚区分良品与不良？"], teachGo:["구분 확인","检查能否区分"],
  teachFail:["이 사례의 구분이 어렵습니다.","这个情况不容易区分。"], more:["이 상황 사진 3장 더 넣기","补充这个情况的 3 张照片"],
  verify:["가려 둔 사진으로 마지막 확인을 할까요?","用预留的照片做最后确认吗？"],
  separated:["양품과 불량이 잘 구분됩니다.","能够清楚区分良品与不良。"],
  verifyInfo:["불량을 모두 찾고, 양품을 틀리게 판정하지 않으며, 촬영 무효는 재촬영이 되어야 합니다.","必须检出所有不良、不能错判良品，拍摄无效时应提示重拍。"],
  verifyGo:["마지막 확인 시작","开始最终确认"], verifyFail:["일부 사진이 합격 기준을 충족하지 못했습니다.","部分照片没有达到合格条件。"],
  expected:["기대 판정","预期结果"], result:["실제 판정","实际结果"], reasons:["상세 사유 보기","查看详细原因"],
  validated:["모두 맞았습니다. 운영에 적용할까요?","所有确认均通过。是否应用到生产？"],
  confirmName:["확인자 이름","确认人姓名"], reason:["메모 또는 사유","备注或原因"],
  nameNote:["이름은 이 PC에서 작업을 확인한 기록에 사용됩니다.","姓名用于记录在这台电脑上确认了操作。"],
  activate:["운영에 적용","应用到生产"], active:["현재 적용된 버전","当前生效版本"], approval:["승인·적용 완료","已批准及应用"],
  rollback:["되돌리기","回退"], rollbackHelp:["이전 승인 버전으로 되돌릴 수 있습니다.","可回退到之前批准的版本。"],
  rollbackEmpty:["되돌릴 이전 승인 버전이 아직 없습니다.","还没有可回退的已批准版本。"],
  v:["버전","版本"], addItem:["부착품 추가","添加小件"], adjust:["기준 조정","调整判定标准"], addPicture:["사진 더 넣기","添加照片"],
  reviseInfo:["변경은 새 버전으로 진행하며 기존 적용본은 유지됩니다.","修改会创建新版本，当前生效配方仍继续使用。"],
  historicTitle:["비교용 기준을 준비했습니다","已备好对照用参考配方"],
  historicInfo:["65인치 2 POLE STAND의 기준과 사진 해시를 확인했습니다. 이 업체 자료는 비교에만 사용합니다.","已核验 65 英寸 2 POLE STAND 的参考及照片哈希。此原设备资料仅用于对照。"],
  historicPhotos:["비교 사진","对照照片"], historicDifference:["판정 차이","判定差异"], historicProof:["새 실물로 검사 확인과 품질 승인을 받아야 합니다.","需用新的实物样本验证并批准后，方可投用。"],
  review:["이전 답 보기","查看前面的答案"], readOnly:["이 버전의 답입니다. 답을 바꾸려면 새 버전을 시작하세요.","以下为该版本的答案。修改请新建版本。"],
  advanced:["고급 보기","高级查看"], working:["처리 중입니다","处理中"],
  supplied:["예","是"], no:["아니오","否"], presence:["붙어 있는지만","只检查有无"], position:["위치·기울기까지","也检查位置和倾角"],
  strict:["엄격","严格"], normal:["보통","普通"], wide:["여유","宽松"], damper:["댐퍼","缓冲垫"], label:["라벨","标签"],
  sticker:["스티커","贴纸"], screw:["나사","螺丝"], other:["기타 · 이름 입력","其他 · 填写名称"],
  login:["관리 화면에서 로그인한 뒤 다시 열어 주세요.","请在管理页面登录后重新打开。"],
  denied:["이 계정으로는 이 동작을 할 수 없습니다.","此账号无权执行该操作。"],
  copied:["저장했습니다.","已保存。"], noAnswer:["사진이나 값을 먼저 선택하세요.","请先选择照片或填写信息。"],
  shape:["좌우 구분","左右区分"], direction:["방향","方向"], statusOK:["정상","正常"], statusNG:["불량","不良"], statusretake:["재촬영","重拍"],
  statusundetermined:["판정 보류","暂缓判定"],
};

let lang = "ko", screen = null, savedFile = null, savedOriginal = null, box = null, dragging = null, busy = false;
const node = document.querySelector("#screen");
const notice = document.querySelector("#notice");
const q = (name) => T[name]?.[lang === "ko" ? 0 : 1] || name;
const h = (value) => String(value ?? "").replaceAll("&","&amp;").replaceAll("<","&lt;").replaceAll(">","&gt;").replaceAll('"',"&quot;").replaceAll("'","&#39;");
const localized = (names) => names?.[lang] || names?.ko || "";
const str = (ko, zh) => lang === "ko" ? ko : zh;
const declare = (state) => [state.interview_id,state.state,state.step??"",state.case?.slot??"",state.case?.id??"",state.current??"",state.item??""].join("|");
const caption = (kind) => q(kind);
const adv = () => '<a class="link" href="/">'+h(q("advanced"))+'</a>';
const link = (label, action, extra = "") => '<button type="button" class="link" data-action="'+h(action)+'" '+extra+'>'+h(q(label))+'</button>';
const button = (label, action, primary = true, extra = "") => '<button type="button" class="'+(primary?"primary":"")+'" data-action="'+h(action)+'" '+extra+'>'+h(q(label))+'</button>';
function notify(message) {
  notice.hidden = !message;
  notice.textContent = message || "";
}
async function request(path, payload) {
  const result = await fetch(path,{cache:"no-store",...(payload ? {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload)} : {})});
  if (result.status === 401) throw new Error(q("login"));
  if (result.status === 403) throw new Error(q("denied"));
  const data = await result.json();
  if (!result.ok) {
    const aliasErrors = {
      "Enter a WJ model name of 1–150 characters": "aliasNameInvalid",
      "Invalid model code": "aliasCodeInvalid",
      "The alias changed. Reopen the alias table": "aliasChanged",
    };
    throw new Error(aliasErrors[data.error] ? q(aliasErrors[data.error]) : data.error || "HTTP "+result.status);
  }
  return data;
}
function select(state) {
  if (!screen || declare(screen) !== declare(state)) {
    savedFile = null;
    savedOriginal = null;
    box = null;
  }
  screen = state;
  render();
}
async function call(action,payload={}) {
  if (busy) return;
  busy = true;
  node.setAttribute("aria-busy","true");
  for (const control of node.querySelectorAll("button")) control.disabled = true;
  try {
    let base = {};
    if (screen?.interview_id) base = {interview_id:screen.interview_id,revision:screen.revision};
    const value = await request("/api/action",{action:"interview_"+action,...base,...payload});
    notify("");
    select(value);
    if (value.interview_id) history.replaceState(null,"", "/interview?draft="+encodeURIComponent(value.interview_id));
    else history.replaceState(null,"","/interview");
  } catch (error) {
    notify(error.message);
  } finally {
    busy = false;
    node.removeAttribute("aria-busy");
    for (const control of node.querySelectorAll("button")) control.disabled = false;
  }
}
const enc = (value) => h(JSON.stringify(value));
function choice(label,value,active=false,sub="",warning=false) {
  return '<button type="button" role="button" class="choice '+(warning?"warning":"")+'" aria-pressed="'+String(active)+'" data-answer="'+enc(value)+'">'+h(label)+(sub?'<small>'+h(sub)+'</small>':'')+'</button>';
}
function options(choices) {
  return '<div class="choices">'+choices.map(([name,value])=>choice(name,value,value===screen.current)).join("")+'</div>';
}
function promptField(hint="", initial=screen.current || "") {
  return '<input id="answer-text" required maxlength="64" autocomplete="off" aria-label="'+h(hint||q("manual"))+'" value="'+h(initial)+'" placeholder="'+h(hint)+'">';
}
function numeric(val) { return h(Number(val)||0); }
function statsBar(value,total,label="") {
  return '<div class="progress">'+(label?h(label)+" · ":"")+numeric(value)+' / '+numeric(total)+' <progress value="'+numeric(value)+'" max="'+(Number(total)||1)+'"></progress></div>';
}
function card(title, body, {progress="",foot="",help=""}={}) {
  return '<section class="card">'+progress+'<h1>'+h(title)+'</h1>'+(help?'<p>'+h(help)+'</p>':'')+body+(foot?'<footer>'+foot+'</footer>':'')+'</section>';
}
function questionFooter(extra="") {
  return '<div class="minor">'+link("back","back")+link("later","list")+'</div>'+(extra || adv());
}
function workflowFooter(extra="", review=true) {
  return '<div class="minor">'+(review?link("review","review"):"")+link("later","list")+'</div>'+extra;
}
function warning(plan) {
  if (!plan?.mismatch) return "";
  return '<p class="callout">'+h(q("mismatch"))+' · '+h(q("barcodeModel"))+' '+h(plan.barcode_model)+' / WJ '+h(plan.model_name||plan.model_hint)+'</p>';
}
function renderAliases() {
  const rows = (screen.aliases || []).map(({wj_model,model_code}) =>
    '<div class="form-row alias-row" data-wj-model="'+h(wj_model)+'" data-previous="'+h(model_code)+'">'+
    '<div><span class="label">'+h(q("wjModel"))+'</span>'+h(wj_model)+'</div>'+
    '<div><label class="label">'+h(q("modelCode"))+
    '<input name="model_code" maxlength="64" value="'+h(model_code)+'" required></label></div>'+
    button("aliasUpdate","save_alias",false)+button("aliasRemove","remove_alias",false)+'</div>').join("");
  const add = '<div class="form-row alias-row">'+
    '<div><label class="label">'+h(q("wjModel"))+'<input name="wj_model" maxlength="150" required></label></div>'+
    '<div><label class="label">'+h(q("modelCode"))+'<input name="model_code" maxlength="64" required></label></div>'+
    button("aliasNew","save_alias")+'</div>';
  node.innerHTML=card(q("modelAliases"),(rows?'<div class="draft-limit">'+rows+'</div>':"")+add,
    {help:q("aliasHelp"),foot:link("back","list")});
}
function renderLanding() {
  const more = (screen.drafts || []).map((draft,index)=>'<button type="button" class="choice" data-load="'+h(draft.id)+'">'+h(draft.title || (q("resume")+" "+String(index+1)))+
    '<small>'+h(draft.updated.replace("T"," ").slice(0,16))+' · '+h(draft.complete?q("approval"):q("resume"))+'</small></button>').join("");
  node.innerHTML = card(q("begin"),'<div class="choices">'+button("new","new")+button("similar","similar",false)+'</div>'+
    (more?'<h2>'+h(q("history"))+'</h2><div class="draft-limit"><div class="choices vertical">'+more+'</div></div>':""),
    {help:q("intro"),foot:'<div class="minor">'+link("modelAliases","aliases")+adv()+'<a class="link" href="/#operator">'+h(q("work"))+'</a></div>'});
}
function renderTemplates() {
  const templates = (screen.templates || []).map(row => '<button type="button" class="choice" data-template="'+
    enc(row.key)+'">'+h(localized(row.model)+" · "+localized(row.part)+" · v"+row.version)+
    (row.key[0]==="archive"?'<small>'+h(q("archiveTemplate"))+'</small>':"")+'</button>').join("");
  node.innerHTML=card(q("chooseTemplate"),templates?'<div class="choices vertical draft-limit">'+templates+'</div>':
    '<p>'+h(q("noTemplate"))+'</p>',{help:q("similarHint"),foot:link("back","list")});
}
function questionTitle(step) {
  const [kind,index] = step.split(":");
  if (kind === "item" || kind === "attachment") return str(index+"번째 부착품은 무엇인가요？","第 "+index+" 个小件是什么？");
  return q(({ "new-model":"newModel", "attachment-name":"itemName", "attachment-check":"itemCheck",
    "attachment-tolerance":"tolerance", "advanced-info":"extraInfo", "archive-choice":"archiveChoice",
    "similar-check":"similarCheck" })[kind] || kind);
}
function renderQuestion() {
  const [kind,index] = screen.step.split(":");
  const title = questionTitle(screen.step);
  let body = "", help = "", extra = "";
  if (screen.state === "review") {
    const value = screen.current;
    const translated = typeof value === "boolean" ? q(value?"supplied":"no") : q(String(value||q("skip")));
    node.innerHTML=card(title,'<p class="callout ok">'+h(translated)+'</p>',
      {progress:statsBar(screen.index,screen.total),help:q("readOnly"),foot:questionFooter(button("again","continue"))});
    return;
  }
  if (kind === "catalog") {
    const choices = (screen.wj||[]).map(row=>choice(row.part_no,row.part_no,row.part_no===screen.current,
      [row.model_name,row.part_spec,row.product_family_name,row.observed_on?q("historicalPlan")+" "+row.observed_on:"",row.mismatch?q("mismatch"):""].filter(Boolean).join(" · "),row.mismatch));
    body = '<div class="choices vertical draft-limit">'+choices.join("")+choice(q("manual"),"manual")+'</div>';
    help = q("catalogHint");
  }
  if (kind === "model") {
    const plan = screen.plan;
    const proposal = plan?.model_hint ? q("modelProposal")+" "+plan.model_hint+" · "+q("confirmModel") : q("unknownModel");
    body=(plan?'<p class="callout">'+h(q("wjModel")+" "+(plan.model_name || "—")+" · "+proposal)+'</p>':"")+
      options([["55","55"],["65","65"],["75","75"],["85","85"],["G7C7","G7C7"],[q("fresh"),"other"]]);
  }
  if (["new-model","part","attachment-name"].includes(kind)) {
    body = promptField(kind==="part"?str("예 · 2 POLE STAND","例如 · 2 POLE STAND"):"", screen.current ||
                      (kind==="part" && screen.answers.model==="65"?"2 POLE STAND":""));
    extra = button("next","submit_answer");
  }
  if (["split","rotate","flip","extra"].includes(kind)) body=options([[q("supplied"),true],[q("no"),false]]);
  if (kind === "side") {
    body=options([["A","A"],["B","B"]]);
    help=index;
  }
  if (kind === "sku") {
    const plan = screen.plan;
    const selected = screen.wants_part || screen.current || "";
    const codes = (screen.barcode || []).map(row=>'<option value="'+h(row.part_no)+'">'+h(row.model_name)+'</option>').join("");
    body = warning(plan)+promptField(str("품번","料号"),selected).replace('id="answer-text"','id="answer-text" list="known-parts"')+
      '<datalist id="known-parts">'+codes+'</datalist><div class="choices">'+
      (screen.wants_part ? choice(q("usePlan"),screen.wants_part,false,screen.wants_part) : "")+
      choice(q("skip"),"")+'</div>';
    help = index === "single" ? q("skuHint") : index+" · "+q("skuHint");
    extra = button("next","submit_answer");
  }
  if (kind === "count") body=options(Array.from({length:7},(_,i)=>[String(i),i]));
  if (kind === "attachment") body=options(["damper","label","sticker","screw","other"].map(key=>[q(key),key]));
  if (kind === "attachment-check") {
    body=options(["presence","position"].map(key=>[q(key),key]));
    help=screen.answers["attachment-name:"+index] || q(screen.answers["attachment:"+index] || "other");
  }
  if (kind === "attachment-tolerance") {
    body=options(["strict","normal","wide"].map(key=>[q(key),key]));
    help=q("toleranceHint");
  }
  if (kind === "advanced-info") body=options([[q("again"),true]]);
  if (kind === "archive-choice") {
    body=options([[q("archive"),"archive"],[q("newRecipe"),"new"]]);
    help=q("archiveHint");
  }
  if (kind === "similar-check") {
    const a=screen.answers;
    const attachments=Array.from({length:a.count},(_,n)=>{
      const i=n+1;
      return (localized(screen.template.attachments?.[n]) || a["attachment-name:"+i] ||
        q(a["attachment:"+i]))+" · "+q(a["attachment-check:"+i]);
    });
    const assigned=a.split?"Cam1 "+a["side:Cam1"]+" / Cam2 "+a["side:Cam2"]+" · A/B":"Cam1";
    const checks=[assigned, str("앞뒤","正反")+" "+q(a.flip?"supplied":"no"),
      str("위아래","上下")+" "+q(a.rotate?"supplied":"no"), ...attachments];
    body='<p class="callout">'+h(q("imported")+" · "+localized(screen.template.model)+" · "+
      localized(screen.template.part))+'</p><ul>'+checks.map(row=>'<li>'+h(row)+'</li>').join("")+
      '</ul>'+options([[q("similarUse"),true]])+button("new","new",false);
    help=q("similarHint");
  }
  node.innerHTML=card(title, (kind!=="sku"?warning(screen.plan):"")+body,
    {progress:statsBar(screen.index,screen.total),help,foot:questionFooter(extra)});
}
function caseInfo(scenario) {
  const {id, labels} = scenario;
  if (id === "good") return ["normalCase","normal",""];
  if (id === "invalid") return ["invalidCase","empty",""];
  if (id.endsWith("back-side")) return ["flipped","rotated",""];
  if (id.endsWith("upside-down")) return ["rotated","rotated",""];
  if (scenario.item === "shape") return ["wrongSide","rotated",""];
  if (id.endsWith("-position")) return ["moved","rotated",localized(labels)];
  return ["missingCase","missing",localized(labels).split(" · ")[0]];
}
function renderTake() {
  const [instruction,diagram,name] = caseInfo(screen.case);
  const headline = instruction === "missingCase" ? str(name+"을(를) 뺀 부품을 올려 주세요","请取下「"+name+"」后放入部件") : q(instruction);
  const old = screen.parts_seen || [];
  const sourceSelect = screen.picpath ? button("choosePic","picpath",false)+'<select id="picpath-choices" hidden></select>' : "";
  const body = '<div class="gallery"><div class="illustration"><div class="diagram '+h(diagram)+'"><span></span><span></span><span></span></div><strong>'+
    h(name||q(instruction))+'</strong></div><div>'+
    '<label class="label" for="sample-file">'+h(q("localFile"))+'</label><input id="sample-file" type="file" accept="image/png,image/jpeg,image/bmp">'+sourceSelect+
    (savedFile?'<p class="tip">'+h(savedFile.name)+'</p>':"")+
    '<label class="label" for="physical">'+h(q("physical"))+'</label><select id="physical"><option value="new">'+h(q("physicalFresh"))+'</option>'+
    old.map((id,i)=>'<option value="'+h(id)+'">'+h(q("existingPhysical"))+' '+(i+1)+'</option>').join("")+'</select>'+
    '<label class="confirm"><input id="confirm-physical" type="checkbox"> '+h(q("confirmPhysical"))+'</label></div></div>';
  node.innerHTML=card(headline,body,{progress:statsBar(screen.received,screen.total_samples,
    screen.case.slot+" · "+screen.current+"/"+screen.required),
    help:q("photoHint")+" "+q(screen.picpath?"picHint":"photoSource")+" "+q("originHint"),
    foot:workflowFooter(button("savePhoto","save_photo"))});
}
function renderLocate() {
  const info = screen.slot+" · "+localized(screen.labels);
  const title = screen.item_type==="shape"?q("locateShape"):q("locate");
  const body='<p class="tip">'+h(info)+'</p><div class="canvas-wrap"><canvas id="part-picture"></canvas></div>'+
    '<div class="choices">'+(screen.box?button("acceptBox","confirm_box")+button("draw","draw_box",false):button("saveBox","confirm_box"))+
    (screen.item_type==="presence" && !screen.similar?button("propose","suggest",false):"")+
    button("prevBox","undo_position",false)+'</div>';
  node.innerHTML=card(title,body,{help:q(screen.similar?(screen.box?"scaledHint":"scaledMissing"):
    (screen.box?"locationHint":"manualBoxHint")),foot:workflowFooter(adv())});
  attachCanvas();
}
function renderTeach() {
  const failures=(screen.failures||[]).map(item=>'<div class="callout"><strong>'+h(item.slot+" · "+localized(item.labels))+'</strong> · '+h(q("teachFail"))+
    ' '+button("more","more",false,'data-slot="'+h(item.slot)+'" data-case="'+h(item.case)+'"')+'</div>').join("");
  node.innerHTML=card(q("teach"),failures+button("teachGo","teach")+' '+button("prevBox","undo_position",false),{foot:workflowFooter(adv())});
}
function editChoices() {
  return '<div class="choices">'+choiceEdit("addItem","attachments")+choiceEdit("adjust","regions")+choiceEdit("addPicture","samples")+'</div>';
}
function choiceEdit(label,mode) {
  return button(label,"edit",false,'data-edit="'+h(mode)+'"');
}
function renderVerify() {
  const rows=(screen.failures||[]).map(fail=>{
    const values = Object.values(fail.items || {}).filter(item=>item.status!=="OK");
    return '<li>'+h([fail.slot,fail.case_id,q("expected")+" "+q("status"+fail.expected),q("result")+" "+q("status"+fail.overall)].join(" · "))+
      '<details><summary>'+h(q("reasons"))+'</summary>'+h(values.map(v=>v.reason).join(" · "))+'</details></li>';
  }).join("");
  node.innerHTML=card(q(screen.failed?"verifyFail":"verify"),
    screen.failed ? '<ol class="short-list">'+rows+'</ol><p>'+h(q("reviseInfo"))+'</p>'+editChoices()
                  : '<p class="callout ok">'+h(q("separated"))+'</p>'+button("verifyGo","validate"),
    {help:q("verifyInfo"),foot:workflowFooter(adv())});
}
function signFields() {
  return '<div class="form-row"><div><label class="label" for="confirmed">'+h(q("confirmName"))+'</label><input id="confirmed" maxlength="64" autocomplete="off"></div>'+
    '<div><label class="label" for="why">'+h(q("reason"))+'</label><input id="why" maxlength="300"></div></div>';
}
function renderActivate() {
  node.innerHTML=card(q("validated"),signFields(),
    {help:q("nameNote"),foot:workflowFooter(button("activate","sign_apply"))});
}
function renderDone() {
  const versions=screen.rollback?.map(version=>'<option value="'+numeric(version)+'">v'+numeric(version)+'</option>').join("") || "";
  const body = '<p class="callout ok">'+h(q("active"))+' v'+numeric(screen.active)+'</p>'+
    (versions?'<details><summary>'+h(q("rollback"))+'</summary><p>'+h(q("rollbackHelp"))+'</p>'+
     '<select id="rollback-version">'+versions+'</select>'+signFields()+button("rollback","sign_rollback")+'</details>'
     :'<p>'+h(q("rollbackEmpty"))+'</p>')+'<p>'+h(q("reviseInfo"))+'</p>'+editChoices();
  node.innerHTML=card(q("approval"),body,{foot:workflowFooter(adv(),false)});
}
function renderHistoric() {
  const archive=screen.archive;
  const body=Number.isInteger(archive.photos)?'<p class="callout ok">'+h(q("historicPhotos"))+' '+numeric(archive.photos)+' · '+
      h(q("historicDifference"))+' '+numeric(archive.different_photos)+'</p>':"";
  node.innerHTML=card(q("historicTitle"),body+'<p>'+h(q("historicProof"))+'</p>'+
    '<details><summary>'+h(q("advanced"))+'</summary><code>'+h(archive.sha256)+'</code></details>',
    {help:q("historicInfo"),foot:workflowFooter(adv(),false)});
}
function render() {
  document.documentElement.lang=lang;
  document.querySelectorAll("[data-lang]").forEach(button=>button.setAttribute("aria-pressed",String(button.dataset.lang===lang)));
  if (!screen) return;
  if (screen.state==="aliases") return renderAliases();
  if (screen.state==="templates") return renderTemplates();
  if (screen.drafts) return renderLanding();
  if (screen.state==="question" || screen.state==="review") return renderQuestion();
  if (screen.state==="prepare") {
    const part=screen.answers.part;
    const count=screen.answers.count;
    const label=screen.answers.newModel || screen.answers["new-model"] || screen.answers.model;
    return void(node.innerHTML=card(q("prepare"),'<p class="callout ok">'+h(label+" · "+part)+" · "+numeric(count)+'</p>'+
      button("take","prepare"),{foot:questionFooter()}));
  }
  ({take:renderTake,locate:renderLocate,teach:renderTeach,verify:renderVerify,activate:renderActivate,done:renderDone,
    historic:renderHistoric})[screen.state]?.();
}
function attachCanvas(useSuggestion=true) {
  const canvas=document.querySelector("#part-picture");
  const ctx=canvas.getContext("2d");
  const [width,height]=screen.size;
  canvas.width=width; canvas.height=height;
  const [model_id,part_id,version]=screen.selected;
  const sample=new Image();
  sample.src="/api/sample-image?"+new URLSearchParams({model_id,part_id,version,sample_id:screen.reference});
  if (!box && screen.box && useSuggestion) box=screen.box;
  function draw() {
    if (!canvas.isConnected) return;
    ctx.fillStyle="#d5e0eb";
    ctx.fillRect(0,0,width,height);
    if (sample.complete && sample.naturalWidth) ctx.drawImage(sample,0,0,width,height);
    if (box) {
      ctx.lineWidth=Math.max(2,width/186);
      ctx.strokeStyle="#a6f94e";
      ctx.strokeRect(...box);
      ctx.fillStyle="#b7ee5430";
      ctx.fillRect(...box);
    }
  }
  function xy(event) {
    const bound=canvas.getBoundingClientRect();
    return [Math.max(0,Math.min(width,Math.round((event.clientX-bound.left)*width/bound.width))),
            Math.max(0,Math.min(height,Math.round((event.clientY-bound.top)*height/bound.height)))];
  }
  sample.addEventListener("load",draw);
  canvas.addEventListener("pointerdown",event=>{
    dragging=xy(event);
    canvas.setPointerCapture(event.pointerId);
  });
  canvas.addEventListener("pointermove",event=>{
    if (!dragging) return;
    const [x,y]=xy(event), [a,b]=dragging;
    box=[Math.min(x,a),Math.min(y,b),Math.abs(x-a),Math.abs(y-b)];
    draw();
  });
  canvas.addEventListener("pointerup",event=>{
    if (!dragging) return;
    const [x,y]=xy(event), [a,b]=dragging;
    box=[Math.min(x,a),Math.min(y,b),Math.abs(x-a),Math.abs(y-b)];
    dragging=null;
    draw();
  });
  canvas.addEventListener("pointercancel",()=>{dragging=null;});
  draw();
}
async function imagePayload(file) {
  if (!file || file.size>12*1024*1024) throw new Error(q("noAnswer"));
  return new Promise((resolve,reject)=>{
    const reader=new FileReader();
    reader.onload=()=>resolve(String(reader.result).split(",")[1]);
    reader.onerror=reject;
    reader.readAsDataURL(file);
  });
}

node.addEventListener("change",event=>{
  if (event.target.id==="sample-file") {savedFile=event.target.files[0];savedOriginal=null;}
  if (event.target.id==="picpath-choices") {savedOriginal=event.target.value;savedFile=null;}
});
node.addEventListener("click",async event=>{
  if (busy) return;
  const control=event.target.closest("[data-action],[data-answer],[data-load],[data-template]");
  if (!control) return;
  if (control.hasAttribute("data-answer")) return void call("answer",{step:screen.step,value:JSON.parse(control.dataset.answer)});
  if (control.hasAttribute("data-load")) return void call("state",{interview_id:control.dataset.load});
  if (control.hasAttribute("data-template")) return void call("new_similar",{template:JSON.parse(control.dataset.template)});
  const action=control.dataset.action;
  try {
    if (action==="submit_answer") return void call("answer",{step:screen.step,value:document.querySelector("#answer-text").value});
    if (action==="save_alias" || action==="remove_alias") {
      const row=control.closest(".alias-row");
      const wj_model=row.dataset.wjModel || row.querySelector('[name="wj_model"]').value.trim();
      const model_code=action==="remove_alias"?null:row.querySelector('[name="model_code"]').value.trim();
      if (!wj_model || model_code==="") return notify(q("noAnswer"));
      if (action==="remove_alias" && !window.confirm(q("aliasRemovePrompt"))) return;
      return void call("alias_save",{wj_model,model_code,previous_model_code:row.dataset.previous || null});
    }
    if (action==="picpath") {
      const [active,wanted]=[screen.interview_id,screen.case.slot];
      const data=await request("/api/picpath");
      const input=document.querySelector("#picpath-choices");
      if (screen.interview_id!==active || screen.case?.slot!==wanted || !input) return;
      const images=(data.images||[]).filter(image=>!image.camera || image.camera===wanted);
      input.hidden=false;
      input.innerHTML='<option value="">'+h(images.length?q("choosePic"):q("noPic"))+'</option>'+
        images.map(image=>'<option value="'+h(image.id)+'">'+h(image.label)+'</option>').join("");
      return;
    }
    if (action==="save_photo") {
      const [physical,confirmed]=[document.querySelector("#physical").value,document.querySelector("#confirm-physical").checked];
      if (physical==="new" && !confirmed) return notify(q("confirmPhysical"));
      const data=savedOriginal?{picpath_id:savedOriginal}:{image_b64:await imagePayload(savedFile)};
      return void call("sample",{...data,physical,new_physical:confirmed});
    }
    if (action==="draw_box") {box=null;return attachCanvas(false);}
    if (action==="confirm_box") return void (box && Math.min(box[2],box[3])>=4?call("position",{box}):notify(q("manualBoxHint")));
    if (action==="sign_apply" || action==="sign_rollback") {
      const name=document.querySelector("#confirmed").value.trim();
      const reason=document.querySelector("#why").value.trim();
      if (!name||!reason) return notify(q("noAnswer"));
      return void call(action==="sign_apply"?"activate":"rollback",{confirmed_name:name,reason,
        target_version:Number(document.querySelector("#rollback-version")?.value||0)});
    }
    if (action==="edit") return void call("edit",{edit:control.dataset.edit});
    if (action==="more") return void call("more",{slot:control.dataset.slot,case:control.dataset.case});
    return void call(action);
  } catch (error) {
    notify(error.message);
  }
});
document.querySelector("header").addEventListener("click",async event=>{
  const control=event.target.closest("[data-lang]");
  if (!control || busy) return;
  try {
    const data=await request("/api/preferences",{language:control.dataset.lang});
    const textInput=document.querySelector("#answer-text");
    const answer=textInput?.value;
    lang=data.language;render();
    if (textInput && document.querySelector("#answer-text")) document.querySelector("#answer-text").value=answer;
  } catch (error) {notify(error.message);}
});
(async()=>{
  try {
    const pending=new URLSearchParams(location.search).get("draft");
    const prefs=await request("/api/preferences");
    lang=prefs.language||"ko";render();
    await call(pending?"state":"list",pending?{interview_id:pending}:{});
  } catch(error) {notify(error.message);}
})();

window.wjBrowserReady = true;
