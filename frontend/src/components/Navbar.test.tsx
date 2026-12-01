import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { describe, expect, it } from 'vitest';
import { ComparisonProvider } from '../context/ComparisonProvider';
import { useComparison } from '../context/comparisonContext';
import { Navbar } from './Navbar';

function ViewProbe() {
  const { activeView, comparison } = useComparison();
  return <output data-testid="state">{`${activeView}:${comparison.id}`}</output>;
}

describe('Navbar', () => {
  it('renders <a href> tabs with ?comparison and only intercepts plain left-clicks (Review Focus #1)', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(
        <ComparisonProvider initialView="chat" initialComparisonId="monolith-step-05-to-step-06" syncWithUrl={false}>
          <Navbar health={{ backendAvailable: false, model: 'none', message: 'Offline' }} onRefreshHealth={() => {}} />
          <ViewProbe />
        </ComparisonProvider>,
      );
    });

    const arc42Link = Array.from(container.querySelectorAll('a')).find((a) =>
      a.textContent?.includes('arc42 Architecture Views'),
    )!;
    expect(arc42Link.getAttribute('href')).toBe('/arc42?comparison=monolith-step-05-to-step-06');

    for (const init of [
      { button: 1 },
      { button: 0, ctrlKey: true },
      { button: 0, metaKey: true },
      { button: 0, shiftKey: true },
      { button: 0, altKey: true },
    ]) {
      const event = new MouseEvent('click', { bubbles: true, cancelable: true, ...init });
      act(() => {
        arc42Link.dispatchEvent(event);
      });
      expect(event.defaultPrevented).toBe(false);
      expect(container.querySelector('[data-testid="state"]')?.textContent).toBe('chat:monolith-step-05-to-step-06');
    }

    const leftClick = new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 });
    act(() => {
      arc42Link.dispatchEvent(leftClick);
    });
    expect(leftClick.defaultPrevented).toBe(true);
    expect(container.querySelector('[data-testid="state"]')?.textContent).toBe('arc42:monolith-step-05-to-step-06');

    act(() => root.unmount());
  });

  it('updates comparison from selector and toggles Legacy/Target snapshot inspector', () => {
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(
        <ComparisonProvider initialView="chat" initialComparisonId="step-05-to-step-06" syncWithUrl={false}>
          <Navbar health={{ backendAvailable: false, model: 'none', message: 'Offline' }} onRefreshHealth={() => {}} />
          <ViewProbe />
        </ComparisonProvider>,
      );
    });

    const select = container.querySelector('select[aria-label="Migration comparison"]') as HTMLSelectElement;
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set;
      setter?.call(select, 'step-01-to-step-05');
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    expect(container.querySelector('[data-testid="state"]')?.textContent).toBe('chat:step-01-to-step-05');

    const toggle = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Snapshots'),
    )!;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    act(() => toggle.click());
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(container.textContent).toContain('Legacy System');
    expect(container.textContent).toContain('Target System');
    expect(container.textContent).toContain('9438b7e1');
    expect(container.textContent).toContain('fc150cc6');

    act(() => toggle.click());
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(container.querySelector('[data-testid="snapshot-summary"]')).toBeNull();

    act(() => root.unmount());
  });
});
