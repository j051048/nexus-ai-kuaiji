import { describe, expect, it } from 'vitest';
import {
  adjacentTaskKey,
  continueTaskRow,
  nextTaskKeyAfter,
  queueShortcutAllowed,
} from './task-queue-nav';

const rows = [{ key: 'a' }, { key: 'b' }, { key: 'c' }];

describe('task queue navigation helpers', () => {
  it('continues only to the row that followed the handled item on this page', () => {
    expect(nextTaskKeyAfter(rows, 'a')).toBe('b');
    expect(nextTaskKeyAfter(rows, 'b')).toBe('c');
    expect(nextTaskKeyAfter(rows, 'c')).toBe('');
    expect(nextTaskKeyAfter(rows, 'missing')).toBe('');
    expect(nextTaskKeyAfter([], 'a')).toBe('');
  });

  it('never resurrects a row that is absent or no longer visible after reload', () => {
    expect(continueTaskRow(rows, 'b')).toEqual({ key: 'b' });
    expect(continueTaskRow(rows, 'gone')).toBeUndefined();
    expect(continueTaskRow(rows, '')).toBeUndefined();
    expect(continueTaskRow([], 'a')).toBeUndefined();
  });

  it('moves focus with J/K and clamps at both ends', () => {
    expect(adjacentTaskKey(rows, 'a', 1)).toBe('b');
    expect(adjacentTaskKey(rows, 'b', -1)).toBe('a');
    expect(adjacentTaskKey(rows, 'c', 1)).toBe('c');
    expect(adjacentTaskKey(rows, 'a', -1)).toBe('a');
  });

  it('starts from the first/last row when nothing is focused or the row changed', () => {
    expect(adjacentTaskKey(rows, '', 1)).toBe('a');
    expect(adjacentTaskKey(rows, '', -1)).toBe('c');
    expect(adjacentTaskKey(rows, 'gone', 1)).toBe('a');
    expect(adjacentTaskKey(rows, 'gone', -1)).toBe('c');
    expect(adjacentTaskKey([], '', 1)).toBe('');
  });

  it('does not steal typing, IME composition, modifier or dialog keystrokes', () => {
    expect(queueShortcutAllowed({ key: 'j' }, null)).toBe(true);
    expect(queueShortcutAllowed({ key: 'j', defaultPrevented: true }, null)).toBe(false);
    expect(queueShortcutAllowed({ key: 'j', isComposing: true }, null)).toBe(false);
    expect(queueShortcutAllowed({ key: 'j', keyCode: 229 }, null)).toBe(false);
    expect(queueShortcutAllowed({ key: 'j', ctrlKey: true }, null)).toBe(false);
    expect(queueShortcutAllowed({ key: 'j', metaKey: true }, null)).toBe(false);
    expect(queueShortcutAllowed({ key: 'j', altKey: true }, null)).toBe(false);
    for (const selector of [
      'input',
      'textarea',
      'select',
      '[contenteditable="true"]',
      '[role="textbox"]',
      '[role="combobox"]',
      '[role="dialog"]',
      '[aria-modal="true"]',
    ]) {
      const target = { closest: (wanted: string) => (wanted.includes(selector) ? {} : null) };
      expect(queueShortcutAllowed({ key: 'j', target }, null)).toBe(false);
    }
    const root = { querySelector: () => ({}) };
    expect(queueShortcutAllowed({ key: 'j' }, root)).toBe(false);
    const emptyRoot = { querySelector: () => null };
    expect(queueShortcutAllowed({ key: 'j' }, emptyRoot)).toBe(true);
  });
});
