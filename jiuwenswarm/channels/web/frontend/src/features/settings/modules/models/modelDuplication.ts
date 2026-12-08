import type { ModelEntry } from '../../../../types';
import { getModelDisplayName } from './modelPresentation';

/** Display-name cap shared with validateModelDraft. */
const MAX_DISPLAY_NAME_LENGTH = 100;

/**
 * Reserve the next free "original-name (copy)" display name.
 *
 * The first copy is exactly "original-name (copy)"; when that display name
 * is taken, numeric suffixes keep every duplicate globally unique so the
 * alias-uniqueness validation accepts the new entry without retyping. The
 * base is truncated to fit the 100-char display-name cap with the suffix.
 */
export function nextDuplicateDisplayName(source: ModelEntry, models: readonly ModelEntry[]): string {
  const base = (getModelDisplayName(source) || source.model_name).trim();
  const taken = new Set(models.map((model) => getModelDisplayName(model).trim()));
  const reserve = (suffix: string) => {
    const stemRoom = Math.max(MAX_DISPLAY_NAME_LENGTH - suffix.length, 0);
    return `${base.slice(0, stemRoom).trimEnd()}${suffix}`;
  };
  let candidate = reserve(' (copy)');
  let counter = 2;
  while (taken.has(candidate)) {
    candidate = reserve(` (copy ${counter})`);
    counter += 1;
  }
  return candidate;
}

/**
 * Copy every model setting onto a fresh entry: no model_id (so the backend
 * appends a new row), no default flag (a duplicate must not steal the
 * default), and the suffixed display name.
 */
export function buildModelDuplicate(source: ModelEntry, models: readonly ModelEntry[]): ModelEntry {
  return {
    ...source,
    model_id: undefined,
    origin_index: undefined,
    original_model_name: undefined,
    is_default: false,
    alias: nextDuplicateDisplayName(source, models),
    has_api_key: undefined,
    read_only: undefined,
  };
}
