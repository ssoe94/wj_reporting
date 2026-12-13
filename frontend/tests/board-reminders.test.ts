import test from 'node:test';
import assert from 'node:assert/strict';
import { selectBoardReminders } from '../src/domains/production/board-reminders.ts';
import type { InjectionQualityView } from '../src/domains/production/injection-quality-status';

const soon = '2026-12-12T20:30:00+08:00';
const later = '2026-12-12T13:00:00Z';

function view(machine: number, status: InjectionQualityView['periodicStatus'],
  dueAt: string | null = null, schedule: InjectionQualityView['scheduleStatus'] = dueAt ? 'scheduled' : 'unverified',
): InjectionQualityView {
  return {
    data: { machine_number: machine, binding_status: 'verified', complete: true,
      periodic: { next_due_at: dueAt } } as InjectionQualityView['data'],
    freshness: 'fresh', availability: 'ok', historical: false, firstStatus: 'failed',
    periodicStatus: status, scheduleStatus: schedule,
    counts: { unknown: 0, waiting: 0, in_progress: 0, passed: 1, failed: 1 },
  };
}

test('reminders prioritize current problems, then actual due instants and machine number', () => {
  const views = [view(1, 'passed', later), view(2, 'passed', soon), view(3, 'waiting'),
    view(4, 'passed', soon, 'overdue'), view(5, 'failed', soon, 'overdue'),
    view(6, 'in_progress'), view(7, 'passed', soon), view(8, 'waiting', later)];
  assert.deepEqual(selectBoardReminders(views), [
    { machineNumber: 5, kind: 'failed', dueAt: soon },
    { machineNumber: 4, kind: 'overdue', dueAt: soon },
    { machineNumber: 8, kind: 'waiting', dueAt: later },
    { machineNumber: 3, kind: 'waiting', dueAt: null },
    { machineNumber: 6, kind: 'in_progress', dueAt: null },
    { machineNumber: 2, kind: 'scheduled', dueAt: soon },
    { machineNumber: 7, kind: 'scheduled', dueAt: soon },
    { machineNumber: 1, kind: 'scheduled', dueAt: later },
  ]);
});

test('expired, unavailable or ambiguous evidence never becomes a new periodic reminder', () => {
  const current = view(1, 'failed', soon, 'overdue');
  for (const override of [
    { data: null }, { freshness: 'stale' }, { freshness: 'fixture' }, { availability: 'error' },
    { historical: true }, { data: { ...current.data!, complete: false } },
    { data: { ...current.data!, binding_status: 'unresolved' } }, { periodicStatus: 'unknown' },
  ] satisfies Partial<InjectionQualityView>[]) {
    assert.deepEqual(selectBoardReminders([{ ...current, ...override }]), []);
  }
  // A failed first-article check alone should never trigger a periodic reminder.
  assert.deepEqual(selectBoardReminders([view(1, 'passed'), view(2, 'passed', soon, 'unknown'),
    view(4, 'waiting'), view(4, 'in_progress', soon, 'unverified')]),
  [{ machineNumber: 4, kind: 'in_progress', dueAt: null }]);
});
