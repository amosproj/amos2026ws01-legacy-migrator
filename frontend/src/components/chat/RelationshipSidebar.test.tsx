import { act } from 'react';
import { createRoot, type Root } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { SymbolNeighbor, SymbolSummary } from '../../types/chat';
import { RelationshipSidebar, type RelationshipLookup } from './RelationshipSidebar';

type TapHandler = (event: { target: { id: () => string } }) => void;

const cytoscapeMock = vi.hoisted(() => {
  const instances: { options: { elements: { group: string; data: { id: string } }[] }; handlers: Map<string, TapHandler>; destroy: () => void }[] = [];
  const factory = (options: (typeof instances)[number]['options']) => {
    const instance = { options, handlers: new Map<string, TapHandler>(), destroy: () => {} };
    instance.destroy = vi.fn();
    instances.push(instance);
    return {
      on: (event: string, selector: string, handler: TapHandler) => { instance.handlers.set(`${event} ${selector}`, handler); },
      destroy: () => instance.destroy(),
      zoom: () => 1,
      center: () => {},
    };
  };
  return { instances, factory };
});

vi.mock('cytoscape', () => ({ default: cytoscapeMock.factory }));

const symbol = (observationId: string, name: string): SymbolSummary => ({
  snapshotId: 'snapshot-1',
  observationId,
  name,
  kind: 'class',
  sourceStatus: 'source_backed',
});

const resource = symbol('resource', 'ProductResource');
const service = symbol('service', 'ProductService');
const neighbors: SymbolNeighbor[] = [
  { symbol: service, relationships: [{ type: 'CALLS', direction: 'outgoing', label: 'Calls' }] },
];

let container: HTMLDivElement;
let root: Root;

beforeEach(() => {
  cytoscapeMock.instances.length = 0;
  container = document.createElement('div');
  document.body.append(container);
  root = createRoot(container);
});

afterEach(() => {
  act(() => root.unmount());
});

async function renderSidebar(lookup: RelationshipLookup, onSelect = vi.fn(), onBack?: () => void) {
  await act(async () => {
    root.render(
      <RelationshipSidebar symbol={resource} lookup={lookup} onSelect={onSelect} onRetry={vi.fn()} onBack={onBack} onClose={vi.fn()} />,
    );
  });
  return onSelect;
}

function button(name: string) {
  const match = [...document.querySelectorAll('button')].find((element) => element.textContent?.trim() === name);
  if (!match) throw new Error(`No button "${name}"`);
  return match;
}

async function click(element: HTMLElement) {
  await act(async () => { element.click(); });
}

describe('RelationshipSidebar graph view', () => {
  it('keeps the list as default and switches to a graph of the selected node and its neighbours', async () => {
    const onSelect = await renderSidebar({ status: 'ready', neighbors });

    expect(button('List').getAttribute('aria-pressed')).toBe('true');
    expect(container.textContent).toContain('Outgoing');
    expect(cytoscapeMock.instances).toHaveLength(0);

    await click(button('Graph'));

    expect(button('Graph').getAttribute('aria-pressed')).toBe('true');
    expect(container.textContent).not.toContain('Outgoing');
    expect(container.querySelector('[role="img"]')?.getAttribute('aria-label')).toBe('Graph of ProductResource and 1 direct neighbours');
    expect(cytoscapeMock.instances).toHaveLength(1);
    expect(cytoscapeMock.instances[0].options.elements.map(({ data }) => data.id)).toEqual([
      'resource',
      'service',
      'resource->service:CALLS',
    ]);

    act(() => cytoscapeMock.instances[0].handlers.get('tap node.neighbor')!({ target: { id: () => 'service' } }));
    expect(onSelect).toHaveBeenCalledWith(service);
  });

  it('opens a larger graph in a dialog and closes it with Escape', async () => {
    await renderSidebar({ status: 'ready', neighbors });
    await click(button('Graph'));
    await click(button('Enlarge graph'));

    const dialog = document.querySelector('[role="dialog"]');
    expect(dialog?.getAttribute('aria-label')).toBe('Graph of ProductResource');
    expect(cytoscapeMock.instances).toHaveLength(2);

    await act(async () => { window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' })); });
    expect(document.querySelector('[role="dialog"]')).toBeNull();
    expect(cytoscapeMock.instances[1].destroy).toHaveBeenCalled();
  });

  it('offers no graph switch without neighbours', async () => {
    await renderSidebar({ status: 'ready', neighbors: [] });

    expect(container.querySelector('[aria-label="Relationship view"]')).toBeNull();
    expect(container.textContent).toContain('No direct relationships.');
  });

  it('shows the list again when the graph library cannot be loaded', async () => {
    await renderSidebar({ status: 'ready', neighbors });
    cytoscapeMock.instances.length = 0;
    vi.doMock('cytoscape', () => { throw new Error('chunk failed'); });
    vi.resetModules();
    const { RelationshipSidebar: FreshSidebar } = await import('./RelationshipSidebar');
    await act(async () => {
      root.render(<FreshSidebar symbol={resource} lookup={{ status: 'ready', neighbors }} onSelect={vi.fn()} onRetry={vi.fn()} onClose={vi.fn()} />);
    });
    await click(button('Graph'));
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 0)); });

    expect(container.textContent).toContain('Could not load the graph. Use the list instead.');
    vi.doUnmock('cytoscape');
  });
});
