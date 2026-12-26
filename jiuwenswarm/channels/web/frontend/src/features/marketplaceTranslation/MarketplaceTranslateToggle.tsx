/**
 * Toolbar switch that shows marketplace metadata in English.
 *
 * Hidden when the Appearance setting is `off`; while `auto` is selected the
 * listing is already translated and the button only offers the original back.
 */

import { useEffect, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { Languages, Loader2 } from 'lucide-react';
import {
  getMarketplaceTranslationMode,
  resetTranslationStatus,
  setTranslationRequested,
  useTranslationError,
  useTranslationLoading,
  useTranslationRequested,
} from './useMarketplaceTranslation';

export function MarketplaceTranslateToggle({
  testId = 'marketplace-translate-toggle',
}: {
  testId?: string;
}) {
  const { t } = useTranslation();
  const [mode] = useState(() => getMarketplaceTranslationMode());
  const requested = useTranslationRequested();
  const error = useTranslationError();
  const loading = useTranslationLoading();

  // The toggle sits in each page's toolbar, so unmounting means the user left
  // that page. Drop the paused banner and the spent retry budget here, so
  // coming back re-asks at once instead of showing a stale state.
  useEffect(() => () => resetTranslationStatus(), []);

  if (mode === 'off') return null;
  const on = mode === 'auto' || requested;

  const label = loading
    ? t('marketplaceTranslate.translating')
    : error
      ? t('marketplaceTranslate.paused')
      : t(on ? 'marketplaceTranslate.showOriginal' : 'marketplaceTranslate.translate');

  return (
    <button
      type="button"
      className={`marketplace-translate-toggle inline-flex h-[34px] shrink-0 items-center gap-1.5 rounded-md border px-3 text-[12px] font-semibold shadow-sm transition-colors ${
        error && !loading
          ? 'border-danger/50 bg-danger/10 text-danger'
          : on || loading
            ? 'border-border-strong bg-secondary text-text-strong hover:bg-secondary/70'
            : 'border-border-strong bg-card text-text hover:border-border-hover hover:bg-secondary'
      } ${loading ? 'cursor-progress' : ''}`}
      data-testid={testId}
      data-error={error ? 'true' : undefined}
      data-loading={loading ? 'true' : undefined}
      title={error ?? undefined}
      aria-pressed={on}
      aria-busy={loading}
      onClick={() => setTranslationRequested(!on)}
    >
      {loading ? (
        <Loader2 size={14} aria-hidden="true" className="shrink-0 animate-spin" />
      ) : (
        <Languages size={14} aria-hidden="true" className="shrink-0" />
      )}
      {label}
    </button>
  );
}
