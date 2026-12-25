import { useEffect, useRef, useState } from 'react';
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/react';
import { ChevronDown, ClipboardCheck, ListPlus, Plus, Search, Undo2, X } from 'lucide-react';
import { isAxiosError } from 'axios';
import { useAuth } from '@/contexts/AuthContext';
import { useLang } from '@/i18n';
import api from '@/lib/api';
import EcoPartPicker from './EcoPartPicker';
import {
  addParts, completion, draftKey, fillBlanks, readDraft, savePayload, startDocument, validStock,
  type Detail, type Document, type Field, type PartOption, type Snapshot,
} from './workflow';
import './editor.css';

type Props = { ecoId: number | null; onClose: () => void; onSaved: () => void };
type Pane = 'parts' | 'review' | null;

function messageFor(error: unknown, zh: boolean) {
  const t = (ko: string, cn: string) => zh ? cn : ko;
  const response = isAxiosError(error) ? error.response : null;
  const detail = response?.data?.detail;
  if (detail === 'legacy_details') return t('기존 품번 연결이 누락되거나 중복되어 수정할 수 없습니다.', '原料号缺少关联或存在重复，无法编辑。');
  if (detail === 'part_exists') return t('이미 등록된 신규 품번이 있습니다. 해당 행을 제외하고 검색에서 다시 선택하세요.', '新增料号已存在，请移除后重新搜索选择。');
  if (response?.status === 409) return t('다른 변경이 있습니다. 임시저장 후 최신 내용을 다시 열어 비교하세요.', '数据已变更。请保存草稿并重新打开最新记录进行核对。');
  if (response?.status === 403) return t('ECO 권한을 확인하세요.', '请检查 ECO 权限。');
  if (response?.status === 404) return t('ECO를 찾을 수 없습니다. 목록을 새로고침하세요.', '未找到 ECO，请刷新列表。');
  if (response?.data?.eco_no) return t('ECO 번호가 중복되었거나 올바르지 않습니다.', 'ECO 编号重复或无效。');
  if (response?.status === 400) return t('품번, 재고 수량과 입력 형식을 확인하세요.', '请检查料号、库存数量及输入格式。');
  return t('서버 응답을 확인하지 못했습니다. 다시 시도하세요.', '未能确认服务器响应，请重试。');
}

function Stock({ part, zh }: { part: PartOption; zh: boolean }) {
  if (part.stock_state !== 'ok' || part.stock_qty === null || !part.stock_at) {
    return <span className="ee-warn">{part.stock_state === 'unlinked' ? (zh ? '未关联' : '미연결')
      : part.stock_state === 'pending' ? (zh ? '待登记' : '등록 전') : (zh ? '未采集' : '미수집')}</span>;
  }
  const date = new Date(part.stock_at);
  const time = date.toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' });
  return <span title={`${zh ? '生产规格' : '생산 사양'} #${part.part_spec_id} · ${part.valid_from} · ${time} Shanghai`}>
    <strong>{part.stock_qty.toLocaleString()}</strong>
    <time dateTime={part.stock_at}>{time.slice(5, 16)}</time>
  </span>;
}

export default function EcoEditor({ ecoId, onClose, onSaved }: Props) {
  const { lang } = useLang();
  const { user } = useAuth();
  const zh = lang === 'zh';
  const t = (ko: string, cn: string) => zh ? cn : ko;
  const key = user ? draftKey(user.id, ecoId) : '';
  const [stored, setStored] = useState(() => key ? readDraft(key) : null);
  const [base, setBase] = useState<Document | null>(() => ecoId ? null : startDocument());
  const [doc, setDoc] = useState<Document | null>(base);
  const [dirty, setDirty] = useState(false);
  const [drafted, setDrafted] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [dates, setDates] = useState(false);
  const [pane, setPane] = useState<Pane>(null);
  const pending = useRef(false);
  const plus = useRef<HTMLButtonElement>(null);
  const review = useRef<HTMLButtonElement>(null);
  const aside = useRef<HTMLElement>(null);
  const [picked, setPicked] = useState(0);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    if (!ecoId) return;
    const controller = new AbortController();
    api.get<Snapshot>(`/ecos/${ecoId}/editor/`, { signal: controller.signal }).then(({ data }) => {
      if (controller.signal.aborted) return;
      if (!data.version || data.header.id !== ecoId || !Array.isArray(data.details)) throw new Error();
      const initial = startDocument(data);
      setBase(initial);
      setDoc(initial);
    }).catch(e => { if (!controller.signal.aborted) setError(messageFor(e, zh)); });
    return () => controller.abort();
  }, [ecoId, attempt, zh]);

  useEffect(() => {
    if (!dirty && !saving) return;
    const guard = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = true; };
    window.addEventListener('beforeunload', guard);
    return () => window.removeEventListener('beforeunload', guard);
  }, [dirty, saving]);

  useEffect(() => {
    if (pane === 'review') aside.current?.focus();
  }, [pane]);

  function leavePicker() {
    return !picked || window.confirm(t(
      `선택만 한 품번 ${picked}개는 추가되지 않습니다. 계속할까요?`,
      `已勾选的 ${picked} 个料号还未添加，确定继续吗？`,
    ));
  }
  function dismissPane(added = false) {
    if (!added && !leavePicker()) return;
    setPicked(0);
    setPane(null);
    const focus = pane === 'parts' ? plus : review;
    requestAnimationFrame(() => focus.current?.focus());
  }
  function close() {
    if (!pending.current && leavePicker() && (!dirty || window.confirm(t('임시저장하지 않은 변경을 버리고 닫을까요?', '放弃未存为草稿的更改并关闭？')))) onClose();
  }
  function change(next: Document) {
    setDoc(next);
    setDirty(true);
    setDrafted(false);
    setError('');
  }
  function discardDraft() {
    try { sessionStorage.removeItem(key); } catch { /* tab storage unavailable */ }
    setStored(null);
  }
  function saveDraft() {
    if (!key || !leavePicker()) return;
    try {
      sessionStorage.setItem(key, JSON.stringify(doc));
      setDirty(false);
      setDrafted(true);
      setError('');
    } catch { setError(t('임시저장이 불가능합니다. 브라우저 저장 공간을 확인하세요.', '无法保存草稿，请检查浏览器存储空间。')); }
  }
  async function save() {
    if (!doc || pending.current) return;
    pending.current = true;
    setSaving(true);
    setError('');
    try {
      const { data } = await api.post('/ecos/save/', savePayload(ecoId, doc));
      if (!data?.id || (ecoId && ecoId !== data.id)) throw new Error();
      discardDraft();
      onSaved();
    } catch (e) {
      setError(messageFor(e, zh));
    } finally {
      pending.current = false;
      setSaving(false);
    }
  }

  const rows = doc?.details ?? [];
  const h = doc?.header;
  const { closed, status } = completion(rows);
  const fresh = rows.filter(d => d.part.id === null);
  const removed = doc?.excluded.filter(d => d.id !== null) ?? [];
  const unknown = rows.filter(d => d.part.stock_state !== 'ok').length;
  const blank = rows.filter(d => !d.change_details.trim() && !h?.change_details.trim()).length;
  const stale = doc && base && doc.version !== base.version;
  const cleared = h && base ? (Object.keys(h) as Field[]).filter(k => base.header[k] && !h[k]) : [];
  const issues = [
    !h?.eco_no.trim() && t('ECO 번호를 입력하세요.', '请填写 ECO 编号。'),
    !rows.length && t('품번을 한 개 이상 추가하세요.', '请至少添加一个料号。'),
    rows.length > 500 && t('한 ECO에 품번은 500개까지 가능합니다.', '每份 ECO 最多可添加 500 个料号。'),
    h && (!validStock(h.inventory_finished) || !validStock(h.inventory_material)) && t('재고 수량은 0 이상의 정수로 입력하세요.', '库存数量必须是非负整数。'),
    stale && t('서버 원본이 변경된 임시저장본입니다. 최신 ECO에서 변경 내용을 다시 확인하세요.', '原始数据已更新，请在最新 ECO 中重新核对。'),
  ].filter(Boolean);
  const labels = {
    eco_no: t('ECO 번호', 'ECO 编号'), customer: t('고객사', '客户'), eco_model: t('적용 모델', '适用型号'),
    received_date: t('접수일', '接收日期'), applicable_date: t('적용 예정일', '计划实施日'),
    applicable_work_order: t('적용 작업지시', '适用工单'), prepared_date: t('제정일', '制定日'),
    issued_date: t('발표일', '发布日期'), due_date: t('완료 목표일', '预计完成日'),
    change_reason: t('변경 사유', '变更原因'), change_details: t('공통 변경 내용', '共通变更内容'),
    inventory_finished: t('완제품 재고 (EA)', '成品库存 (EA)'), inventory_material: t('자재 재고 (EA)', '材料库存 (EA)'),
    storage_action: t('재고 처리 방법', '库存处理方式'),
  };
  function field(k: Field) {
    if (!h || !doc) return null;
    const props = {
      id: k, value: h[k], required: k === 'eco_no',
      onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
        change({ ...doc, header: { ...h, [k]: e.target.value } }),
    };
    const stock = k.startsWith('inventory_');
    return <label className={`ee-field ee-${k}`}><span>{labels[k]}{props.required && <b> *</b>}</span>
      {k.startsWith('change_') ? <textarea {...props} rows={2} /> :
        <input {...props} type={k.endsWith('_date') ? 'date' : 'text'} data-autofocus={props.required || undefined}
          maxLength={k === 'eco_no' ? 50 : ['customer', 'eco_model'].includes(k) ? 100 : stock ? 10 : 200}
          inputMode={stock ? 'numeric' : undefined} placeholder={stock ? t('미확인', '未确认') : undefined} />}
    </label>;
  }
  function editRow(target: Detail, updates: Partial<Detail>) {
    if (doc) change({ ...doc, details: rows.map(d => d === target ? { ...d, ...updates } : d) });
  }
  function add(parts: PartOption[]) {
    if (!doc) return;
    change(addParts(doc, parts));
    if (pane && window.matchMedia('(max-width: 1039px)').matches &&
      (!picked || aside.current?.querySelector('.ep-search'))) dismissPane(true);
  }

  return <Dialog open onClose={() => { if (!saving) { if (pane) dismissPane(); else close(); } }} className="ee-layer">
    <div className="ee-backdrop" aria-hidden="true" />
    <div className="ee-position">
      <DialogPanel className={`ee-window${pane ? ' ee-split' : ''}`} onKeyDown={e => {
        if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k' && doc && !saving && !stored) {
          e.preventDefault();
          setPane('parts');
          aside.current?.querySelector('input')?.focus();
        }
      }}>
        <header className="ee-heading">
          <DialogTitle>{ecoId ? t('ECO 수정', '编辑 ECO') : t('새 ECO 등록', '新增 ECO')}</DialogTitle>
          {doc && <strong className={`ee-tag ee-${status}`}>{status}</strong>}
          {doc && !stored && <button className="ee-link ee-find" disabled={saving} onClick={() => setPane('parts')}>
            <Search size={16}/>{t('품번 찾기', '查找料号')}<kbd>Ctrl K</kbd>
          </button>}
          <button className="ee-link ee-x" onClick={close} disabled={saving} aria-label={t('닫기', '关闭')}><X size={19}/></button>
        </header>
        {error && <div className="ee-alert" role="alert">{error} {!doc && <button onClick={() => { setError(''); setAttempt(n => n + 1); }}>{t('다시 시도', '重试')}</button>}</div>}
        {!doc && !error && <p className="ee-notice" role="status">{t('불러오는 중…', '加载中…')}</p>}
        {stored && doc && <div className="ee-notice">
          <strong>{t('이 탭에 임시저장된 ECO', '此标签页的草稿')} · {stored.header.eco_no || '—'} ({stored.details.length})</strong>
          {stored.version !== doc.version && <p>{t('원본이 변경되었습니다. 복원 후 비교만 가능합니다.', '原记录已更新，恢复后仅可对比。')}</p>}
          <button className="ee-primary" onClick={() => { setDoc({ ...stored, details: stored.details.map(d =>
            ({ ...d, part: doc.details.find(r => r.part.id === d.part.id)?.part ?? d.part })) });
            setStored(null); setDrafted(true); }}>{t('복원', '恢复')}</button>
          <button className="ee-link" onClick={discardDraft}>{t('임시저장본 삭제', '删除草稿')}</button>
        </div>}
        {doc && h && !stored && <div className="ee-body">
          <fieldset disabled={saving} className="ee-left">
            <div className="ee-scroll">
              {stale && <div className="ee-alert">{t('이전 버전의 임시저장본입니다. 최신 원본을 확인하세요.', '草稿版本已过期，请查看最新记录。')}
                <details>
                  <summary>{t('최신 원본과 비교', '对比最新记录')}</summary>
                  {base && (Object.keys(labels) as Field[]).filter(k => base.header[k] !== h[k]).map(k =>
                    <p key={k}>{labels[k]} · {base.header[k] || '—'} → {h[k] || '—'}</p>)}
                  {base?.details.map(d => <p key={d.id}>{d.part.part_no} · {d.status} · {d.change_details}</p>)}
                </details>
                <button onClick={() => { if (base && window.confirm(t('임시저장본을 삭제하고 최신 내용을 열까요?', '删除草稿并打开最新内容？'))) {
                  discardDraft(); setDoc(base); setDirty(false); setDrafted(false);
                } }}>{t('최신 원본 열기', '打开最新记录')}</button></div>}
              <div className="ee-section ee-between">
                <h3>{t('기본 정보', '基本信息')}</h3>
                <button className="ee-link" aria-expanded={dates} onClick={() => setDates(!dates)}>
                  {t('문서 일정', '文件日期')}<ChevronDown size={15}/></button>
              </div>
              <div className="ee-grid">
                {field('eco_no')}{field('customer')}{field('eco_model')}
                {field('received_date')}{field('applicable_date')}{field('applicable_work_order')}
                {dates && <>{field('prepared_date')}{field('issued_date')}{field('due_date')}</>}
              </div>
              <div className="ee-grid ee-two">{field('change_reason')}{field('change_details')}</div>
              <div className="ee-section ee-between ee-parts">
                <h3>{t('적용 품번', '适用料号')} <b>{rows.length}</b></h3>
                <button className="ee-link" disabled={!h.change_details.trim() || !rows.some(r => !r.change_details.trim())}
                  onClick={() => change(fillBlanks(doc))}><ListPlus size={16}/>{t('빈 행에 공통 내용 적용', '空白行套用共通内容')}</button>
              </div>
              <table className="ee-table" aria-label={t('품번별 변경 내용', '各料号变更内容')}>
                <thead><tr>
                  <th>Part No. <button className="ee-plus" ref={plus} aria-label={t('품번 추가', '添加料号')} title={t('품번 추가', '添加料号')}
                    onClick={() => setPane('parts')}><Plus size={16} strokeWidth={2.25} aria-hidden/></button></th>
                  <th>{t('변경 내용', '变更内容')}</th><th>{t('재고', '库存')} EA</th><th>{t('상태', '状态')}</th><th aria-label={t('제외', '移除')}/>
                </tr></thead>
                <tbody>{rows.map(row => {
                  const part = row.part;
                  const name = [part.description, part.model_code].filter(Boolean).join(' · ');
                  return <tr key={part.part_no}>
                    <td><strong>{part.part_no}</strong>{!part.id && <b> {t('신규', '新增')}</b>}
                      <span title={name}>{name}</span></td>
                    <td><textarea rows={1} aria-label={part.part_no + ' ' + t('변경 내용', '变更内容')}
                      value={row.change_details} onChange={e => editRow(row, { change_details: e.target.value })}/></td>
                    <td><Stock part={part} zh={zh}/></td>
                    <td><select className={`ee-${row.status}`} aria-label={part.part_no + ' ' + t('상태', '状态')}
                      value={row.status} onChange={e => editRow(row, { status: e.target.value as Detail['status'] })}>
                      <option>OPEN</option><option>CLOSED</option>
                    </select></td>
                    <td><button className="ee-link ee-remove" aria-label={part.part_no + ' ' + t('제외', '移除')}
                      onClick={() => change({ ...doc, details: rows.filter(d => d !== row), excluded: [...doc.excluded, row] })}><X size={16}/></button></td>
                  </tr>;
                })}</tbody>
              </table>
              {!rows.length && <button className="ee-empty" onClick={() => setPane('parts')}><Plus size={16}/>{t('품번 검색 및 추가', '搜索并添加料号')}</button>}
              {doc.excluded.map(d => <button className="ee-link" key={d.part.part_no} onClick={() => add([d.part])}>
                <Undo2 size={15}/>{d.part.part_no} {t('제외 취소', '撤销移除')}</button>)}
              {rows.length > 0 && <div className="ee-caption">{t('생산 재고 수집 시각 · 상하이', '生产库存采集时间 · 上海')}
                {unknown > 0 && <span className="ee-warn"> · {t('확인 필요', '待确认')} {unknown}</span>}</div>}
              <details className="ee-stock">
                <summary>{t('재고 처리', '库存处理')}<span>{h.storage_action || (h.inventory_finished || h.inventory_material ? t('수량 입력됨', '已填数量') : t('미입력', '未填写'))}</span></summary>
                <div className="ee-grid">{field('inventory_finished')}{field('inventory_material')}{field('storage_action')}</div>
                <div className="ee-caption">{t('ECO 전체 확인 수량입니다. 조회 재고와 합산하지 않습니다.', '单独记录整份 ECO 的核实数量，不与查询库存相加。')}</div>
              </details>
            </div>
            <footer className="ee-foot ee-between">
              <div><progress max={rows.length || 1} value={closed} aria-label={t('완료', '已完成')}/>
                {t('완료', '完成')} {closed}/{rows.length}{!!fresh.length && <b> · {t('신규', '新增')} {fresh.length}</b>}</div>
              <div>
                <button className="ee-secondary" onClick={saveDraft} disabled={!key || drafted || !!stale}>{drafted ? t('이 탭에 임시저장됨', '草稿已存于本页') : t('임시저장', '存为草稿')}</button>
                <button className="ee-primary" ref={review} onClick={() => { if (leavePicker()) { setPicked(0); setPane('review'); } }}><ClipboardCheck size={16}/>{t('저장 검토', '保存前核对')}</button>
              </div>
            </footer>
          </fieldset>
          {pane && <aside className="ee-aside" ref={aside} tabIndex={-1} aria-label={pane === 'parts' ? t('품번 추가', '添加料号') : t('저장 검토', '保存前核对')}>
            {pane === 'parts' ? <EcoPartPicker selected={rows.map(r => r.part)} onAdd={add} onClose={() => dismissPane()} onPending={setPicked} zh={zh}/> :
              <section className="ee-review">
                <div className="ee-between"><h3>{t('저장 검토', '保存前核对')}</h3>
                  <button className="ee-link" disabled={saving} onClick={() => dismissPane()} aria-label={t('검토 닫기', '关闭核对')}><X size={18}/></button></div>
                <div className="ee-checks">
                  {[[labels.eco_no, h.eco_no || '—'], [t('진행 상태', '进度'), `${status} · ${closed}/${rows.length}`],
                    [t('적용 품번', '适用料号'), rows.length], [t('신규 등록 예정', '待新增料号'), fresh.length],
                    [labels.applicable_date, h.applicable_date || t('미정', '未定')], [labels.applicable_work_order, h.applicable_work_order || '—']
                  ].map(([label, value]) => <div className="ee-between" key={label}><span>{label}</span><strong>{value}</strong></div>)}
                  {!!fresh.length && <h4>{t('공용 품번 목록에 등록', '将登记至共用料号清单')}</h4>}
                  {fresh.map(d => <p key={d.part.part_no}>{d.part.part_no} · {d.part.description} {d.part.model_code}</p>)}
                  {!!removed.length && <p className="ee-warn">{t('이 ECO에서 제외', '从此 ECO 移除')} · {removed.map(d => d.part.part_no).join(', ')}</p>}
                  {!!cleared.length && <p className="ee-warn">{t('값 삭제', '清空字段')} · {cleared.map(k => labels[k]).join(', ')}</p>}
                  {!!unknown && <p className="ee-warn">{t('재고 확인 필요', '库存待核对')} · {unknown}</p>}
                  {!!blank && <p className="ee-warn">{t('변경 내용 미입력', '未填变更内容')} · {blank}</p>}
                  {issues.map(s => <p className="ee-alert" role="alert" key={String(s)}>{s}</p>)}
                </div>
                <button className="ee-primary" disabled={!!issues.length || saving} onClick={save}>
                  {saving ? t('저장 중…', '保存中…') : t('ECO 저장 확정', '确认保存 ECO')}</button>
                <button className="ee-link" disabled={saving} onClick={() => dismissPane()}>{t('계속 편집', '继续编辑')}</button>
              </section>}
          </aside>}
        </div>}
      </DialogPanel>
    </div>
  </Dialog>;
}
