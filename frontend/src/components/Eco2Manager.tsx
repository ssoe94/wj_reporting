import { useEffect, useRef, useState } from 'react';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronLeft, ChevronRight, Download, Eye, History, Languages, Pencil, Plus, Search, Trash2, Upload } from 'lucide-react';
import { toast } from 'react-toastify';
import { useLang } from '@/i18n';
import api from '@/lib/api';
import type { Eco } from '@/hooks/useEcos';
import PermissionButton from './common/PermissionButton';
import { useAuth } from '@/contexts/AuthContext';
import EcoEditor from './eco/EcoEditor';
import type { PartOption } from './eco/workflow';
import EcoViewModal from './EcoViewModal';
import { ecoPreview, ecoText, previewPollInterval, type EcoText } from './eco/translation';
import './eco-list.css';

// CSV 파싱 함수들 (간소화)
const parseCSVRow = (line: string): string[] => {
  const result: string[] = [];
  let current = '';
  let inQuotes = false;

  for (let i = 0; i < line.length; i++) {
    const char = line[i];
    const nextChar = line[i + 1];

    if (char === '"') {
      if (inQuotes && nextChar === '"') {
        current += '"';
        i++; // Skip next quote
      } else {
        inQuotes = !inQuotes;
      }
    } else if (char === ',' && !inQuotes) {
      result.push(current.trim());
      current = '';
    } else {
      current += char;
    }
  }

  result.push(current.trim());

  return result.map(field => {
    if (field.startsWith('"') && field.endsWith('"')) {
      return field.slice(1, -1);
    }
    return field;
  });
};

const parseCSV = (content: string): Partial<Eco>[] => {
  const cleanContent = content.replace(/^\uFEFF/, '');
  const lines = cleanContent.trim().split(/\r?\n/);

  if (lines.length < 2) return [];

  const header = parseCSVRow(lines[0]);
  const requiredHeaders = ['eco_no', 'eco_model', 'customer', 'status', 'prepared_date'];

  if (!requiredHeaders.every(h => header.includes(h))) {
    throw new Error(`CSV must include ${requiredHeaders.join(', ')} columns.`);
  }

  return lines.slice(1).map(line => {
    const values = parseCSVRow(line);
    const eco: Record<string, string> = {};

    header.forEach((key, i) => {
      if (values[i] !== undefined && values[i] !== '') {
        eco[key] = values[i];
      }
    });

    // 기본값 설정
    if (!eco.customer || eco.customer.trim() === '') {
      eco.customer = 'N/A';
    }
    if (!eco.form_type || !['REGULAR', 'TEMP'].includes(eco.form_type)) {
      eco.form_type = 'REGULAR';
    }
    if (!eco.status || !['OPEN', 'WIP', 'CLOSED'].includes(eco.status)) {
      eco.status = 'OPEN';
    }

    return eco as Partial<Eco>;
  });
};

type SearchType = 'eco' | 'part' | 'model' | 'all';
type Filters = { type: SearchType; keyword: string; status: string; page: number };
type ListedEco = Eco & EcoText;
type Results = { results: ListedEco[]; count: number; next: string | null };

async function searchEcos({ type, keyword, status, page }: Filters, signal?: AbortSignal, lang?: 'ko' | 'zh'): Promise<Results> {
  const params: Record<string, string | number> = { type, page };
  if (lang === 'ko') params.lang = lang;
  if (status) params.status = status;
  if (type === 'part' && /[,，]/.test(keyword)) {
    const numbers = keyword.split(/[,，]/).map(part => part.trim().toUpperCase()).filter(Boolean);
    if (!numbers.length) return { results: [], count: 0, next: null };
    params.part_numbers = numbers.join(',');
  } else if (keyword) {
    params.keyword = keyword;
  }
  const { data } = await api.get<Results | ListedEco[]>('/ecos/unified-search/', { params, signal });
  return Array.isArray(data) ? { results: data, count: data.length, next: null } : data;
}

async function downloadCsv(filters: Filters) {
  const columns = ['eco_no', 'eco_model', 'customer', 'status', 'prepared_date', 'issued_date', 'change_reason', 'change_details'] as const;
  const lines = [columns.join(',')];
  // The list API is paginated. Export the full current filter, starting on page one.
  for (let page = 1; ; page++) {
    const { results, next } = await searchEcos({ ...filters, page });
    for (const eco of results) {
      lines.push(columns.map(key => `"${(eco[key] ?? '').replace(/"/g, '""')}"`).join(','));
    }
    if (!next) break;
  }
  const blob = new Blob(['\uFEFF', lines.join('\r\n')], { type: 'text/csv;charset=utf-8;' });
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = `eco_list_${new Date().toLocaleDateString('sv-SE', { timeZone: 'Asia/Shanghai' })}.csv`;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

export default function Eco2Manager() {
  const { t, lang } = useLang();
  const { user } = useAuth();
  const zh = lang === 'zh';
  const [showOriginal, setShowOriginal] = useState(false);
  const displayLang = showOriginal ? 'zh' : lang;
  const [input, setInput] = useState('');
  const [filters, setFilters] = useState<Filters>({ keyword: '', type: 'all', status: '', page: 1 });
  const [editorId, setEditorId] = useState<number | null | undefined>(undefined);
  const [viewer, setViewer] = useState<{ eco: Eco; history: boolean } | null>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const queryClient = useQueryClient();
  const { keyword, type, page, status } = filters;
  const typing = input.trim() !== keyword;

  useEffect(() => {
    if (!typing) return;
    const timer = setTimeout(() => setFilters(prev => ({ ...prev, keyword: input.trim(), page: 1 })), 250);
    return () => clearTimeout(timer);
  }, [input, typing]);

  const list = useQuery({
    queryKey: ['unified-eco-search', filters, lang, user?.id],
    queryFn: ({ signal }) => searchEcos(filters, signal, lang),
    refetchInterval: ({ state }) => viewer || editorId !== undefined || typing || state.status === 'error'
      ? false : previewPollInterval(state.data?.results ?? [], displayLang),
    refetchIntervalInBackground: false,
    enabled: !typing,
    retry: false,
  });

  // Suggest existing part numbers only. Commas allow selecting multiple exact numbers.
  const splitAt = Math.max(keyword.lastIndexOf(','), keyword.lastIndexOf('，')) + 1;
  const partQuery = keyword.slice(splitAt).trim();
  const suggestions = useQuery({
    queryKey: ['eco-list-suggestions', partQuery],
    enabled: !typing && type === 'part' && !!partQuery,
    queryFn: async ({ signal }) => (await api.get<{ results: PartOption[] }>('/ecos/part-options/', {
      params: { q: partQuery }, signal,
    })).data.results,
    staleTime: 60_000,
    retry: false,
  });

  function refresh() {
    for (const key of ['unified-eco-search', 'ecos', 'part-eco-count', 'ecos-by-part', 'ecos-by-parts',
      'eco-list-suggestions', 'eco-part-options', 'eco-parts-search', 'assembly-partspecs', 'assembly-partspecs-by-model']) {
      void queryClient.invalidateQueries({ queryKey: [key] });
    }
  }

  const del = useMutation({
    mutationFn: (id: number) => api.delete(`/ecos/${id}/`),
    onSuccess: () => {
      if (page > 1 && list.data?.results.length === 1) setFilters({ ...filters, page: page - 1 });
      refresh();
      toast.success(zh ? '删除成功' : '삭제했습니다.');
    },
    onError: () => toast.error(zh ? '无法删除 ECO。' : 'ECO 삭제에 실패했습니다.'),
  });

  const upload = useMutation({
    mutationFn: async (file: File) => {
      const contents = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error(t('csv_parse_fail')));
        reader.readAsText(file, 'UTF-8');
      });
      const data = parseCSV(contents);
      if (!data.length) throw new Error(t('csv_parse_fail'));
      await api.post('/ecos/bulk-upload/', data);
    },
    onSuccess: () => {
      refresh();
      toast.success(t('bulk_upload_success'));
    },
    onError: (error: Error & { response?: { data?: { error?: string } } }) => {
      toast.error(error.response?.data?.error || (error.response ? (zh ? '上传失败' : '업로드에 실패했습니다.') : error.message));
    },
  });

  const download = useMutation({
    mutationFn: downloadCsv,
    onError: () => toast.error(zh ? '下载失败' : '다운로드에 실패했습니다.'),
  });

  const placeholder = {
    all: zh ? 'ECO 编号、料号、型号、客户' : 'ECO 번호, 품번, 모델, 고객사',
    eco: t('eco_no'),
    part: zh ? '搜索料号，多个完整料号用逗号分隔' : '품번 검색, 여러 품번은 전체 번호를 쉼표로 구분',
    model: t('eco_model'),
  }[type];
  const historyLabel = zh ? '变更记录' : '변경 이력';
  const rows = list.data?.results ?? [];
  const count = list.data?.count ?? 0;
  const hasTranslation = !zh && rows.some(row => ecoPreview(row, lang).translated);

  return (
    <>
      <section className="eco-list" aria-label={zh ? 'ECO 列表' : 'ECO 목록'}>
        <div className="eco-list__toolbar">
          <h1>{zh ? 'ECO 管理' : 'ECO 관리'}</h1>
          <div className="eco-list__filters">
            <select aria-label={zh ? '搜索范围' : '검색 범위'} value={type}
              onChange={e => {
                setInput('');
                setFilters({ type: e.target.value as SearchType, status, keyword: '', page: 1 });
              }}>
              <option value="all">{zh ? '综合搜索' : '통합 검색'}</option>
              <option value="eco">{t('eco_no')}</option>
              <option value="part">Part No.</option>
              <option value="model">{t('eco_model')}</option>
            </select>
            <div className="eco-list__search">
              <Search size={16} aria-hidden />
              <input type="search" aria-label={placeholder} placeholder={placeholder} value={input}
                list={type === 'part' ? 'eco-list-parts' : undefined}
                onChange={e => setInput(e.target.value)} />
              {type === 'part' && !typing && <datalist id="eco-list-parts">
                {suggestions.data?.map(part => (
                  <option key={part.id} value={keyword.slice(0, splitAt) + part.part_no}>
                    {[part.description, part.model_code].filter(Boolean).join(' · ')}
                  </option>
                ))}
              </datalist>}
            </div>
            <select aria-label={t('status')} value={status}
              onChange={e => setFilters({ ...filters, status: e.target.value, page: 1 })}>
              <option value="">{zh ? '全部状态' : '전체 상태'}</option>
              <option>OPEN</option>
              <option>WIP</option>
              <option>CLOSED</option>
            </select>
          </div>
          <div className="eco-list__tools">
            {!zh && (hasTranslation || showOriginal) && (
              <button className="eco-list__button eco-translation-toggle" onClick={() => setShowOriginal(!showOriginal)}
                title={showOriginal ? '한국어 번역 보기' : '원문 보기'}>
                <Languages size={16} aria-hidden /><span>{showOriginal ? '한국어 보기' : '원문 보기'}</span>
              </button>
            )}
            <PermissionButton permission="can_edit_eco" className="eco-list__button" disabled={upload.isPending}
              onClick={() => fileInputRef.current?.click()}>
              <Upload size={16} aria-hidden /><span>{upload.isPending ? t('uploading') : t('bulk_upload')}</span>
            </PermissionButton>
            <input type="file" ref={fileInputRef} hidden accept=".csv" onChange={event => {
              const file = event.target.files?.[0];
              if (file) upload.mutate(file);
              event.target.value = '';
            }} />
            <button type="button" className="eco-list__button" onClick={() => download.mutate(filters)}
              disabled={typing || !count || download.isPending}>
              <Download size={16} aria-hidden /><span>{t('download_csv')}</span>
            </button>
            <PermissionButton permission="can_edit_eco" className="eco-list__button eco-list__primary"
              onClick={() => setEditorId(null)}>
              <Plus size={17} aria-hidden />{t('new_eco')}
            </PermissionButton>
          </div>
        </div>
        <div className="eco-list__scroll">
          <table aria-busy={typing || list.isFetching}>
            <thead>
              <tr>
                <th>{t('eco_no')}</th>
                <th>{zh ? '客户 · 型号' : '고객사 · 모델'}</th>
                <th>{t('change_details')} · Part No.</th>
                <th>{zh ? '计划实施日' : '적용 예정일'}</th>
                <th>{zh ? '完成 / 总数' : '완료 / 전체'}</th>
                <th>{t('status')}</th>
                <th>{zh ? '操作' : '작업'}</th>
              </tr>
            </thead>
            <tbody>
              {typing || list.isLoading ? (
                <tr><td colSpan={7}>{t('loading')}</td></tr>
              ) : list.isError ? (
                <tr><td colSpan={7} role="alert">
                  {zh ? '无法获取 ECO 列表。' : 'ECO 목록을 불러오지 못했습니다.'}
                  <button className="eco-list__button" onClick={() => void list.refetch()}>{t('retry')}</button>
                </td></tr>
              ) : !rows.length ? (
                <tr><td colSpan={7}>{zh ? '未找到符合条件的 ECO。' : '조건에 맞는 ECO가 없습니다.'}</td></tr>
              ) : rows.map(eco => {
                const details = eco.details ?? [];
                const preview = ecoPreview(eco, displayLang);
                const description = [ecoText(eco, 'change_reason', displayLang).text,
                  ecoText(eco, 'change_details', displayLang).text].filter(Boolean).join('\n');
                const parts = details.map(row => row.part_no || '—');
                const closed = details.filter(row => row.status === 'CLOSED').length;
                return (
                  <tr key={eco.id} className="eco-list__record">
                    <td>
                      <button className="eco-list__number" title={eco.eco_no} onClick={() => setViewer({ eco, history: false })}>
                        {eco.eco_no}
                      </button>
                    </td>
                    <td>
                      <span title={eco.customer}>{eco.customer || '—'}</span>
                      {eco.eco_model && <span className="eco-list__sub" title={eco.eco_model}>{eco.eco_model}</span>}
                    </td>
                    <td title={description}>
                      <span lang={preview.translated ? 'ko' : undefined}>{preview.text || '—'}</span>
                      {parts.length > 0 && (
                        <span className="eco-list__sub" title={parts.join(', ')}>
                          {parts.slice(0, 2).join(', ')}{parts.length > 2 && ` +${parts.length - 2}`}
                        </span>
                      )}
                    </td>
                    <td><span className="eco-list__mobile">{zh ? '实施' : '적용'} </span>{eco.applicable_date || '—'}</td>
                    <td><span className="eco-list__mobile">{zh ? '完成' : '완료'} </span>{closed} / {details.length}</td>
                    <td><span className="eco-list__state" data-state={eco.status}>{eco.status}</span></td>
                    <td>
                      <div className="eco-list__tools">
                        <button aria-label={t('detail_view')} title={t('detail_view')} onClick={() => setViewer({ eco, history: false })}>
                          <Eye size={16} />
                        </button>
                        <button aria-label={historyLabel} title={historyLabel} onClick={() => setViewer({ eco, history: true })}>
                          <History size={16} />
                        </button>
                        <PermissionButton className="eco-list__edit" permission="can_edit_eco" onClick={() => setEditorId(eco.id)}>
                          <Pencil size={16} aria-hidden /><span className="sr-only">{preview.translated ? '원문 수정' : t('edit')}</span>
                        </PermissionButton>
                        <PermissionButton permission="can_edit_eco" className="eco-list__delete" disabled={del.isPending}
                          onClick={() => {
                            if (window.confirm(zh ? `确定要删除 ${eco.eco_no} 吗？` : `${eco.eco_no}을(를) 삭제하시겠습니까?`)) del.mutate(eco.id);
                          }}>
                          <Trash2 size={16} aria-hidden /><span className="sr-only">{t('delete')}</span>
                        </PermissionButton>
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <div className="eco-list__pager">
          <span aria-live="polite">{!typing && list.isSuccess && (zh ? `共 ${count} 条` : `총 ${count}건`)}</span>
          {(page > 1 || list.data?.next) && <>
            <button disabled={typing || page === 1} aria-label={zh ? '上一页' : '이전 페이지'}
              onClick={() => setFilters({ ...filters, page: page - 1 })}><ChevronLeft size={17} /></button>
            <span>{page}</span>
            <button disabled={typing || !list.data?.next} aria-label={zh ? '下一页' : '다음 페이지'}
              onClick={() => setFilters({ ...filters, page: page + 1 })}><ChevronRight size={17} /></button>
          </>}
        </div>
      </section>
      {editorId !== undefined && (
        <EcoEditor key={`${user?.id}:${editorId ?? 'new'}`} ecoId={editorId} onClose={() => setEditorId(undefined)}
          onSaved={() => {
            setEditorId(undefined);
            refresh();
            toast.success(t('save_success'));
          }} />
      )}
      {viewer && (
        <EcoViewModal eco={viewer.eco} initialHistory={viewer.history} onClose={() => {
            setViewer(null);
            if (previewPollInterval([viewer.eco], lang)) void list.refetch();
          }}
          onEdit={() => {
            setEditorId(viewer.eco.id);
            setViewer(null);
          }} />
      )}
    </>
  );
}
