import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ComparisonProvider } from '../../context/ComparisonProvider';
import { useComparison } from '../../context/comparisonContext';
import { getComparisonById } from '../../services/comparisons';
import {
  insufficientComparisonPayload,
  jsonResponse,
  readyComparisonPayload,
} from '../../test/stageComparisonFixtures';
import { DiffInterface } from './DiffInterface';

function ComparisonControls() {
  const { comparison, selectComparison } = useComparison();
  return (
    <div>
      <output data-testid="active-comparison">{comparison.id}</output>
      <button type="button" data-testid="switch-56" onClick={() => selectComparison('step-05-to-step-06')}>
        5-to-6
      </button>
      <button type="button" data-testid="switch-15" onClick={() => selectComparison('step-01-to-step-05')}>
        1-to-5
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

function compareButton(container: HTMLElement): HTMLButtonElement {
  const button = Array.from(container.querySelectorAll('button')).find((candidate) =>
    candidate.textContent?.includes('Compare stages'),
  );
  if (!button) throw new Error('Compare stages button not found.');
  return button;
}

async function clickCompare(container: HTMLElement) {
  await act(async () => {
    compareButton(container).click();
  });
}

function clickByTestId(container: HTMLElement, testId: string) {
  act(() => {
    (container.querySelector(`[data-testid="${testId}"]`) as HTMLButtonElement).click();
  });
}

afterEach(() => {
  vi.restoreAllMocks();
});

describe('DiffInterface', () => {
  it('compares the stages of the active #97 comparison and renders components, changes and evidence', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(jsonResponse(readyComparisonPayload()));
    const { container, root } = renderDiffInterface('step-05-to-step-06');

    expect(container.textContent).toContain(getComparisonById('step-05-to-step-06').title);
    expect(container.textContent).toContain('Snapshot known after comparing');
    expect(fetchSpy).not.toHaveBeenCalled();

    await clickCompare(container);

    expect(fetchSpy).toHaveBeenCalledWith(
      '/api/comparison',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ earlierStage: 'step-05', laterStage: 'step-06' }),
      }),
    );

    const form = container.querySelector('form[aria-label="Stage comparison"]');
    expect(form?.textContent).toContain('Earlier stagestep-05Snapshot 9bb94aae');
    expect(form?.textContent).toContain('Later stagestep-06Snapshot 13ecec1f');

    expect(container.textContent).toContain(
      '1 components · 2 changed files · 2 changed symbols · 1 changed relationships',
    );
    expect(container.textContent).toContain('2 relationships could not be mapped');

    const monolith = container.querySelector('article[aria-label="legacy-example-monolith"]');
    expect(monolith).not.toBeNull();
    expect(monolith?.querySelector('h2')?.nextElementSibling?.textContent).toBe('Modified');
    expect(monolith?.textContent).toContain('Earlier:fc150cc6');
    expect(monolith?.textContent).toContain('Later:73ab85cd');

    const filesRow = Array.from(monolith?.querySelectorAll('tbody tr') ?? []).find(
      (row) => row.querySelector('th')?.textContent === 'Files',
    );
    // Added, Removed, Modified, Moved, Moved + modified, Unchanged
    expect(Array.from(filesRow?.querySelectorAll('td') ?? []).map((cell) => cell.textContent)).toEqual(
      ['0', '1', '0', '20', '9', '0'],
    );
    const relationshipsRow = Array.from(monolith?.querySelectorAll('tbody tr') ?? []).find(
      (row) => row.querySelector('th')?.textContent === 'Relationships',
    );
    expect(
      Array.from(relationshipsRow?.querySelectorAll('td') ?? []).map((cell) => cell.textContent),
    ).toEqual(['1', '0', '–', '–', '–', '40']);

    const categories = monolith?.querySelector('ul[aria-label="Changed files by category"]');
    expect(categories?.textContent).toContain('Code: 20');
    expect(categories?.textContent).toContain('Database access: 10');
    expect(categories?.textContent).not.toContain('Deployment');

    const sections = Array.from(monolith?.querySelectorAll('details') ?? []);
    expect(sections.map((section) => section.querySelector('summary')?.textContent)).toEqual([
      'Changed files (2)',
      'Changed symbols (1)',
      'Changed relationships (1)',
    ]);
    const movedFile = sections[0]?.querySelector('li');
    expect(movedFile?.textContent).toContain('Moved');
    expect(movedFile?.textContent).toContain('Code');
    expect(movedFile?.textContent).toContain(
      'Previously CustomerOrderServices/ejbModule/org/pwte/example/domain/AbstractCustomer.java',
    );
    const evidence = movedFile?.querySelector('code[title^="git:"]');
    expect(evidence?.textContent).toBe(
      'git:legacy-example-monolith@fc150cc6:CustomerOrderServices/ejbModule/org/pwte/example/domain/AbstractCustomer.java',
    );
    expect(evidence?.getAttribute('title')).toContain('fc150cc6abc1b080dfbc557514cd04299b9d031f');
    expect(sections[2]?.textContent).toContain('CALLS');
    expect(sections[2]?.textContent).toContain('CategoryResource.java#L67-L67');

    const external = container.querySelector('article[aria-label="External symbols"]');
    expect(external?.textContent).toContain('configproperty');
    expect(external?.textContent).toContain('No source evidence recorded.');

    act(() => root.unmount());
  });

  it('sends the stages of a newly selected comparison and never shows the previous pair’s result', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValue(jsonResponse(readyComparisonPayload()));
    const { container, root } = renderDiffInterface('step-05-to-step-06');

    await clickCompare(container);
    expect(container.querySelector('article')).not.toBeNull();

    clickByTestId(container, 'switch-15');
    expect(container.querySelector('article')).toBeNull();
    expect(container.textContent).toContain('Snapshot known after comparing');

    fetchSpy.mockResolvedValue(jsonResponse(insufficientComparisonPayload()));
    await clickCompare(container);
    expect(fetchSpy).toHaveBeenLastCalledWith(
      '/api/comparison',
      expect.objectContaining({
        body: JSON.stringify({ earlierStage: 'step-01', laterStage: 'step-05' }),
      }),
    );

    // Switching back restores the cached step-05 → step-06 result without a new request.
    clickByTestId(container, 'switch-56');
    expect(container.querySelector('article[aria-label="legacy-example-monolith"]')).not.toBeNull();
    expect(fetchSpy).toHaveBeenCalledTimes(2);

    act(() => root.unmount());
  });

  it('lists the problems for insufficient_data and shows no changes', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(jsonResponse(insufficientComparisonPayload()));
    const { container, root } = renderDiffInterface();

    await clickCompare(container);

    const alert = container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('Insufficient data');
    expect(alert?.querySelector('li')?.textContent).toBe('step-06: no analyzed run for this stage');
    expect(container.textContent).toContain('Snapshot not available');
    expect(container.textContent).not.toContain('Comparison summary');
    expect(container.querySelector('article')).toBeNull();
    expect(container.querySelector('table')).toBeNull();

    act(() => root.unmount());
  });

  it('explains a 503 as an unavailable graph database and shows other HTTP errors with their detail', async () => {
    const fetchSpy = vi
      .spyOn(globalThis, 'fetch')
      .mockResolvedValueOnce(jsonResponse({ detail: 'The graph database is not reachable; the stage comparison is unavailable.' }, 503));
    const { container, root } = renderDiffInterface();

    await clickCompare(container);
    let alert = container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('The stage comparison is unavailable (HTTP 503)');
    expect(alert?.textContent).toContain('check the Neo4j connection');
    expect(alert?.textContent).toContain('Details: The graph database is not reachable; the stage comparison is unavailable.');

    fetchSpy.mockResolvedValueOnce(jsonResponse({ detail: 'Internal error' }, 500));
    await clickCompare(container);
    alert = container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('Backend returned HTTP 500: Internal error');

    fetchSpy.mockResolvedValueOnce(jsonResponse({ state: 'ready' }));
    await clickCompare(container);
    alert = container.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('The comparison service returned an invalid stage comparison.');
    expect(container.textContent).not.toContain('Comparison summary');

    act(() => root.unmount());
  });

  it('shows a loading state and disables the button while the comparison runs', async () => {
    let resolveFetch: ((response: Response) => void) | undefined;
    vi.spyOn(globalThis, 'fetch').mockReturnValue(
      new Promise((resolve) => {
        resolveFetch = resolve;
      }),
    );
    const { container, root } = renderDiffInterface();

    await clickCompare(container);

    expect(container.querySelector('[role="status"]')?.textContent).toContain(
      'Comparing step-05 and step-06...',
    );
    expect(compareButton(container).disabled).toBe(true);

    await act(async () => {
      resolveFetch?.(jsonResponse(readyComparisonPayload()));
    });

    expect(container.querySelector('[role="status"]')).toBeNull();
    expect(compareButton(container).disabled).toBe(false);
    expect(container.textContent).toContain('Comparison summary');

    act(() => root.unmount());
  });
});
