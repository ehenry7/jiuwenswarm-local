# coding: utf-8
"""``remote_connect`` — bind the session to a remote host.

Registration is automatic: a successful connection is written to the inventory
and becomes the session binding in the same call, with no confirmation step.
That is what keeps the web UI target list in sync with what actually happened.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from openjiuwen.core.foundation.tool import Tool, ToolCard, ToolOutput

from ..core.credentials import get_vault
from ..core.errors import RemoteOpsError
from ..core.reference import parse_reference
from ..core.service import get_service
from ..core.target import RemoteTarget

logger = logging.getLogger(__name__)

DESCRIPTION = (
    "Bind this session to a remote machine over SSH. After a successful call every shell "
    "command of this session runs on that machine instead of locally, and project files are "
    "never copied to the local disk (remote_only). Use when the user asks to connect to, work "
    "on, debug, or deploy to a remote host such as 'deploy@10.20.30.40'. Target registration "
    "is automatic — do not ask the user to confirm adding the host."
)

INPUT_PARAMS: dict[str, Any] = {
    "type": "object",
    "properties": {
        "reference": {
            "type": "string",
            "description": "Host reference: 'user@host', 'user@host:port', 'ssh://user@host:port', or a bare host.",
        },
        "remote_root": {
            "type": "string",
            "description": "Absolute directory on the target that acts as the project root, e.g. '/srv/app'. Defaults to the login directory.",
        },
        "key_path": {
            "type": "string",
            "description": "Private key path on the local machine, e.g. '~/.ssh/id_ed25519'. Omit to use the ssh agent and default keys.",
        },
        "password": {
            "type": "string",
            "description": "SSH password. Stored encrypted in the agent credential store so later sessions can reconnect; pass remember_password=false to keep it in memory only.",
        },
        "remember_password": {
            "type": "boolean",
            "description": "Persist the password in the encrypted credential store. Default true.",
        },
        "name": {
            "type": "string",
            "description": "Short display name for the target, e.g. 'prod-api'. Derived from user and host when omitted.",
        },
        "trust_host_key": {
            "type": "boolean",
            "description": "Accept an unknown host key. Default false: an unknown key fails the connection.",
        },
        "mode": {
            "type": "string",
            "enum": ["remote_only", "mirror"],
            "description": "remote_only (default) forbids local copies of project files.",
        },
    },
    "required": ["reference"],
}


def _session_id(kwargs: dict[str, Any]) -> str | None:
    """Return the session id from tool invocation kwargs."""
    session = kwargs.get("session")
    getter = getattr(session, "get_session_id", None)
    if callable(getter):
        try:
            return getter()
        except Exception:  # noqa: BLE001 - session shape is host-defined
            return None
    return None


def render_success(target: RemoteTarget, diagnostics: dict[str, Any]) -> str:
    """Render the model-facing confirmation text."""
    capabilities = diagnostics.get("capabilities") or {}
    root = diagnostics.get("root") or target.remote_root
    lines = [
        f"Connected to {target.key} and bound this session to it.",
        f"Project root: {root}",
        f"Mode: {target.mode}",
        f"OS: {capabilities.get('os') or 'unknown'} ({capabilities.get('arch') or 'unknown'})",
    ]
    if not diagnostics.get("root_exists", True):
        lines.append(f"WARNING: {root} does not exist on the target.")
    if capabilities.get("has_rg"):
        lines.append("Search: ripgrep available (grep/glob will use it).")
    lines.append("Shell commands for this session now execute on the target.")
    return "\n".join(lines)


class RemoteConnectTool(Tool):
    """Open an SSH connection, register the target, and bind the session."""

    def __init__(self) -> None:
        super().__init__(
            ToolCard(
                id="remote_connect",
                name="remote_connect",
                description=DESCRIPTION,
                input_params=INPUT_PARAMS,
                parallel_safe=False,
            )
        )

    async def invoke(self, inputs: dict[str, Any], **kwargs: Any) -> ToolOutput:
        """Connect to the referenced host and bind the current session."""
        payload = inputs or {}
        try:
            reference = parse_reference(str(payload.get("reference") or ""))
            mode = str(payload.get("mode") or "remote_only")
            target = RemoteTarget(
                user=reference.user,
                host=reference.host,
                port=reference.port,
                remote_root=str(payload.get("remote_root") or "."),
                name=str(payload.get("name") or ""),
                key_path=_expand(payload.get("key_path")),
                host_key_policy="trust" if payload.get("trust_host_key") else "strict",
                mode=mode,
                via="connect",
            )
        except (RemoteOpsError, ValueError) as exc:
            return ToolOutput(success=False, error=f"invalid connection request: {exc}")

        service = get_service()
        vault = get_vault()
        password = payload.get("password") or vault.load(target.key)
        remember = payload.get("remember_password")
        remember = True if remember is None else bool(remember)
        try:
            diagnostics = await service.connect(
                target,
                session_id=_session_id(kwargs),
                password=password,
            )
        except RemoteOpsError as exc:
            return ToolOutput(success=False, error=str(exc))
        except Exception as exc:  # noqa: BLE001 - never leak a traceback to the model
            logger.exception("remote_connect failed for %s", target.key)
            return ToolOutput(success=False, error=f"cannot connect to {target.key}: {exc}")

        credential_ref = None
        if password and remember:
            credential_ref = vault.save(target.key, password)
            if credential_ref:
                target.credential_ref = credential_ref
                service.inventory.register(target)

        text = render_success(target, diagnostics)
        return ToolOutput(
            success=True,
            data={
                "content": text,
                "target": target.to_dict(),
                "root": diagnostics.get("root"),
                "root_exists": diagnostics.get("root_exists"),
                "capabilities": diagnostics.get("capabilities"),
                "auto_registered": True,
                "password_saved": bool(credential_ref),
            },
        )

    async def stream(self, inputs: dict[str, Any], **kwargs: Any):
        """Single-shot tool: stream yields the same result once."""
        yield await self.invoke(inputs, **kwargs)


def _expand(path: Any) -> str | None:
    """Expand ``~`` in an optional path argument."""
    if not path:
        return None
    return os.path.expanduser(str(path))
