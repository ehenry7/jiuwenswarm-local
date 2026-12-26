# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Transport implementing the SDK's stream-json surface over an ACP session.

The Claude harness wraps this transport with its lifecycle tap, so frames must
keep the CLI's stream-json dialect: ``system``/``assistant``/``user``/``result``.
No delivery receipts are emitted, which is the tap's documented fallback path:
the first ``result`` frame settles the turn.
"""

from __future__ import annotations

import json
from typing import Any

from ..._acp import AcpSession
from ..._types import ClaudeAgentOptions, user_frame_text


class SubprocessCLITransport:
    """Run CodeAgent in ACP mode and expose its frames to the SDK client."""

    def __init__(self, prompt: Any = None, options: ClaudeAgentOptions | None = None, **_kwargs: Any) -> None:
        self._prompt = prompt
        self.options = options or ClaudeAgentOptions()
        self._session: AcpSession | None = None

    async def connect(self) -> None:
        self._session = AcpSession(self.options)
        await self._session.start()

    async def write(self, data: str) -> None:
        """Translate one outbound stream-json frame into an ACP prompt."""
        if self._session is None:
            return
        try:
            frame = json.loads(data)
        except json.JSONDecodeError:
            return
        if not isinstance(frame, dict) or frame.get("type") != "user":
            # Control requests and keep-alives have no ACP equivalent.
            return
        text = user_frame_text(frame)
        if text:
            await self._session.submit(text)

    async def read_messages(self):  # noqa: ANN201 - async generator
        if self._session is None:
            return
        async for frame in self._session.frames():
            yield frame

    async def close(self) -> None:
        if self._session is not None:
            await self._session.close()
            self._session = None

    async def end_input(self) -> None:
        """ACP keeps stdin open for the session's lifetime."""
        return None

    def is_ready(self) -> bool:
        return bool(self._session is not None and self._session.ready)

    async def interrupt(self) -> None:
        if self._session is not None:
            await self._session.interrupt()

    def server_info(self) -> dict[str, Any]:
        return self._session.server_info() if self._session is not None else {}
