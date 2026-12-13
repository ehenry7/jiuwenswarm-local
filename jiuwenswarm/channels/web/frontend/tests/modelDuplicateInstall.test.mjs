import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';

import { buildModelDuplicate, nextDuplicateDisplayName } from '../node_modules/.cache/settings-refactor/modules/models/modelDuplication.js';
import {
  buildRemoteModelEntry,
  buildRemoteModelPlans,
  findRemoteDisplayNameConflict,
} from '../node_modules/.cache/settings-refactor/modules/models/remoteModelInstall.js';

const root = new URL('../', import.meta.url);
const source = (path) => readFileSync(new URL(path, root), 'utf8');
const t = (key, values = {}) => `${key}:${JSON.stringify(values)}`;

function entry(overrides = {}) {
  return {
    model_id: 'mdl_one',
    model_name: 'glm-5.2',
    alias: 'GLM',
    api_base: 'https://api.example.com/v1',
    api_key: 'sk-test',
    model_provider: 'OpenAI',
    reasoning_level: 'low',
    context_window_tokens: 131072,
    max_tokens: 16384,
    timeout: 600,
    temperature: 0.7,
    vendor_key: 'zhipu',
    plan: 'token_plan',
    endpoint_profile: 'zhipu',
    is_default: true,
    origin_index: 3,
    extensions: { kv_cache: { mode: 'none' } },
    ...overrides,
  };
}

test('duplicate display name is exactly "original-name (copy)" and stays unique with numeric suffixes', () => {
  const models = [entry()];
  assert.equal(nextDuplicateDisplayName(models[0], models), 'GLM (copy)');
  const withCopy = [...models, entry({ model_id: 'mdl_two', alias: 'GLM (copy)' })];
  assert.equal(nextDuplicateDisplayName(models[0], withCopy), 'GLM (copy 2)');
  const withCopy2 = [
    ...withCopy,
    entry({ model_id: 'mdl_three', alias: 'GLM (copy 2)' }),
  ];
  assert.equal(nextDuplicateDisplayName(models[0], withCopy2), 'GLM (copy 3)');
});

test('duplicate display name falls back to the model name and keeps the 100-char cap', () => {
  const unnamed = entry({ alias: '' });
  assert.equal(nextDuplicateDisplayName(unnamed, [unnamed]), 'glm-5.2 (copy)');
  const longName = 'x'.repeat(120);
  const longModel = entry({ alias: longName });
  const duplicate = nextDuplicateDisplayName(longModel, [longModel]);
  assert.equal(duplicate.length, 100);
  assert.ok(duplicate.endsWith('(copy)'));
  assert.ok(duplicate.startsWith('xxx'));
});

test('duplicate copies every setting onto a fresh non-default identity', () => {
  const models = [entry()];
  const copy = buildModelDuplicate(models[0], models);
  assert.equal(copy.model_id, undefined);
  assert.equal(copy.origin_index, undefined);
  assert.equal(copy.is_default, false);
  assert.equal(copy.alias, 'GLM (copy)');
  assert.equal(copy.model_name, 'glm-5.2');
  assert.equal(copy.api_base, 'https://api.example.com/v1');
  assert.equal(copy.api_key, 'sk-test');
  assert.equal(copy.model_provider, 'OpenAI');
  assert.equal(copy.reasoning_level, 'low');
  assert.equal(copy.context_window_tokens, 131072);
  assert.equal(copy.max_tokens, 16384);
  assert.equal(copy.timeout, 600);
  assert.equal(copy.temperature, 0.7);
  assert.equal(copy.vendor_key, 'zhipu');
  assert.equal(copy.plan, 'token_plan');
  assert.equal(copy.endpoint_profile, 'zhipu');
  assert.deepEqual(copy.extensions, { kv_cache: { mode: 'none' } });
});

test('remote model plans preserve endpoint order, skip installed pairs, and uniquify display names', () => {
  const apiBase = 'https://gw.example/v1';
  const models = [
    entry({ model_id: 'mdl_one', model_name: 'm-a', alias: 'm-a', api_base: apiBase }),
    entry({ model_id: 'mdl_two', model_name: 'other', alias: 'm-c', api_base: 'https://elsewhere.example/v1' }),
  ];
  const plans = buildRemoteModelPlans(['m-a', 'm-b', 'm-c'], models, apiBase);
  assert.deepEqual(
    plans.map((plan) => [plan.modelId, plan.displayName, plan.alreadyInstalled]),
    [
      ['m-a', 'm-a', true],
      ['m-b', 'm-b', false],
      ['m-c', 'm-c (2)', false],
    ],
  );
});

test('a 100-char taken model name still yields a distinct installable display name', () => {
  const longId = 'y'.repeat(100);
  const models = [entry({ model_id: 'mdl_long', model_name: 'other', alias: longId, api_base: 'https://elsewhere.example/v1' })];
  const plans = buildRemoteModelPlans([longId], models, 'https://gw.example/v1');
  assert.equal(plans.length, 1);
  assert.equal(plans[0].alreadyInstalled, false);
  assert.equal(plans[0].displayName.length, 100);
  assert.ok(plans[0].displayName.endsWith('(2)'));
  assert.notEqual(plans[0].displayName, longId);
});

test('remote model entries are custom OpenAI models on the probed endpoint', () => {
  const entry2 = buildRemoteModelEntry(
    { modelId: 'm-b', displayName: 'm-b', alreadyInstalled: false },
    ' https://gw.example/v1 ',
    ' sk-secret ',
  );
  assert.equal(entry2.model_name, 'm-b');
  assert.equal(entry2.alias, 'm-b');
  assert.equal(entry2.api_base, 'https://gw.example/v1');
  assert.equal(entry2.api_key, 'sk-secret');
  assert.equal(entry2.model_provider, 'OpenAI');
  assert.equal(entry2.is_default, false);
  assert.equal(entry2.reasoning_level, '');
  assert.equal(entry2.context_window_tokens, undefined);
  assert.equal(entry2.max_tokens, undefined);
});

test('edited display names reject empty, oversized, and colliding values but allow renames', () => {
  const catalog = [entry({ model_id: 'mdl_one', model_name: 'other', alias: 'GLM' })];
  const otherSelected = new Map([['m-b', 'renamed-model']]);
  // Empty and oversized are structurally invalid.
  assert.equal(findRemoteDisplayNameConflict('   ', 'm-a', otherSelected, catalog), 'empty');
  assert.equal(findRemoteDisplayNameConflict('x'.repeat(101), 'm-a', otherSelected, catalog), 'tooLong');
  // Colliding with another selected row's edited name flags both.
  assert.equal(findRemoteDisplayNameConflict('renamed-model', 'm-a', otherSelected, catalog), 'duplicate');
  // Colliding with an existing catalog display name is rejected...
  assert.equal(findRemoteDisplayNameConflict('GLM', 'm-a', otherSelected, catalog), 'duplicate');
  // ...but renaming to a fresh unique value passes, and a name equal to its
  // own row's id never self-collides.
  assert.equal(findRemoteDisplayNameConflict('renamed-model', 'm-b', otherSelected, catalog), null);
  assert.equal(findRemoteDisplayNameConflict('m-b', 'm-b', otherSelected, catalog), null);
});

test('duplicate action reuses the models.get detail plus models.upsert path', () => {
  const page = source('src/features/settings/modules/models/ModelsSettings.tsx');
  assert.match(page, /const duplicateModel = async \(model: ModelEntry\) => \{/);
  assert.match(page, /request\('models\.get', \{ model_id: model\.model_id \}\)/);
  assert.match(page, /buildModelDuplicate\(detail, models\)/);
  assert.match(page, /saveQueue\.enqueue\(\s*'model\.duplicate',/);
  assert.match(page, /data-testid="settings-models-card-duplicate-btn"/);
  // A duplicate must not steal the default flag: the copy entry is non-default.
  const duplication = source('src/features/settings/modules/models/modelDuplication.ts');
  assert.match(duplication, /is_default: false/);
  assert.match(duplication, /model_id: undefined/);
});

test('install-all flow searches a remote catalog then adds models one by one', () => {
  const page = source('src/features/settings/modules/models/ModelsSettings.tsx');
  const dialog = source('src/features/settings/modules/models/InstallModelsDialog.tsx');
  assert.match(page, /data-testid="settings-models-install-all-btn"/);
  assert.match(page, /<InstallModelsDialog\b/);
  assert.match(page, /const installModels = async \(/);
  assert.match(page, /for \(const entry of entries\) \{/);
  assert.match(page, /request<ModelResourceResult>\('models\.upsert', \{ model: buildModelResourcePayload\(entry\) \}/);
  assert.match(page, /onProgress\?\.\(installed, total\)/);
  assert.doesNotMatch(page, /Promise\.all\(\[\s*'models\.upsert/);
  assert.doesNotMatch(dialog, /Promise\.all/);
  assert.match(dialog, /'models\.remote_list'/);
  assert.match(dialog, /buildRemoteModelPlans\(modelIds, models, trimmedBase\)/);
  assert.match(dialog, /buildRemoteModelEntry\(plan, apiBase, apiKey\)/);
  assert.match(dialog, /testIdPrefix="settings-install-models-dialog"/);
  assert.match(dialog, /data-testid="settings-install-models-base-input"/);
  assert.match(dialog, /data-testid="settings-install-models-key-input"/);
  assert.match(dialog, /data-testid="settings-install-models-search-btn"/);
  assert.match(dialog, /data-testid="settings-install-models-list"/);
  assert.match(dialog, /data-testid="settings-install-models-item-checkbox"/);
  assert.match(dialog, /type="password"/);
  // Discovered models expose an editable display name per row, validated
  // against the other selected rows and the catalog, and the entry is saved
  // with the edited (trimmed) name.
  assert.match(dialog, /data-testid="settings-install-models-item-name-input"/);
  assert.match(dialog, /data-testid="settings-install-models-item-name-error"/);
  assert.match(dialog, /const \[nameDrafts, setNameDrafts\] = useState<Record<string, string>>\(\{\}\)/);
  assert.match(dialog, /findRemoteDisplayNameConflict\(/);
  assert.match(dialog, /hasNameConflicts/);
  assert.match(dialog, /selectedCount === 0 \|\| hasNameConflicts/);
  assert.match(dialog, /alias: \(nameDrafts\[plan\.modelId\] \?\? plan\.displayName\)\.trim\(\)/);
  assert.match(dialog, /aria-label=\{t\('settingsPanel\.models\.customName'\)\}/);
});

test('remote catalog RPC is served by the model-setup web plugin and never leaks credentials', () => {
  const extension = source('../../../../jiuwenswarm/extensions/model_setup/extension.py');
  const yaml = source('../../../../jiuwenswarm/extensions/model_setup/extension.yaml');
  const catalog = source('../../../../jiuwenswarm/common/config_panel/remote_model_catalog.py');
  assert.match(extension, /channel\.register_method\(\s*"models\.remote_list"/);
  assert.match(extension, /local_only=True/);
  assert.match(extension, /asyncio\.to_thread\(fetch_remote_models_sync/);
  assert.match(yaml, /package_type: application/);
  assert.match(catalog, /Bearer \{key\}/);
  assert.match(catalog, /MAX_REMOTE_MODEL_IDS = 500/);
  assert.match(catalog, /f"\{base\}\/v1\/models"/);
  // Error paths must not echo the API key or the endpoint.
  assert.doesNotMatch(catalog, /api_key in|api_key\}/);
  assert.match(catalog, /check the API key/);
});

test('both locales ship the duplicate and install-all copy', () => {
  const en = source('src/i18n/locales/en.json');
  const zh = source('src/i18n/locales/zh.json');
  // The launcher button is called "Add Multiple Models..." per product naming.
  assert.match(en, /"installAllModels": "Add Multiple Models\.\.\.",/);
  assert.match(en, /"installAllModelsTitle": "Add Multiple Models",/);
  assert.match(zh, /"installAllModels": "[^"]*\.\.\.",/);
  for (const localeFile of [en, zh]) {
    assert.match(localeFile, /"remoteModelsSearch":/);
    assert.match(localeFile, /"installAllModelsConfirm":/);
    assert.match(localeFile, /"duplicateModelAction":/);
    assert.match(localeFile, /"duplicatedModel":/);
    assert.match(localeFile, /"installAllModelsPartialError":/);
  }
});

test('the duplicate action icon is registered in the settings action set', () => {
  const icons = source('src/assets/settings/index.ts');
  const svg = source('src/assets/settings/actions/duplicate.svg');
  assert.match(icons, /import DuplicateIcon from '\.\/actions\/duplicate\.svg\?react';/);
  assert.match(icons, /duplicate: DuplicateIcon,/);
  assert.match(svg, /stroke="currentColor"/);
  assert.match(svg, /viewBox="0 0 16 16"/);
});
