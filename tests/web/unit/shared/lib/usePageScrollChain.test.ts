import { afterEach, describe, expect, it } from 'vitest';
import { chainPageScroll, clampScrollTarget } from '@/shared/lib/usePageScrollChain';

function scrollBox(options: { top?: number; height?: number; total?: number; left?: number; width?: number; totalWidth?: number } = {}) {
  const element = document.createElement('div');
  element.style.overflowX = 'auto';
  element.style.overflowY = 'auto';
  const values = {
    scrollTop: options.top ?? 0,
    scrollLeft: options.left ?? 0,
    clientHeight: options.height ?? 100,
    scrollHeight: options.total ?? 300,
    clientWidth: options.width ?? 100,
    scrollWidth: options.totalWidth ?? 100,
  };
  for (const key of Object.keys(values)) {
    Object.defineProperty(element, key, {
      configurable: true,
      get: () => values[key as keyof typeof values],
      set: (next: number) => { values[key as keyof typeof values] = next; },
    });
  }
  return { element, values };
}

afterEach(() => {
  document.body.innerHTML = '';
  delete (document.documentElement as unknown as Record<string, unknown>).scrollTop;
  delete (document.documentElement as unknown as Record<string, unknown>).scrollHeight;
  delete (document.documentElement as unknown as Record<string, unknown>).clientHeight;
  delete (document.documentElement as unknown as Record<string, unknown>).scrollLeft;
  delete (document.documentElement as unknown as Record<string, unknown>).scrollWidth;
  delete (document.documentElement as unknown as Record<string, unknown>).clientWidth;
});

describe('scroll chain', () => {
  it('clamps a delta to the scroll range and reports the unconsumed part', () => {
    expect(clampScrollTarget(20, 100, 30)).toEqual({ next: 50, remaining: 0 });
    expect(clampScrollTarget(20, 100, -50)).toEqual({ next: 0, remaining: -30 });
    expect(clampScrollTarget(80, 100, 50)).toEqual({ next: 100, remaining: 30 });
  });

  it('scrolls the table first and then the page when the table reaches its edge', () => {
    const root = document.documentElement;
    for (const [key, value] of Object.entries({
      scrollTop: 0, scrollLeft: 0, scrollHeight: 1200, clientHeight: 500, scrollWidth: 500, clientWidth: 500,
    })) {
      Object.defineProperty(root, key, { configurable: true, writable: true, value });
    }
    const grid = scrollBox({ top: 150, height: 100, total: 300 });
    const cell = document.createElement('span');
    grid.element.append(cell);
    document.body.append(grid.element);

    expect(chainPageScroll(cell, 0, 40)).toBe(true);
    expect(grid.values.scrollTop).toBe(190);
    expect(root.scrollTop).toBe(0);

    expect(chainPageScroll(cell, 0, 60)).toBe(true);
    expect(grid.values.scrollTop).toBe(200);
    expect(root.scrollTop).toBe(50);
  });

  it('passes horizontal scroll to the page after the table edge', () => {
    const root = document.documentElement;
    for (const [key, value] of Object.entries({
      scrollTop: 0, scrollLeft: 0, scrollHeight: 500, clientHeight: 500, scrollWidth: 1200, clientWidth: 500,
    })) {
      Object.defineProperty(root, key, { configurable: true, writable: true, value });
    }
    const matrix = scrollBox({ left: 80, width: 100, totalWidth: 200, total: 300 });
    const cell = document.createElement('td');
    matrix.element.append(cell);
    document.body.append(matrix.element);

    expect(chainPageScroll(cell, 50, 0)).toBe(true);
    expect(matrix.values.scrollLeft).toBe(100);
    expect(root.scrollLeft).toBe(30);
  });
});
