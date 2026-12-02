import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { ComparisonProvider } from './ComparisonProvider';
import { useComparison } from './comparisonContext';
import { DEFAULT_COMPARISON_ID } from '../services/comparisons';

function Probe() {
  const { activeView, comparison, selectView, selectComparison } = useComparison();
  return (
    <div>
      <span data-testid="view">{activeView}</span>
      <span data-testid="comparison">{comparison.id}</span>
      <button type="button" onClick={() => selectView('arc42')}>go-arc42</button>
      <button type="button" onClick={() => selectComparison('step-01-to-step-05')}>pick-15</button>
      <button type="button" onClick={() => selectComparison('invalid-id')}>pick-bad</button>
    </div>
  );
}

describe('ComparisonProvider', () => {
  beforeEach(() => {
    window.history.replaceState(null, '', '/');
  });

  afterEach(() => {
    window.history.replaceState(null, '', '/');
  });

  it('initializes from URL, normalizes alias/malformed routes via replaceState, and updates URL on pushState/popstate (Review Focus #2)', () => {
    window.history.replaceState(null, '', '/graph?comparison=bad-id');
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(<ComparisonProvider><Probe /></ComparisonProvider>);
    });

    expect(container.querySelector('[data-testid="view"]')?.textContent).toBe('diff');
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe(DEFAULT_COMPARISON_ID);
    expect(window.location.pathname + window.location.search).toBe(`/diff?comparison=${DEFAULT_COMPARISON_ID}`);

    const buttons = Array.from(container.querySelectorAll('button'));
    act(() => buttons[0].click()); // go-arc42
    expect(window.location.pathname + window.location.search).toBe(`/arc42?comparison=${DEFAULT_COMPARISON_ID}`);

    act(() => buttons[1].click()); // pick-15
    expect(window.location.pathname + window.location.search).toBe('/arc42?comparison=step-01-to-step-05');

    // Invalid comparison selection is ignored
    act(() => buttons[2].click());
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe('step-01-to-step-05');

    // popstate updates state from browser location
    window.history.replaceState(null, '', '/chat?comparison=catalog-monolith-to-service');
    act(() => {
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    expect(container.querySelector('[data-testid="view"]')?.textContent).toBe('chat');
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe('catalog-monolith-to-service');

    act(() => root.unmount());
  });

  it('supports isolated test mode with syncWithUrl=false without mutating window.location', () => {
    window.history.replaceState(null, '', '/chat?comparison=step-05-to-step-06');
    const container = document.createElement('div');
    document.body.appendChild(container);
    const root = createRoot(container);

    act(() => {
      root.render(
        <ComparisonProvider initialView="diff" initialComparisonId="step-01-to-step-05" syncWithUrl={false}>
          <Probe />
        </ComparisonProvider>,
      );
    });

    expect(container.querySelector('[data-testid="view"]')?.textContent).toBe('diff');
    expect(container.querySelector('[data-testid="comparison"]')?.textContent).toBe('step-01-to-step-05');
    expect(window.location.pathname).toBe('/chat');
    act(() => root.unmount());
  });
});
