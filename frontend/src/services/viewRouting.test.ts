import { describe, expect, it } from 'vitest';
import { DEFAULT_COMPARISON_ID } from './comparisons';
import { APP_VIEWS, buildViewHref, isPlainLeftClick, parseRouteLocation } from './viewRouting';

describe('viewRouting service', () => {
  it('registers chat, diff, and arc42 views and builds validated hrefs', () => {
    expect(APP_VIEWS.map((v) => v.id)).toEqual(['chat', 'diff', 'arc42']);
    expect(buildViewHref('arc42', 'catalog-monolith-to-service')).toBe(
      '/arc42?comparison=catalog-monolith-to-service',
    );
    expect(buildViewHref('diff', 'invalid')).toBe(`/diff?comparison=${DEFAULT_COMPARISON_ID}`);
  });

  it('parses canonical routes, trailing slashes, aliases (/graph, /views, /), and malformed inputs (Review Focus #2)', () => {
    expect(
      parseRouteLocation({ pathname: '/arc42', search: '?comparison=step-01-to-step-05' }),
    ).toEqual({
      view: 'arc42',
      comparisonId: 'step-01-to-step-05',
      needsCanonicalReplace: false,
    });
    expect(
      parseRouteLocation({ pathname: '/diff/', search: '?comparison=monolith-step-05-to-step-06' }),
    ).toEqual({
      view: 'diff',
      comparisonId: 'monolith-step-05-to-step-06',
      needsCanonicalReplace: true,
    });
    expect(
      parseRouteLocation({ pathname: '/graph', search: '?comparison=step-01-to-step-05' }),
    ).toEqual({
      view: 'diff',
      comparisonId: 'step-01-to-step-05',
      needsCanonicalReplace: true,
    });
    expect(parseRouteLocation({ pathname: '/views', search: '' })).toEqual({
      view: 'arc42',
      comparisonId: DEFAULT_COMPARISON_ID,
      needsCanonicalReplace: true,
    });
    expect(
      parseRouteLocation({ pathname: '/unknown/path', search: '?comparison=does-not-exist' }),
    ).toEqual({
      view: 'chat',
      comparisonId: DEFAULT_COMPARISON_ID,
      needsCanonicalReplace: true,
    });
  });

  it('returns true only for unmodified primary left-clicks', () => {
    const base = { button: 0, metaKey: false, ctrlKey: false, shiftKey: false, altKey: false };
    expect(isPlainLeftClick(base)).toBe(true);
    expect(isPlainLeftClick({ ...base, button: 1 })).toBe(false);
    expect(isPlainLeftClick({ ...base, metaKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, ctrlKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, shiftKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, altKey: true })).toBe(false);
    expect(isPlainLeftClick({ ...base, defaultPrevented: true })).toBe(false);
  });
});
