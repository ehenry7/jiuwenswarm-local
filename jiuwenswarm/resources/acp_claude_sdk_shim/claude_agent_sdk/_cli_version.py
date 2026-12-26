# Copyright (c) Huawei Technologies Co., Ltd. 2026. All rights reserved.

"""Reference CLI version the Claude integration compares against.

JiuwenSwarm's External CLI detector reads this module and treats an empty value
as "builtin SDK not installed". The shim reports the CodeAgent build it drives,
so the comparison is like-for-like instead of failing on a missing reference.
"""

from __future__ import annotations

__cli_version__ = "1.2615.02"
