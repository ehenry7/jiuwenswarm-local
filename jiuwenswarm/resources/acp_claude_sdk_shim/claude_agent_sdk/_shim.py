# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Shim marker: identifies a JiuwenSwarm-generated fake ``claude_agent_sdk``.

The installer refuses to touch a package without this marker, so a genuine
``claude-agent-sdk`` installation is never overwritten by accident.
"""

SHIM_ID = "jiuwenswarm.codeagent.claude-sdk-shim"
SHIM_VERSION = "0.1.0"
"""Marker written into every install so uninstall can prove ownership."""
