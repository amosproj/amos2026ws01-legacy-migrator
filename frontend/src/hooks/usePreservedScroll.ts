import { useEffect, useLayoutEffect, useRef } from 'react';
import type React from 'react';

interface ScrollPosition {
  scrollTop: number;
  scrollLeft: number;
}

/**
 * Preserves and restores an element's scroll offsets across inactive/hidden transitions
 * and optional `scopeKey` changes (for example, per-comparison view state).
 */
export function usePreservedScroll<T extends HTMLElement>(
  isActive: boolean,
  scopeKey?: string,
): React.RefObject<T | null> {
  const elementRef = useRef<T | null>(null);
  const positionsRef = useRef<Map<string, ScrollPosition>>(new Map());
  const isRestoringRef = useRef(false);
  const activeScope = scopeKey ?? 'default';

  useLayoutEffect(() => {
    const element = elementRef.current;
    if (!element || !isActive) {
      return;
    }

    const saved = positionsRef.current.get(activeScope) ?? { scrollTop: 0, scrollLeft: 0 };
    isRestoringRef.current = true;
    element.scrollTop = saved.scrollTop;
    element.scrollLeft = saved.scrollLeft;
    isRestoringRef.current = false;
  }, [isActive, activeScope]);

  useEffect(() => {
    const element = elementRef.current;
    if (!element || !isActive) {
      return;
    }

    const handleScroll = () => {
      if (isRestoringRef.current) {
        return;
      }
      positionsRef.current.set(activeScope, {
        scrollTop: element.scrollTop,
        scrollLeft: element.scrollLeft,
      });
    };

    element.addEventListener('scroll', handleScroll, { passive: true });
    return () => {
      element.removeEventListener('scroll', handleScroll);
    };
  }, [isActive, activeScope]);

  return elementRef;
}
