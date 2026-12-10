/**
 * Marketplace metadata translation.
 *
 * The SkillHub catalog mixes Chinese and English. Translation lives on the
 * display layer: cards hand in the strings they are about to render, the hook
 * asks the AgentServer once per distinct string, and the mapped value is
 * rendered instead. Identifiers (`name`, `asset_id`, versions, links) are never
 * routed through here.
 */

import { useCallback, useEffect, useMemo, useState } from 'react';
import { webRequest } from '../../services/webClient';
import {
  normalizeMarketplaceTranslation,
  readAppearancePreferences,
  type MarketplaceTranslationMode,
} from '../settings/modules/appearance/appearancePreferences';

export const MARKETPLACE_TRANSLATE_METHOD = 'marketplace.translate';

/** Process-wide cache so scrolling, remounting or tab switches never re-bill a string. */
const translationCache = new Map<string, string>();

export function clearTranslationCache(): void {
  translationCache.clear();
}

export function getMarketplaceTranslationMode(): MarketplaceTranslationMode {
  try {
    return normalizeMarketplaceTranslation(
      readAppearancePreferences(window.localStorage).marketplaceTranslation,
    );
  } catch {
    return 'manual';
  }
}

// ── shared on/off switch (one toolbar button drives every card on screen) ────
let translationRequested = false;
const requestListeners = new Set<() => void>();

function emitRequestChange(): void {
  requestListeners.forEach((listener) => listener());
}

export function setTranslationRequested(value: boolean): void {
  if (translationRequested === value) return;
  translationRequested = value;
  emitRequestChange();
}

export function isTranslationRequested(): boolean {
  return translationRequested;
}

export function useTranslationRequested(): boolean {
  const [value, setValue] = useState(translationRequested);
  useEffect(() => {
    const listener = (): void => setValue(translationRequested);
    requestListeners.add(listener);
    listener();
    return () => {
      requestListeners.delete(listener);
    };
  }, []);
  return value;
}

// ── shared failure state (a silent failure reads as "the button does nothing") ─
let translationError: string | null = null;
const errorListeners = new Set<() => void>();

function setTranslationError(message: string | null): void {
  if (translationError === message) return;
  translationError = message;
  errorListeners.forEach((listener) => listener());
}

export function useTranslationError(): string | null {
  const [value, setValue] = useState(translationError);
  useEffect(() => {
    const listener = (): void => setValue(translationError);
    errorListeners.add(listener);
    listener();
    return () => {
      errorListeners.delete(listener);
    };
  }, []);
  return value;
}

interface TranslateResponse {
  translations?: unknown;
  code?: string;
  error?: string;
}

/** Translate display strings; the caller keeps the original text on failure. */
export async function translateMarketplaceTexts(
  texts: string[],
  target = 'en',
): Promise<string[]> {
  if (texts.length === 0) return texts;
  const response = await webRequest<TranslateResponse>(MARKETPLACE_TRANSLATE_METHOD, {
    texts,
    target,
  });
  const values = response?.translations;
  if (!Array.isArray(values) || values.length !== texts.length) {
    throw new Error(response?.error || 'translation unavailable');
  }
  return values.map((value, index) =>
    typeof value === 'string' && value.trim() ? value : texts[index],
  );
}

export interface MarketplaceTranslation {
  mode: MarketplaceTranslationMode;
  /** True when the current card/list should render translated text. */
  enabled: boolean;
  loading: boolean;
  error: string | null;
  /** Resolve one display string. */
  t: (text: string) => string;
}

/**
 * Translate the strings a card is about to render.
 *
 * `texts` is read once per render; only strings missing from the cache are
 * requested, so re-renders stay free.
 */
export function useMarketplaceTranslation(texts: string[]): MarketplaceTranslation {
  const mode = useMemo(() => getMarketplaceTranslationMode(), []);
  const requested = useTranslationRequested();
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [version, setVersion] = useState(0);
  const enabled = mode !== 'off' && (mode === 'auto' || requested);
  const textsKey = texts.join('\u0000');

  useEffect(() => {
    if (!enabled || !textsKey) return;
    const wanted = textsKey
      .split('\u0000')
      .filter((text) => text.length > 1 && !translationCache.has(text));
    if (wanted.length === 0) return;
    let cancelled = false;
    setLoading(true);
    translateMarketplaceTexts(wanted)
      .then((translated) => {
        wanted.forEach((text, index) => {
          const value = translated[index];
          if (typeof value === 'string' && value.trim() && value !== text) {
            translationCache.set(text, value);
          }
        });
        if (!cancelled) {
          setTranslationError(null);
          setError(null);
          setVersion((current) => current + 1);
        }
      })
      .catch((err: unknown) => {
        const message = err instanceof Error ? err.message : 'translation failed';
        setTranslationError(message);
        if (!cancelled) setError(message);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [enabled, textsKey]);

  const t = useCallback(
    (text: string) => {
      if (!enabled || !text) return text;
      return translationCache.get(text) ?? text;
    },
    // `version` re-creates the resolver once new translations land.
    [enabled, version],
  );

  return { mode, enabled, loading, error, t };
}
