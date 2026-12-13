import { injectionQualityAttention } from './injection-quality-attention.ts';
import type { InjectionQualityView } from './injection-quality-status';

export interface BoardReminder {
  machineNumber: number;
  kind: 'failed' | 'overdue' | 'waiting' | 'in_progress' | 'scheduled';
  dueAt: string | null;
}

const priority = { failed: 0, overdue: 1, waiting: 2, in_progress: 2, scheduled: 3 };
const byTime = (item: BoardReminder) => item.dueAt ? Date.parse(item.dueAt) : Number.MAX_SAFE_INTEGER;

/** One current periodic item per machine. The card and this list use the same derived deadline. */
export function selectBoardReminders(views: readonly InjectionQualityView[]): BoardReminder[] {
  const reminders: BoardReminder[] = [];
  views.forEach((view, index) => {
    const machineNumber = index + 1;
    const { data, periodicStatus, scheduleStatus } = view;
    if (!data || data.machine_number !== machineNumber || view.historical || periodicStatus === 'unknown'
      || !injectionQualityAttention(view).verified) return;

    const dueAt = scheduleStatus === 'scheduled' || scheduleStatus === 'overdue'
      ? data.periodic.next_due_at : null;
    // Current work takes precedence over a future appointment, even when both are known.
    let kind: BoardReminder['kind'];
    if (periodicStatus === 'failed') kind = 'failed';
    else if (scheduleStatus === 'overdue' && dueAt) kind = 'overdue';
    else if (periodicStatus === 'waiting' || periodicStatus === 'in_progress') kind = periodicStatus;
    else if (scheduleStatus === 'scheduled' && dueAt) kind = 'scheduled';
    else return;
    reminders.push({ machineNumber, kind, dueAt });
  });
  return reminders.sort((a, b) =>
    priority[a.kind] - priority[b.kind] || byTime(a) - byTime(b) || a.machineNumber - b.machineNumber);
}
