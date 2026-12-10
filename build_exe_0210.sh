#!/bin/bash
# Build the WorkSwarm 0.2.10-local Windows installer exe.
# NOSIGN=1: no code-signing certificate available on this machine; matches
# the previous local 0.2.9 build (dist/WorkSwarm-0.2.9-windows.exe).
cd "C:/Users/h00569653/Desktop/Work/jiuwenSrc" || exit 1
export NOSIGN=1
export NO_SIGN=1
export REQUIRE_SIGNING=0
powershell -ExecutionPolicy Bypass -File ./scripts/build-exe.ps1
echo "BUILD_EXIT_CODE=$?"
