import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { IngestionControls } from './IngestionControls';

function renderControls() {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => root.render(<IngestionControls initialStepId="step-06" />));
  return { container, root };
}

function statusResponse(
  status: string,
  stepId: string | null = null,
  entityCount: number | null = null,
  relationshipCount: number | null = null,
) {
  return new Response(JSON.stringify({
    status,
    stepId,
    snapshotId: status === 'success' ? 'snapshot-123' : null,
    entityCount,
    relationshipCount,
    error: null,
  }));
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.useRealTimers();
  document.body.innerHTML = '';
});

describe('IngestionControls', () => {
  it('starts the selected stage, polls in the background, and reports persisted counts', async () => {
    vi.useFakeTimers();
    let statusPolls = 0;
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      const url = String(input);
      if (url.endsWith('/ingestion/stages')) {
        return Promise.resolve(new Response(JSON.stringify({ stages: ['step-05', 'step-06'] })));
      }
      if (init?.method === 'POST') {
        return Promise.resolve(statusResponse('running', 'step-06'));
      }
      statusPolls += 1;
      return Promise.resolve(statusPolls === 1
        ? statusResponse('idle')
        : statusResponse('success', 'step-06', 754, 1890));
    });

    const { container, root } = renderControls();
    await act(async () => {});

    const select = container.querySelector('select[aria-label="Ingestion stage"]') as HTMLSelectElement | null;
    expect(select?.value).toBe('step-06');

    const button = Array.from(container.querySelectorAll('button')).find((item) =>
      item.textContent?.includes('Start ingestion'),
    );
    expect(button).toBeDefined();
    await act(async () => {
      button?.click();
    });

    expect(container.textContent).toContain('Ingestion running for step-06.');
    expect(fetchSpy).toHaveBeenCalledWith('/api/ingestion', expect.objectContaining({
      method: 'POST',
      body: JSON.stringify({ stepId: 'step-06' }),
    }));

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1500);
    });

    expect(container.textContent).toContain('754 entities and 1890 relationships persisted.');
    act(() => root.unmount());
  });

  it('reports the failed step-05 start separately from the last successful step-06 job', async () => {
    vi.spyOn(globalThis, 'fetch').mockImplementation((input, init) => {
      if (String(input).endsWith('/ingestion/stages')) {
        return Promise.resolve(new Response(JSON.stringify({ stages: ['step-05', 'step-06'] })));
      }
      if (init?.method === 'POST') {
        return Promise.resolve(new Response(JSON.stringify({
          detail: { code: 'stage_list_unavailable', message: 'Reading the reference stage tags timed out.' },
        }), { status: 503 }));
      }
      return Promise.resolve(statusResponse('success', 'step-06', 754, 1890));
    });

    const { container, root } = renderControls();
    await act(async () => {});
    const select = container.querySelector('select');
    if (!select) throw new Error('Missing ingestion stage selector');
    act(() => {
      select.value = 'step-05';
      select.dispatchEvent(new Event('change', { bubbles: true }));
    });
    const button = Array.from(container.querySelectorAll('button')).find((item) =>
      item.textContent?.includes('Start ingestion'),
    );
    await act(async () => {
      button?.click();
    });

    expect(container.querySelector('[role="alert"]')?.textContent)
      .toContain('Could not start ingestion for step-05. Backend returned HTTP 503: Reading the reference stage tags timed out.');
    expect(container.querySelector('[role="status"]')?.textContent)
      .toContain('Ingestion complete for step-06:');
    act(() => root.unmount());
  });
});
