import { useEffect, useMemo, useState } from 'react';
import { useTranslation } from 'react-i18next';
import { FormDialog } from '../../../../components/form';
import { Button, Input, Tag } from '../../../../components/ui';
import type { ModelEntry } from '../../../../types';
import { useSettingsServices } from '../../services/SettingsServicesProvider';
import {
  buildRemoteModelEntry,
  buildRemoteModelPlans,
  findRemoteDisplayNameConflict,
  type RemoteNameConflict,
} from './remoteModelInstall';
import './InstallModelsDialog.css';

const REMOTE_LIST_TIMEOUT_MS = 30_000;

type InstallProgress = { installed: number; total: number };

/** Conflict reason -> existing i18n message shared with the edit dialog. */
const REMOTE_NAME_ERROR_KEYS: Record<RemoteNameConflict, string> = {
  empty: 'settingsPanel.models.validation.aliasRequired',
  tooLong: 'config.modelList.aliasTooLong',
  duplicate: 'settingsPanel.models.validation.aliasConflict',
};

/** selectable model id -> checked state is kept as a plain Set of ids. */
function toggleSelection(current: ReadonlySet<string>, modelId: string, checked: boolean): ReadonlySet<string> {
  const next = new Set(current);
  if (checked) next.add(modelId);
  else next.delete(modelId);
  return next;
}

export function InstallModelsDialog({
  open,
  models,
  onClose,
  onInstall,
}: {
  open: boolean;
  models: ModelEntry[];
  onClose: () => void;
  onInstall: (entries: ModelEntry[], onProgress: (installed: number, total: number) => void) => Promise<void>;
}) {
  const { t } = useTranslation();
  const { isConnected, request } = useSettingsServices();
  const [apiBase, setApiBase] = useState('');
  const [apiKey, setApiKey] = useState('');
  /** Raw endpoint answer; plans are re-derived so a partial install flips rows to installed. */
  const [remoteModelIds, setRemoteModelIds] = useState<string[]>([]);
  const [selected, setSelected] = useState<ReadonlySet<string>>(new Set());
  /** Editable display name per model id; seeds come from the uniquified plans. */
  const [nameDrafts, setNameDrafts] = useState<Record<string, string>>({});
  const [fetching, setFetching] = useState(false);
  const [fetchError, setFetchError] = useState('');
  const [installing, setInstalling] = useState(false);
  const [installError, setInstallError] = useState('');
  const [progress, setProgress] = useState<InstallProgress | null>(null);

  useEffect(() => {
    if (!open) return;
    setApiBase('');
    setApiKey('');
    setRemoteModelIds([]);
    setSelected(new Set());
    setNameDrafts({});
    setFetchError('');
    setInstallError('');
    setProgress(null);
  }, [open]);

  const baseInvalid = Boolean(apiBase.trim()) && !/^https?:\/\//i.test(apiBase.trim());
  const plans = useMemo(
    () => buildRemoteModelPlans(remoteModelIds, models, apiBase.trim()),
    [apiBase, models, remoteModelIds],
  );
  const selectedCount = useMemo(
    () => plans.filter((plan) => !plan.alreadyInstalled && selected.has(plan.modelId)).length,
    [plans, selected],
  );
  const installedCount = useMemo(() => plans.filter((plan) => plan.alreadyInstalled).length, [plans]);

  // Seed drafts for newly discovered rows only, so user renames survive a
  // re-search and the post-failure plan recompute.
  useEffect(() => {
    setNameDrafts((current) => {
      let changed = false;
      const next = { ...current };
      for (const plan of plans) {
        if (next[plan.modelId] === undefined) {
          next[plan.modelId] = plan.displayName;
          changed = true;
        }
      }
      return changed ? next : current;
    });
  }, [plans]);

  const selectedNameDrafts = useMemo(() => {
    const map = new Map<string, string>();
    for (const plan of plans) {
      if (!plan.alreadyInstalled && selected.has(plan.modelId)) {
        map.set(plan.modelId, nameDrafts[plan.modelId] ?? plan.displayName);
      }
    }
    return map;
  }, [nameDrafts, plans, selected]);

  const nameConflicts = useMemo(() => {
    const errors: Record<string, RemoteNameConflict | null> = {};
    for (const plan of plans) {
      if (plan.alreadyInstalled) {
        errors[plan.modelId] = null;
        continue;
      }
      const others = new Map(selectedNameDrafts);
      others.delete(plan.modelId);
      errors[plan.modelId] = findRemoteDisplayNameConflict(
        nameDrafts[plan.modelId] ?? plan.displayName,
        plan.modelId,
        others,
        models,
      );
    }
    return errors;
  }, [models, nameDrafts, plans, selectedNameDrafts]);

  const hasNameConflicts = useMemo(
    () =>
      plans.some(
        (plan) => !plan.alreadyInstalled && selected.has(plan.modelId) && nameConflicts[plan.modelId] !== null,
      ),
    [nameConflicts, plans, selected],
  );

  const searchRemoteModels = async () => {
    const trimmedBase = apiBase.trim();
    if (!trimmedBase || !/^https?:\/\//i.test(trimmedBase) || fetching || installing) return;
    setFetching(true);
    setFetchError('');
    setInstallError('');
    try {
      const result = await request<{ models?: unknown }>(
        'models.remote_list',
        { api_base: trimmedBase, api_key: apiKey.trim() },
        { timeoutMs: REMOTE_LIST_TIMEOUT_MS },
      );
      const modelIds = Array.isArray(result.models)
        ? result.models.filter((modelId): modelId is string => typeof modelId === 'string')
        : [];
      if (modelIds.length === 0) throw new Error(t('settingsPanel.models.remoteModelsEmpty'));
      const nextPlans = buildRemoteModelPlans(modelIds, models, trimmedBase);
      setRemoteModelIds(modelIds);
      setSelected(new Set(nextPlans.filter((plan) => !plan.alreadyInstalled).map((plan) => plan.modelId)));
      setProgress(null);
    } catch (error) {
      setRemoteModelIds([]);
      setSelected(new Set());
      setFetchError(error instanceof Error ? error.message : t('settingsPanel.models.remoteModelsFetchFailed'));
    } finally {
      setFetching(false);
    }
  };

  const installSelected = async () => {
    const entries = plans
      .filter((plan) => !plan.alreadyInstalled && selected.has(plan.modelId))
      .map((plan) => ({
        ...buildRemoteModelEntry(plan, apiBase, apiKey),
        alias: (nameDrafts[plan.modelId] ?? plan.displayName).trim(),
      }));
    if (entries.length === 0 || installing) return;
    setInstalling(true);
    setInstallError('');
    try {
      await onInstall(entries, (installed, total) => setProgress({ installed, total }));
      onClose();
    } catch (error) {
      setInstallError(error instanceof Error ? error.message : t('settingsPanel.feedback.saveFailed'));
    } finally {
      setInstalling(false);
    }
  };

  const installFailedAfterCount = installError && progress ? progress.installed : null;

  return (
    <FormDialog
      open={open}
      title={t('settingsPanel.models.installAllModelsTitle')}
      description={t('settingsPanel.models.installAllModelsDescription')}
      submitting={installing}
      confirmLoading={installing}
      confirmDisabled={!isConnected || installing || fetching || selectedCount === 0 || hasNameConflicts}
      confirmLabel={
        progress && installing
          ? t('settingsPanel.models.installAllModelsProgress', progress)
          : t(selectedCount === 1 ? 'settingsPanel.models.installAllModelsConfirmOne' : 'settingsPanel.models.installAllModelsConfirm', { count: selectedCount })
      }
      cancelLabel={t('common.cancel')}
      dialogClassName="settings-install-models-dialog"
      testIdPrefix="settings-install-models-dialog"
      onConfirm={() => void installSelected()}
      onCancel={onClose}
    >
      <div className="settings-install-models">
        <div className="settings-install-models__connection">
          <label className="settings-install-models__field">
            <span className="settings-install-models__label">{t('settingsPanel.fields.api_base.title')}</span>
            <Input
              value={apiBase}
              onChange={(next) => {
                setApiBase(next);
                setRemoteModelIds([]);
                setSelected(new Set());
                setFetchError('');
              }}
              disabled={fetching || installing}
              invalid={baseInvalid}
              placeholder={t('settingsPanel.fields.api_base.placeholder')}
              data-testid="settings-install-models-base-input"
            />
          </label>
          <label className="settings-install-models__field">
            <span className="settings-install-models__label">{t('settingsPanel.models.apiKeyLabel')}</span>
            <Input
              type="password"
              value={apiKey}
              onChange={(next) => {
                setApiKey(next);
                setRemoteModelIds([]);
                setSelected(new Set());
                setFetchError('');
              }}
              disabled={fetching || installing}
              passwordVisibilityLabels={{
                show: t('settingsPanel.common.showValue'),
                hide: t('settingsPanel.common.hideValue'),
              }}
              placeholder={t('settingsPanel.fields.api_key.placeholder')}
              data-testid="settings-install-models-key-input"
            />
          </label>
          <Button
            disabled={!isConnected || fetching || installing || !apiBase.trim() || baseInvalid}
            loading={fetching}
            onClick={() => void searchRemoteModels()}
            data-testid="settings-install-models-search-btn"
          >
            {fetching ? t('settingsPanel.models.remoteModelsSearching') : t('settingsPanel.models.remoteModelsSearch')}
          </Button>
        </div>
        {fetchError ? (
          <div className="settings-install-models__error" role="alert" data-testid="settings-install-models-fetch-error">
            {fetchError}
          </div>
        ) : null}
        {plans.length > 0 ? (
          <div className="settings-install-models__results" data-testid="settings-install-models-results">
            <div className="settings-install-models__summary" data-testid="settings-install-models-summary">
              <span>
                {t('settingsPanel.models.remoteModelsSummary', {
                  count: selectedCount,
                  total: plans.length,
                })}
              </span>
              {installedCount > 0 ? (
                <Tag variant="neutral" data-testid="settings-install-models-installed-tag">
                  {t('settingsPanel.models.remoteModelsInstalledCount', { count: installedCount })}
                </Tag>
              ) : null}
            </div>
            <ul className="settings-install-models__list" data-testid="settings-install-models-list">
              {plans.map((plan) => {
                const conflict = nameConflicts[plan.modelId];
                return (
                  <li
                    className="settings-install-models__item"
                    key={plan.modelId}
                    data-testid="settings-install-models-item"
                    data-variant={plan.modelId}
                  >
                    <div className="settings-install-models__item-row">
                      <input
                        type="checkbox"
                        checked={selected.has(plan.modelId)}
                        disabled={plan.alreadyInstalled || installing}
                        onChange={(event) =>
                          setSelected((current) => toggleSelection(current, plan.modelId, event.target.checked))
                        }
                        data-testid="settings-install-models-item-checkbox"
                        data-variant={plan.modelId}
                      />
                      {plan.alreadyInstalled ? (
                        <span
                          className="settings-install-models__item-model-id"
                          title={plan.modelId}
                        >
                          {plan.modelId}
                        </span>
                      ) : (
                        <div className="settings-install-models__item-fields">
                          <Input
                            size="small"
                            value={nameDrafts[plan.modelId] ?? plan.displayName}
                            onChange={(next) =>
                              setNameDrafts((current) => ({ ...current, [plan.modelId]: next }))
                            }
                            disabled={installing}
                            invalid={Boolean(conflict)}
                            aria-label={t('settingsPanel.models.customName')}
                            data-testid="settings-install-models-item-name-input"
                            data-variant={plan.modelId}
                          />
                          <span
                            className="settings-install-models__item-model-id"
                            title={plan.modelId}
                          >
                            {plan.modelId}
                          </span>
                        </div>
                      )}
                      {plan.alreadyInstalled ? (
                        <Tag variant="neutral" data-testid="settings-install-models-item-installed" data-variant={plan.modelId}>
                          {t('settingsPanel.models.remoteModelInstalled')}
                        </Tag>
                      ) : null}
                    </div>
                    {!plan.alreadyInstalled && conflict && selected.has(plan.modelId) ? (
                      <span
                        className="settings-install-models__item-error"
                        data-testid="settings-install-models-item-name-error"
                        data-variant={plan.modelId}
                      >
                        {t(REMOTE_NAME_ERROR_KEYS[conflict])}
                      </span>
                    ) : null}
                  </li>
                );
              })}
            </ul>
          </div>
        ) : null}
        {installError ? (
          <div className="settings-install-models__error" role="alert" data-testid="settings-install-models-error">
            {installFailedAfterCount !== null
              ? t('settingsPanel.models.installAllModelsPartialError', {
                  installed: installFailedAfterCount,
                  total: progress?.total ?? 0,
                  detail: installError,
                })
              : installError}
          </div>
        ) : null}
      </div>
    </FormDialog>
  );
}
