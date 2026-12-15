#!/bin/bash
# run_cpu_test.sh -- CPU smoke test: is this computer fast enough, and are the gNB cores isolated?
# One run (about 5 min): UE1 plays channel/cpu_test/channel_cpu_ramp.txt (10 -> 36 dB at 0.5 dB/s), UE2 holds 20 dB,
# stock scheduler (PF). Then check_cpu_test.py checks that the uplink MCS follows the SNR up and reaches 28.
#   ./run_cpu_test.sh              result: PASS/FAIL lines, $CAPP_DATA/smoke/cpu_test/cpu_test.png
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/../common.sh"
CH="$CHAN_ROOT/cpu_test"
[[ -s "$CH/channel_cpu_ramp.txt" ]] || "$PY" "$CH/make_channel.py" || exit 1
OUT="$CAPP_DATA/smoke/cpu_test"
capp_prepare || exit 1
[[ -d "$OUT" ]] && mv "$OUT" "${OUT}_old$(date +%s)"
echo "=== [$(date '+%F %T')] cpu_test start -> $OUT"
RIC_POLICY=none capp_run "$CH/channel_cpu_ramp.txt" "$OUT" "cpu_test" || echo "WARN the run did not reach the end of the channel (see $OUT/driver.log)"
echo "=== [$(date '+%F %T')] cpu_test run done"
"$PY" "$HERE/check_cpu_test.py" "$OUT"
