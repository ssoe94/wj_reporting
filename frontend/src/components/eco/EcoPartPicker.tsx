import { useEffect, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, Plus, Search, X } from 'lucide-react';
import api from '@/lib/api';
import { normalizePart, type PartOption } from './workflow';
import { ambiguousNumbers, checkedPage, readPartNumbers, reviewPartNumbers, type PartPage } from './partPicker';
import './picker.css';

interface Props {
  selected: PartOption[];
  onAdd: (parts: PartOption[]) => void;
  onClose: () => void;
  onPending: (count: number) => void;
  zh: boolean;
}

type Tab = 'search' | 'bulk' | 'new';
const emptyPart = { part_no: '', description: '', model_code: '' };
const endpoint = '/ecos/part-options/';

function highlight(text: string, query: string) {
  const i = text.toUpperCase().indexOf(query);
  if (!query || i < 0) return text;
  return <>{text.slice(0, i)}<mark>{text.slice(i, i + query.length)}</mark>{text.slice(i + query.length)}</>;
}

export default function EcoPartPicker({ selected, onAdd, onClose, onPending, zh }: Props) {
  const t = (ko: string, cn: string) => zh ? cn : ko;
  const tabs = { search: t('품번 검색', '搜索料号'), bulk: t('일괄 입력', '批量输入'), new: t('신규 등록', '新增料号') };
  const [tab, setTab] = useState<Tab>('search');
  const [query, setQuery] = useState('');
  const [page, setPage] = useState(1);
  const [checked, setChecked] = useState<PartOption[]>([]);
  const [paste, setPaste] = useState('');
  const [part, setPart] = useState(emptyPart);
  const [confirmed, setConfirmed] = useState(false);
  const list = useRef<HTMLDivElement>(null);
  const search = useRef<HTMLInputElement>(null);
  const used = new Set(selected.map(p => normalizePart(p.part_no)));
  const picks = checked.filter(p => !used.has(normalizePart(p.part_no)));
  useEffect(() => { onPending(picks.length); }, [picks.length, onPending]);
  const picked = new Set(picks.map(p => normalizePart(p.part_no)));
  const numbers = useMemo(() => readPartNumbers(paste), [paste]);
  const no = normalizePart(part.part_no);
  const term = tab === 'bulk' ? paste : tab === 'new' ? no : normalizePart(query);
  const [debounced, setDebounced] = useState('');
  useEffect(() => {
    const timeout = setTimeout(() => setDebounced(term), 220);
    return () => clearTimeout(timeout);
  }, [term]);

  const invalid = (s: string) => s.length > 100 || /[\s,，;；]/u.test(s);
  const warning = tab === 'bulk'
    ? numbers.length > 200 ? t('한 번에 200개까지 입력하세요.', '每次最多输入 200 条。')
      : numbers.some(invalid) ? t('품번 열을 확인하세요. 품번당 최대 100자입니다.', '请检查料号列，每个料号不超过 100 字。') : ''
    : tab !== 'new' ? ''
    : invalid(no) ? t('공백과 구분자 없이 품번 하나를 입력하세요.', '请输入一个不含空格或分隔符的料号。')
    : used.has(no) ? t('이미 추가한 품번입니다.', '此料号已添加。')
    : picked.has(no) ? t('검색에서 이미 선택한 품번입니다.', '已在搜索中选中该料号。') : '';
  const eligible = !warning && (tab === 'search' || (tab === 'bulk' ? numbers.length > 0 : !!no));
  const lookup = useQuery({
    queryKey: ['eco-part-options', tab, debounced, page],
    enabled: eligible && debounced === term,
    gcTime: 0,
    retry: false,
    queryFn: async ({ signal }) => {
      const response = tab === 'bulk'
        ? await api.post<PartPage>(endpoint, { numbers: [...new Set(numbers)] }, { signal })
        : await api.get<PartPage>(endpoint, { params: { q: debounced, page }, signal });
      return checkedPage(response.data);
    },
  });
  const current = eligible && term === debounced && !lookup.isFetching;
  const result = current && lookup.isSuccess ? lookup.data : null;
  const notice = warning ? <p role="alert">{warning}</p>
    : !eligible || result ? null
    : current && lookup.isError ? <p role="alert">{t('품번 조회 실패', '料号查询失败')} <button type="button"
      onClick={() => void lookup.refetch()}>{t('다시 시도', '重试')}</button></p>
    : <p role="status">{t('조회 중…', '查询中…')}</p>;

  const matches = result?.results ?? [];
  const ambiguous = ambiguousNumbers(matches);
  const available = matches.filter(p => !used.has(normalizePart(p.part_no)) && !ambiguous.has(normalizePart(p.part_no)));
  const all = available.length > 0 && available.every(p => picked.has(normalizePart(p.part_no)));
  const toggle = (p: PartOption) => setChecked(picked.has(normalizePart(p.part_no))
    ? picks.filter(item => item.id !== p.id) : [...picks, p]);
  const batch = reviewPartNumbers(tab === 'bulk' && result ? numbers : [], matches, used, picked);
  const status = {
    ambiguous: t('등록 중복', '登记重复'), duplicate: t('중복', '重复'), used: t('추가됨', '已添加'), picked: t('검색에서 선택 중', '搜索中已选'),
    available: t('추가 가능', '可添加'), unknown: t('미등록', '未登记'),
  };
  const existing = matches.some(p => normalizePart(p.part_no) === no);
  const similar = matches.filter(p => normalizePart(p.part_no).startsWith(no));
  const canStage = !!result && !existing && (!similar.length || confirmed) && !!part.description.trim();
  const openNew = (number: string) => {
    setPart({ ...emptyPart, part_no: number });
    setConfirmed(false);
    setTab('new');
    setPage(1);
  };
  const stage = () => {
    if (!canStage) return;
    onAdd([{ ...part, part_no: no, description: part.description.trim(), model_code: part.model_code.trim(),
      id: null, stock_qty: null, stock_at: null, stock_state: 'pending', part_spec_id: null, valid_from: null }]);
    openNew('');
  };
  const placeholder = t('품번, 품명, 모델 검색', '搜索料号、品名或型号');
  return (
    <div className="eco-picker" onKeyDown={event => {
      if (event.key !== 'Enter' || event.nativeEvent.isComposing || !(event.target instanceof HTMLInputElement)) return;
      event.preventDefault();
      if (event.target.type === 'checkbox') event.target.click();
      else if (event.target === search.current) list.current?.querySelector<HTMLInputElement>('input:enabled')?.focus();
    }}>
      <div className="ep-between ep-head">
        <h2>{t('품번 추가', '添加料号')}</h2>
        <button type="button" aria-label={t('품번 추가 닫기', '关闭添加料号')} onClick={onClose}><X size={18} /></button>
      </div>
      <div className="ep-tabs">
        {(Object.keys(tabs) as Tab[]).map(key => <button type="button" key={key} aria-pressed={tab === key}
          onClick={() => { setTab(key); setPage(1); }}>{tabs[key]}</button>)}
      </div>

      {tab === 'search' && <>
        <div className="ep-search">
          <Search size={16} aria-hidden />
          <input ref={search} type="text" data-autofocus autoFocus autoComplete="off" spellCheck={false} maxLength={100}
            value={query} placeholder={placeholder} aria-label={placeholder}
            onChange={e => { setQuery(e.target.value); setPage(1); }}
            onKeyDown={e => { if (e.key === 'ArrowDown') list.current?.querySelector<HTMLInputElement>('input:enabled')?.focus(); }} />
          {query && <button type="button" aria-label={t('검색어 지우기', '清除搜索词')}
            onClick={() => { setQuery(''); setPage(1); search.current?.focus(); }}><X size={16} /></button>}
        </div>
        <div className="ep-between ep-bar">
          {notice ?? <span role="status">{t('검색 결과', '搜索结果')} <b>{result?.count}</b></span>}
          <button type="button" disabled={!available.length} onClick={() => {
            const other = picks.filter(p => !available.some(x => x.id === p.id));
            setChecked(all ? other : [...other, ...available]);
          }}>{all ? t('이 페이지 해제', '取消本页全选') : t('이 페이지 전체 선택', '本页全选')}</button>
        </div>
        <div className="ep-scroll" ref={list} key={term + ':' + page}
          onKeyDown={e => {
            if (e.key !== 'ArrowUp' && e.key !== 'ArrowDown') return;
            e.preventDefault();
            const inputs = Array.from(e.currentTarget.querySelectorAll<HTMLInputElement>('input:enabled'));
            const i = inputs.indexOf(e.target as HTMLInputElement) + (e.key === 'ArrowUp' ? -1 : 1);
            if (i < 0) search.current?.focus();
            else inputs[i]?.focus();
          }}>
          {matches.map(p => {
            const added = used.has(normalizePart(p.part_no));
            const conflict = ambiguous.has(normalizePart(p.part_no));
            const chosen = picked.has(normalizePart(p.part_no));
            return <label className="ep-row" key={p.id} data-added={added || conflict} data-checked={chosen}>
              <input type="checkbox" disabled={added || conflict} checked={added || chosen} aria-label={p.part_no} onChange={() => toggle(p)} />
              <span><b>{highlight(p.part_no, term)}</b><span>{highlight([p.description, p.model_code].filter(Boolean).join(' · '), term)}</span></span>
              <span title={p.stock_at ? new Date(p.stock_at).toLocaleString(zh ? 'zh-CN' : 'ko-KR', { timeZone: 'Asia/Shanghai' }) : undefined}>
                {added ? status.used : conflict ? status.ambiguous : p.stock_qty == null ? (p.stock_state === 'unlinked'
                ? t('미연결', '未关联') : t('미확인', '待确认')) : `${p.stock_qty.toLocaleString()} EA`}</span>
            </label>;
          })}
          {result?.count === 0 && <div className="ep-empty">
            <p>{t('일치하는 품번이 없습니다.', '未找到匹配的料号。')}</p>
            <button type="button" onClick={() => openNew(normalizePart(query))}><Plus size={16} />{t('신규 품번 입력', '输入新料号')}</button>
          </div>}
        </div>
        {(page > 1 || result?.has_next) && <div className="ep-pages">
          <button type="button" disabled={page === 1} onClick={() => setPage(page - 1)} aria-label={t('이전', '上一页')}><ChevronLeft size={16} /></button>
          {page}
          <button type="button" disabled={!result?.has_next} onClick={() => setPage(page + 1)} aria-label={t('다음', '下一页')}><ChevronRight size={16} /></button>
        </div>}
        <div className="ep-foot">
          {picks.length > 0 && <>
            <div className="ep-between">{t('선택', '已选')} {picks.length}
              <button type="button" onClick={() => setChecked([])}>{t('선택 해제', '清空选择')}</button>
            </div>
            <div className="ep-picks">{picks.map(p => <button type="button" key={p.id} onClick={() => toggle(p)}
              aria-label={p.part_no + t(' 선택 해제', ' 取消选择')}>{p.part_no}<X size={14} /></button>)}</div>
          </>}
          <button type="button" className="ep-add" disabled={!picks.length} onClick={() => { onAdd(picks); setChecked([]); }}>
            <Plus size={16} />{picks.length ? t(`선택한 ${picks.length}개 추가`, `添加已选的 ${picks.length} 个料号`) : t('선택한 품번 추가', '添加选中料号')}</button>
        </div>
      </>}

      {tab === 'bulk' && <>
        <div className="ep-scroll ep-fields">
          <label>{t('품번 붙여넣기', '粘贴料号')}
            <textarea autoFocus spellCheck={false} rows={4} value={paste} onChange={e => setPaste(e.target.value)}
              placeholder={'AAN00843723\nAAN00843724'} />
          </label>
          <p>{t('엑셀 품번 열 또는 줄바꿈·쉼표·공백으로 구분한 품번을 최대 200개까지 입력하세요.', '请粘贴 Excel 料号列，或用换行、逗号、空格分隔，最多 200 条。')}</p>
          {notice}
          {result && <><b role="status">{t('총', '共')} {numbers.length} · {status.available} {batch.ready.length}</b>
            {batch.rows.map(({ no: code, state }, i) => <div key={i} className="ep-batch">
              <b>{code}</b><span>{status[state]}</span>
              {state === 'unknown' && <button type="button" onClick={() => openNew(code)}>{t('신규 검토', '核对新增')}</button>}
            </div>)}</>}
        </div>
        <div className="ep-foot">
          <button type="button" className="ep-add" disabled={!result || !batch.ready.length}
            onClick={() => onAdd(batch.ready)}><Plus size={16} />{t(`${batch.ready.length}개 추가`, `添加 ${batch.ready.length} 个料号`)}</button>
        </div>
      </>}

      {tab === 'new' && <>
        <div className="ep-scroll ep-fields">
          <p>{t('이 ECO의 저장을 확정할 때 공용 품번 목록에 등록합니다.', '确认保存本 ECO 时才登记至共用料号清单。')}</p>
          {(['part_no', 'description', 'model_code'] as const).map(field => {
            const label = { part_no: 'Part No.', description: t('품명', '品名'), model_code: t('적용 모델', '适用型号') }[field];
            return <label key={field}>{label}{field !== 'model_code' && ' *'}
              <input autoFocus={field === 'part_no'} aria-label={label} aria-required={field !== 'model_code'} autoComplete="off"
                maxLength={field === 'description' ? 200 : 100} value={part[field]}
                onChange={e => {
                  if (field === 'part_no') setConfirmed(false);
                  setPart({ ...part, [field]: e.target.value });
                }} />
            </label>;
          })}
          {notice}
          {result && (existing || similar.length > 0) && <>
            <p role="status">{existing ? t('이미 등록된 품번입니다.', '料号已登记。')
              : t('같은 문자로 시작하는 품번이 있습니다.', '存在以相同字符开头的料号。')}</p>
            {similar.slice(0, 3).map(p => <div key={p.id}><b>{p.part_no}</b> {p.description}</div>)}
            <button type="button" onClick={() => { setQuery(no); setTab('search'); }}>{t('검색 결과 보기', '查看搜索结果')}</button>
            {!existing && <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
              {t('전체 품번을 확인했습니다', '已核对完整料号')}</label>}
          </>}
        </div>
        <div className="ep-foot">
          <button type="button" className="ep-add" disabled={!canStage} onClick={stage}><Plus size={16} />{t('신규 품번 담기', '加入新增料号')}</button>
        </div>
      </>}
    </div>
  );
}
