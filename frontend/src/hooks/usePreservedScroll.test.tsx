import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it } from 'vitest';
import { usePreservedScroll } from './usePreservedScroll';

function ScrollBox({ isActive, scopeKey }: { isActive: boolean; scopeKey?: string }) {
  const ref = usePreservedScroll<HTMLDivElement>(isActive, scopeKey);
  return <div ref={ref} data-testid="box" />;
}

describe('usePreservedScroll', () => {
  it('saves scroll position while active and restores it when reactivated or switching scopeKeys (Review Focus #5)', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-a" />));
    const box = container.querySelector('[data-testid="box"]') as HTMLDivElement;

    box.scrollTop = 240;
    box.scrollLeft = 45;
    act(() => box.dispatchEvent(new Event('scroll')));

    // Simulate display: none resetting scrollTop/scrollLeft to 0 while inactive
    act(() => root.render(<ScrollBox isActive={false} scopeKey="comp-a" />));
    box.scrollTop = 0;
    box.scrollLeft = 0;

    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-a" />));
    expect(box.scrollTop).toBe(240);
    expect(box.scrollLeft).toBe(45);

    // Switching scopeKey loads that scope's saved scroll (default 0) and switching back restores comp-a
    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-b" />));
    expect(box.scrollTop).toBe(0);
    box.scrollTop = 90;
    act(() => box.dispatchEvent(new Event('scroll')));

    act(() => root.render(<ScrollBox isActive={true} scopeKey="comp-a" />));
    expect(box.scrollTop).toBe(240);

    act(() => root.unmount());
  });
});
