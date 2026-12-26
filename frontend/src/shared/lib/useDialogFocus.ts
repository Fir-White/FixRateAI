import { useLayoutEffect, useRef } from "react";
import type { RefObject } from "react";

const FOCUSABLE_SELECTOR =
  'a[href], button:not([disabled]), textarea:not([disabled]), input:not([disabled]), select:not([disabled]), summary, [tabindex]:not([tabindex="-1"])';

const dialogStack: HTMLElement[] = [];
let bodyOverflowBeforeDialogs='';
let pendingFocusRestore: HTMLElement | null = null;

function isAvailable(element:HTMLElement) {
  if(element.hasAttribute('disabled')||element.closest('[hidden],[inert],[aria-hidden="true"]'))return false;
  let parent=element.parentElement;
  while(parent){
    if(parent instanceof HTMLDetailsElement&&!parent.open&&!parent.querySelector(':scope > summary')?.contains(element))return false;
    parent=parent.parentElement;
  }
  return true;
}

export function useDialogFocus<T extends HTMLElement>(
  open: boolean,
  onClose: () => void,
): RefObject<T | null> {
  const containerRef = useRef<T>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useLayoutEffect(() => {
    if (!open) {
      return;
    }

    const container = containerRef.current;
    const active = document.activeElement as HTMLElement | null;
    // A replacement dialog can mount after its predecessor's focused node was
    // removed but before the deferred restoration runs.
    const previousFocus = (!active || active === document.body || !active.isConnected || !isAvailable(active) || container?.contains(active))
      ? pendingFocusRestore ?? active : active;
    if(dialogStack.length===0)bodyOverflowBeforeDialogs=document.body.style.overflow;
    document.body.style.overflow = "hidden";

    if(container)dialogStack.push(container);
    const items = () =>
      Array.from(
        container?.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR) ?? [],
      ).filter(isAvailable);

    (container?.querySelector<HTMLElement>("[data-dialog-autofocus]") ?? items()[0])?.focus();

    const handleKeyDown = (event: KeyboardEvent) => {
      if(container&&dialogStack.at(-1)!==container)return;
      if (event.key === "Escape") {
        event.preventDefault();
        onCloseRef.current();
        return;
      }

      if (event.key !== "Tab" || !container) {
        return;
      }

      const focusable = items();
      if (!focusable.length) {
        event.preventDefault();
        return;
      }

      const first = focusable[0];
      const last = focusable[focusable.length - 1];

      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    document.addEventListener("keydown", handleKeyDown);
    return () => {
      if(container){const index=dialogStack.lastIndexOf(container);if(index>=0)dialogStack.splice(index,1);}
      document.removeEventListener("keydown", handleKeyDown);
      document.body.style.overflow = dialogStack.length?'hidden':bodyOverflowBeforeDialogs;
      pendingFocusRestore = previousFocus;
      // React removes the background's inert attribute later in this commit.
      // Focusing it during layout cleanup is ignored by the browser.
      queueMicrotask(() => {
        const top = dialogStack.at(-1);
        if (previousFocus?.isConnected && !previousFocus.closest("[inert]") && (!top || top.contains(previousFocus))) {
          previousFocus.focus();
        }
        if (pendingFocusRestore === previousFocus) pendingFocusRestore = null;
      });
    };
  }, [open]);

  return containerRef;
}
