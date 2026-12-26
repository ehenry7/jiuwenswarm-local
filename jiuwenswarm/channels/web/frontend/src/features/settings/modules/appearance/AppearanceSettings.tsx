import { useState, useEffect, useCallback } from 'react';
import { useTranslation } from 'react-i18next';
import { Button, Input, Select, type SelectOption } from '../../../../components/ui';
import { SettingRow } from '../../components';
import type { SettingsCustomItemProps } from '../../registry/types';
import {
  applyAppearancePreferences,
  clearAppearancePreferences,
  defaultAppearancePreferences,
  FONT_SCALE_STEPS,
  normalizeMarketplaceTranslation,
  readAppearancePreferences,
  saveAppearancePreferences,
  type AppearancePreferences,
  type AppearanceStorageLike,
  type AppearanceStyleTarget,
} from './appearancePreferences';
import './AppearanceSettings.css';

const FONT_SCALE_LABEL_KEYS: Record<number, string> = {
  90: 'settingsPanel.appearance.fontSizeSmaller',
  100: 'settingsPanel.appearance.fontSizeDefault',
  110: 'settingsPanel.appearance.fontSizeLarger',
  125: 'settingsPanel.appearance.fontSizeLarge',
  140: 'settingsPanel.appearance.fontSizeXLarge',
  160: 'settingsPanel.appearance.fontSizeXXLarge',
  180: 'settingsPanel.appearance.fontSizeHuge',
  200: 'settingsPanel.appearance.fontSizeMax',
};

const HIGHLIGHT_PRESETS: { value: string; bg: string; fg: string }[] = [
  { value: 'blue', bg: '#2563eb', fg: '#ffffff' },
  { value: 'green', bg: '#16a34a', fg: '#ffffff' },
  { value: 'orange', bg: '#ea580c', fg: '#ffffff' },
  { value: 'purple', bg: '#9333ea', fg: '#ffffff' },
  { value: 'red', bg: '#dc2626', fg: '#ffffff' },
  { value: 'dark', bg: '#1e293b', fg: '#ffffff' },
  { value: 'custom', bg: '', fg: '' },
];

function browserLocalStorage(): AppearanceStorageLike | null {
  try {
    return typeof window === 'undefined' ? null : window.localStorage;
  } catch {
    return null;
  }
}

function rootStyleTarget(): AppearanceStyleTarget | null {
  return typeof document === 'undefined' ? null : document.documentElement.style;
}

/** Detect which highlight preset matches the current colors (or 'custom'). */
function detectHighlightPreset(bg: string, fg: string): string {
  for (const preset of HIGHLIGHT_PRESETS) {
    if (preset.value !== 'custom' && preset.bg.toLowerCase() === bg.toLowerCase() && preset.fg.toLowerCase() === fg.toLowerCase()) {
      return preset.value;
    }
  }
  return 'custom';
}

/** 外观设置面板：界面字体 / 界面字号 / 代码字体 / 高亮颜色，预览后点 Apply 应用。 */
export function AppearanceSettingsPanel({ disabled }: SettingsCustomItemProps) {
  const { t } = useTranslation();
  // Saved prefs (what's currently applied)
  const [savedPrefs, setSavedPrefs] = useState<AppearancePreferences>(() => readAppearancePreferences(browserLocalStorage()));
  // Draft prefs (what the user is editing, applied on Apply click)
  const [draft, setDraft] = useState<AppearancePreferences>(() => readAppearancePreferences(browserLocalStorage()));
  // Custom font input drafts
  const [uiFontCustomDraft, setUiFontCustomDraft] = useState<string | null>(null);
  const [codeFontCustomDraft, setCodeFontCustomDraft] = useState<string | null>(null);
  // Configured model aliases offered as the dedicated translator model.
  const [translatorModelOptions, setTranslatorModelOptions] = useState<SelectOption[]>([
    { value: '', label: t('settingsPanel.appearance.marketplaceTranslationModelDefault') },
  ]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const { webRequest } = await import('../../../../services/webClient');
        const response = await webRequest<{ models?: Array<Record<string, unknown>> }>('models.list');
        if (cancelled) return;
        const aliases = (response?.models ?? [])
          .map((entry) => String(entry?.alias ?? entry?.name ?? '').trim())
          .filter((alias, index, all) => Boolean(alias) && all.indexOf(alias) === index);
        if (aliases.length === 0) return;
        setTranslatorModelOptions([
          { value: '', label: t('settingsPanel.appearance.marketplaceTranslationModelDefault') },
          ...aliases.map((alias) => ({ value: alias, label: alias })),
        ]);
      } catch {
        // Keep the default-only list; the setting still works with the shared model.
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [t]);

  const hasChanges = JSON.stringify(draft) !== JSON.stringify(savedPrefs);

  // Live preview: apply draft to CSS variables on every change so the user sees the effect immediately
  useEffect(() => {
    applyAppearancePreferences(draft, rootStyleTarget());
  }, [draft]);

  const handleApply = useCallback((): void => {
    saveAppearancePreferences(browserLocalStorage(), draft);
    setSavedPrefs(draft);
  }, [draft]);

  const commitUiFontCustom = (): void => {
    if (uiFontCustomDraft === null) return;
    setDraft((prev) => ({ ...prev, uiFontCustom: uiFontCustomDraft }));
    setUiFontCustomDraft(null);
  };

  const commitCodeFontCustom = (): void => {
    if (codeFontCustomDraft === null) return;
    setDraft((prev) => ({ ...prev, codeFontCustom: codeFontCustomDraft }));
    setCodeFontCustomDraft(null);
  };

  const handleReset = (): void => {
    clearAppearancePreferences(browserLocalStorage());
    setUiFontCustomDraft(null);
    setCodeFontCustomDraft(null);
    setDraft({ ...defaultAppearancePreferences });
    setSavedPrefs({ ...defaultAppearancePreferences });
  };

  const uiFontOptions: SelectOption[] = [
    { value: 'default', label: t('settingsPanel.appearance.uiFontDefault') },
    { value: 'zh-hei', label: t('settingsPanel.appearance.uiFontZhHei') },
    { value: 'zh-song', label: t('settingsPanel.appearance.uiFontZhSong') },
    { value: 'zh-kai', label: t('settingsPanel.appearance.uiFontZhKai') },
    { value: 'custom', label: t('settingsPanel.appearance.uiFontCustom') },
  ];

  const fontSizeOptions: SelectOption[] = FONT_SCALE_STEPS.map((step) => ({
    value: String(step),
    label: t(FONT_SCALE_LABEL_KEYS[step] ?? 'settingsPanel.appearance.fontSizeDefault'),
  }));

  const codeFontOptions: SelectOption[] = [
    { value: 'default', label: t('settingsPanel.appearance.codeFontDefault') },
    { value: 'jetbrains-fira', label: t('settingsPanel.appearance.codeFontJetbrainsFira') },
    { value: 'cascadia-code', label: t('settingsPanel.appearance.codeFontCascadia') },
    { value: 'custom', label: t('settingsPanel.appearance.codeFontCustom') },
  ];

  const highlightPresetOptions: SelectOption[] = [
    { value: 'blue', label: t('settingsPanel.appearance.highlightBlue') },
    { value: 'green', label: t('settingsPanel.appearance.highlightGreen') },
    { value: 'orange', label: t('settingsPanel.appearance.highlightOrange') },
    { value: 'purple', label: t('settingsPanel.appearance.highlightPurple') },
    { value: 'red', label: t('settingsPanel.appearance.highlightRed') },
    { value: 'dark', label: t('settingsPanel.appearance.highlightDark') },
    { value: 'custom', label: t('settingsPanel.appearance.highlightCustom') },
  ];

  const currentHighlightPreset = detectHighlightPreset(draft.selectionBg, draft.selectionFg);

  return (
    <>
      <SettingRow
        title={t('settingsPanel.appearance.uiFont')}
        description={t('settingsPanel.appearance.uiFontDescription')}
        subSettings={
          draft.uiFontPreset === 'custom' ? (
            <div className="appearance-panel__custom">
              <Input
                value={uiFontCustomDraft ?? draft.uiFontCustom}
                placeholder={t('settingsPanel.appearance.customFontPlaceholder')}
                onChange={(value) => setUiFontCustomDraft(value)}
                onBlur={commitUiFontCustom}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') commitUiFontCustom();
                }}
                disabled={disabled}
                data-testid="appearance-ui-font-custom-input"
              />
              <p className="appearance-panel__custom-hint">{t('settingsPanel.appearance.customFontHint')}</p>
            </div>
          ) : null
        }
      >
        <Select
          value={draft.uiFontPreset}
          options={uiFontOptions}
          onChange={(value) => setDraft((prev) => ({ ...prev, uiFontPreset: value }))}
          disabled={disabled}
          data-testid="appearance-ui-font-select"
        />
      </SettingRow>

      <SettingRow
        title={t('settingsPanel.appearance.fontSize')}
        description={t('settingsPanel.appearance.fontSizeDescription')}
      >
        <Select
          value={String(nearestFontScaleStep(draft.fontScale))}
          options={fontSizeOptions}
          onChange={(value) => setDraft((prev) => ({ ...prev, fontScale: Number(value) }))}
          disabled={disabled}
          data-testid="appearance-font-size-select"
        />
      </SettingRow>

      <SettingRow
        title={t('settingsPanel.appearance.marketplaceTranslation')}
        description={t('settingsPanel.appearance.marketplaceTranslationDescription')}
      >
        <Select
          value={draft.marketplaceTranslation}
          options={[
            { value: 'manual', label: t('settingsPanel.appearance.marketplaceTranslationManual') },
            { value: 'auto', label: t('settingsPanel.appearance.marketplaceTranslationAuto') },
            { value: 'off', label: t('settingsPanel.appearance.marketplaceTranslationOff') },
          ]}
          onChange={(value) =>
            setDraft((prev) => ({
              ...prev,
              marketplaceTranslation: normalizeMarketplaceTranslation(value, prev.marketplaceTranslation),
            }))
          }
          disabled={disabled}
          data-testid="appearance-marketplace-translation-select"
        />
      </SettingRow>

      <SettingRow
        title={t('settingsPanel.appearance.marketplaceTranslationModel')}
        description={t('settingsPanel.appearance.marketplaceTranslationModelDescription')}
      >
        <Select
          value={draft.marketplaceTranslationModel}
          options={translatorModelOptions}
          onChange={(value) =>
            setDraft((prev) => ({ ...prev, marketplaceTranslationModel: value }))
          }
          disabled={disabled}
          data-testid="appearance-marketplace-translation-model-select"
        />
      </SettingRow>

      <SettingRow
        title={t('settingsPanel.appearance.codeFont')}
        description={t('settingsPanel.appearance.codeFontDescription')}
        subSettings={
          draft.codeFontPreset === 'custom' ? (
            <div className="appearance-panel__custom">
              <Input
                value={codeFontCustomDraft ?? draft.codeFontCustom}
                placeholder={t('settingsPanel.appearance.customFontPlaceholder')}
                onChange={(value) => setCodeFontCustomDraft(value)}
                onBlur={commitCodeFontCustom}
                onKeyDown={(event) => {
                  if (event.key === 'Enter') commitCodeFontCustom();
                }}
                disabled={disabled}
                data-testid="appearance-code-font-custom-input"
              />
              <p className="appearance-panel__custom-hint">{t('settingsPanel.appearance.customFontHint')}</p>
            </div>
          ) : null
        }
      >
        <Select
          value={draft.codeFontPreset}
          options={codeFontOptions}
          onChange={(value) => setDraft((prev) => ({ ...prev, codeFontPreset: value }))}
          disabled={disabled}
          data-testid="appearance-code-font-select"
        />
      </SettingRow>

      <SettingRow
        title={t('settingsPanel.appearance.highlightColor')}
        description={t('settingsPanel.appearance.highlightColorDescription')}
        subSettings={
          currentHighlightPreset === 'custom' ? (
            <div className="appearance-panel__custom">
              <div className="appearance-panel__color-row">
                <label className="appearance-panel__color-label">
                  {t('settingsPanel.appearance.highlightBg')}
                  <input
                    type="color"
                    value={draft.selectionBg || '#2563eb'}
                    onChange={(e) => setDraft((prev) => ({ ...prev, selectionBg: e.target.value }))}
                    disabled={disabled}
                    className="appearance-panel__color-picker"
                    data-testid="appearance-highlight-bg-picker"
                  />
                </label>
                <label className="appearance-panel__color-label">
                  {t('settingsPanel.appearance.highlightFg')}
                  <input
                    type="color"
                    value={draft.selectionFg || '#ffffff'}
                    onChange={(e) => setDraft((prev) => ({ ...prev, selectionFg: e.target.value }))}
                    disabled={disabled}
                    className="appearance-panel__color-picker"
                    data-testid="appearance-highlight-fg-picker"
                  />
                </label>
              </div>
            </div>
          ) : null
        }
      >
        <Select
          value={currentHighlightPreset}
          options={highlightPresetOptions}
          onChange={(value) => {
            const preset = HIGHLIGHT_PRESETS.find((p) => p.value === value);
            if (preset) {
              setDraft((prev) => ({ ...prev, selectionBg: preset.bg || prev.selectionBg, selectionFg: preset.fg || prev.selectionFg }));
            }
          }}
          disabled={disabled}
          data-testid="appearance-highlight-preset-select"
        />
      </SettingRow>

      <div className="appearance-panel__preview" data-testid="appearance-preview">
        <span className="appearance-panel__preview-label">{t('settingsPanel.appearance.preview')}</span>
        <p className="appearance-panel__preview-body">{t('settingsPanel.appearance.previewBody')}</p>
        <code className="appearance-panel__preview-code">{t('settingsPanel.appearance.previewCodeSample')}</code>
      </div>

      <div className="appearance-panel__actions">
        <Button
          onClick={handleApply}
          disabled={disabled || !hasChanges}
          variant={hasChanges ? 'primary' : 'secondary'}
          data-testid="appearance-apply-button"
        >
          {t('settingsPanel.appearance.applyButton')}
        </Button>
        <Button onClick={handleReset} disabled={disabled} data-testid="appearance-reset-button">
          {t('settingsPanel.appearance.resetButton')}
        </Button>
      </div>
    </>
  );
}

/** 字号选择框显示值：把历史保存的非标准档位吸附到最近的可选档位。 */
function nearestFontScaleStep(scale: number): number {
  let nearest: (typeof FONT_SCALE_STEPS)[number] = FONT_SCALE_STEPS[0];
  for (const step of FONT_SCALE_STEPS) {
    if (Math.abs(step - scale) < Math.abs(nearest - scale)) nearest = step;
  }
  return nearest;
}
