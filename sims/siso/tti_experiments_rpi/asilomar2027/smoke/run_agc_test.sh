#!/bin/bash
# run_agc_test.sh -- AGC smoke test: the same deep fade without and with the UE downlink AGC.
# Two runs (about 5 min each): UE1 plays channel/agc_test/channel_agc_fade.txt (15 dB, 5 s at -10 dB, back to 15 dB),
# UE2 holds 20 dB, stock scheduler (PF). First TT_AGC=0, then TT_AGC=1. Then check_agc_test.py checks that UE1
# stays lost without the AGC and reconnects with it.
#   ./run_agc_test.sh              result: PASS/FAIL lines, $CAPP_DATA/smoke/agc_test/agc_test.png
#   ./run_agc_test.sh on           only one of the two runs (off | on)
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/../common.sh"
CH="$CHAN_ROOT/agc_test"
[[ -s "$CH/channel_agc_fade.txt" ]] || "$PY" "$CH/make_channel.py" || exit 1
OUT="$CAPP_DATA/smoke/agc_test"
capp_prepare || exit 1
for mode in ${*:-off on}; do
  case "$mode" in off) export TT_AGC=0 ;; on) export TT_AGC=1 ;; *) echo "usage: $0 [off] [on]"; exit 1 ;; esac
  RD="$OUT/agc_$mode"
  [[ -d "$RD" ]] && mv "$RD" "${RD}_old$(date +%s)"
  echo "=== [$(date '+%F %T')] agc_test TT_AGC=$TT_AGC start -> $RD"
  RIC_POLICY=none capp_run "$CH/channel_agc_fade.txt" "$RD" "agc_test agc_$mode" || echo "WARN the run did not reach the end of the channel (see $RD/driver.log)"
  grep -a -m1 "TinyTwin DL AGC" "$RD/docker_tt-ue1.log" | sed 's/^[^[]*//'
  echo "=== [$(date '+%F %T')] agc_test TT_AGC=$TT_AGC done"
  sleep 10
done
"$PY" "$HERE/check_agc_test.py" "$OUT"
