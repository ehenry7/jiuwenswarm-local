/**
 * Toolbar switch that shows marketplace metadata in English.
 *
 * Hidden when the Appearance setting is `off`; while `auto` is selected the
 * listing is already translated and the button only offers the original back.
 */

import { useState } from 'react';
import { useTranslation } from 'react-i18next';
import {
  getMarketplaceTranslationMode,
  setTranslationRequested,
  useTranslationError,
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

  if (mode === 'off') return null;
  const on = mode === 'auto' || requested;

  return (
    <button
      type="button"
      className={`marketplace-translate-toggle inline-flex h-[34px] shrink-0 items-center gap-1 rounded-md border border-border px-3 text-[12px] font-medium ${
        error ? 'text-danger' : 'text-text-secondary hover:text-text-primary'
      }`}
      data-testid={testId}
      data-error={error ? 'true' : undefined}
      title={error ?? undefined}
      aria-pressed={on}
      onClick={() => setTranslationRequested(!on)}
    >
      {error
        ? t('marketplaceTranslate.failed')
        : t(on ? 'marketplaceTranslate.showOriginal' : 'marketplaceTranslate.translate')}
    </button>
  );
}
