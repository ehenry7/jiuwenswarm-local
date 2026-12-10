# Remote Targets Panel (`remote-ops.ui`)

A system plugin for the **Agentserver** domain. It adds a *Remote targets* section to
**Settings → General** that lists every host recorded by the `remote_ops` behaviour
plugin, lets you switch the current session's binding, and forget a target.

The two packages are independent: this one never opens a connection and never touches
the agent loop. They share one file on disk, `remote_targets.json`.

## What it shows

| Element | Source |
| --- | --- |
| Target name and `user@host:port` | `targets` map of the inventory document |
| Root, mode, discovery channel | same record |
| `bound` / `observed` badge | `bindings` map, `status` field |
| *Use in this session* | writes `bindings[session] = key` |
| *Forget* | removes the record and every binding to it |
| *Refresh* | re-reads the document and re-renders |

## Where the state lives

The plugin reads the same document as `remote_ops`:

1. `$JIUWENSWARM_REMOTE_OPS_DIR/remote_targets.json` when the variable is set,
2. `<agent workspace>/.remote_ops/remote_targets.json`,
3. `~/.jiuwenswarm-data/agent/workspace/.remote_ops/remote_targets.json`.

The document is edited atomically (temp file + `os.replace`) because the behaviour
plugin may write it at the same moment.

## Install

```text
/extension install <path to remote-ops.ui-0.1.0.zip>
/extension query remote-ops.ui
```

Maintenance commands:

```text
/extension query remote-ops.ui
/extension reload remote-ops.ui
/extension uninstall remote-ops.ui
```

## Limits

- The panel is read/write for the inventory only. Connecting to a new host is
  `remote_connect` in the conversation.
- Application-scope slots carry no chat id, so the "current binding" comes from the
  host's session context; when that context is absent the panel renders read-only.
- A remote file browser is **not** included. The built-in explorer shows the local
  workspace, which is empty by design in `remote_only` mode.
