# coding: utf-8
"""Remote Ops plugin package.

Binds an agent session to a remote host and reroutes shell execution to it.
The package is loaded by the harness extension loader as
``openjiuwen.extensions.harness.remote_ops``; intra-package imports are
therefore relative.
"""

__all__ = ["__version__"]

__version__ = "0.1.0"
