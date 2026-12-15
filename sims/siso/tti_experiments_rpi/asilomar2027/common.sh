# common.sh -- settings and helpers shared by the run scripts (sourced, not run).
#
# Paths come from where the repo is cloned. Override before launching:
#   CAPP_DATA   where runs are saved      (default: <parent of the repos folder>/data/tti_experiments_rpi/asilomar2027)
#   CAPP_VENV   python environment with numpy and matplotlib (default: <repo>/.venv, else the system python3)
#   TT_GNB_CPUS, TT_UE_CPUS, HOUSEKEEPING, ISOLATED   core layout (defaults are for a 20-core DGX Spark)
CAPP_HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
RPI="$(dirname "$CAPP_HERE")"
TT_ROOT="$(cd "$CAPP_HERE/../../../.." && pwd)"
CAPP_DATA="${CAPP_DATA:-$(dirname "$(dirname "$TT_ROOT")")/data/tti_experiments_rpi/asilomar2027}"
CHAN_ROOT="$TT_ROOT/channel"
BUILD="$TT_ROOT/cmake_targets/ran_build/build"
GNB_LOG="$BUILD/gnb.log"
if [[ -n "${CAPP_VENV:-}" ]]; then PY="$CAPP_VENV/bin/python3"
elif [[ -x "$TT_ROOT/.venv/bin/python3" ]]; then PY="$TT_ROOT/.venv/bin/python3"
else PY="$(command -v python3)"; fi

# Core layout: the gNB and UE containers are pinned to isolated cores; everything else stays on the housekeeping cores.
export TT_GNB_CPUS="${TT_GNB_CPUS:-15,16,17,18}" TT_UE_CPUS="${TT_UE_CPUS:-19}"
export ISOLATED="${ISOLATED:-5-9,15-19}" HOUSEKEEPING="${HOUSEKEEPING:-0-4,10-14}"

# The setup of every run (the "corrected setup" of the paper runs).
export TT_AGC="${TT_AGC:-1}" TT_AGC_MAX_DB="${TT_AGC_MAX_DB:-60}"        # UE downlink AGC
export TT_APP_MODEL="${TT_APP_MODEL:-mqtt}"                              # application reconnect model
export TT_APP_RETRY_START=1 TT_APP_RETRY_MAX=120 TT_APP_KEEPALIVE=0
export TT_RIC_EXTRA="${TT_RIC_EXTRA:---stale 0.2 --grace 1.0}"           # max-min policy: drop a UE that stopped reporting
UE2_DB="${UE2_DB:-20}"            # constant SNR of UE2 (dB)
UL_RATE="${UL_RATE:-15M}"         # offered uplink UDP rate per UE (saturating)
DL_RATE="${DL_RATE:-1M}"
RIC_GAMMA="${RIC_GAMMA:-3}"       # max-min exponent
CAP="${CAP:-1200}"                # wall-clock cap of one run (s)

capp_prepare() {   # checks and machine setup before a batch of runs
  "$PY" -c "import numpy, matplotlib" 2>/dev/null || { echo "python ($PY) needs numpy and matplotlib: see README, step 2"; return 1; }
  local f
  for f in nr-softmodem nr-uesoftmodem librfsimulator.so; do
    [[ -s "$BUILD/$f" ]] || { echo "$BUILD/$f is missing: run ./build_oai.sh"; return 1; }
  done
  strings "$BUILD/librfsimulator.so" | grep -q "TinyTwin DL AGC" || { echo "librfsimulator.so has no AGC: run ./build_oai.sh"; return 1; }
  if pgrep -x "nr-softmodem|nr-uesoftmodem" >/dev/null; then echo "another gNB or UE is running: stop it first ($RPI/oai_preflight.sh --stop)"; return 1; fi
  local eff; eff=$(cat /sys/fs/cgroup/system.slice/cpuset.cpus.effective 2>/dev/null || echo "")
  if [[ "$eff" != "$HOUSEKEEPING" ]]; then
    sudo ISOLATED="$ISOLATED" HOUSEKEEPING="$HOUSEKEEPING" "$RPI/setup_cpu_isolation.sh" >/dev/null 2>&1
    eff=$(cat /sys/fs/cgroup/system.slice/cpuset.cpus.effective 2>/dev/null || echo "")
    [[ "$eff" == "$HOUSEKEEPING" ]] || echo "WARNING: CPU isolation is not active (system.slice runs on '$eff', expected '$HOUSEKEEPING')"
  fi
  "$RPI/oai_preflight.sh" --stop | tail -1
  # keep the gNB at real-time priority for as long as the calling script lives
  sudo bash -c 'while kill -0 '$$' 2>/dev/null; do
    for p in $(pgrep -x nr-softmodem 2>/dev/null); do chrt -p "$p" 2>/dev/null | grep -q FIFO || chrt -f -p 80 "$p" 2>/dev/null; done
    sleep 2; done' >/dev/null 2>&1 &
}

capp_follow() {    # <container> <file>: save the container's log while it runs; prints the follower's pid
  ( until docker ps --format '{{.Names}}' 2>/dev/null | grep -qx "$1"; do sleep 1; done; docker logs -f -t "$1" > "$2" 2>&1 ) >/dev/null 2>&1 & echo $!
}

capp_run() {       # <channel file> <run dir> <label> [coverage TTI]: one run; scheduler from RIC_POLICY=none|maxmin
  local chan="$1" out="$2" label="$3" man snr cov c F=()
  man="$(dirname "$chan")/channel_manifest.json"
  snr=$("$PY" -c "import json; print(json.load(open('$man'))['anchor_db'])") || return 1
  cov="${4:-$("$PY" -c "import json; print(json.load(open('$man'))['coverage_tti'])")}"
  mkdir -p "$out"; rm -f "$GNB_LOG"
  for c in tt-ue1 tt-ue2 oai-smf; do F+=("$(capp_follow "$c" "$out/docker_$c.log")"); done
  ( cd "$CAPP_HERE" && "$PY" tti_experiment.py 2 1 --channel "$chan" --snr "$snr" --ue2-snr "$UE2_DB" \
      --duration "$CAP" --coverage-tti "$cov" --ul-rate "$UL_RATE" --ul-proto udp --dl-rate "$DL_RATE" \
      --ric-policy "${RIC_POLICY:-none}" --ric-gamma "$RIC_GAMMA" --label "$label" --out "$out/" ) > "$out/driver.log" 2>&1
  kill "${F[@]}" 2>/dev/null; pkill -f "docker logs -f -t (tt-ue|oai-)" 2>/dev/null
  cp "$GNB_LOG" "$out/gnb_softmodem.log" 2>/dev/null || echo "WARN no gnb.log for $out"
  grep -q "coverage_reached" "$out/driver.log"
}

capp_stuck() {     # <run dir>: true if UE1 carried no uplink traffic in the last 60 s of the run
  "$PY" - "$1/iperf_ul_ue1.txt" <<'PY'
import re, sys
v = [float(m.group(1)) for m in re.finditer(r"\[ *\d+\] +[\d.]+-[\d.]+ sec +[\d.]+ \w+ +([\d.]+) Kbits/sec", open(sys.argv[1], errors="ignore").read())]
sys.exit(0 if (len(v) < 30 or max(v[-60:]) < 100) else 1)
PY
}
