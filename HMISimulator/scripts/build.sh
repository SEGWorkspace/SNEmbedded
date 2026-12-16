#!/usr/bin/env sh
# Builds and tests everything that builds on Linux: engine, C target library, Java SDK,
# and (when the tools are installed) the web panel and the C# projects.
set -e
cd "$(dirname "$0")/.."
cmake -S . -B build -DCMAKE_BUILD_TYPE=Release
cmake --build build -j
./build/hmisim_tests
./build/hmi_target_tests
if command -v tsc >/dev/null 2>&1; then (cd web && tsc -p . && node scripts/copy-static.mjs); fi
if command -v javac >/dev/null 2>&1; then ./java/build.sh; fi
if command -v dotnet >/dev/null 2>&1; then dotnet build windows/MagnaHmiSim.sln -c Release; fi
echo "Done. Start with: ./build/hmisim run   (panel: http://127.0.0.1:8600/)"
