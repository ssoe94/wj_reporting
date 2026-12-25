import { useImperativeHandle, useState, type Ref } from 'react';
import { useEcoPartSearch } from '@/hooks/useEcoPartSearch';
import { Input } from '@/components/ui/input';
import { Button } from '@/components/ui/button';
import EcoPartDialog from '@/components/EcoPartDialog';
import type { PartSpec } from '@/hooks/usePartSpecs';
import { useLang } from '@/i18n';

export interface PartMultiSelectHandle {
  openAddDialog: () => void;
}

interface Props {
  ref?: Ref<PartMultiSelectHandle>;
  addedPartNos?: string[];
  onAdd: (parts: PartSpec[]) => void;
}

export default function PartMultiSelect({ ref, addedPartNos = [], onAdd }: Props) {
  const { t } = useLang();
  const [keyword, setKeyword] = useState('');
  const [selected, setSelected] = useState<PartSpec[]>([]);
  const [manualPartNo, setManualPartNo] = useState<string | null>(null);
  const { data: results = [], isSuccess } = useEcoPartSearch(keyword.trim());

  useImperativeHandle(ref, () => ({
    openAddDialog: () => setManualPartNo(''),
  }), []);

  const toggle = (p: PartSpec) => {
    setSelected(prev=> prev.some(it=>it.id===p.id) ? prev.filter(it=>it.id!==p.id) : [...prev, p]);
  };

  return (
    <>
      <div className="rounded p-3 space-y-2">
        <div className="flex gap-2 items-center">
          <div className="relative flex-1">
            <Input 
              value={keyword} 
              onChange={(e)=>setKeyword(e.target.value)} 
              placeholder={t('search_placeholder')}
              aria-label={t('search_placeholder')}
              onKeyDown={event => {
                if (event.key === 'Enter') event.preventDefault();
                if (event.key === 'Escape') setKeyword('');
              }}
              className="pl-8"
            />
            <span className="absolute left-2 top-1/2 -translate-y-1/2 text-[var(--wj-muted)] text-xs">PN</span>
            {keyword.trim() && manualPartNo === null && isSuccess && (
              <ul className="absolute z-50 mt-1 left-0 right-0 max-h-60 overflow-auto border rounded bg-[var(--wj-surface-solid)] p-2 text-sm space-y-1 shadow-lg">
                {results.map(r=> (
                  <li key={r.id} className="flex items-center gap-2 px-1 py-1 rounded hover:bg-[var(--wj-surface-solid)]" title={`${r.part_no}${r.description ? ` - ${r.description}` : ''}`}>
                    <input type="checkbox" aria-label={r.part_no} checked={selected.some(it=>it.id===r.id)} onChange={()=>toggle(r)} />
                    <span className="font-mono text-xs bg-[var(--wj-bg-strong)] px-1 rounded" title={r.part_no}>{r.part_no}</span>
                    <span className="text-[var(--wj-muted)] text-xs truncate" title={r.description || ''}>{r.description}</span>
                  </li>
                ))}
                {!results.length && (
                  <li className="text-center text-xs py-4">
                    <button type="button" className="text-[var(--wj-accent-strong)] underline" onClick={() => setManualPartNo(keyword.trim())}>"{keyword.trim()}" {t('add_directly')}</button>
                  </li>
                )}
              </ul>
            )}
          </div>
          <Button type="button" size="sm" onClick={()=>{onAdd(selected); setSelected([]); setKeyword('');}} disabled={!selected.length}>{t('select')}</Button>
        </div>
        {selected.length > 0 && (
          <div className="flex flex-wrap gap-1 mt-1 text-xs">
            {selected.map(p=> (
              <span key={p.id} className="border rounded px-1 py-0.5 bg-[var(--wj-warning-bg)] text-[var(--wj-text)] font-mono">
                {p.part_no}
              </span>
            ))}
          </div>
        )}
      </div>

      {manualPartNo !== null && (
        <EcoPartDialog
          initialPartNo={manualPartNo}
          addedPartNos={addedPartNos}
          onClose={() => setManualPartNo(null)}
          onAdd={part => {
            onAdd([part]);
            setKeyword('');
            setSelected(prev => prev.filter(item => item.id !== part.id));
            setManualPartNo(null);
          }}
        />
      )}
    </>
  );
}
