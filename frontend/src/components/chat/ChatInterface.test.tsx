import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ComparisonProvider } from '../../context/ComparisonProvider';
import { useComparison } from '../../context/comparisonContext';
import * as api from '../../services/api';
import { getComparisonById } from '../../services/comparisons';
import { apiUrl } from '../../services/http';
import { ChatInterface } from './ChatInterface';

const position = {
  stage: 'step-06',
  repoId: 'legacy-example-catalog-service',
  path: 'src/main/java/com/ibm/catalog/CategoryResource.java',
  commitSha: '474422cf156eb9bcce4267578b089a15edcc3733',
  startLine: 17,
  endLine: 17,
};
const githubUrl = `https://github.com/legacy-modernization-example/${position.repoId}/blob/${position.commitSha}/${position.path}#L17-L17`;
const source = { position, githubUrl, fragment: '@Path("/CustomerOrderServicesWeb/jaxrs/Category")' };
const resource = {
  snapshotId: 'catalog-snapshot',
  observationId: 'category-resource',
  name: 'CategoryResource',
  kind: 'class',
  sourceStatus: 'source_backed',
};
const method = { ...resource, observationId: 'list-categories', name: 'listCategories', kind: 'method' };

function neighborsUrl({ snapshotId, observationId }: typeof resource) {
  return apiUrl(`graph/snapshots/${snapshotId}/observations/${observationId}/neighbors`);
}

function mockRelationshipChat() {
  const events = [
    { type: 'evidence', text: JSON.stringify([{ ...source, symbol: resource }, { ...source, symbol: method }]) },
    { type: 'content', text: 'Here are the catalog symbols.' },
  ];
  return vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
    new Response(events.map((event) => `${JSON.stringify(event)}\n`).join('')),
  );
}

function buttonWithText(container: HTMLElement, label: string) {
  const button = Array.from(container.querySelectorAll('button')).find((button) =>
    button.textContent?.includes(label),
  );
  if (!button) throw new Error(`Button "${label}" was not found.`);
  return button;
}

function evidenceLinks(container: HTMLElement) {
  return Array.from(container.querySelectorAll<HTMLAnchorElement>('a[title="Open on GitHub"]'));
}

function relationshipSidebar(container: HTMLElement) {
  const panels = container.querySelectorAll<HTMLElement>('aside, [role="complementary"]');
  expect(panels).toHaveLength(1);
  return panels[0];
}
vi.mock('./IngestionControls', () => ({
  IngestionControls: () => null,
}));

function ComparisonControls() {
  const { activeView, comparison, selectComparison, selectView } = useComparison();
  return (
    <div>
      <output data-testid="test-state">{`${activeView}:${comparison.id}`}</output>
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
      <button type="button" data-testid="view-chat" onClick={() => selectView('chat')}>
        View Chat
      </button>
      <button type="button" data-testid="view-diff" onClick={() => selectView('diff')}>
        View Diff
      </button>
    </div>
  );
}

function renderChat(comparisonId = 'step-05-to-step-06') {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => {
    root.render(
      <ComparisonProvider initialView="chat" initialComparisonId={comparisonId} syncWithUrl={false}>
        <ComparisonControls />
        <ChatInterface />
      </ComparisonProvider>,
    );
  });
  return { container, root };
}

function enterQuery(container: HTMLElement, query: string) {
  const textarea = container.querySelector('textarea');
  if (!textarea) throw new Error('Chat textarea was not rendered.');

  act(() => {
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value')?.set;
    setter?.call(textarea, query);
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    textarea.dispatchEvent(new KeyboardEvent('keydown', { key: 'Enter', bubbles: true }));
  });
}

function clickButtonByTestId(container: HTMLElement, testId: string) {
  const btn = container.querySelector(`[data-testid="${testId}"]`) as HTMLButtonElement | null;
  if (!btn) throw new Error(`Button with data-testid="${testId}" was not found.`);
  act(() => {
    btn.click();
  });
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.innerHTML = '';
});

describe('ChatInterface', () => {
  it('hides suggestions and the blank assistant bubble while the first answer is pending', async () => {
    let resolveQuery: ((value: Awaited<ReturnType<typeof api.submitMigrationQuery>>) => void) | undefined;
    vi.spyOn(api, 'submitMigrationQuery').mockReturnValue(
      new Promise((resolve) => {
        resolveQuery = resolve;
      }),
    );

    const { container, root } = renderChat();
    expect(container.textContent).toContain('Suggested queries');

    enterQuery(container, 'How far along is the migration?');

    expect(container.textContent).not.toContain('Suggested queries');
    expect(container.textContent).toContain('The LLM is warming up.');
    expect(container.textContent).not.toContain('Waiting for the LLM to start answering');
    expect(container.textContent).toContain('DEVELOPER INQUIRY');

    await act(async () => {
      resolveQuery?.({
        answer: 'The migration is progressing.',
        evidence: [],
        stepId: 'step-06',
        executionTimeMs: 120,
        suggestedNextQueries: ['What remains?'],
      });
    });

    expect(container.textContent).toContain('The migration is progressing.');
    expect(container.textContent).not.toContain('Source evidence');
    act(() => root.unmount());
  });

  it('shows returned source fragments with pinned links to the reference repository', async () => {
    const events = [
      { type: 'sources', text: JSON.stringify(['llm:mock']) },
      {
        type: 'evidence',
        text: JSON.stringify([
          source,
          source,
          { ...source, githubUrl: githubUrl.replace('#L17-L17', '#L18-L18') },
          { ...source, githubUrl: githubUrl.replace('github.com', 'github.com.example.org') },
        ]),
      },
      { type: 'content', text: 'The Category route is in the Catalog service.' },
    ];
    vi.spyOn(globalThis, 'fetch').mockResolvedValue(
      new Response(events.map((event) => `${JSON.stringify(event)}\n`).join('')),
    );

    const { container, root } = renderChat();
    await act(async () => {
      enterQuery(container, 'Where is the Category route?');
    });

    const links = evidenceLinks(container);
    expect(links).toHaveLength(1);
    expect(links[0].getAttribute('href')).toBe(githubUrl);
    expect(container.textContent).toContain('CategoryResource.java:17');
    expect(container.querySelector('pre code')?.textContent).toBe(source.fragment);
    expect(container.textContent).not.toContain('llm:mock');
    expect(container.textContent).not.toContain('Migrated to Target');
    expect(links[0].parentElement?.textContent).toContain('Relationships unavailable');
    act(() => root.unmount());
  });

  it('explores each citation and follows a neighbor within the original snapshot and step', async () => {
    const external = {
      snapshotId: resource.snapshotId,
      observationId: 'external-client',
      name: 'CatalogClient',
      kind: 'external',
      sourceStatus: 'external',
    };
    const repository = { ...resource, observationId: 'category-repository', name: 'CategoryRepository' };
    const fetchSpy = mockRelationshipChat()
      .mockResolvedValueOnce(Response.json({ symbol: resource, neighbors: [] }))
      .mockResolvedValueOnce(Response.json({
        symbol: method,
        neighbors: [{
          symbol: external,
          relationships: [
            { type: 'CALLS', direction: 'outgoing', label: 'Calls' },
            { type: 'CALLS', direction: 'incoming', label: 'Called by' },
            { type: 'RELATED_TO', direction: 'incoming', label: 'Related to' },
          ],
        }],
      }))
      .mockResolvedValueOnce(Response.json({
        symbol: external,
        neighbors: [{
          symbol: repository,
          relationships: [{ type: 'REFERENCES', direction: 'incoming', label: 'Referenced by' }],
        }],
      }));

    const { container, root } = renderChat('step-01-to-step-05');
    await act(async () => enterQuery(container, 'Which catalog symbols are related?'));

    const links = evidenceLinks(container);
    expect(links.map((link) => link.getAttribute('href'))).toEqual([githubUrl, githubUrl]);
    expect(links[0].parentElement?.parentElement?.textContent).toContain('CategoryResource · class');
    expect(links[1].parentElement?.parentElement?.textContent).toContain('listCategories · method');
    const [first, second] = links.map((link) => buttonWithText(link.parentElement!, 'View Graph Node'));

    await act(async () => first.click());
    const sidebar = relationshipSidebar(container);
    const back = buttonWithText(sidebar, 'Back');
    expect(back.disabled).toBe(true);
    expect(sidebar.getAttribute('aria-label')).toBe('View Graph Node');
    expect(Array.from(sidebar.querySelectorAll('h3'), (heading) => heading.textContent))
      .toEqual(['Selected Node', 'Relationships']);
    expect(sidebar.textContent).toContain(resource.name);
    expect(sidebar.textContent).toMatch(/step[ -]0?6/i);
    expect(sidebar.textContent).toContain('Source-backed');
    expect(sidebar.textContent).not.toContain(position.path);
    expect(sidebar.textContent).not.toContain(position.commitSha.slice(0, 8));
    expect(sidebar.querySelector('a')).toBeNull();
    expect(fetchSpy.mock.lastCall?.[0]).toBe(neighborsUrl(resource));
    const callsAfterOpening = fetchSpy.mock.calls.length;
    await act(async () => first.click());
    expect(fetchSpy).toHaveBeenCalledTimes(callsAfterOpening);

    await act(async () => second.click());
    expect(relationshipSidebar(container)).toBe(sidebar);
    expect(sidebar.textContent).toContain(method.name);
    expect(sidebar.textContent).toMatch(/step[ -]0?6/i);
    expect(fetchSpy.mock.lastCall?.[0]).toBe(neighborsUrl(method));
    const incoming = sidebar.querySelector<HTMLElement>('section[aria-label="Incoming"]')!;
    const outgoing = sidebar.querySelector<HTMLElement>('section[aria-label="Outgoing"]')!;
    const incomingNeighbor = buttonWithText(incoming, external.name);
    const outgoingNeighbor = buttonWithText(outgoing, external.name);
    expect(incomingNeighbor.textContent).toContain('Called by');
    expect(incomingNeighbor.textContent).toContain('Related to');
    expect(incomingNeighbor.textContent).not.toContain('(incoming)');
    expect(incomingNeighbor.textContent).not.toContain('Calls');
    expect(outgoingNeighbor.textContent).toContain('Calls');
    expect(outgoingNeighbor.textContent).not.toContain('Called by');
    expect(outgoingNeighbor.textContent).toContain(external.kind);

    await act(async () => outgoingNeighbor.click());
    expect(relationshipSidebar(container)).toBe(sidebar);
    expect(sidebar.textContent).toContain(external.name);
    expect(sidebar.textContent).not.toContain(method.name);
    expect(sidebar.textContent).toMatch(/step[ -]0?6/i);
    expect(buttonWithText(sidebar, repository.name).textContent).toContain('Referenced by');
    expect(fetchSpy.mock.lastCall?.[0]).toBe(neighborsUrl(external));

    const requestCount = fetchSpy.mock.calls.length;
    expect(back.disabled).toBe(false);
    await act(async () => back.click());
    expect(sidebar.textContent).toContain(method.name);
    expect(buttonWithText(sidebar, external.name).textContent).toContain('Called by');
    await act(async () => back.click());
    expect(sidebar.textContent).toContain(resource.name);
    expect(sidebar.textContent).toMatch(/step[ -]0?6/i);
    expect(back.disabled).toBe(true);
    expect(fetchSpy).toHaveBeenCalledTimes(requestCount);
    clickButtonByTestId(container, 'switch-56');
    expect(container.querySelector('aside[aria-label="View Graph Node"]')).toBeNull();
    clickButtonByTestId(container, 'switch-15');
    expect(container.querySelector('aside[aria-label="View Graph Node"]')).toBeNull();
    act(() => root.unmount());
  });

  it('links the selected node to the Neo4j Browser only for a configured http(s) URL', async () => {
    const browserUrl = 'http://localhost:7474/browser/?dbms=neo4j%3A%2F%2Fneo4j%40localhost%3A7687&cmd=edit&arg=MATCH';
    mockRelationshipChat()
      .mockResolvedValueOnce(Response.json({ symbol: resource, neighbors: [], graphBrowserUrl: browserUrl }))
      .mockResolvedValueOnce(Response.json({ symbol: method, neighbors: [], graphBrowserUrl: 'javascript:alert(1)' }));

    const { container, root } = renderChat('step-01-to-step-05');
    await act(async () => enterQuery(container, 'Which catalog symbols are related?'));
    const [first, second] = evidenceLinks(container).map((link) => buttonWithText(link.parentElement!, 'View Graph Node'));

    await act(async () => first.click());
    const sidebar = relationshipSidebar(container);
    const link = sidebar.querySelector('a');
    expect(link?.textContent).toContain(`Open ${resource.name} in Neo4j Browser`);
    expect(link?.getAttribute('href')).toBe(browserUrl);
    expect(link?.getAttribute('target')).toBe('_blank');
    expect(link?.getAttribute('rel')).toBe('noopener noreferrer');

    // A click reuses one named Browser tab, so the Neo4j login survives.
    const browserTab = { focus: vi.fn() };
    const openSpy = vi.spyOn(window, 'open').mockReturnValue(browserTab as unknown as Window);
    act(() => link!.click());
    expect(openSpy).toHaveBeenCalledWith(browserUrl, 'sunsettracker-neo4j-browser');
    expect(browserTab.focus).toHaveBeenCalled();
    openSpy.mockRestore();

    await act(async () => second.click());
    expect(sidebar.textContent).toContain(method.name);
    expect(sidebar.querySelector('a')).toBeNull();
    act(() => root.unmount());
  });

  it('keeps the symbol visible for missing, failed, and empty lookups and recovers on Retry', async () => {
    const fetchSpy = mockRelationshipChat()
      .mockResolvedValueOnce(Response.json({
        detail: { code: 'symbol_not_found', message: 'The symbol was not found in the requested graph snapshot.' },
      }, { status: 404 }))
      .mockResolvedValueOnce(Response.json({
        detail: { code: 'graph_lookup_failed', message: "Could not read the symbol's neighbors from the graph." },
      }, { status: 503 }))
      .mockResolvedValueOnce(Response.json({ symbol: method, neighbors: [] }))
      .mockResolvedValueOnce(Response.json({ symbol: resource, neighbors: [] }));

    const { container, root } = renderChat();
    await act(async () => enterQuery(container, 'Show the catalog relationships.'));
    const [first, second] = evidenceLinks(container).map((link) =>
      buttonWithText(link.parentElement!, 'View Graph Node'),
    );

    await act(async () => first.click());
    const sidebar = relationshipSidebar(container);
    expect(sidebar.textContent).toContain(resource.name);
    expect(sidebar.textContent).toMatch(/symbol.*not found/i);

    await act(async () => second.click());
    expect(sidebar.textContent).toContain(method.name);
    expect(sidebar.textContent).toMatch(/could not (read|load)|lookup failed|failed to load/i);

    await act(async () => buttonWithText(sidebar, 'Retry').click());
    expect(sidebar.textContent).toContain(method.name);
    expect(sidebar.textContent).toMatch(/no (direct )?(neighbors|relationships|connected symbols)/i);
    expect(sidebar.textContent).not.toContain('Retry');
    expect(fetchSpy.mock.lastCall?.[0]).toBe(neighborsUrl(method));
    await act(async () => buttonWithText(sidebar, 'Back').click());
    expect(sidebar.textContent).toContain(resource.name);
    expect(sidebar.textContent).not.toMatch(/symbol.*not found/i);
    expect(fetchSpy.mock.lastCall?.[0]).toBe(neighborsUrl(resource));
    act(() => root.unmount());
  });

  it('displays Legacy System and Target System labels in the header and sends target stepId', async () => {
    const submitSpy = vi.spyOn(api, 'submitMigrationQuery').mockResolvedValue({
      answer: 'Answer text',
      evidence: [],
      stepId: 'step-06',
      executionTimeMs: 15,
      suggestedNextQueries: [],
    });

    const comp56 = getComparisonById('step-05-to-step-06');
    const comp15 = getComparisonById('step-01-to-step-05');

    const { container, root } = renderChat('step-05-to-step-06');
    const header = container.querySelector('[data-testid="chat-session-header"]');
    expect(header?.textContent).toContain('Legacy System');
    expect(header?.textContent).toContain(comp56.legacy.label);
    expect(header?.textContent).toContain('Target System');
    expect(header?.textContent).toContain(comp56.target.label);

    await act(async () => {
      enterQuery(container, 'Query under step-06');
    });
    expect(submitSpy).toHaveBeenNthCalledWith(
      1,
      { query: 'Query under step-06', stepId: 'step-06' },
      expect.any(Object),
      expect.any(AbortSignal),
    );

    clickButtonByTestId(container, 'switch-15');
    expect(header?.textContent).toContain('Legacy System');
    expect(header?.textContent).toContain(comp15.legacy.label);
    expect(header?.textContent).toContain('Target System');
    expect(header?.textContent).toContain(comp15.target.label);

    await act(async () => {
      enterQuery(container, 'Query under step-05');
    });
    expect(submitSpy).toHaveBeenNthCalledWith(
      2,
      { query: 'Query under step-05', stepId: 'step-05' },
      expect.any(Object),
      expect.any(AbortSignal),
    );

    act(() => root.unmount());
  });

  it('attributes source evidence cards to Target System, Legacy System, or Outside selected snapshots (Review Focus #5)', async () => {
    const targetEvidence = {
      position: {
        repoId: 'legacy-example-catalog-service',
        path: 'src/main/java/com/ibm/catalog/CategoryResource.java',
        commitSha: '474422cf156eb9bcce4267578b089a15edcc3733',
        startLine: 17,
        endLine: 17,
      },
      githubUrl:
        'https://github.com/legacy-modernization-example/legacy-example-catalog-service/blob/474422cf156eb9bcce4267578b089a15edcc3733/src/main/java/com/ibm/catalog/CategoryResource.java#L17-L17',
      fragment: '@Path("/CustomerOrderServicesWeb/jaxrs/Category")',
    };
    const legacyEvidence = {
      position: {
        repoId: 'legacy-example-monolith',
        path: 'src/main/java/org/pwte/example/resources/CategoryResource.java',
        commitSha: 'fc150cc6abc1b080dfbc557514cd04299b9d031f',
        startLine: 10,
        endLine: 20,
      },
      githubUrl:
        'https://github.com/legacy-modernization-example/legacy-example-monolith/blob/fc150cc6abc1b080dfbc557514cd04299b9d031f/src/main/java/org/pwte/example/resources/CategoryResource.java#L10-L20',
      fragment: 'public class CategoryResource {}',
    };
    const externalEvidence = {
      position: {
        repoId: 'legacy-example-monolith',
        path: 'src/main/java/org/pwte/example/resources/Unpinned.java',
        commitSha: 'ffffffffffffffffffffffffffffffffffffffff',
        startLine: 1,
        endLine: 1,
      },
      githubUrl:
        'https://github.com/legacy-modernization-example/legacy-example-monolith/blob/ffffffffffffffffffffffffffffffffffffffff/src/main/java/org/pwte/example/resources/Unpinned.java#L1-L1',
      fragment: 'class Unpinned {}',
    };

    vi.spyOn(api, 'submitMigrationQuery').mockResolvedValue({
      answer: 'Attributed evidence.',
      evidence: [targetEvidence, legacyEvidence, externalEvidence],
      stepId: 'step-06',
      executionTimeMs: 30,
      suggestedNextQueries: [],
    });

    const { container, root } = renderChat('step-05-to-step-06');
    await act(async () => {
      enterQuery(container, 'Show evidence origin');
    });

    expect(container.textContent).toContain('Target System · catalog-service');
    expect(container.textContent).toContain('Legacy System · monolith');
    expect(container.textContent).toContain('Outside selected snapshots');
    expect(container.textContent).not.toContain('Migrated to Target');
    act(() => root.unmount());
  });

  it('isolates per-comparison threads and preserves mid-stream responses across comparison switches and resets (Review Focus #3)', async () => {
    let capturedCallbacks: api.StreamCallbacks | undefined;
    let resolvePending:
      | ((value: Awaited<ReturnType<typeof api.submitMigrationQuery>>) => void)
      | undefined;
    vi.spyOn(api, 'submitMigrationQuery').mockImplementation(
      (_req, callbacks) => {
        capturedCallbacks = callbacks;
        return new Promise((resolve) => {
          resolvePending = resolve;
        });
      },
    );

    const { container, root } = renderChat('step-05-to-step-06');

    enterQuery(container, 'Catalog prompt in 5-to-6');
    expect(container.textContent).toContain('Catalog prompt in 5-to-6');
    expect(container.textContent).toContain('The LLM is warming up.');

    // Switch to step-01-to-step-05 while query is still pending
    clickButtonByTestId(container, 'switch-15');
    expect(container.textContent).not.toContain('Catalog prompt in 5-to-6');
    expect(container.textContent).not.toContain('The LLM is warming up.');
    expect(container.textContent).toContain('Suggested queries');

    // Streaming updates for step-05-to-step-06 arrive while viewing step-01-to-step-05
    act(() => {
      capturedCallbacks?.onThinking('Inspecting catalog extraction...');
      capturedCallbacks?.onDelta('Partial catalog answer');
    });
    expect(container.textContent).not.toContain('Inspecting catalog extraction...');
    expect(container.textContent).not.toContain('Partial catalog answer');

    // Reset Session in step-01-to-step-05
    const resetButton = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Reset Session'),
    );
    expect(resetButton).toBeDefined();
    act(() => {
      resetButton?.click();
    });

    // Resolve the pending query belonging to step-05-to-step-06
    await act(async () => {
      resolvePending?.({
        answer: 'Catalog reply',
        evidence: [],
        stepId: 'step-06',
        executionTimeMs: 42,
        suggestedNextQueries: [],
      });
    });

    // step-01-to-step-05 must remain clean and must not show the step-05-to-step-06 reply
    expect(container.textContent).not.toContain('Catalog reply');
    expect(container.textContent).not.toContain('Catalog prompt in 5-to-6');

    // Switch back to step-05-to-step-06: both original prompt and reply are preserved
    clickButtonByTestId(container, 'switch-56');
    expect(container.textContent).toContain('Catalog prompt in 5-to-6');
    expect(container.textContent).toContain('Catalog reply');
    expect(container.textContent).not.toContain('The LLM is warming up.');

    act(() => root.unmount());
  });

  it('preserves messages scroll position when switching views away from chat and back (Review Focus #5)', () => {
    const { container, root } = renderChat('step-05-to-step-06');
    const scrollContainer = container.querySelector(
      '[data-testid="chat-messages-scroll"]',
    ) as HTMLDivElement | null;
    expect(scrollContainer).not.toBeNull();

    scrollContainer!.scrollTop = 215;
    act(() => {
      scrollContainer!.dispatchEvent(new Event('scroll'));
    });

    clickButtonByTestId(container, 'view-diff');
    // Simulate CSS hidden resetting scrollTop to 0
    scrollContainer!.scrollTop = 0;

    clickButtonByTestId(container, 'view-chat');
    expect(scrollContainer!.scrollTop).toBe(215);

    act(() => root.unmount());
  });

  it('streams thinking and content deltas and keeps the partial answer when Stop is clicked mid-stream', async () => {
    const encoder = new TextEncoder();
    let streamController: ReadableStreamDefaultController<Uint8Array> | undefined;

    vi.spyOn(globalThis, 'fetch').mockImplementation((_input, init) => {
      const stream = new ReadableStream<Uint8Array>({
        start(controller) {
          streamController = controller;
          init?.signal?.addEventListener('abort', () => {
            controller.error(new DOMException('Aborted', 'AbortError'));
          });
        },
      });
      return Promise.resolve(new Response(stream, { status: 200 }));
    });

    const { container, root } = renderChat('step-05-to-step-06');
    enterQuery(container, 'Explain catalog extraction');
    await act(async () => {});

    expect(streamController).toBeDefined();
    await act(async () => {
      streamController?.enqueue(
        encoder.encode(`${JSON.stringify({ type: 'thinking', text: 'Checking catalog routes...' })}\n`),
      );
    });

    expect(container.textContent).toContain('Checking catalog routes...');

    await act(async () => {
      streamController?.enqueue(
        encoder.encode(`${JSON.stringify({ type: 'content', text: 'Partial answer' })}\n`),
      );
    });

    expect(container.textContent).toContain('Thought process');
    expect(container.textContent).toContain('Partial answer');

    const stopButton = Array.from(container.querySelectorAll('button')).find((b) =>
      b.textContent?.includes('Stop'),
    );
    expect(stopButton).toBeDefined();

    await act(async () => {
      stopButton?.click();
    });

    expect(container.textContent).toContain('Partial answer');
    expect(container.textContent).not.toContain('The LLM is warming up.');
    expect(
      Array.from(container.querySelectorAll('button')).find((b) => b.textContent?.includes('Stop')),
    ).toBeUndefined();
    expect(
      Array.from(container.querySelectorAll('button')).find((b) =>
        b.textContent?.includes('Query Graph'),
      ),
    ).toBeDefined();
    expect(container.querySelector('.text-\\[\\#991b1b\\]')).toBeNull();

    act(() => root.unmount());
  });

  it('renders HTTP ApiError and unreachable-backend error banners from real fetch failures', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValueOnce(
      new Response(JSON.stringify({ detail: 'LLM provider request failed' }), { status: 502 }),
    );

    const { container, root } = renderChat('step-05-to-step-06');

    await act(async () => {
      enterQuery(container, 'Trigger HTTP 502');
    });

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    expect(container.textContent).toContain(
      'Backend returned HTTP 502: LLM provider request failed',
    );
    expect(container.textContent).not.toContain('Waiting for the LLM to start answering');

    fetchSpy.mockRejectedValueOnce(new TypeError('Failed to fetch'));

    await act(async () => {
      enterQuery(container, 'Trigger network error');
    });

    expect(fetchSpy).toHaveBeenCalledTimes(2);
    expect(container.textContent).toContain(
      'Backend unreachable. Is the backend running on port 8000?',
    );
    expect(container.textContent).not.toContain('Backend returned HTTP 502');

    act(() => root.unmount());
  });
});
