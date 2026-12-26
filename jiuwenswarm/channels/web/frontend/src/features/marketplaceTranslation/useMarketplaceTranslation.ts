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

/** Model alias dedicated to translation; empty string means "use the default model". */
export function getMarketplaceTranslationModel(): string {
  try {
    return readAppearancePreferences(window.localStorage).marketplaceTranslationModel || '';
  } catch {
    return '';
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
  // A deliberate click deserves a fresh retry budget, even if the automatic
  // attempts were already spent on an exhausted quota.
  if (value) resetTranslationRetry();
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

// ── shared in-flight state (a slow batch must not look like a dead button) ───
let translationLoading = false;
const loadingListeners = new Set<() => void>();

function setTranslationLoading(value: boolean): void {
  if (translationLoading === value) return;
  translationLoading = value;
  loadingListeners.forEach((listener) => listener());
}

export function useTranslationLoading(): boolean {
  const [value, setValue] = useState(translationLoading);
  useEffect(() => {
    const listener = (): void => setValue(translationLoading);
    loadingListeners.add(listener);
    listener();
    return () => {
      loadingListeners.delete(listener);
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
  /** Server reports that some strings kept their source text (usually a 429). */
  partial?: unknown;
}

export interface TranslateResult {
  translations: string[];
  partial: boolean;
}

/** Backend caps one request at 400 items; stay clear of the limit. */
const REQUEST_TEXTS_LIMIT = 300;
/** Cards mount together, so a short debounce merges them into one request. */
const BATCH_WINDOW_MS = 40;
/** Wait before re-asking for strings the quota stopped from being translated. */
const RETRY_DELAY_MS = 60_000;
/** Bounded so a genuinely unavailable model does not poll forever. */
const MAX_RETRIES = 2;
const RETRY_MESSAGE = 'rate limited — retrying in 60s';

let retryTexts = new Set<string>();
let retryTimer: ReturnType<typeof setTimeout> | null = null;
let retryCount = 0;

// ── shared revision (a background retry must repaint the cards) ──────────────
let translationRevision = 0;
const revisionListeners = new Set<() => void>();

function bumpTranslationRevision(): void {
  translationRevision += 1;
  revisionListeners.forEach((listener) => listener());
}

let batchTexts = new Set<string>();
let batchWaiters: Array<(error: string | null) => void> = [];
let batchTimer: ReturnType<typeof setTimeout> | null = null;
let batchFlushing = false;

function scheduleBatchFlush(): void {
  if (batchTimer !== null) return;
  batchTimer = setTimeout(() => {
    batchTimer = null;
    void flushTranslationBatch();
  }, BATCH_WINDOW_MS);
}

/**
 * Ask for a batch of strings and resolve once it has landed (or failed).
 *
 * Every card on screen would otherwise issue its own RPC: a catalog page with
 * a hundred cards meant a hundred `marketplace.translate` calls in a few
 * milliseconds, which alone exhausts the model's per-minute quota.
 */
function enqueueTranslation(texts: string[]): Promise<string | null> {
  return new Promise((resolve) => {
    texts.forEach((text) => batchTexts.add(text));
    batchWaiters.push(resolve);
    scheduleBatchFlush();
  });
}

/**
 * Bring back strings the model refused to translate, without the user
 * clicking anything: the quota refills by the minute, so one minute is the
 * cheapest safe wait. Bounded by `MAX_RETRIES` so a broken model settles.
 */
function scheduleTranslationRetry(texts: string[]): void {
  texts.forEach((text) => retryTexts.add(text));
  if (retryTimer !== null || retryCount >= MAX_RETRIES) return;
  retryTimer = setTimeout(() => {
    retryTimer = null;
    retryCount += 1;
    const pending = [...retryTexts].filter((text) => !translationCache.has(text));
    retryTexts = new Set();
    if (pending.length === 0) return;
    void enqueueTranslation(pending);
  }, RETRY_DELAY_MS);
}

/** Drop the retry bookkeeping so the next batch starts with a full budget. */
function resetTranslationRetry(): void {
  retryTexts = new Set();
  retryCount = 0;
  if (retryTimer !== null) {
    clearTimeout(retryTimer);
    retryTimer = null;
  }
}

/**
 * Leaving the tab resets the visible status.
 *
 * A paused banner left behind on an unmounted page is worse than useless: the
 * cards are gone, and the retry budget was spent while nobody was looking. So
 * we forget the rate-limit state here and let the next visit start clean —
 * remounted cards re-ask for whatever is still missing, immediately.
 */
export function resetTranslationStatus(): void {
  resetTranslationRetry();
  // Only the transient quota message: a hard failure (no model, broken RPC)
  // must stay visible so it does not look like the feature suddenly worked.
  if (translationError === RETRY_MESSAGE) setTranslationError(null);
}

async function flushTranslationBatch(): Promise<void> {
  // Drain in one go: texts queued while this request is in flight belong to
  // the same page render, so they are picked up by the loop below.
  if (batchFlushing) return;
  batchFlushing = true;
  if (batchWaiters.length > 0) {
    setTranslationError(null);
    setTranslationLoading(true);
  }
  try {
    while (batchWaiters.length > 0) {
      const waiters = batchWaiters;
      const wanted = [...batchTexts].filter((text) => !translationCache.has(text));
      batchWaiters = [];
      batchTexts = new Set();
      if (wanted.length === 0) {
        waiters.forEach((resolve) => resolve(null));
        continue;
      }

      let error: string | null = null;
      let stalled: string[] = [];
      let filled = 0;
      for (let start = 0; start < wanted.length; start += REQUEST_TEXTS_LIMIT) {
        const chunk = wanted.slice(start, start + REQUEST_TEXTS_LIMIT);
        try {
          const { translations, partial } = await translateMarketplaceTexts(chunk);
          chunk.forEach((text, index) => {
            const value = translations[index];
            if (typeof value === 'string' && value.trim() && value !== text) {
              translationCache.set(text, value);
              filled += 1;
            }
          });
          // The server answered but some strings kept their source text, which
          // means the model quota ran out mid-batch. Those are worth re-asking.
          if (partial) stalled = stalled.concat(chunk);
        } catch (err: unknown) {
          error = err instanceof Error ? err.message : 'translation failed';
          break;
        }
      }
      // Repaint whenever anything new landed. A background retry has no waiter
      // of its own, so without this bump a recovered batch would fill the cache
      // and still leave the Chinese text on screen.
      if (filled > 0) bumpTranslationRevision();
      if (!error) {
        if (stalled.length > 0) {
          error = RETRY_MESSAGE;
          scheduleTranslationRetry(stalled);
        } else {
          retryCount = 0;
        }
      }
      setTranslationError(error);
      waiters.forEach((resolve) => resolve(error));
    }
  } finally {
    batchFlushing = false;
    setTranslationLoading(false);
  }
}

/** Translate display strings; the caller keeps the original text on failure. */
export async function translateMarketplaceTexts(
  texts: string[],
  target = 'en',
): Promise<TranslateResult> {
  if (texts.length === 0) return { translations: texts, partial: false };
  const model = getMarketplaceTranslationModel();
  const response = await webRequest<TranslateResponse>(MARKETPLACE_TRANSLATE_METHOD, {
    texts,
    target,
    ...(model ? { model } : {}),
  });
  const values = response?.translations;
  if (!Array.isArray(values) || values.length !== texts.length) {
    throw new Error(response?.error || 'translation unavailable');
  }
  return {
    translations: values.map((value, index) =>
      typeof value === 'string' && value.trim() ? value : texts[index],
    ),
    partial: response?.partial === true,
  };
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

  // Repaint when a background retry fills the cache: this card may have no
  // waiter of its own by then, since the first round already resolved.
  useEffect(() => {
    const listener = (): void => setVersion((current) => current + 1);
    revisionListeners.add(listener);
    return () => {
      revisionListeners.delete(listener);
    };
  }, []);

  useEffect(() => {
    if (!enabled || !textsKey) return;
    const wanted = textsKey
      .split('\u0000')
      .filter((text) => text.length > 1 && !translationCache.has(text));
    if (wanted.length === 0) return;
    let cancelled = false;
    setLoading(true);
    enqueueTranslation(wanted)
      .then((message) => {
        if (cancelled) return;
        setError(message);
        setVersion((current) => current + 1);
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
