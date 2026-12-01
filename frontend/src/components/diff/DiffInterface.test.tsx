import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ComparisonProvider } from '../../context/ComparisonProvider';
import { useComparison } from '../../context/comparisonContext';
import * as diffApi from '../../services/diffApi';
import { getComparisonById } from '../../services/comparisons';
import { DiffInterface } from './DiffInterface';

function ComparisonControls() {
  const { comparison, selectComparison } = useComparison();
  return (
    <div>
      <output data-testid="active-comparison">{comparison.id}</output>
      <button
        type="button"
        data-testid="switch-56"
        onClick={() => selectComparison('step-05-to-step-06')}
      >
        5-to-6
      </button>
      <button
        type="button"
        data-testid="switch-15"
        onClick={() => selectComparison('step-01-to-step-05')}
      >
        1-to-5
      </button>
      <button
        type="button"
        data-testid="switch-cross"
        onClick={() => selectComparison('catalog-monolith-to-service')}
      >
        cross
      </button>
    </div>
  );
}

function renderDiffInterface(comparisonId = 'step-05-to-step-06') {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => {
    root.render(
      <ComparisonProvider initialView="diff" initialComparisonId={comparisonId} syncWithUrl={false}>
        <ComparisonControls />
        <DiffInterface />
      </ComparisonProvider>,
    );
  });
  return { container, root };
}

async function flushEffects() {
  await act(async () => {});
}

function setSelectValue(select: HTMLSelectElement, value: string) {
  act(() => {
    const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set;
    setter?.call(select, value);
    select.dispatchEvent(new Event('change', { bubbles: true }));
  });
}

function clickByTestId(container: HTMLElement, testId: string) {
  const button = container.querySelector(`[data-testid="${testId}"]`) as HTMLButtonElement | null;
  if (!button) {
    throw new Error(`Button with data-testid="${testId}" was not found.`);
  }
  act(() => {
    button.click();
  });
}

function findExplainButton(container: HTMLElement): HTMLButtonElement | undefined {
  return Array.from(container.querySelectorAll('button')).find((button) =>
    button.textContent?.includes('Explain changes'),
  );
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('DiffInterface', () => {
  it('explains a same-repo component pair from the active comparison and badges files by system origin', async () => {
    const explainSpy = vi.spyOn(diffApi, 'explainDiff').mockResolvedValue({
      summary: 'Extracts catalog lookup boundaries from the monolith.',
      risk: 'medium',
      files: [
        {
          path: 'src/main/java/org/pwte/example/resources/CategoryResource.java',
          status: 'modified',
          additions: 12,
          deletions: 4,
          explanation: 'Delegates category queries to the catalog client.',
          patch: '- legacyLookup()\n+ catalogClient.fetchCategories()',
        },
        {
          path: 'src/main/java/org/pwte/example/client/CatalogClient.java',
          status: 'added',
          additions: 38,
          deletions: 0,
          explanation: 'Adds the HTTP client targeting the extracted service.',
          patch: '+ public class CatalogClient {}',
        },
        {
          path: 'src/main/java/org/pwte/example/legacy/OldCatalogHelper.java',
          status: 'deleted',
          additions: 0,
          deletions: 19,
          explanation: 'Removes the obsolete inline catalog query helper.',
          patch: '- public class OldCatalogHelper {}',
        },
      ],
      warnings: ['Verify fallback timeouts for CatalogClient.'],
    });

    const comparison56 = getComparisonById('step-05-to-step-06');
    const { container, root } = renderDiffInterface('step-05-to-step-06');
    await flushEffects();

    const summaryPanel = container.querySelector('[data-testid="snapshot-summary"]');
    expect(summaryPanel).not.toBeNull();
    expect(summaryPanel?.textContent).toContain('Legacy System');
    expect(summaryPanel?.textContent).toContain(comparison56.legacy.label);
    expect(summaryPanel?.textContent).toContain('Target System');
    expect(summaryPanel?.textContent).toContain(comparison56.target.label);

    const componentSelect = container.querySelector(
      'select[aria-label="Component comparison"]',
    ) as HTMLSelectElement | null;
    expect(componentSelect).not.toBeNull();
    setSelectValue(componentSelect!, 'monolith');
    expect(componentSelect?.selectedOptions[0]?.textContent).toContain('Legacy & Target · Same Repo');

    const form = container.querySelector('form');
    expect(form).not.toBeNull();
    await act(async () => {
      form?.dispatchEvent(new Event('submit', { bubbles: true, cancelable: true }));
    });
    await flushEffects();

    expect(explainSpy).toHaveBeenCalledWith({
      repository: 'legacy-modernization-example/legacy-example-monolith',
      provider: 'github',
      base: 'fc150cc6abc1b080dfbc557514cd04299b9d031f',
      head: '73ab85cde6ed245fb199373fe4c3d726f3e1eb4b',
    });

    expect(container.textContent).toContain('Extracts catalog lookup boundaries from the monolith.');
    expect(container.textContent).toContain('Verify fallback timeouts for CatalogClient.');
    expect(container.textContent).not.toContain('Migrated to Target');

    const fileCards = Array.from(container.querySelectorAll('details'));
    expect(fileCards).toHaveLength(3);
    expect(fileCards[0]?.textContent).toContain('CategoryResource.java');
    expect(fileCards[0]?.textContent).toContain('Legacy → Target');
    expect(fileCards[1]?.textContent).toContain('CatalogClient.java');
    expect(fileCards[1]?.textContent).toContain('Target System Only');
    expect(fileCards[2]?.textContent).toContain('OldCatalogHelper.java');
    expect(fileCards[2]?.textContent).toContain('Legacy System Only');

    act(() => root.unmount());
  });

  it('guards target-only and cross-repo pairs without calling explainDiff (Review Focus #4)', async () => {
    const explainSpy = vi.spyOn(diffApi, 'explainDiff');

    const { container, root } = renderDiffInterface('step-05-to-step-06');
    await flushEffects();

    const componentSelect = container.querySelector(
      'select[aria-label="Component comparison"]',
    ) as HTMLSelectElement | null;
    expect(componentSelect).not.toBeNull();
    setSelectValue(componentSelect!, 'catalog-service');

    expect(findExplainButton(container)).toBeUndefined();
    const membershipCard = container.querySelector('[data-testid="non-same-repo-card"]');
    expect(membershipCard).not.toBeNull();
    expect(membershipCard?.textContent).toContain('Target System Only');
    expect(membershipCard?.textContent).toContain('legacy-example-catalog-service');
    expect(membershipCard?.textContent).toContain('474422cf');
    expect(explainSpy).not.toHaveBeenCalled();

    clickByTestId(container, 'switch-cross');

    expect(findExplainButton(container)).toBeUndefined();
    const crossCard = container.querySelector('[data-testid="non-same-repo-card"]');
    expect(crossCard).not.toBeNull();
    expect(crossCard?.textContent).toContain('Legacy & Target · Different Repos');
    expect(crossCard?.textContent).toContain('legacy-example-monolith');
    expect(crossCard?.textContent).toContain('fc150cc6');
    expect(crossCard?.textContent).toContain('legacy-example-catalog-service');
    expect(crossCard?.textContent).toContain('474422cf');
    expect(explainSpy).not.toHaveBeenCalled();

    act(() => root.unmount());
  });

  it('caches explanations per (comparison, component), prevents stale output, and restores cached state without re-fetching (Review Focus #4)', async () => {
    const explainSpy = vi.spyOn(diffApi, 'explainDiff').mockResolvedValue({
      summary: 'Step 05 to 06 monolith diff summary.',
      risk: 'low',
      files: [
        {
          path: 'src/CatalogRoute.java',
          status: 'modified',
          additions: 5,
          deletions: 3,
          explanation: 'Points route to extracted service.',
          patch: '- oldRoute()\n+ newRoute()',
        },
      ],
      warnings: [],
    });

    const { container, root } = renderDiffInterface('step-05-to-step-06');
    await flushEffects();

    const explainButton = findExplainButton(container);
    expect(explainButton).toBeDefined();
    await act(async () => {
      explainButton?.click();
    });
    await flushEffects();

    expect(container.textContent).toContain('Step 05 to 06 monolith diff summary.');
    const summaryToggle = container.querySelector('details summary') as HTMLElement | null;
    expect(summaryToggle).not.toBeNull();
    act(() => {
      summaryToggle?.click();
    });
    expect(container.querySelector('details')?.hasAttribute('open')).toBe(true);

    // Switch to step-01-to-step-05: stale step-05-to-step-06 explanation must not appear
    clickByTestId(container, 'switch-15');
    expect(container.textContent).not.toContain('Step 05 to 06 monolith diff summary.');
    expect(container.textContent).not.toContain('src/CatalogRoute.java');

    // Switch back to step-05-to-step-06: cached explanation and open details restore without re-fetching
    clickByTestId(container, 'switch-56');
    expect(container.textContent).toContain('Step 05 to 06 monolith diff summary.');
    expect(container.querySelector('details')?.hasAttribute('open')).toBe(true);
    expect(explainSpy).toHaveBeenCalledTimes(1);

    act(() => root.unmount());
  });

  it('routes mid-flight diff responses to their originating (comparison, component) cache key without leaking to active view', async () => {
    let resolvePending:
      | ((value: Awaited<ReturnType<typeof diffApi.explainDiff>>) => void)
      | undefined;
    vi.spyOn(diffApi, 'explainDiff').mockReturnValue(
      new Promise((resolve) => {
        resolvePending = resolve;
      }),
    );

    const { container, root } = renderDiffInterface('step-05-to-step-06');
    await flushEffects();

    await act(async () => {
      findExplainButton(container)?.click();
    });
    expect(container.textContent).toContain('Analyzing changed files...');

    // Switch comparisons while request is still in flight
    clickByTestId(container, 'switch-15');
    expect(container.textContent).not.toContain('Analyzing changed files...');

    await act(async () => {
      resolvePending?.({
        summary: 'Completed while viewing another comparison.',
        risk: 'low',
        files: [],
        warnings: [],
      });
    });

    // Must not bleed into step-01-to-step-05
    expect(container.textContent).not.toContain('Completed while viewing another comparison.');

    // Switching back shows the completed cached result
    clickByTestId(container, 'switch-56');
    expect(container.textContent).toContain('Completed while viewing another comparison.');

    act(() => root.unmount());
  });

  it('shows backend errors scoped to the active pair without crashing', async () => {
    vi.spyOn(diffApi, 'explainDiff').mockRejectedValue(new Error('GitHub token is missing.'));

    const { container, root } = renderDiffInterface('step-05-to-step-06');
    await flushEffects();

    await act(async () => {
      findExplainButton(container)?.click();
    });
    await flushEffects();

    const alert = container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('GitHub token is missing.');

    // Switching to another component or comparison must not show the scoped error
    const componentSelect = container.querySelector(
      'select[aria-label="Component comparison"]',
    ) as HTMLSelectElement;
    setSelectValue(componentSelect, 'proxy');
    expect(container.querySelector('[role="alert"]')).toBeNull();

    clickByTestId(container, 'switch-15');
    expect(container.querySelector('[role="alert"]')).toBeNull();

    // Switching back restores the scoped error on step-05-to-step-06:monolith
    clickByTestId(container, 'switch-56');
    setSelectValue(
      container.querySelector('select[aria-label="Component comparison"]') as HTMLSelectElement,
      'monolith',
    );
    expect(container.querySelector('[role="alert"]')?.textContent).toContain(
      'GitHub token is missing.',
    );

    act(() => root.unmount());
  });
});
