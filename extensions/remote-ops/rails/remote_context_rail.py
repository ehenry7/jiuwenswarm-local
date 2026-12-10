# coding: utf-8
"""``RemoteContextRail`` — publish the target's project instructions.

``AgentMdPromptRail`` scans the *local* session directory for ``agent.md`` /
``claude.md``. In remote-only mode there is nothing to find there, so the
project's operating instructions would silently disappear. This rail publishes
the same information from the target instead, under a distinct section name so
both can coexist when the local tree does contain a file. ``AGENTS.md`` (the
convention most target repositories use) is checked as well.
"""

from __future__ import annotations

import logging
import posixpath
from typing import Any

from openjiuwen.core.single_agent.prompts.builder import PromptSection
from openjiuwen.harness.rails.base import DeepAgentRail

from ..core.service import get_service
from ..core.target import RemoteTarget
from .remote_ops_rail import session_id_of

logger = logging.getLogger(__name__)

#: Prompt section name. Deliberately distinct from ``project.instructions``.
SECTION_NAME = "remote.project.instructions"

#: Files checked in order; the first match wins.
CANDIDATES = ("agent.md", "AGENTS.md", "claude.md")

#: Same cap the local rail uses, so prompt budget is unchanged.
MAX_CHARS = 12_000

#: Bytes read from the remote file before truncating to ``MAX_CHARS`` characters.
MAX_BYTES = 64 * 1024


class RemoteContextRail(DeepAgentRail):
    """Inject the remote project's instruction file into the system prompt."""

    def __init__(self) -> None:
        super().__init__()
        self._builder: Any | None = None
        self._installed = False
        self._cache: dict[str, tuple[tuple[str, float, float], str]] = {}

    def init(self, agent: Any) -> None:
        """Cache the agent's prompt builder."""
        self._builder = getattr(agent, "system_prompt_builder", None)

    def uninit(self, agent: Any) -> None:  # noqa: ARG002 - signature fixed by base
        """Remove the section and drop all cached state."""
        self._remove()
        self._builder = None
        self._cache.clear()

    async def before_model_call(self, ctx: Any) -> None:
        """Publish the remote instructions before each model call."""
        if self._builder is None:
            return
        target = self._binding(session_id_of(ctx))
        if target is None:
            self._remove()
            return
        try:
            text = await self._load(target)
        except Exception as exc:  # noqa: BLE001 - prompt enrichment must never break a turn
            logger.debug("remote_ops: cannot read remote instructions: %s", exc)
            return
        if not text:
            self._remove()
            return
        self._publish(text)

    # -- internals --------------------------------------------------------

    @staticmethod
    def _binding(session_id: str | None) -> RemoteTarget | None:
        """Return the session's target, tolerating an unavailable service."""
        try:
            return get_service().binding(session_id)
        except Exception:  # noqa: BLE001 - never break the turn
            return None

    async def _load(self, target: RemoteTarget) -> str | None:
        """Read the first instruction file that exists on the target."""
        transport = get_service().transport_for(target)
        for name in CANDIDATES:
            path = posixpath.join(target.remote_root, name)
            info = await transport.stat(path)
            if info is None or info["is_dir"]:
                continue
            stamp = (path, float(info["size"]), float(info["mtime"]))
            cached = self._cache.get(path)
            if cached is not None and cached[0] == stamp:
                return cached[1]
            data = await transport.read_bytes(path, max_bytes=MAX_BYTES)
            body = data.decode("utf-8", errors="replace")[:MAX_CHARS]
            header = (
                f"Remote project instructions from {path} on {target.key}. "
                "The local working tree is not a copy of this project; read and write through the "
                "file tools, which reach the target."
            )
            value = f"{header}\n\n{body}"
            self._cache[path] = (stamp, value)
            return value
        return None

    def _publish(self, text: str) -> None:
        """Install or replace the prompt section."""
        try:
            self._builder.add_section(
                PromptSection(name=SECTION_NAME, content={"cn": text, "en": text})
            )
            self._installed = True
        except Exception as exc:  # noqa: BLE001 - a prompt failure must stay local
            logger.warning("remote_ops: cannot publish remote instructions: %s", exc)

    def _remove(self) -> None:
        """Remove the section if it is currently installed."""
        if not self._installed or self._builder is None:
            return
        try:
            self._builder.remove_section(SECTION_NAME)
        except Exception as exc:  # noqa: BLE001 - best effort
            logger.debug("remote_ops: cannot remove prompt section: %s", exc)
        finally:
            self._installed = False
