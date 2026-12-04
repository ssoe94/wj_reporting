import { useEffect, useRef, useState } from 'react';
import type { ReactNode } from 'react';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { fieldZpl, initialLabel, parseFieldZpl, portNames } from '@/domains/field-monitoring/label-config';
import type { ConfigDoc, ElementField, Label, Preview, Stock } from '@/domains/field-monitoring/label-config';
import { previewLabel } from '@/domains/field-monitoring/label-api';
import type { Tx } from '@/domains/field-monitoring/labels';
import { selectClass } from './FieldMonitoringViews';

export function Caption({ children, title }: { children: ReactNode; title: string }) {
  return (
    <label className="grid min-w-0 content-start gap-1 text-sm">
      <span className="font-medium">{title}</span>
      {children}
    </label>
  );
}
const line = 'grid items-end gap-2 border-b border-[var(--wj-border)] py-3';
type Edit = { tx: Tx; value: ConfigDoc; change: (doc: ConfigDoc) => void };
function drop<T>(list: T[], i: number) {
  return list.filter((_, n) => i !== n);
}
function set<T>(list: T[], i: number, value: T) {
  return list.map((old, n) => (n === i ? value : old));
}
function Remove({ click, tx }: { click: () => void; tx: Tx }) {
  return (
    <Button type="button" variant="ghost" size="sm" onClick={click}>
      {tx('행 제거', '移除行')}
    </Button>
  );
}
export function PartsEditor({ value, change, tx, savedParts }: Edit & { savedParts: string[] }) {
  const update = (parts: ConfigDoc['parts']) => change({ ...value, parts });
  return (
    <section aria-label={tx('품번', '品号')}>
      {value.parts.map((part, i) => (
        <div key={i} className={line + ' sm:grid-cols-[2fr_1.3fr_1fr_auto_auto]'}>
          <Caption title={tx('품번', '品号')}>
            <Input
              readOnly={savedParts.includes(part.part_no)}
              value={part.part_no}
              onChange={(e) => update(set(value.parts, i, { ...part, part_no: e.target.value }))}
            />
          </Caption>
          <Caption title={tx('모델 그룹', '型号组')}>
            <select
              className={selectClass}
              value={part.model_group}
              onChange={(e) => update(set(value.parts, i, { ...part, model_group: e.target.value }))}
            >
              <option value="">{tx('선택', '请选择')}</option>
              {[...new Set([...value.settings.model_groups, part.model_group].filter(Boolean))].map((g) => (
                <option key={g}>{g}</option>
              ))}
            </select>
          </Caption>
          <Caption title={tx('A/B 측', 'A/B 侧')}>
            <select
              className={selectClass}
              value={part.side}
              onChange={(e) => update(set(value.parts, i, { ...part, side: e.target.value as typeof part.side }))}
            >
              <option value="">{tx('해당 없음', '不适用')}</option>
              <option>A</option>
              <option>B</option>
            </select>
          </Caption>
          <label className="flex min-h-10 items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={part.enabled}
              onChange={(e) => update(set(value.parts, i, { ...part, enabled: e.target.checked }))}
            />
            {tx('사용', '启用')}
          </label>
          {!savedParts.includes(part.part_no) && <Remove tx={tx} click={() => update(drop(value.parts, i))} />}
        </div>
      ))}
      {!value.settings.model_groups.length && (
        <p className="my-2 text-sm text-[var(--wj-muted)]">
          {tx('장치·모델 그룹에서 그룹을 먼저 추가하세요.', '请先在「设备与型号组」添加型号组。')}
        </p>
      )}
      <Button
        className="mt-3"
        type="button"
        disabled={!value.settings.model_groups.length}
        variant="secondary"
        onClick={() =>
          update([
            ...value.parts,
            { part_no: '', model_group: value.settings.model_groups[0] ?? '', side: '', enabled: true },
          ])
        }
      >
        {tx('품번 추가', '添加品号')}
      </Button>
    </section>
  );
}
export function RulesEditor({ value, change, tx }: Edit) {
  const update = (reading_rules: ConfigDoc['reading_rules']) => change({ ...value, reading_rules });
  return (
    <section aria-label={tx('바코드 리딩 규칙', '条码读取规则')}>
      {value.reading_rules.map((r, i) => (
        <div key={i} className={line + ' sm:grid-cols-[2fr_2fr_1fr_1fr_auto]'}>
          <Caption title={tx('품번', '品号')}>
            <select
              className={selectClass}
              value={r.part_no}
              onChange={(e) => update(set(value.reading_rules, i, { ...r, part_no: e.target.value }))}
            >
              <option value="">{tx('선택', '请选择')}</option>
              {[...new Set([...value.parts.map((p) => p.part_no), r.part_no].filter(Boolean))].map((n) => (
                <option key={n}>{n}</option>
              ))}
            </select>
          </Caption>
          <Caption title={tx('바코드 접두어', '条码前缀')}>
            <Input
              value={r.prefix}
              onChange={(e) => update(set(value.reading_rules, i, { ...r, prefix: e.target.value }))}
            />
          </Caption>
          {(['min_length', 'max_length'] as const).map((k) => (
            <Caption key={k} title={k === 'min_length' ? tx('최소 길이', '最小长度') : tx('최대 길이', '最大长度')}>
              <Input
                type="number"
                min={1}
                value={r[k]}
                onChange={(e) => update(set(value.reading_rules, i, { ...r, [k]: Number(e.target.value) }))}
              />
            </Caption>
          ))}
          <Remove tx={tx} click={() => update(drop(value.reading_rules, i))} />
        </div>
      ))}
      <Button
        className="mt-3"
        type="button"
        variant="secondary"
        disabled={!value.parts.length}
        onClick={() =>
          update([
            ...value.reading_rules,
            { part_no: value.parts[0].part_no, prefix: '', min_length: 1, max_length: 64 },
          ])
        }
      >
        {tx('리딩 규칙 추가', '添加读取规则')}
      </Button>
    </section>
  );
}
export function SettingsEditor({ value, change, tx }: Edit) {
  const s = value.settings;
  const update = (setting: typeof s) => change({ ...value, settings: setting });
  const names = {
    scanner_a: tx('A측 스캐너', 'A 侧扫描器'),
    scanner_b: tx('B측 스캐너', 'B 侧扫描器'),
    scale: tx('저울', '电子秤'),
    reader: tx('재리딩 스캐너', '复读扫描器'),
  };
  return (
    <section className="grid gap-4">
      <div>
        <h4 className="text-sm font-semibold">{tx('모델 그룹', '型号组')}</h4>
        <div className="mt-1 flex flex-wrap items-end gap-2">
          {s.model_groups.map((g, i) => (
            <div className="flex items-center gap-1" key={i}>
              <Input
                className="max-w-32"
                aria-label={tx('모델 그룹', '型号组') + ' ' + (i + 1)}
                value={g}
                onChange={(e) => update({ ...s, model_groups: set(s.model_groups, i, e.target.value) })}
              />
              <Remove tx={tx} click={() => update({ ...s, model_groups: drop(s.model_groups, i) })} />
            </div>
          ))}
          <Button
            type="button"
            variant="secondary"
            size="sm"
            onClick={() => update({ ...s, model_groups: [...s.model_groups, ''] })}
          >
            {tx('그룹 추가', '添加组')}
          </Button>
        </div>
      </div>
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        {portNames.map((k) => (
          <Caption key={k} title={names[k]}>
            <Input
              placeholder="COM"
              value={s.ports[k] ?? ''}
              onChange={(e) => {
                const ports = { ...s.ports };
                if (e.target.value) ports[k] = e.target.value;
                else delete ports[k];
                update({ ...s, ports });
              }}
            />
          </Caption>
        ))}
      </div>
      <div className="max-w-lg">
        <Caption title={tx('프린터', '打印机')}>
          <Input value={s.printer} onChange={(e) => update({ ...s, printer: e.target.value })} />
        </Caption>
      </div>
    </section>
  );
}
function LabelPreview({ preview, tx }: { preview: Preview; tx: Tx }) {
  return (
    <figure className="min-w-0">
      <figcaption className="mb-2 text-sm font-semibold">
        {tx('시험값 미리보기', '测试数据预览')} · {preview.width} × {preview.height} dot
      </figcaption>
      <svg
        role="img"
        aria-label={tx('합성 시험 라벨', '模拟测试标签')}
        viewBox={`0 0 ${preview.width} ${preview.height}`}
        className="block w-full max-w-[46rem] rounded border border-[var(--wj-border)] bg-white"
      >
        {preview.elements.map((e, i) =>
          e.kind === 'barcode' && e.bits ? (
            <g key={i} fill="black">
              {Array.from(e.bits.matchAll(/1+/g), (m) => (
                <rect key={m.index} x={e.x + m.index} y={e.y} width={m[0].length} height={e.height} />
              ))}
            </g>
          ) : (
            <text
              key={i}
              x={e.x}
              y={e.y}
              dominantBaseline="hanging"
              fontSize={e.height}
              textLength={e.width}
              lengthAdjust="spacingAndGlyphs"
              fill="black"
            >
              {e.text}
            </text>
          ),
        )}
      </svg>
    </figure>
  );
}
function LabelEditor({
  label,
  parts,
  change,
  tx,
  station,
  authSessionId,
}: {
  label: Label;
  parts: string[];
  change: (label: Label) => void;
  tx: Tx;
  station: string;
  authSessionId: string | null;
}) {
  const [message, msg] = useState<'parse' | 'preview' | null>(null);
  const [result, show] = useState<{ source: Label; data: Preview } | null>(null);
  const [busy, load] = useState(false);
  const active = useRef<AbortController | null>(null);
  useEffect(() => () => active.current?.abort(), []);
  function edit(next: Label) {
    active.current?.abort();
    active.current = null;
    load(false);
    msg(null);
    show(null);
    change(next);
  }
  function switchKind(kind: 'fields' | 'zpl') {
    if (label.kind === 'fields' && kind === 'zpl') edit({ ...label, kind, body: fieldZpl(label.body) });
    if (label.kind === 'zpl' && kind === 'fields') {
      const body = parseFieldZpl(label.body);
      if (body) edit({ ...label, kind, body });
      else msg('parse');
    }
  }
  async function preview() {
    active.current?.abort();
    const request = new AbortController();
    active.current = request;
    load(true);
    msg(null);
    show(null);
    try {
      const data = await previewLabel(station, label, { authSessionId, signal: request.signal });
      if (!request.signal.aborted) show({ source: label, data });
    } catch {
      if (!request.signal.aborted) msg('preview');
    } finally {
      if (active.current === request) {
        active.current = null;
        load(false);
      }
    }
  }
  function updateRow(index: number, field: ElementField) {
    if (label.kind === 'fields') edit({ ...label, body: set(label.body, index, field) });
  }
  return (
    <div className="grid gap-3">
      <div className="flex flex-wrap items-end gap-3">
        <Caption title={tx('라벨 규격', '标签规格')}>
          <select
            className={selectClass}
            value={label.group}
            onChange={(e) => edit({ ...label, group: e.target.value as Stock })}
          >
            <option>70/75</option>
            <option>85</option>
          </select>
        </Caption>
        <Caption title={tx('편집 방식', '编辑方式')}>
          <select
            className={selectClass}
            value={label.kind}
            onChange={(e) => switchKind(e.target.value as Label['kind'])}
          >
            <option value="fields">{tx('필드 편집', '字段编辑')}</option>
            <option value="zpl">{tx('제한 ZPL', '受限 ZPL')}</option>
          </select>
        </Caption>
      </div>
      <fieldset>
        <legend className="mb-1 text-sm font-medium">{tx('적용 품번', '适用品号')}</legend>
        <div className="flex flex-wrap gap-x-4 gap-y-2">
          {[...new Set([...parts, ...label.parts].filter(Boolean))].map((p) => (
            <label className="flex items-center gap-2 text-sm" key={p}>
              <input
                type="checkbox"
                checked={label.parts.includes(p)}
                onChange={(e) =>
                  edit({ ...label, parts: e.target.checked ? [...label.parts, p] : label.parts.filter((v) => v !== p) })
                }
              />
              {p}
            </label>
          ))}
          {!parts.length && <span className="text-sm">{tx('품번을 먼저 추가하세요.', '请先添加品号。')}</span>}
        </div>
      </fieldset>
      {label.kind === 'zpl' ? (
        <Caption title={tx('ZPL 본문', 'ZPL 内容')}>
          <textarea
            rows={7}
            spellCheck={false}
            className="ui-input w-full p-2 font-mono text-sm"
            value={label.body}
            onChange={(e) => edit({ ...label, body: e.target.value })}
          />
        </Caption>
      ) : (
        <div>
          <div className="grid gap-2">
            {label.body.map((f, i) => (
              <div
                key={i}
                className="grid grid-cols-2 items-end gap-2 rounded border border-[var(--wj-border)] p-2 sm:grid-cols-4 lg:grid-cols-[minmax(10rem,3fr)_repeat(4,minmax(4rem,1fr))_auto]"
              >
                <Caption title={f.kind === 'barcode' ? tx('바코드', '条码') : tx('텍스트', '文本')}>
                  <Input
                    readOnly={f.kind === 'barcode'}
                    value={f.text}
                    onChange={(e) => updateRow(i, { ...f, text: e.target.value })}
                  />
                </Caption>
                {(['x', 'y', 'height'] as const).map((k) => (
                  <Caption key={k} title={k === 'height' ? tx('높이', '高度') : k.toUpperCase()}>
                    <Input
                      type="number"
                      value={f[k]}
                      onChange={(e) => updateRow(i, { ...f, [k]: Number(e.target.value) })}
                    />
                  </Caption>
                ))}
                <Caption title={f.kind === 'text' ? tx('글자 폭', '字宽') : tx('모듈 폭', '模块宽')}>
                  <Input
                    type="number"
                    value={f.kind === 'text' ? f.width : f.module}
                    onChange={(e) =>
                      updateRow(
                        i,
                        f.kind === 'text'
                          ? { ...f, width: Number(e.target.value) }
                          : { ...f, module: Number(e.target.value) },
                      )
                    }
                  />
                </Caption>
                {f.kind === 'text' && <Remove tx={tx} click={() => edit({ ...label, body: drop(label.body, i) })} />}
              </div>
            ))}
          </div>
          <Button
            className="mt-2"
            type="button"
            size="sm"
            variant="secondary"
            disabled={label.body.length >= 24}
            onClick={() =>
              edit({
                ...label,
                body: [...label.body, { kind: 'text', x: 35, y: 240, height: 20, width: 16, text: '{model}' }],
              })
            }
          >
            {tx('텍스트 추가', '添加文本')}
          </Button>
        </div>
      )}
      <p className="text-sm text-[var(--wj-muted)]">
        {tx('품번·날짜 코드·시리얼·바코드는 현장 원장 값을 사용합니다.', '品号、日期码、序列号和条码使用现场台账值。')}{' '}
        <code>{'{part_no} {date_code} {serial} {barcode}'}</code>
      </p>
      <div>
        <Button type="button" variant="secondary" disabled={busy || !label.parts.length} onClick={() => void preview()}>
          {tx('시험값으로 미리보기', '用测试值预览')}
        </Button>
      </div>
      {message && (
        <p className="text-sm text-[var(--wj-danger)]" role="alert">
          {message === 'parse'
            ? tx('제한 ZPL 문법을 확인한 뒤 필드 편집으로 전환하세요.', '请检查受限 ZPL 语法后切换字段模式。')
            : tx(
                '미리보기를 만들 수 없습니다. 대상 품번, 필수 변수, 영역 겹침과 명령을 확인하세요.',
                '无法预览。请检查适用品号、必填变量、重叠区域和指令。',
              )}
        </p>
      )}
      {result && result.source === label && <LabelPreview preview={result.data} tx={tx} />}
    </div>
  );
}
export function TemplatesEditor({
  value,
  change,
  tx,
  station,
  authSessionId,
}: Edit & { station: string; authSessionId: string | null }) {
  const [selected, select] = useState(0);
  const i = Math.min(selected, Math.max(0, value.labels.length - 1));
  return (
    <section className="grid gap-4">
      <div className="flex flex-wrap items-end gap-2">
        {value.labels.length > 0 && (
          <Caption title={tx('라벨 선택', '选择标签')}>
            <select className={selectClass} value={i} onChange={(e) => select(Number(e.target.value))}>
              {value.labels.map((l, n) => (
                <option value={n} key={n}>
                  {l.group} · {l.parts.join(', ') || tx('품번 미지정', '未选品号')} · {n + 1}
                </option>
              ))}
            </select>
          </Caption>
        )}
        {(['70/75', '85'] as const).map((g) => (
          <Button
            key={g}
            variant="secondary"
            type="button"
            onClick={() => {
              select(value.labels.length);
              change({ ...value, labels: [...value.labels, initialLabel(g)] });
            }}
          >
            {g} {tx('라벨 추가', '添加标签')}
          </Button>
        ))}
      </div>
      {value.labels[i] && !value.labels[i].parts.length && (
        <div>
          <Remove
            tx={tx}
            click={() => {
              change({ ...value, labels: drop(value.labels, i) });
              select(Math.max(0, i - 1));
            }}
          />
        </div>
      )}
      {value.labels[i] && (
        <LabelEditor
          key={i}
          label={value.labels[i]}
          parts={value.parts
            .filter(
              (p) =>
                p.enabled &&
                !(station === 'imm11' && p.part_no === 'MAM66002511') &&
                !value.labels.some((other, n) => n !== i && other.parts.includes(p.part_no)),
            )
            .map((p) => p.part_no)}
          tx={tx}
          station={station}
          authSessionId={authSessionId}
          change={(label) => change({ ...value, labels: set(value.labels, i, label) })}
        />
      )}
    </section>
  );
}
