#!/bin/bash
# Clone all openJiuwen-ai module repos needed for WorkSwarm 0.2.10
# Git deps are pinned by v0.2.10's uv.lock; PyPI first-party deps cloned from defaults.
set -x
cd "C:/Users/h00569653/Desktop/Work/openJiuwen-ai" || exit 1
export GIT_LFS_SKIP_SMUDGE=1

for repo in agent-core agent-gateway agent-protocol computer-use agent-memory agent-security agent-runtime agent-studio; do
  if [ -d "$repo/.git" ]; then
    echo "=== $repo already cloned"
  else
    echo "=== cloning $repo"
    git clone "https://github.com/openJiuwen-ai/$repo.git" 2>&1 | tail -2
  fi
done
echo "=== ALL CLONES DONE"
