import { useState } from 'react';
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/react';
import { useQuery } from '@tanstack/react-query';
import { History, Pencil, X } from 'lucide-react';
import { useLang } from '@/i18n';
import type { Eco } from '@/hooks/useEcos';
import api from '@/lib/api';
import PermissionButton from './common/PermissionButton';
import type { PartOption } from './eco/workflow';

interface Props {
  eco: Eco;
  initialHistory: boolean;
  onClose: () => void;
  onEdit: () => void;
}

interface PartRow {
  id: number;
  part?: PartOption;
  part_no?: string;
  description?: string;
  change_details: string;
  status: string;
}

interface Revision {
  actor: string;
  at: string;
  action: 'create' | 'update';
  changes: { field: string; before: string | null; after: string | null }[];
}

const shanghai = new Intl.DateTimeFormat('sv-SE', {
  timeZone: 'Asia/Shanghai', year: 'numeric', month: '2-digit', day: '2-digit',
  hour: '2-digit', minute: '2-digit', second: '2-digit',
});

function HistoryPanel({ id, labels }: { id: number; labels: Record<string, string> }) {
  const { t, lang } = useLang();
  const zh = lang === 'zh';
  const history = useQuery({
    queryKey: ['eco-history', id],
    queryFn: async ({ signal }) => (await api.get<{ results: Revision[] }>(`/ecos/${id}/history/`, { signal })).data.results,
    gcTime: 0, retry: false,
  });
  if (history.isLoading) return <p>{t('loading')}</p>;
  if (history.isError) return (
    <div role="alert">
      {zh ? '无法加载变更记录。' : '변경 이력을 불러오지 못했습니다.'}
      <button className="eco-list__button" onClick={() => void history.refetch()}>{t('retry')}</button>
    </div>
  );
  if (!history.data?.length) return <p>{zh ? '新版编辑器暂无保存记录。' : '새 편집기에서 저장한 이력이 없습니다.'}</p>;

  function label(field: string) {
    const start = field.lastIndexOf(' · ') + 3;
    return start < 3 ? labels[field] ?? field : field.slice(0, start) + (labels[field.slice(start)] ?? field.slice(start));
  }

  return (
    <div className="eco-view__history">
      <p>{zh ? '新版编辑器保存记录 · 上海时间' : '새 편집기 저장 이력 · 상하이 기준'}</p>
      {history.data.map((entry, index) => (
        <details key={entry.at + index} open={index === 0}>
          <summary>
            {shanghai.format(new Date(entry.at))} · {entry.actor} · {entry.action === 'create'
              ? (zh ? '新增' : '등록') : (zh ? '修改' : '수정')} ({entry.changes.length})
          </summary>
          <table>
            <thead>
              <tr>
                <th>{zh ? '项目' : '항목'}</th>
                <th>{zh ? '变更前' : '변경 전'}</th>
                <th>{zh ? '变更后' : '변경 후'}</th>
              </tr>
            </thead>
            <tbody>
              {entry.changes.map(({ field, before, after }) => (
                <tr key={field}>
                  <td>{label(field)}</td>
                  <td>{before || '—'}</td>
                  <td>{after || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </details>
      ))}
    </div>
  );
}

function Stock({ part, zh }: { part?: PartOption; zh: boolean }) {
  if (part?.stock_state === 'unlinked') return zh ? '未关联' : '미연결';
  if (part?.stock_state === 'missing') return zh ? '未采集' : '미수집';
  if (part?.stock_state !== 'ok' || part.stock_qty == null || !part.stock_at) return zh ? '未确认' : '미확인';
  return (
    <span title={`PartSpec #${part.part_spec_id} · ${part.valid_from}`}>
      {part.stock_qty.toLocaleString()}
      <time dateTime={part.stock_at}>{shanghai.format(new Date(part.stock_at))}</time>
    </span>
  );
}

export default function EcoViewModal({ eco: original, initialHistory, onClose, onEdit }: Props) {
  const { lang, t } = useLang();
  const zh = lang === 'zh';
  const [history, setHistory] = useState(initialHistory);
  const query = useQuery({
    queryKey: ['eco-view', original.id],
    queryFn: async ({ signal }) => (await api.get<{ header: Partial<Eco>; details: PartRow[] }>(
      `/ecos/${original.id}/editor/`, { signal },
    )).data,
    enabled: !history,
    gcTime: 0, retry: false,
  });
  const eco = { ...original, ...query.data?.header };
  const details: PartRow[] = query.data?.details ?? original.details ?? [];
  const labels: Record<string, string> = {
    eco_no: t('eco_no'), customer: t('customer'), eco_model: t('eco_model'),
    prepared_date: t('prepared_date'), issued_date: t('issued_date'),
    received_date: zh ? '接收日' : '접수일', due_date: zh ? '计划完成日' : '완료 예정일',
    applicable_date: zh ? '计划实施日' : '적용 예정일', close_date: zh ? '完成日' : '완료일',
    change_reason: t('change_reason'), change_details: t('change_details'),
    applicable_work_order: zh ? '适用工单' : '적용 작업지시',
    inventory_finished: t('inventory_finished'), inventory_material: t('inventory_material'),
    storage_action: t('storage_action'), description: zh ? '品名' : '품명',
    status: t('status'), model_code: zh ? '型号' : '모델', note: t('header_note'),
  };
  const fields = (keys: (keyof Eco)[]) => keys.map(field => (
    <div key={field}>
      <dt>{labels[field]}</dt>
      <dd>{typeof eco[field] === 'number' ? eco[field].toLocaleString() : (eco[field] || '—')}</dd>
    </div>
  ));

  return (
    <Dialog open onClose={onClose} className="eco-view">
      <div className="eco-view__overlay">
        <DialogPanel className="eco-view__panel">
          <header>
            <DialogTitle>{eco.eco_no}</DialogTitle>
            <span className="eco-list__state" data-state={eco.status}>{eco.status}</span>
            <PermissionButton className="eco-list__button eco-list__primary" permission="can_edit_eco" onClick={onEdit}>
              <Pencil size={16} aria-hidden />{t('edit')}
            </PermissionButton>
            <button aria-label={t('close')} className="eco-list__button" onClick={onClose}><X size={18} /></button>
          </header>
          <div className="eco-view__switch">
            <button className="eco-list__button" aria-pressed={!history} onClick={() => setHistory(false)}>{t('detail_view')}</button>
            <button className="eco-list__button" aria-pressed={history} onClick={() => setHistory(true)}>
              <History size={16} aria-hidden />{zh ? '变更记录' : '변경 이력'}
            </button>
          </div>
          <div className="eco-view__body" key={history ? 'history' : 'detail'}>
            {history ? (
              <HistoryPanel id={eco.id} labels={labels} />
            ) : (
              <>
                {query.isError && (
                  <div role="alert">
                    {zh ? '未能刷新，当前为列表内容。' : '최신 조회에 실패해 목록의 내용을 표시합니다.'}
                    <button className="eco-list__button" onClick={() => void query.refetch()}>{t('retry')}</button>
                  </div>
                )}
                <dl>
                  {fields(['customer', 'eco_model', 'applicable_work_order', 'received_date', 'applicable_date', 'due_date',
                    'prepared_date', 'issued_date', 'close_date'])}
                </dl>
                <dl className="eco-view__changes">{fields(['change_reason', 'change_details'])}</dl>
                <div className="eco-view__parts">
                  <table>
                    <thead>
                      <tr>
                        <th>Part No. ({details.length})</th>
                        <th>{t('change_details')}</th>
                        <th>{zh ? '库存快照 · 上海时间' : '조회 재고 · 상하이 기준'}</th>
                        <th>{t('status')}</th>
                      </tr>
                    </thead>
                    <tbody>
                      {!details.length && <tr><td colSpan={4}>{zh ? '无关联料号' : '연결된 품번이 없습니다.'}</td></tr>}
                      {details.map(row => (
                        <tr key={row.id}>
                          <td>
                            <strong>{row.part?.part_no || row.part_no || '—'}</strong>
                            <span>{[row.part?.description || row.description, row.part?.model_code].filter(Boolean).join(' · ')}</span>
                          </td>
                          <td>{row.change_details || '—'}</td>
                          <td>{query.isLoading ? t('loading') : <Stock part={row.part} zh={zh} />}</td>
                          <td><span className="eco-list__state" data-state={row.status}>{row.status}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
                <dl>{fields(['inventory_finished', 'inventory_material', 'storage_action'])}</dl>
                {eco.note && <dl>{fields(['note'])}</dl>}
              </>
            )}
          </div>
        </DialogPanel>
      </div>
    </Dialog>
  );
}
