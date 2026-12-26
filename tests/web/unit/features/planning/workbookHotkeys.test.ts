import { describe, expect, it } from 'vitest';
import { clampGridPosition, gridNavigation, shortcutLetter, type WorkbookKeyLike } from '@/features/planning/workbookHotkeys';

const key = (overrides: Partial<WorkbookKeyLike> = {}): WorkbookKeyLike => ({
  key: '', ctrlKey: false, metaKey: false, shiftKey: false, altKey: false, ...overrides,
});

describe('gridNavigation', () => {
  it('leaves plain arrows and page keys to native grid navigation', () => {
    expect(gridNavigation(key({ key: 'ArrowDown' }), { rowIdx: 1, idx: 2 }, 5, 4)).toBeNull();
    expect(gridNavigation(key({ key: 'PageDown' }), { rowIdx: 1, idx: 2 }, 50, 4)).toBeNull();
    expect(gridNavigation(key({ key: 'Tab' }), { rowIdx: 1, idx: 2 }, 5, 4)).toBeNull();
    expect(gridNavigation(key({ key: 'ArrowDown', altKey: true }), { rowIdx: 1, idx: 2 }, 5, 4)).toBeNull();
  });

  it('extends selection with Shift + arrows, Enter and paging', () => {
    expect(gridNavigation(key({ key: 'ArrowRight', shiftKey: true }), { rowIdx: 1, idx: 2 }, 5, 4))
      .toEqual({ position: { rowIdx: 1, idx: 3 }, extend: true });
    expect(gridNavigation(key({ key: 'ArrowLeft', shiftKey: true }), { rowIdx: 1, idx: 1 }, 5, 4))
      .toEqual({ position: { rowIdx: 1, idx: 1 }, extend: true });
    expect(gridNavigation(key({ key: 'Enter', shiftKey: true }), { rowIdx: 2, idx: 2 }, 5, 4))
      .toEqual({ position: { rowIdx: 1, idx: 2 }, extend: false });
    expect(gridNavigation(key({ key: 'PageDown', shiftKey: true }), { rowIdx: 2, idx: 2 }, 50, 4, 10))
      .toEqual({ position: { rowIdx: 12, idx: 2 }, extend: true });
    expect(gridNavigation(key({ key: 'PageUp', shiftKey: true }), { rowIdx: 2, idx: 2 }, 50, 4, 10))
      .toEqual({ position: { rowIdx: 0, idx: 2 }, extend: true });
  });

  it('moves Enter down and clamps at the last row', () => {
    expect(gridNavigation(key({ key: 'Enter' }), { rowIdx: 1, idx: 2 }, 5, 4))
      .toEqual({ position: { rowIdx: 2, idx: 2 }, extend: false });
    expect(gridNavigation(key({ key: 'Enter' }), { rowIdx: 4, idx: 2 }, 5, 4))
      .toEqual({ position: { rowIdx: 4, idx: 2 }, extend: false });
  });

  it('jumps to sheet edges with Ctrl + arrows and Home/End without entering the number column', () => {
    expect(gridNavigation(key({ key: 'ArrowDown', ctrlKey: true }), { rowIdx: 2, idx: 2 }, 10, 5))
      .toEqual({ position: { rowIdx: 9, idx: 2 }, extend: false });
    expect(gridNavigation(key({ key: 'ArrowLeft', metaKey: true }), { rowIdx: 2, idx: 2 }, 10, 5))
      .toEqual({ position: { rowIdx: 2, idx: 1 }, extend: false });
    expect(gridNavigation(key({ key: 'ArrowRight', ctrlKey: true, shiftKey: true }), { rowIdx: 2, idx: 2 }, 10, 5))
      .toEqual({ position: { rowIdx: 2, idx: 4 }, extend: true });
    expect(gridNavigation(key({ key: 'Home' }), { rowIdx: 2, idx: 3 }, 10, 5))
      .toEqual({ position: { rowIdx: 2, idx: 1 }, extend: false });
    expect(gridNavigation(key({ key: 'End', shiftKey: true }), { rowIdx: 2, idx: 3 }, 10, 5))
      .toEqual({ position: { rowIdx: 2, idx: 4 }, extend: true });
    expect(gridNavigation(key({ key: 'Home', ctrlKey: true }), { rowIdx: 2, idx: 3 }, 10, 5))
      .toEqual({ position: { rowIdx: 0, idx: 1 }, extend: false });
    expect(gridNavigation(key({ key: 'End', metaKey: true }), { rowIdx: 2, idx: 3 }, 10, 5))
      .toEqual({ position: { rowIdx: 9, idx: 4 }, extend: false });
  });

  it('clamps positions to data columns and rows', () => {
    expect(clampGridPosition(-5, 0, 3, 5)).toEqual({ rowIdx: 0, idx: 1 });
    expect(clampGridPosition(99, 99, 3, 5)).toEqual({ rowIdx: 2, idx: 4 });
    expect(clampGridPosition(1, 2, 0, 0)).toEqual({ rowIdx: 0, idx: 1 });
  });

  it('recognizes letter shortcuts by physical code on Latin and Cyrillic layouts', () => {
    expect(shortcutLetter({ code: 'KeyC', key: 'с' })).toBe('c');
    expect(shortcutLetter({ code: 'KeyV', key: 'м' })).toBe('v');
    expect(shortcutLetter({ code: 'KeyZ', key: 'я' })).toBe('z');
    expect(shortcutLetter({ code: '', key: 'S' })).toBe('s');
    expect(shortcutLetter({ code: 'Enter', key: 'Enter' })).toBe('');
  });
});
