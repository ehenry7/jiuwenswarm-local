#!/bin/bash
# Full test suite run for WorkSwarm 0.2.10-local
# --ignore: tests/unit_tests/test_agentos_file_transfer.py imports
#   agent_gateway.extensions.yuanrong_frontend_client, a module REMOVED from
#   the agent-gateway release pinned by upstream v0.2.10's own uv.lock
#   (deleted in gateway commit 10a8f0cc5 on 2026-11-29, before the pinned
#   f6db31472). The file is identical at tag v0.2.10, so it cannot collect
#   against the release dependency set; excluded here and documented.
cd "C:/Users/h00569653/Desktop/Work/jiuwenSrc" || exit 1
uv run pytest -v tests/ \
  --ignore=tests/unit_tests/test_agentos_file_transfer.py
echo "TESTS_EXIT_CODE=$?"
