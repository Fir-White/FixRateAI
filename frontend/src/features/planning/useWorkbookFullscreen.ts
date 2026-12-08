import { useCallback, useEffect, useLayoutEffect, useRef, useState, type RefObject } from 'react';

export function useWorkbookFullscreen(surface: RefObject<HTMLElement | null>) {
  const [expanded, setExpanded] = useState(false);
  const requested = useRef(false);

  const close=useCallback(()=>{
    requested.current = false;
    if (surface.current && document.fullscreenElement === surface.current) {
      void document.exitFullscreen().catch(() => {});
    } else {
      setExpanded(false);
    }
  },[surface]);

  function toggle() {
    if (expanded) {
      close();
      return;
    }
    const element = surface.current;
    if (!element) return;
    requested.current = true;
    setExpanded(true);
    if (document.fullscreenEnabled && !document.fullscreenElement && element.requestFullscreen) {
      void element.requestFullscreen().then(() => {
        if (!requested.current && document.fullscreenElement === element) {
          return document.exitFullscreen();
        }
      }).catch(() => {
        // The fixed workspace remains usable when the browser denies fullscreen.
      });
    }
  }

  useEffect(() => {
    const element = surface.current;
    let native = false;
    function onFullscreenChange() {
      if (document.fullscreenElement === element) native = true;
      else if (native) {
        native = false;
        requested.current = false;
        setExpanded(false);
      }
    }
    document.addEventListener('fullscreenchange', onFullscreenChange);
    return () => {
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      requested.current = false;
      if (element && document.fullscreenElement === element) {
        void document.exitFullscreen().catch(() => {});
      }
    };
  }, [surface]);

  useLayoutEffect(() => {
    const element = surface.current;
    if (!expanded || !element) return;
    const siblings: HTMLElement[] = [];
    for (let branch: HTMLElement | null = element; branch && branch !== document.body; branch = branch.parentElement) {
      for (const sibling of branch.parentElement?.children ?? []) {
        if (sibling instanceof HTMLElement && sibling !== branch && !sibling.inert) {
          sibling.inert = true;
          siblings.push(sibling);
        }
      }
    }

    const viewport = window.visualViewport;
    const fitViewport = () => {
      if (!viewport) return;
      element.style.setProperty('--workbook-viewport-top', `${viewport.offsetTop}px`);
      element.style.setProperty('--workbook-viewport-height', `${viewport.height}px`);
    };
    fitViewport();
    viewport?.addEventListener('resize', fitViewport, { passive: true });
    viewport?.addEventListener('scroll', fitViewport, { passive: true });
    return () => {
      for (const sibling of siblings) sibling.inert = false;
      viewport?.removeEventListener('resize', fitViewport);
      viewport?.removeEventListener('scroll', fitViewport);
      element.style.removeProperty('--workbook-viewport-top');
      element.style.removeProperty('--workbook-viewport-height');
    };
  }, [expanded, surface]);

  return { expanded, toggle, close };
}
