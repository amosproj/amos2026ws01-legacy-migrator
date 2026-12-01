import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ComparisonProvider } from '../../context/ComparisonProvider';
import { useComparison } from '../../context/comparisonContext';
import { getComparisonById } from '../../services/comparisons';
import { ViewsInterface } from './ViewsInterface';

vi.mock('mermaid', () => ({
  default: {
    initialize: vi.fn(),
    render: vi.fn().mockResolvedValue({ svg: '<svg data-testid="mock-svg"></svg>' }),
  },
}));

function ComparisonControls() {
  const { activeView, comparison, selectComparison, selectView } = useComparison();
  return (
    <div>
      <output data-testid="active-state">{`${activeView}:${comparison.id}`}</output>
      <button
        type="button"
        data-testid="switch-catalog"
        onClick={() => selectComparison('catalog-monolith-to-service')}
      >
        Catalog Cross-Repo
      </button>
      <button
        type="button"
        data-testid="switch-56"
        onClick={() => selectComparison('step-05-to-step-06')}
      >
        Step 5 to 6
      </button>
      <button type="button" data-testid="view-chat" onClick={() => selectView('chat')}>
        Go Chat
      </button>
      <button type="button" data-testid="view-arc42" onClick={() => selectView('arc42')}>
        Go arc42
      </button>
    </div>
  );
}

function renderViewsInterface(comparisonId = 'step-05-to-step-06') {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => {
    root.render(
      <ComparisonProvider initialView="arc42" initialComparisonId={comparisonId} syncWithUrl={false}>
        <ComparisonControls />
        <ViewsInterface />
      </ComparisonProvider>,
    );
  });
  return { container, root };
}

async function flushEffects() {
  await act(async () => {});
}

function clickButtonByTestId(container: HTMLElement, testId: string) {
  const button = container.querySelector(`[data-testid="${testId}"]`) as HTMLButtonElement | null;
  if (!button) {
    throw new Error(`Button with data-testid="${testId}" was not found.`);
  }
  act(() => {
    button.click();
  });
}

function findButtonByText(container: HTMLElement, text: string): HTMLButtonElement | undefined {
  return Array.from(container.querySelectorAll('button')).find((btn) =>
    btn.textContent?.includes(text),
  );
}

afterEach(() => {
  vi.clearAllMocks();
});

describe('ViewsInterface', () => {
  it('renders synced Legacy and Target snapshot details and updates when comparison changes', async () => {
    const initial = getComparisonById('step-05-to-step-06');
    const crossRepo = getComparisonById('catalog-monolith-to-service');

    const { container, root } = renderViewsInterface('step-05-to-step-06');
    await flushEffects();

    expect(container.querySelector('[data-testid="mock-svg"]')).not.toBeNull();
    expect(container.textContent).toContain(initial.title);
    expect(container.textContent).toContain(initial.summary);
    expect(container.textContent).toContain('Legacy System');
    expect(container.textContent).toContain('Target System');
    expect(container.textContent).toContain('legacy-example-monolith');
    expect(container.textContent).toContain('fc150cc6');
    expect(container.textContent).toContain('legacy-example-catalog-service');
    expect(container.textContent).toContain('474422cf');
    expect(container.textContent).not.toContain('Migrated to Target');

    // Select Deployment (7.0) and zoom in before switching comparisons
    const deploymentBtn = findButtonByText(container, 'Deployment (7.0)');
    expect(deploymentBtn).toBeDefined();
    act(() => {
      deploymentBtn?.click();
    });
    await flushEffects();
    expect(container.textContent).toContain('Deployment View:');

    const zoomInBtn = container.querySelector('button[title="Zoom In"]') as HTMLButtonElement | null;
    expect(zoomInBtn).not.toBeNull();
    act(() => {
      zoomInBtn?.click();
    });

    const diagramWrapper = container.querySelector('[data-testid="arc42-diagram-scroll"] > div') as HTMLElement | null;
    expect(diagramWrapper?.style.transform).toBe('scale(1.15)');

    // Switch comparison and verify snapshot header updates while sub-tab and zoom stay preserved
    clickButtonByTestId(container, 'switch-catalog');
    await flushEffects();

    expect(container.textContent).toContain(crossRepo.title);
    expect(container.textContent).toContain(crossRepo.summary);
    expect(container.textContent).toContain('monolith@step-05');
    expect(container.textContent).toContain('catalog-service@step-06');
    expect(container.textContent).toContain('legacy-example-monolith');
    expect(container.textContent).toContain('fc150cc6');
    expect(container.textContent).toContain('legacy-example-catalog-service');
    expect(container.textContent).toContain('474422cf');
    expect(container.textContent).not.toContain('Migrated to Target');
    expect(container.textContent).toContain('Deployment View:');
    expect(
      (container.querySelector('[data-testid="arc42-diagram-scroll"] > div') as HTMLElement | null)
        ?.style.transform,
    ).toBe('scale(1.15)');

    act(() => root.unmount());
  });

  it('preserves diagram canvas scroll offsets across activeView toggles (Review Focus #5)', async () => {
    const { container, root } = renderViewsInterface('step-05-to-step-06');
    await flushEffects();

    const scrollEl = container.querySelector('[data-testid="arc42-diagram-scroll"]') as HTMLDivElement | null;
    expect(scrollEl).not.toBeNull();

    scrollEl!.scrollTop = 185;
    scrollEl!.scrollLeft = 65;
    act(() => {
      scrollEl!.dispatchEvent(new Event('scroll'));
    });

    // Switch away to chat and simulate browser resetting scroll on hidden container
    clickButtonByTestId(container, 'view-chat');
    scrollEl!.scrollTop = 0;
    scrollEl!.scrollLeft = 0;

    // Return to arc42 and verify scroll position is restored
    clickButtonByTestId(container, 'view-arc42');
    expect(scrollEl!.scrollTop).toBe(185);
    expect(scrollEl!.scrollLeft).toBe(65);

    act(() => root.unmount());
  });
});
