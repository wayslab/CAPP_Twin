#!/bin/bash
# run_route_test.sh -- one campaign route under both schedulers (about 6 min each), to check the whole chain
# (EdgeRIC max-min policy, AGC, MQTT application model) before starting the campaign.
#   ./run_route_test.sh                  pair_14 r3: a route with a deep fade (two link losses, about 4 s in total)
#   ./run_route_test.sh pair_17 r1       any pair and route of channel/asilomar2027
# Runs are saved like campaign runs, in $CAPP_DATA/smoke/route_test/iter01/<pf|maxmin>/<pair>/<route>/, and summarized
# with ../campaign/summarize.py (goodput and radio outage of UE1 over the route).
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/../common.sh"
PAIR="${1:-pair_14}"; R="${2:-r3}"
CH="$CHAN_ROOT/asilomar2027"; MAN="$CH/channel_manifest.json"
COV=$("$PY" -c "import json; print(json.load(open('$MAN'))['pairs']['$PAIR']['coverage_tti'])") || exit 1
OUT="$CAPP_DATA/smoke/route_test"
capp_prepare || exit 1
for pol in pf maxmin; do
  case "$pol" in pf) export RIC_POLICY=none ;; maxmin) export RIC_POLICY=maxmin ;; esac
  RD="$OUT/iter01/$pol/$PAIR/$R"
  [[ -d "$RD" ]] && mv "$RD" "${RD}_old$(date +%s)"
  echo "=== [$(date '+%F %T')] route_test $pol $PAIR $R start -> $RD"
  capp_run "$CH/channel_gt_${PAIR}_${R}.txt" "$RD" "route_test $PAIR $R $pol" "$COV" || echo "WARN the run did not reach the end of the channel (see $RD/driver.log)"
  capp_stuck "$RD" && echo "WARN $pol: UE1 carried no traffic in the last 60 s"
  echo "=== [$(date '+%F %T')] route_test $pol done"
  sleep 10
done
"$PY" "$HERE/../campaign/summarize.py" "$OUT" --pairs "$PAIR"
