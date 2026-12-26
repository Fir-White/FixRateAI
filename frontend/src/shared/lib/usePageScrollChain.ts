import { useEffect } from "react";

const scrollable = /^(auto|scroll|overlay)$/;

/** Clamp a wheel/touch delta to a scroll range and return what could not be consumed. */
export function clampScrollTarget(current: number, max: number, delta: number) {
  const limit = Math.max(0, max);
  const start = Math.max(0, Math.min(limit, current));
  const next = Math.max(0, Math.min(limit, start + delta));
  return { next, remaining: delta - (next - start) };
}

function consume(element: HTMLElement, axis: "x" | "y", delta: number) {
  const style = getComputedStyle(element);
  const overflow = axis === "x" ? style.overflowX : style.overflowY;
  if (!scrollable.test(overflow)) return delta;
  const max = axis === "x"
    ? element.scrollWidth - element.clientWidth
    : element.scrollHeight - element.clientHeight;
  if (max <= 1) return delta;
  const current = axis === "x" ? element.scrollLeft : element.scrollTop;
  const { next, remaining } = clampScrollTarget(current, max, delta);
  if (next !== current) {
    if (axis === "x") element.scrollLeft = next;
    else element.scrollTop = next;
  }
  return remaining;
}

/**
 * Scroll nested containers first, then pass the unused delta to the page.
 * This keeps wheel/touch scrolling useful when a table or matrix reaches its edge.
 */
export function chainPageScroll(target: Element, deltaX: number, deltaY: number) {
  let remainingX = deltaX;
  let remainingY = deltaY;
  let nested = false;
  let moved = false;
  let node: Element | null = target;
  while (node && node !== document.documentElement) {
    if (node instanceof HTMLElement) {
      const style = getComputedStyle(node);
      if (scrollable.test(style.overflowX) || scrollable.test(style.overflowY)) nested = true;
      if (remainingY) {
        const next = consume(node, "y", remainingY);
        if (next !== remainingY) {
          moved = true;
          remainingY = next;
        }
      }
      if (remainingX) {
        const next = consume(node, "x", remainingX);
        if (next !== remainingX) {
          moved = true;
          remainingX = next;
        }
      }
      if (!remainingX && !remainingY) return moved;
    }
    node = node.parentElement;
  }
  if (!nested) return false;
  const root = document.scrollingElement instanceof HTMLElement
    ? document.scrollingElement : document.documentElement;
  if (remainingY) {
    const before = root.scrollTop;
    root.scrollTop = clampScrollTarget(before, root.scrollHeight - root.clientHeight, remainingY).next;
    if (root.scrollTop !== before) moved = true;
  }
  if (remainingX) {
    const before = root.scrollLeft;
    root.scrollLeft = clampScrollTarget(before, root.scrollWidth - root.clientWidth, remainingX).next;
    if (root.scrollLeft !== before) moved = true;
  }
  return moved;
}

/** Make wheel scrolling chain from tables/matrices to the page at their edges. */
export function usePageScrollChain() {
  useEffect(() => {
    const onWheel = (event: WheelEvent) => {
      if (event.defaultPrevented || event.ctrlKey) return;
      const target = event.target;
      if (!(target instanceof Element)) return;
      // Existing guarded panels/modals intentionally keep their own scroll contained.
      if (target.closest('.scroll-boundary, [aria-modal="true"], select, input[type="number"], input[type="range"]')) return;
      const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? window.innerHeight : 1;
      let dx = event.deltaX * unit;
      let dy = event.deltaY * unit;
      if (event.shiftKey && !event.deltaX) {
        dx = dy;
        dy = 0;
      }
      if (!dx && !dy) return;
      if (chainPageScroll(target, dx, dy)) event.preventDefault();
    };
    window.addEventListener("wheel", onWheel, { passive: false });
    return () => window.removeEventListener("wheel", onWheel);
  }, []);
}
