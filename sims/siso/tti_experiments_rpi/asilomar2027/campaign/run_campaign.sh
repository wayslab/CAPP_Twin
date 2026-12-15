#!/bin/bash
# run_campaign.sh -- the paper campaign: every route under PF and under EdgeRIC max-min (gamma 3), 5 iterations.
#   2 UEs: UE1 follows the route, UE2 holds 20 dB. UE downlink AGC on, MQTT application model, max-min policy fix,
#   15 Mb/s UDP offered per UE (all set in ../common.sh).
#
#   ./run_campaign.sh                      all 34 pairs, 124 routes, iterations 1 to 5 (1240 runs, about 5 days)
#   SET=ran ./run_campaign.sh              the 13 pairs (50 routes) that were run for the paper (500 runs, about 2 days)
#   ./run_campaign.sh pair_14 pair_17      only these pairs
#   ITERS="1" POLICIES="pf" ./run_campaign.sh pair_14      one iteration, one scheduler
#   DRY_RUN=1 ./run_campaign.sh            only list the runs this would do, and how many are already done
#
# Start it detached and follow the log:
#   setsid nohup ./run_campaign.sh > /dev/null 2>&1 < /dev/null &
#   tail -f $CAPP_DATA/campaign/campaign.log
#
# Order: iteration > pair > scheduler > route. Resumable: start it again and finished runs are skipped.
# A run in which UE1 carries no traffic in its last 60 s is kept aside (_stuckN) and repeated, at most twice.
# Runs are saved in $CAPP_DATA/campaign/iterNN/<pf|maxmin>/<pair>/<route>/.
set -u
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
source "$HERE/../common.sh"
SET="${SET:-all}"; ITERS="${ITERS:-1 2 3 4 5}"; POLICIES="${POLICIES:-pf maxmin}"
CH="$CHAN_ROOT/asilomar2027"; MAN="$CH/channel_manifest.json"
[[ -s "$MAN" ]] || { echo "no $MAN: run python3 $CH/generate_channels.py"; exit 1; }
PAIRS_TODO="${*:-$("$PY" "$HERE/the_set.py" pairs "$SET")}"
DATA="$CAPP_DATA/campaign"
if [[ "${DRY_RUN:-0}" == 1 ]]; then   # list the runs this command would do (finished ones are marked) and exit
  n=0; m=0
  for it in $ITERS; do for pair in $PAIRS_TODO; do for pol in $POLICIES; do for r in $("$PY" "$HERE/the_set.py" routes "$pair" "$SET"); do
    RD="$DATA/iter$(printf %02d "$it")/$pol/$pair/$r"; n=$((n+1))
    if [[ -s "$RD/iperf_ul_ue1.txt" ]] && grep -q "coverage_reached" "$RD/driver.log" 2>/dev/null; then echo "done  $RD"; m=$((m+1)); else echo "to do $RD"; fi
  done; done; done; done
  echo "$n runs, $m already done, $((n-m)) to do (about $(( (n-m)*6/60 )) h at 6 min per run)"; exit 0
fi
mkdir -p "$DATA"; LOG="$DATA/campaign.log"
capp_prepare 2>&1 | tee -a "$LOG"; [[ "${PIPESTATUS[0]}" == 0 ]] || exit 1
echo "=== [$(date '+%F %T')] campaign start: set=$SET iters='$ITERS' policies='$POLICIES' pairs='$PAIRS_TODO' ul=$UL_RATE agc=$TT_AGC app=$TT_APP_MODEL ===" | tee -a "$LOG"
for it in $ITERS; do
  D="$DATA/iter$(printf %02d "$it")"
  for pair in $PAIRS_TODO; do
    COV=$("$PY" -c "import json; print(json.load(open('$MAN'))['pairs']['$pair']['coverage_tti'])") || exit 1
    for pol in $POLICIES; do
      case "$pol" in pf) export RIC_POLICY=none ;; maxmin) export RIC_POLICY=maxmin ;; *) echo "unknown policy $pol"; exit 1 ;; esac
      for r in $("$PY" "$HERE/the_set.py" routes "$pair" "$SET"); do
        RD="$D/$pol/$pair/$r"
        if [[ -s "$RD/iperf_ul_ue1.txt" ]] && grep -q "coverage_reached" "$RD/driver.log" 2>/dev/null; then
          echo "=== it$it $pol $pair $r already done, skipping" | tee -a "$LOG"; continue
        fi
        [[ -d "$RD" ]] && mv "$RD" "${RD}_partial$(date +%s)"
        for try in 0 1 2; do
          echo "=== [$(date '+%F %T')] it$it $pol $pair $r try $try start" | tee -a "$LOG"
          capp_run "$CH/channel_gt_${pair}_${r}.txt" "$RD" "$pair $r $pol it$it" "$COV" || echo "WARN it$it $pol $pair $r did not reach the end of the channel" | tee -a "$LOG"
          grep -E "app-mqtt.* ue1 (CONNECTION_LOST|RECONNECTED|ATTEMPT_FAILED)" "$RD/driver.log" | cut -c1-150 | tee -a "$LOG"
          if capp_stuck "$RD"; then
            echo "=== [$(date '+%F %T')] it$it $pol $pair $r try $try ended STUCK -> kept as ${RD}_stuck$try" | tee -a "$LOG"
            mv "$RD" "${RD}_stuck$try"; sleep 10; continue
          fi
          echo "=== [$(date '+%F %T')] it$it $pol $pair $r try $try done" | tee -a "$LOG"
          break
        done
        sleep 10
      done
    done
    echo "=== [$(date '+%F %T')] PAIR DONE $pair (iter $it)" | tee -a "$LOG"
  done
  echo "=== [$(date '+%F %T')] ITER DONE $it" | tee -a "$LOG"
done
echo "ALL DONE $(date '+%F %T')" | tee -a "$LOG"
