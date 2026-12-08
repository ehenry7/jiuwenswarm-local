import type { ModelEntry } from '../../../../types';
import { getModelDisplayName } from './modelPresentation';

/**
 * Plan rows for the "install all models" flow: every model a custom
 * OpenAI-compatible endpoint exposes, with the display name each new
 * entry will carry and whether the endpoint/model pair already exists.
 */
export type RemoteModelPlan = {
  /** Model ID exactly as the endpoint reported it; also the saved model_name. */
  modelId: string;
  /** Unique display name for the new entry (the model ID when free). */
  displayName: string;
  /** True when the same endpoint already lists this model: nothing to install. */
  alreadyInstalled: boolean;
};

/** Display-name cap shared with validateModelDraft. */
const MAX_DISPLAY_NAME_LENGTH = 100;

function trimDisplayName(value: string): string {
  const trimmed = value.trim();
  return trimmed.length <= MAX_DISPLAY_NAME_LENGTH ? trimmed : trimmed.slice(0, MAX_DISPLAY_NAME_LENGTH);
}

/**
 * Build one plan row per remote model, deduplicating display names against
 * the editable catalog and skipping endpoint/model pairs that are already
 * installed. Server order is preserved.
 */
export function buildRemoteModelPlans(
  modelIds: readonly string[],
  models: readonly ModelEntry[],
  apiBase: string,
): RemoteModelPlan[] {
  const normalizedBase = apiBase.trim();
  const installedPairs = new Set(
    models.map((model) => `${model.model_name.trim()}\u0000${model.api_base.trim()}`),
  );
  const takenNames = new Set(models.map((model) => getModelDisplayName(model).trim()));
  const plans: RemoteModelPlan[] = [];
  const usedNames = new Set<string>();
  for (const rawId of modelIds) {
    const modelId = rawId.trim();
    if (!modelId) continue;
    const alreadyInstalled = installedPairs.has(`${modelId}\u0000${normalizedBase}`);
    // The numeric suffix is reserved inside the cap so a 100-char model ID
    // still yields a distinct display name on collision. Installed rows are
    // not installable, so their name is shown as reported by the endpoint.
    const stem = trimDisplayName(modelId);
    let displayName = stem;
    if (!alreadyInstalled) {
      let counter = 2;
      while (takenNames.has(displayName) || usedNames.has(displayName)) {
        const suffix = ` (${counter})`;
        const stemRoom = Math.max(MAX_DISPLAY_NAME_LENGTH - suffix.length, 0);
        displayName = `${stem.slice(0, stemRoom).trimEnd()}${suffix}`;
        counter += 1;
      }
      usedNames.add(displayName);
    }
    plans.push({ modelId, displayName, alreadyInstalled });
  }
  return plans;
}

/**
 * The entry saved per installed model: a custom OpenAI-protocol model on
 * the probed endpoint with the fetched API key, mirroring the fields the
 * custom-vendor branch of ModelDialog produces.
 */
export function buildRemoteModelEntry(plan: RemoteModelPlan, apiBase: string, apiKey: string): ModelEntry {
  return {
    alias: plan.displayName,
    model_name: plan.modelId,
    api_base: apiBase.trim(),
    api_key: apiKey.trim(),
    model_provider: 'OpenAI',
    reasoning_level: '',
    is_default: false,
  };
}

/** Why an edited display name cannot be used for a new entry. */
export type RemoteNameConflict = 'empty' | 'tooLong' | 'duplicate';

/**
 * Validate one edited display name against the rows that will actually be
 * installed and the editable catalog. `otherSelectedNames` carries the draft
 * names of the other selected rows (model id -> name) so two rows edited to
 * the same name both flag as duplicates, while a name edited back to its own
 * row's value never self-collides.
 */
export function findRemoteDisplayNameConflict(
  value: string,
  modelId: string,
  otherSelectedNames: ReadonlyMap<string, string>,
  models: readonly ModelEntry[],
): RemoteNameConflict | null {
  const trimmed = value.trim();
  if (!trimmed) return 'empty';
  if (trimmed.length > MAX_DISPLAY_NAME_LENGTH) return 'tooLong';
  for (const [otherId, otherName] of otherSelectedNames) {
    if (otherId !== modelId && otherName.trim() === trimmed) return 'duplicate';
  }
  if (models.some((model) => getModelDisplayName(model).trim() === trimmed)) return 'duplicate';
  return null;
}
