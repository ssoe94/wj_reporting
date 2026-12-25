import { useState, type FormEvent } from 'react';
import { Dialog, DialogPanel, DialogTitle } from '@headlessui/react';
import { useQueryClient } from '@tanstack/react-query';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { useEcoPartSearch } from '@/hooks/useEcoPartSearch';
import type { PartSpec } from '@/hooks/usePartSpecs';
import { useLang } from '@/i18n';
import api from '@/lib/api';

interface Props {
  initialPartNo: string;
  addedPartNos: string[];
  onAdd: (part: PartSpec) => void;
  onClose: () => void;
}

export default function EcoPartDialog({ initialPartNo, addedPartNos, onAdd, onClose }: Props) {
  const { t } = useLang();
  const queryClient = useQueryClient();
  const [input, setInput] = useState(initialPartNo);
  const [description, setDescription] = useState('');
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);

  const partNo = input.trim().toUpperCase();
  const duplicate = addedPartNos.some(no => no.trim().toUpperCase() === partNo);
  const lookup = useEcoPartSearch(duplicate ? '' : partNo);
  const existing = lookup.data?.find(part => part.part_no.toUpperCase() === partNo);
  const canAdd = !!partNo && !duplicate && !saving && !lookup.isFetching && lookup.isSuccess;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    // The dialog is portalled, but React still bubbles submit to the ECO form.
    event.stopPropagation();
    if (!canAdd) return;
    if (existing) {
      onAdd(existing);
      return;
    }

    setSaving(true);
    setFailed(false);
    try {
      // Create only. An upsert could overwrite another ECO's shared description.
      const { data } = await api.post<PartSpec>('/eco-parts/', {
        part_no: partNo, description: description.trim(),
      });
      if (!Number.isSafeInteger(data?.id) || data.id <= 0 || data.part_no !== partNo) {
        throw new Error('Invalid ECO part response');
      }
      void queryClient.invalidateQueries({ queryKey: ['eco-parts-search'] });
      onAdd(data);
    } catch {
      setFailed(true);
      setSaving(false);
      // Another user may have registered this Part No. since the lookup.
      void lookup.refetch();
    }
  };

  return (
    <Dialog open onClose={() => { if (!saving) onClose(); }} className="relative z-[100]">
      <div className="fixed inset-0 bg-black/40" aria-hidden="true" />
      <div className="fixed inset-0 flex items-center justify-center overflow-y-auto p-4">
        <DialogPanel className="ui-card w-full max-w-sm max-h-full overflow-y-auto p-5 text-[var(--wj-text)]">
          <DialogTitle className="mb-4 text-lg font-semibold">{t('eco_add_part')}</DialogTitle>
          <form className="space-y-4" onSubmit={submit}>
            <div>
              <Label htmlFor="modal-part-no">{t('part_no')}</Label>
              <Input id="modal-part-no" data-autofocus autoComplete="off" maxLength={100}
                className="font-mono uppercase" value={input} disabled={saving} aria-invalid={duplicate}
                onChange={event => { setInput(event.target.value); setFailed(false); }} />
            </div>
            <div>
              <Label htmlFor="modal-description">{t('eco_part_description')}</Label>
              <Input id="modal-description" maxLength={200} value={existing?.description ?? description}
                readOnly={!!existing} disabled={saving || duplicate}
                onChange={event => { setDescription(event.target.value); setFailed(false); }} />
            </div>
            {duplicate ? (
              <p role="alert" className="text-sm text-[var(--wj-danger)]">{t('eco_part_duplicate')}</p>
            ) : existing ? (
              <p role="status" className="text-sm text-[var(--wj-muted)]">{t('eco_part_existing')}</p>
            ) : failed || lookup.isError ? (
              <p role="alert" className="text-sm text-[var(--wj-danger)]">{t('eco_part_failed')}</p>
            ) : (
              <p className="text-sm text-[var(--wj-muted)]">{t('eco_part_register')}</p>
            )}
            <div className="flex justify-end gap-2">
              <Button type="button" variant="ghost" disabled={saving} onClick={onClose}>{t('cancel')}</Button>
              {lookup.isError ? (
                <Button type="button" onClick={() => void lookup.refetch()}>{t('retry')}</Button>
              ) : (
                <Button type="submit" disabled={!canAdd}>
                  {saving ? t('saving') : lookup.isFetching ? t('loading') : t('add')}
                </Button>
              )}
            </div>
          </form>
        </DialogPanel>
      </div>
    </Dialog>
  );
}
