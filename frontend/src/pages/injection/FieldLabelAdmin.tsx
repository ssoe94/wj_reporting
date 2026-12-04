import { useEffect, useRef, useState } from 'react';
import type { RefObject } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import axios from 'axios';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import type { Tx } from '@/domains/field-monitoring/labels';
import { approvalEvidence, emptyConfig, requiredProofs } from '@/domains/field-monitoring/label-config';
import type { StationConfig } from '@/domains/field-monitoring/label-config';
import { approveLabelDraft, getLabelConfig, labelStations, saveLabelDraft } from '@/domains/field-monitoring/label-api';
import { Caption, PartsEditor, RulesEditor, SettingsEditor, TemplatesEditor } from './FieldLabelEditors';
import { FieldBadge, FieldLoadError, FieldNotice, panelClass, selectClass } from './FieldMonitoringViews';

type Props = { tx: Tx; authSessionId: string | null; dirty: RefObject<boolean> };
const docOf = (config: StationConfig) => config.draft?.document ?? config.approved?.document ?? emptyConfig();
function Editor({
  config,
  tx,
  authSessionId,
  dirty,
  refresh,
  accept,
}: Props & {
  config: StationConfig;
  refresh: () => Promise<StationConfig>;
  accept: (value: StationConfig) => void;
}) {
  const [base, store] = useState(config);
  const [doc, edit] = useState(() => docOf(config));
  const [page, open] = useState<'parts' | 'rules' | 'templates' | 'settings'>('parts');
  const [reason, explain] = useState('');
  const [busy, wait] = useState(false);
  const [feedback, notify] = useState<
    'saved' | 'approved' | 'refreshed' | 'conflict' | 'unavailable' | 'permission' | 'invalid' | 'proof' | null
  >(null);
  const active = useRef<AbortController | null>(null);
  const modified = JSON.stringify(doc) !== JSON.stringify(docOf(base));
  dirty.current = modified || !!reason.trim();
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (dirty.current) {
        e.preventDefault();
        e.returnValue = '';
      }
    };
    window.addEventListener('beforeunload', warn);
    return () => {
      window.removeEventListener('beforeunload', warn);
      active.current?.abort();
    };
  }, [dirty]);
  const stale = feedback === 'conflict' || config.version !== base.version;
  const evidence = approvalEvidence(base);
  const checks = requiredProofs(base);
  const pageNames = {
    parts: tx('품번', '品号'),
    rules: tx('리딩 규칙', '读取规则'),
    templates: tx('라벨', '标签'),
    settings: tx('장치·모델 그룹', '设备与型号组'),
  };
  const messages = {
    saved: tx('초안을 저장했습니다.', '草稿已保存。'),
    approved: tx(
      '승인했습니다. 현장 적용은 해당 PC의 다음 안전한 작업 전환 때 확인하세요.',
      '已批准。请在该电脑下次安全切换作业时核对应用结果。',
    ),
    refreshed: tx('최신 버전을 불러왔습니다.', '已载入最新版本。'),
    conflict: tx(
      '다른 사용자가 새 버전을 저장했습니다. 현재 입력을 확인한 뒤 최신 버전을 불러오세요.',
      '其他用户已保存新版本。请核对当前输入，再载入最新版本。',
    ),
    unavailable: tx('요청 결과를 확인하지 못했습니다. 최신 버전을 확인하세요.', '无法确认结果，请查看最新版本。'),
    permission: tx('편집 또는 승인 권한을 확인하세요.', '请检查编辑或审批权限。'),
    invalid: tx(
      '저장할 수 없습니다. 모델 그룹·품번·리딩 범위·COM 포트·라벨 본문을 확인하세요.',
      '无法保存。请检查型号组、品号、读取范围、COM 端口及标签内容。',
    ),
    proof: tx(
      '현장 시험 기록이 일치하지 않습니다. 최신 버전의 시험 인쇄·재리딩을 확인하세요.',
      '现场测试凭证不匹配。请检查最新版本的试打与复读记录。',
    ),
  };
  function install(value: StationConfig) {
    store(value);
    edit(docOf(value));
    explain('');
    accept(value);
  }
  async function act(op: 'save' | 'approve' | 'refresh') {
    if (active.current || busy) return;
    if (
      op === 'refresh' &&
      dirty.current &&
      !window.confirm(tx('현재 입력을 버리고 최신 버전을 불러올까요?', '放弃当前编辑并载入最新版本？'))
    )
      return;
    if (op === 'approve' && (!evidence || modified || !reason.trim() || stale)) return;
    const ctl = new AbortController();
    active.current = ctl;
    wait(true);
    notify(null);
    const opt = { authSessionId, signal: ctl.signal };
    try {
      let next: StationConfig;
      if (op === 'refresh') next = await refresh();
      else if (op === 'save') next = await saveLabelDraft(base.station_id, base.version, doc, reason.trim(), opt);
      else next = await approveLabelDraft(base.station_id, base.version, reason.trim(), evidence!, opt);
      if (!ctl.signal.aborted) {
        install(next);
        notify(op === 'save' ? 'saved' : op === 'approve' ? 'approved' : 'refreshed');
      }
    } catch (e) {
      if (!ctl.signal.aborted) {
        const status = axios.isAxiosError(e) ? e.response?.status : 0;
        const code = axios.isAxiosError(e) ? String(e.response?.data?.code ?? '') : '';
        notify(
          status === 409 && (!code || code === 'stale_version')
            ? 'conflict'
            : code.includes('proof') || code.includes('evidence')
              ? 'proof'
              : status === 403
                ? 'permission'
                : status === 400
                  ? 'invalid'
                  : 'unavailable',
        );
      }
    } finally {
      if (active.current === ctl) {
        active.current = null;
        if (!ctl.signal.aborted) wait(false);
      }
    }
  }
  const props = { tx, value: doc, change: edit };
  return (
    <div className="grid gap-3">
      <section className={panelClass + ' grid gap-4 p-4'}>
        <header className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex flex-wrap items-center gap-2">
            <h2 className="text-lg font-semibold">{base.station_id}</h2>
            <FieldBadge tone={base.approved ? 'success' : 'neutral'}>
              {base.approved ? tx('승인', '已批准') + ' v' + base.approved.version : tx('승인본 없음', '暂无批准版')}
            </FieldBadge>
            {base.draft && (
              <FieldBadge tone="warning">
                {tx('초안', '草稿')} v{base.draft.version}
              </FieldBadge>
            )}
            {modified && <FieldBadge>{tx('미저장', '未保存')}</FieldBadge>}
          </div>
          <Button size="sm" variant="secondary" disabled={busy} onClick={() => void act('refresh')}>
            {tx('최신 버전 불러오기', '载入最新版本')}
          </Button>
        </header>
        <nav aria-label={tx('설정 항목', '配置项目')} className="flex flex-wrap gap-1">
          {(Object.keys(pageNames) as (keyof typeof pageNames)[]).map((k) => (
            <Button
              key={k}
              size="sm"
              variant={page === k ? 'primary' : 'secondary'}
              aria-pressed={page === k}
              onClick={() => open(k)}
            >
              {pageNames[k]}
            </Button>
          ))}
        </nav>
        <fieldset disabled={busy} className="min-w-0">
          {page === 'parts' && <PartsEditor {...props} savedParts={docOf(base).parts.map((p) => p.part_no)} />}
          {page === 'rules' && <RulesEditor {...props} />}
          {page === 'settings' && <SettingsEditor {...props} />}
          {page === 'templates' && (
            <TemplatesEditor {...props} station={base.station_id} authSessionId={authSessionId} />
          )}
        </fieldset>
        <div className="grid items-end gap-2 border-t border-[var(--wj-border)] pt-3 sm:grid-cols-[minmax(12rem,1fr)_auto_auto]">
          <Caption title={tx('변경·승인 사유', '修改或审批原因')}>
            <Input disabled={busy} value={reason} maxLength={240} onChange={(e) => explain(e.target.value)} required />
          </Caption>
          <Button
            type="button"
            variant="secondary"
            disabled={busy || stale || !modified || !reason.trim()}
            onClick={() => void act('save')}
          >
            {tx('초안 저장', '保存草稿')}
          </Button>
          {base.can_approve && (
            <Button
              type="button"
              disabled={busy || stale || modified || !evidence || !reason.trim()}
              onClick={() => void act('approve')}
            >
              {tx('저장된 초안 승인', '批准已保存的草稿')}
            </Button>
          )}
        </div>
        {checks.length > 0 && (
          <div>
            <h3 className="font-semibold text-sm">{tx('현장 시험 인쇄·실물 재리딩', '现场试打与实物复读')}</h3>
            <ul className="mt-1 text-sm">
              {checks.map(({ label, proof }) => (
                <li className="flex flex-wrap items-center gap-2 py-1" key={label.group + '~' + label.parts.join('|')}>
                  <FieldBadge tone={proof ? 'success' : 'warning'}>
                    {proof ? tx('현장 확인', '已现场验证') : tx('현장 기록 대기', '等待现场凭证')}
                  </FieldBadge>
                  <span>
                    {label.group} · {label.parts.join(', ')}
                  </span>
                  {proof && (
                    <span className="break-all text-[var(--wj-muted)]">
                      {proof.test_print_ref} / {proof.rescan_ref}
                    </span>
                  )}
                </li>
              ))}
            </ul>
          </div>
        )}
        {(stale || feedback) && (
          <div
            role={stale || !['saved', 'approved', 'refreshed'].includes(feedback ?? '') ? 'alert' : 'status'}
            className="text-sm font-medium"
          >
            {messages[stale ? 'conflict' : feedback!]}
          </div>
        )}
      </section>
      <details className={panelClass + ' p-4 text-sm'}>
        <summary className="cursor-pointer font-semibold">
          {tx('변경 이력', '变更记录')} ({base.history.length})
        </summary>
        {base.history.length === 0 && <p className="mt-2">{tx('저장된 이력이 없습니다.', '暂无保存记录。')}</p>}
        <ol className="mt-2">
          {base.history.map((h) => (
            <li className="grid gap-1 border-t border-[var(--wj-border)] py-2 sm:grid-cols-[9rem_1fr]" key={h.version}>
              <strong>
                v{h.version} · {h.state === 'approved' ? tx('승인', '已批准') : tx('초안', '草稿')}
              </strong>
              <div className="min-w-0 break-words">
                <span>
                  {h.actor} · {h.at}
                </span>
                <p>{h.reason}</p>
                {h.evidence?.map((e) => (
                  <p key={e.group + e.parts.join()} className="break-all text-[var(--wj-muted)]">
                    {e.group} · {e.parts.join(', ')} · {e.test_print_ref} / {e.rescan_ref}
                  </p>
                ))}
              </div>
            </li>
          ))}
        </ol>
      </details>
    </div>
  );
}
export default function FieldLabelAdmin({ tx, authSessionId, dirty }: Props) {
  const [station, select] = useState('');
  const qc = useQueryClient();
  const list = useQuery({
    queryKey: ['field-label-list', authSessionId],
    queryFn: ({ signal }) => labelStations({ authSessionId, signal }),
    retry: false,
  });
  const key = ['field-label-config', authSessionId, station];
  const query = useQuery({
    queryKey: key,
    queryFn: ({ signal }) => getLabelConfig(station, { authSessionId, signal }),
    enabled: !!station,
    retry: false,
    refetchOnReconnect: false,
    refetchOnWindowFocus: false,
  });
  return (
    <div className="grid min-w-0 gap-3">
      <div className={panelClass + ' grid gap-2 p-3 sm:grid-cols-[minmax(16rem,26rem)]'}>
        <Caption title={tx('현장 PC', '现场电脑')}>
          <select
            className={selectClass}
            value={station}
            onChange={(e) => {
              if (
                dirty.current &&
                !window.confirm(tx('저장하지 않은 변경을 버리고 PC를 바꿀까요?', '放弃未保存的修改并切换电脑？'))
              )
                return;
              dirty.current = false;
              select(e.target.value);
            }}
          >
            <option value="">{tx('설정할 PC 선택', '选择要配置的电脑')}</option>
            {list.data?.stations.map((s) => (
              <option key={s.station_id} value={s.station_id}>
                {s.display_name} · {s.station_id}
              </option>
            ))}
          </select>
        </Caption>
      </div>
      {list.isError && <FieldLoadError tx={tx} retry={() => void list.refetch()} />}
      {list.isSuccess && !list.data.stations.length && (
        <FieldNotice>{tx('등록된 PC가 없습니다.', '暂无已登记的电脑。')}</FieldNotice>
      )}
      {station && query.isPending && <FieldNotice>{tx('설정을 불러오는 중입니다.', '正在加载配置。')}</FieldNotice>}
      {station && query.isError && <FieldLoadError tx={tx} retry={() => void query.refetch()} />}
      {station && query.data?.station_id === station && (
        <Editor
          key={station}
          config={query.data}
          tx={tx}
          authSessionId={authSessionId}
          dirty={dirty}
          refresh={async () => {
            const data = (await query.refetch({ throwOnError: true })).data;
            if (!data) throw new Error('missing_config');
            return data;
          }}
          accept={(v) => qc.setQueryData(key, v)}
        />
      )}
    </div>
  );
}
