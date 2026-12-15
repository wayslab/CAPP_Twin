#!/bin/bash
# build_oai.sh -- compile the gNB, the UE and the rfsim library of this repo inside the tt-gnb:v2 image.
# Run it once after cloning and again after any C change.
#   ./build_oai.sh            log: <repo>/oai_build.log
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TT_ROOT="$(cd "$HERE/../../../.." && pwd)"
docker run --rm --entrypoint /bin/bash -v "$TT_ROOT":/opt/tt-ran/tt:rw tt-gnb:v2 \
  -c 'cd /opt/tt-ran/tt && cmake --preset default && cmake --build --preset 5gdefault' 2>&1 | tee "$TT_ROOT/oai_build.log" | tail -5
B="$TT_ROOT/cmake_targets/ran_build/build"
for f in nr-softmodem nr-uesoftmodem librfsimulator.so; do
  [[ -s "$B/$f" ]] || { echo "BUILD FAILED: $B/$f is missing (see $TT_ROOT/oai_build.log)"; exit 1; }
done
strings "$B/librfsimulator.so" | grep -q "TinyTwin DL AGC" || { echo "BUILD FAILED: librfsimulator.so has no AGC"; exit 1; }
echo "build ok: $B"
