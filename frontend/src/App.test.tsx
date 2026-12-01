import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';
import { checkBackendHealth } from './services/api';
import { INITIAL_SUGGESTIONS } from './services/mockData';

vi.mock('mermaid', () => ({
  default: {
    initialize: vi.fn(),
    render: vi.fn().mockResolvedValue({ svg: '<svg data-testid="mock-svg"></svg>' }),
  },
}));

vi.mock('./services/api', async () => {
  const actual = await vi.importActual<typeof import('./services/api')>('./services/api');
  return {
    ...actual,
    checkBackendHealth: vi.fn().mockResolvedValue({
      backendAvailable: false,
      model: 'none',
      message: 'Test mock mode',
    }),
  };
});

function renderApp() {
  const container = document.createElement('div');
  document.body.appendChild(container);
  const root = createRoot(container);
  act(() => root.render(<App />));
  return { container, root };
}

async function flushEffects() {
  await act(async () => {});
}

beforeEach(() => {
  window.history.replaceState(null, '', '/');
});

afterEach(() => {
  vi.restoreAllMocks();
  window.history.replaceState(null, '', '/');
});

describe('App', () => {
  it('switches between query, architecture, and Git comparison tabs', async () => {
    const { container, root } = renderApp();
    await flushEffects();

    const main = container.querySelector('main');
    const panels = main ? Array.from(main.children) : [];
    expect(panels).toHaveLength(3);
    expect(panels[0]?.className).not.toContain('hidden');
    expect(panels[1]?.className).toContain('hidden');
    expect(panels[2]?.className).toContain('hidden');

    expect(container.textContent).toContain('Query Terminal');
    const diffTab = Array.from(container.querySelectorAll('a')).find((link) => link.textContent?.includes('Git Comparisons'));
    expect(diffTab).toBeDefined();
    act(() => {
      diffTab?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    expect(diffTab?.getAttribute('aria-current')).toBe('page');
    expect(panels[0]?.className).toContain('hidden');
    expect(panels[1]?.className).not.toContain('hidden');
    expect(panels[2]?.className).toContain('hidden');
    expect(container.textContent).toContain('Change explanations');

    const viewsTab = Array.from(container.querySelectorAll('a')).find((link) => link.textContent?.includes('arc42 Architecture Views'));
    expect(viewsTab).toBeDefined();
    act(() => {
      viewsTab?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    expect(viewsTab?.getAttribute('aria-current')).toBe('page');
    expect(panels[0]?.className).toContain('hidden');
    expect(panels[1]?.className).toContain('hidden');
    expect(panels[2]?.className).not.toContain('hidden');
    expect(container.textContent).toContain('Architecture Views');
    expect(checkBackendHealth).toHaveBeenCalled();
    act(() => root.unmount());
  });

  it('preserves chat conversation history when switching tabs (Issue #83)', async () => {
    const { container, root } = renderApp();
    await flushEffects();

    const main = container.querySelector('main');
    const panels = main ? Array.from(main.children) : [];
    expect(panels).toHaveLength(3);
    expect(container.textContent).toContain('SunsetTracker');

    // Click a suggested query to initiate a conversation
    const firstSuggestion = INITIAL_SUGGESTIONS[0];
    const suggestionBtn = Array.from(container.querySelectorAll('button')).find(
      (btn) => btn.textContent?.includes(firstSuggestion),
    );
    expect(suggestionBtn).toBeDefined();
    act(() => {
      suggestionBtn?.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    });
    await flushEffects();

    // Verify user inquiry is now part of the conversation
    expect(container.textContent).toContain(firstSuggestion);

    // Navigate to Git Comparisons tab
    const diffTab = Array.from(container.querySelectorAll('a')).find(
      (link) => link.textContent?.includes('Git Comparisons')
    );
    expect(diffTab).toBeDefined();
    act(() => {
      diffTab?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    await flushEffects();
    expect(panels[0]?.className).toContain('hidden');
    expect(panels[1]?.className).not.toContain('hidden');

    // Navigate back to Query Terminal tab
    const chatTab = Array.from(container.querySelectorAll('a')).find(
      (link) => link.textContent?.includes('Query Terminal')
    );
    expect(chatTab).toBeDefined();
    act(() => {
      chatTab?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    await flushEffects();
    expect(panels[0]?.className).not.toContain('hidden');

    // The chat history must still be preserved, not wiped!
    expect(container.textContent).toContain(firstSuggestion);
    act(() => root.unmount());
  });

  it('boots directly into the view and comparison specified in the URL', async () => {
    window.history.replaceState(null, '', '/arc42?comparison=catalog-monolith-to-service');
    const { container, root } = renderApp();
    await flushEffects();

    const chatLink = Array.from(container.querySelectorAll('a')).find((link) =>
      link.textContent?.includes('Query Terminal'),
    );
    const diffLink = Array.from(container.querySelectorAll('a')).find((link) =>
      link.textContent?.includes('Git Comparisons'),
    );
    const arc42Link = Array.from(container.querySelectorAll('a')).find((link) =>
      link.textContent?.includes('arc42 Architecture Views'),
    );

    expect(arc42Link?.getAttribute('aria-current')).toBe('page');
    expect(chatLink?.getAttribute('aria-current')).toBeNull();
    expect(diffLink?.getAttribute('aria-current')).toBeNull();

    expect(chatLink?.getAttribute('href')).toBe('/chat?comparison=catalog-monolith-to-service');
    expect(diffLink?.getAttribute('href')).toBe('/diff?comparison=catalog-monolith-to-service');
    expect(arc42Link?.getAttribute('href')).toBe('/arc42?comparison=catalog-monolith-to-service');

    const select = container.querySelector(
      'select[aria-label="Migration comparison"]',
    ) as HTMLSelectElement | null;
    expect(select?.value).toBe('catalog-monolith-to-service');

    const main = container.querySelector('main');
    const panels = main ? Array.from(main.children) : [];
    expect(panels).toHaveLength(3);
    expect(panels[0]?.className).toContain('hidden');
    expect(panels[1]?.className).toContain('hidden');
    expect(panels[2]?.className).not.toContain('hidden');

    act(() => root.unmount());
  });

  it('saves and restores window scrollY per view when switching tabs', async () => {
    const scrollToSpy = vi.spyOn(window, 'scrollTo').mockImplementation(() => {});
    let currentScrollY = 0;
    const originalScrollY = Object.getOwnPropertyDescriptor(window, 'scrollY');
    Object.defineProperty(window, 'scrollY', {
      configurable: true,
      get: () => currentScrollY,
    });

    try {
      const { container, root } = renderApp();
      await flushEffects();

      currentScrollY = 260;
      act(() => {
        window.dispatchEvent(new Event('scroll'));
      });

      const diffTab = Array.from(container.querySelectorAll('a')).find((link) =>
        link.textContent?.includes('Git Comparisons'),
      );
      act(() => {
        diffTab?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
      });
      expect(scrollToSpy).toHaveBeenLastCalledWith(0, 0);

      currentScrollY = 120;
      act(() => {
        window.dispatchEvent(new Event('scroll'));
      });

      const chatTab = Array.from(container.querySelectorAll('a')).find((link) =>
        link.textContent?.includes('Query Terminal'),
      );
      act(() => {
        chatTab?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
      });
      expect(scrollToSpy).toHaveBeenLastCalledWith(0, 260);

      act(() => {
        diffTab?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
      });
      expect(scrollToSpy).toHaveBeenLastCalledWith(0, 120);

      act(() => root.unmount());
    } finally {
      if (originalScrollY) {
        Object.defineProperty(window, 'scrollY', originalScrollY);
      } else {
        Reflect.deleteProperty(window, 'scrollY');
      }
    }
  });

  it('syncs comparison across Navbar, Chat, Git Comparisons, and arc42, preserves view-local state, and handles popstate', async () => {
    const { container, root } = renderApp();
    await flushEffects();

    const getNavLinks = () => {
      const links = Array.from(container.querySelectorAll('header nav a'));
      return {
        chat: links.find((link) => link.textContent?.includes('Query Terminal')),
        diff: links.find((link) => link.textContent?.includes('Git Comparisons')),
        arc42: links.find((link) => link.textContent?.includes('arc42 Architecture Views')),
      };
    };

    const comparisonSelect = container.querySelector(
      'select[aria-label="Migration comparison"]',
    ) as HTMLSelectElement | null;
    expect(comparisonSelect).not.toBeNull();

    // 1. Select catalog-monolith-to-service while on Query Terminal
    act(() => {
      const setter = Object.getOwnPropertyDescriptor(HTMLSelectElement.prototype, 'value')?.set;
      setter?.call(comparisonSelect, 'catalog-monolith-to-service');
      comparisonSelect?.dispatchEvent(new Event('change', { bubbles: true }));
    });
    await flushEffects();

    expect(window.location.pathname + window.location.search).toBe(
      '/chat?comparison=catalog-monolith-to-service',
    );
    let nav = getNavLinks();
    expect(nav.chat?.getAttribute('href')).toBe('/chat?comparison=catalog-monolith-to-service');
    expect(nav.diff?.getAttribute('href')).toBe('/diff?comparison=catalog-monolith-to-service');
    expect(nav.arc42?.getAttribute('href')).toBe('/arc42?comparison=catalog-monolith-to-service');

    // Verify Git Comparisons reflects catalog-monolith-to-service
    act(() => {
      nav.diff?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    await flushEffects();

    const main = container.querySelector('main');
    const panels = main ? Array.from(main.children) : [];
    const diffPanel = panels[1] as HTMLElement | undefined;
    const arc42Panel = panels[2] as HTMLElement | undefined;

    expect(diffPanel?.className).not.toContain('hidden');
    expect(diffPanel?.textContent).toContain('Catalog: Monolith → Service (Cross-Repo)');
    expect(diffPanel?.textContent).toContain('Legacy & Target · Different Repos');
    expect(diffPanel?.textContent).toContain('legacy-example-monolith');
    expect(diffPanel?.textContent).toContain('legacy-example-catalog-service');

    // Verify arc42 Architecture Views reflects catalog-monolith-to-service
    act(() => {
      nav.arc42?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    await flushEffects();

    expect(arc42Panel?.className).not.toContain('hidden');
    expect(arc42Panel?.textContent).toContain('Catalog: Monolith → Service (Cross-Repo)');
    expect(arc42Panel?.textContent).toContain('Legacy System');
    expect(arc42Panel?.textContent).toContain('Target System');
    expect(arc42Panel?.textContent).toContain('legacy-example-monolith');
    expect(arc42Panel?.textContent).toContain('legacy-example-catalog-service');

    // 2. Select Deployment (7.0) in arc42, switch to Query Terminal, and return
    const deploymentBtn = Array.from(arc42Panel?.querySelectorAll('button') ?? []).find((btn) =>
      btn.textContent?.includes('Deployment (7.0)'),
    );
    expect(deploymentBtn).toBeDefined();
    act(() => {
      deploymentBtn?.click();
    });
    await flushEffects();
    expect(arc42Panel?.textContent).toContain('Deployment View:');

    act(() => {
      nav.chat?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    await flushEffects();
    expect(panels[0]?.className).not.toContain('hidden');
    expect(arc42Panel?.className).toContain('hidden');

    act(() => {
      nav.arc42?.dispatchEvent(new MouseEvent('click', { bubbles: true, cancelable: true, button: 0 }));
    });
    await flushEffects();
    expect(arc42Panel?.className).not.toContain('hidden');
    expect(arc42Panel?.textContent).toContain('Deployment View:');

    // 3. Browser Back (popstate) restores previous view/comparison cleanly
    window.history.replaceState(null, '', '/diff?comparison=step-01-to-step-05');
    act(() => {
      window.dispatchEvent(new PopStateEvent('popstate'));
    });
    await flushEffects();

    nav = getNavLinks();
    expect(nav.diff?.getAttribute('aria-current')).toBe('page');
    expect(comparisonSelect?.value).toBe('step-01-to-step-05');
    expect(nav.chat?.getAttribute('href')).toBe('/chat?comparison=step-01-to-step-05');
    expect(nav.diff?.getAttribute('href')).toBe('/diff?comparison=step-01-to-step-05');
    expect(nav.arc42?.getAttribute('href')).toBe('/arc42?comparison=step-01-to-step-05');
    expect(diffPanel?.className).not.toContain('hidden');
    expect(diffPanel?.textContent).toContain('step-01 → step-05 (Liberty Baseline)');

    act(() => root.unmount());
  });
});
