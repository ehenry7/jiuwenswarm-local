# Capability choices

Decisions recorded while building this system plugin, so a later version can reuse
them instead of re-deriving them.

| Question | Choice | Evidence |
| --- | --- | --- |
| Runtime domain | `agentserver` | The Settings tree and the `application.settings` slot live in `jiuwenswarm/extensions_v2/webui/` and the frontend under `jiuwenswarm/channels/web/frontend`. |
| Existing events | `ui.ready`, `ui.click` | `WebUIEvent` in `jiuwenswarm/extensions_v2/webui/constants.py`; both are in `UPSTREAM_EVENTS`. |
| Ops used | `ops.ui.render`, `ops.package_metadata`, `ops.session_context` | Namespaces are resolved dynamically by `EventHandlerOps.__getattr__`; only those three are used. |
| UI slot | `application.settings`, section under the native `general` menu | `SLOT_SPECS` allows the slot with an `application` extra scope; `general` is a native module id in `features/settings/modules/general/definition.ts`. |
| Contribution kinds | one `section` plus one `item` (`webui-tree`) | `parse_settings` in `webui/settings.py` requires `location.menu` for a section and `location.menu` + `location.section` for an item. |
| Instance scope | `application`, instance key `remote-targets` | The panel is per browser connection, not per chat; `max_instances` is not set for this slot. |
| Business trigger | opening Settings (slot mount) or pressing a button | No new platform event is registered. |
| State contract | `remote_targets.json` (`targets`, `bindings`) | Written by `remote_ops/core/inventory.py`; read and edited here with atomic writes. |
| Acceptance | unit tests on store, tree validity (`validate_root`) and handler receipts, then the panel in a live Settings page | `validate_root` enforces the component/prop/event rules the browser applies. |
