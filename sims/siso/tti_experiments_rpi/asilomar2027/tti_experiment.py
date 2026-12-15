"""
tti_experiment.py -- one 2-UE run of the TinyTwin rfsim stack (5G core, gNB, EdgeRIC, 2 UEs, iperf).

  UE1 plays the tap file given with --channel (one real tap per row, 2000 rows = 1 simulated second).
  UE2 holds a constant SNR (--ue2-snr) after the same attach hold as UE1.
  --snr is the SNR of tap 1.0; the driver sets the rfsim noise power to match, so
  SNR(row) = snr + 20 log10(tap).

The run scripts (common.sh, campaign/, smoke/) call it like this:

  python3 tti_experiment.py 2 1 --channel <file> --snr 38 --ue2-snr 20 --coverage-tti <TTI> --duration 1200 \
      --ul-rate 15M --ul-proto udp --dl-rate 1M --ric-policy none|maxmin --ric-gamma 3 --out <run dir>/

Settings read from the environment:
  TT_AGC=1, TT_AGC_MAX_DB=60        UE downlink AGC in the rfsim (radio/rfsimulator/apply_channelmod.c)
  TT_APP_MODEL=mqtt                 application reconnect model (see mqtt_app_model below)
  TT_RIC_EXTRA="--stale 0.2 --grace 1.0"   extra arguments for the EdgeRIC policy (muApp_tt/tt_policy.py)
  TT_GNB_CPUS, TT_UE_CPUS           cores of the gNB and UE containers (default 15,16,17,18 and 19)

Written to --out: snr.txt (per-TTI gNB metrics), iperf_ul_ue{1,2}.txt, iperf_dl_ue{1,2}.txt, app_mqtt.log,
run_args.txt and, with a RIC policy, ric_policy.log and gnb_edgeric.log. The driver rewrites
docker-compose.yaml in this folder on every run.

If you change any C code, rebuild first (./build_oai.sh).
"""
import sys
import os
import glob
import argparse
import time
import threading
import math
import numpy as np
import json
import subprocess
import matplotlib


def ts(event):
    """phase timestamp for the smoke-test timing parser"""
    now = time.time()
    print(f"[ts] {event} {now:.3f} {time.strftime('%H:%M:%S', time.localtime(now))}", flush=True)

matplotlib.use('Agg')
import matplotlib.pyplot as plt

# ---------------------------------------------------------------------------
# Paths. Everything is found from the location of this file, so the repo can be
# cloned anywhere. The driver runs with cwd = this folder.
# ---------------------------------------------------------------------------
HERE = os.path.dirname(os.path.abspath(__file__))                 # .../asilomar2027
RPI_DIR = os.path.dirname(HERE)                                   # .../tti_experiments_rpi
SISO_DIR = os.path.dirname(RPI_DIR)                               # .../siso
SIMS_DIR = os.path.dirname(SISO_DIR)                             # .../sims
TT_ROOT = os.path.dirname(SIMS_DIR)                              # repo root
REPO_ROOT = os.path.dirname(TT_ROOT)                             # .../repos

CHANNEL_DIR = os.path.join(TT_ROOT, "channel")
CHAN_DIR_ALT = CHANNEL_DIR
LOGS_DIR = os.path.join(TT_ROOT, "logs")                         # gNB writes snr/tti here
LOGS_GNB = os.path.join(TT_ROOT, "logs_gnb")
LOGS_UE = os.path.join(TT_ROOT, "logs_ue")
TINYTWIN_OAI = TT_ROOT                                            # mounted in the containers as /opt/tt-ran/tt
for _d in (LOGS_DIR, LOGS_GNB, LOGS_UE):
    os.makedirs(_d, exist_ok=True)
GNB_CONF = os.path.join(TT_ROOT, "targets", "PROJECTS", "GENERIC-NR-5GC",
                        "CONF", "gnb.sa.band78.fr1.106PRB.usrpb210.conf")
UE_CONF = os.path.join(TT_ROOT, "ci-scripts", "conf_files", "nrue.uicc.conf")

# shared infra that still lives in the original tti_experiments/ folder
OLD_TTI_EXP = os.path.join(SISO_DIR, "tti_experiments")
EDGERIC_DIR = os.path.join(OLD_TTI_EXP, "edgeric-v2")
DOCKERFILE_EDGERIC = os.path.join(OLD_TTI_EXP, "Dockerfile-edgeric")
OAI_CN_COMPOSE = os.path.join(SIMS_DIR, "oai-cn", "docker-compose.yaml")
EDGERIC_PROM = os.path.join(EDGERIC_DIR, "muApp3", "docker", "prometheus",
                            "docker-compose.yml")
EDGERIC_GRAFANA = os.path.join(EDGERIC_DIR, "muApp3", "docker", "grafana",
                               "docker-compose.yml")

# run.sh / stop.sh / build.sh are generic gNB build/run/stop scripts shared by
# every rpi experiment, so they live one level up in tti_experiments_rpi/.
RUN_SH = os.environ.get("TT_RUN_GNB_SH") or os.path.join(HERE, "run_gnb.sh")  # new-stack launcher (no --sa); TT_RUN_GNB_SH = opt-in debug launcher
STOP_SH = os.path.join(RPI_DIR, "stop.sh")
BUILD_SH = os.path.join(RPI_DIR, "build.sh")
os.chdir(HERE)

# The OAI rfsim C opens hardcoded container paths channel/channel_real.txt and
# channel/channel_imag.txt; channel/ is the tinytwin-oai -> Tiny_Twin symlink,
# so they are just Tiny_Twin/channel/channel_real.txt and channel_imag.txt.
CHANNEL_REAL = os.path.join(CHANNEL_DIR, "channel_real.txt")
CHANNEL_IMAG = os.path.join(CHANNEL_DIR, "channel_imag.txt")

# The OAI rfsim C code opens, inside the container, hardcoded paths
#   channel/channel_real.txt   (real taps)
#   channel/channel_imag.txt   (imag taps)
# and channel/ is the tinytwin-oai -> Tiny_Twin symlink, so these are just
# Tiny_Twin/channel/channel_real.txt and channel_imag.txt on the host.
CHANNEL_REAL = os.path.join(CHANNEL_DIR, "channel_real.txt")
CHANNEL_IMAG = os.path.join(CHANNEL_DIR, "channel_imag.txt")


def resolve_channel(name):
    """Resolve a --channel value to a real-taps file on the host.

    Lookup order: as given -> channel/<name>.
    """
    for cand in (name, os.path.join(CHAN_DIR_ALT, name),
                 os.path.join(CHANNEL_DIR, name)):
        if os.path.isfile(cand):
            return os.path.abspath(cand)
    raise FileNotFoundError(f"channel file not found: {name}")


def stage_channel(real_src):
    """Install the chosen real-taps file as channel_real.txt and write a
    matching all-zeros channel_imag.txt (the tap files are magnitude-only)."""
    with open(real_src) as f:
        nrows = sum(1 for _ in f)
    # real taps: copy verbatim
    with open(real_src) as src, open(CHANNEL_REAL, "w") as dst:
        dst.write(src.read())
    # imag taps: all zeros, one per row (extra taps default to 0 in the C)
    with open(CHANNEL_IMAG, "w") as dst:
        dst.write("".join("0.000000\n" for _ in range(nrows)))
    print(f"[tt] staged real taps: {real_src} ({nrows} rows) -> {CHANNEL_REAL}")
    print(f"[tt] staged imag taps: zeros x{nrows}            -> {CHANNEL_IMAG}")


# UE2 (constant-SNR competitor) channel; bind-mounted over UE2's channel_real.txt
CHANNEL_REAL_2 = os.path.join(CHANNEL_DIR, "channel_real_2.txt")
CHANNEL_IMAG_2 = os.path.join(CHANNEL_DIR, "channel_imag_2.txt")
UE2_WARMUP_ROWS = 120000    # default attach hold; replaced by warm_rows of the channel folder's manifest
UE2_RAMP_ROWS = 12000       # 6 s dB-linear descent warmup -> target (plateau-test proven)
UE2_PAD_ROWS = 200000       # extra constant rows: if UE2's file ran out the rfsim would fall
                            # back to the identity tap (= anchor SNR) while UE1 is still on route
UE1_WARMUP_TAP = 0.709496   # 35 dB at a 38 dB anchor; replaced by warmup_tap of the manifest


def stage_channel_2(const_tap, warmup_tap, ramp_rows=UE2_RAMP_ROWS):
    """Stage UE2's channel: UE1's strong WARMUP tap (this fork's initial sync
    needs a ~26-30 dB SSB, a 15 dB warmup never syncs) for UE2_WARMUP_ROWS rows,
    then a dB-linear RAMP down to the constant target over ramp_rows (a hard
    35->10 dB step risks sync loss; earlier tests showed a 6 s
    descent keeps the UE attached and limping), then the CONSTANT target tap.
    Length matched to UE1's staged channel. With the shared noise anchored at
    --snr, UE2's steady SNR = --snr + 20*log10(const_tap)."""
    with open(CHANNEL_REAL) as f:
        nrows = sum(1 for _ in f) + UE2_PAD_ROWS
    w_db, c_db = 20 * math.log10(warmup_tap), 20 * math.log10(const_tap)
    with open(CHANNEL_REAL_2, "w") as dst:
        for i in range(nrows):
            if i < UE2_WARMUP_ROWS:
                tap = warmup_tap
            elif i < UE2_WARMUP_ROWS + ramp_rows and warmup_tap > const_tap:
                frac = (i - UE2_WARMUP_ROWS) / ramp_rows
                tap = 10 ** ((w_db + (c_db - w_db) * frac) / 20)
            else:
                tap = const_tap
            dst.write(f"{tap:.6f}\n")
    with open(CHANNEL_IMAG_2, "w") as dst:
        dst.write("".join("0.000000\n" for _ in range(nrows)))
    print(f"[tt] staged UE2: warmup {warmup_tap:.4f} x{UE2_WARMUP_ROWS} + ramp x{ramp_rows} "
          f"+ const {const_tap:.6f} -> {CHANNEL_REAL_2} ({nrows} rows)")


parser = argparse.ArgumentParser(
    description="2-UE TinyTwin run: UE1 plays a tap file, UE2 holds a constant SNR")
parser.add_argument("ue", type=int, nargs="?", help="number of UEs")
parser.add_argument("tap", type=int, nargs="?", help="number of channel taps (--TAP)")
parser.add_argument("--channel", default="channel_gt_los.txt",
                    help="real-taps channel file; bare name is looked up in "
                         "channel/ "
                         "(default: channel_gt_los.txt)")
parser.add_argument("--snr", type=float, default=30.0,
                    help="SNR in dB assigned to a unit tap (default: 30)")
parser.add_argument("--out", default=None,
                    help="output directory for this run's snr.txt/tti.txt/plots "
                         "(default: ./plot/ue<#UE>_<#tap>/)")
parser.add_argument("--duration", type=int, default=60,
                    help="traffic-window length in seconds; longer plays more of "
                         "the channel trace (NLOS needs ~250 s for its full "
                         "trajectory) (default: 60). With --coverage-tti this "
                         "becomes the hard wall-clock cap instead.")
parser.add_argument("--coverage-tti", type=int, default=0,
                    help="if >0, end the traffic window as soon as the gNB's "
                         "live snr.txt reaches this TTI Index (rfsim speed "
                         "varies ~20x with channel SNR, so a fixed sleep either "
                         "wastes time or truncates the route); --duration is "
                         "then the hard cap (default: 0 = plain sleep)")
parser.add_argument("--ul-rate", default="8M",
                    help="UL iperf offered rate, e.g. 8M; 'sat' => TCP saturates "
                         "(no -b) to find the max UL throughput")
parser.add_argument("--dl-rate", default="8M",
                    help="DL iperf offered rate, e.g. 8M; 'sat' => UDP flood "
                         "(-b 1000M) to find the max DL throughput")
parser.add_argument("--ul-proto", default="tcp", choices=["tcp", "udp"],
                    help="UL transport: tcp (default; 'sat' saturates) or udp "
                         "(connectionless, won't reset on a marginal link -> use "
                         "with --ul-rate 50M to measure delivered UL goodput)")
parser.add_argument("--ue2-snr", type=float, default=20.0,
                    help="UE2 CONSTANT SNR in dB (flat tap 10^((ue2_snr - snr)/20) "
                         "after a >=15 dB attach warmup) (default: 20)")
parser.add_argument("--ric-policy", default="none", choices=["none", "maxmin", "fixed", "pf"],
                    help="EdgeRIC scheduling policy (no gNB rebuild): gNB started with "
                         "TT_EDGERIC=1 and edgeric-v2/muApp_tt/tt_policy.py sends per-RNTI "
                         "RB-share weights. maxmin: w~se^-gamma (equal UL rate at gamma=1); "
                         "fixed: (w1, 1-w1); pf: agent on, no weights (control). "
                         "none = stock PF, agent off")
parser.add_argument("--ric-gamma", type=float, default=1.0, help="maxmin exponent")
parser.add_argument("--ric-w1", type=float, default=0.3, help="fixed: first-attached UE share")
parser.add_argument("--ue2-warmup-rows", type=int, default=None,
                    help="UE2 attach-hold rows (default: warm_rows from channel_manifest.json next to --channel, else 120000)")
parser.add_argument("--ue2-warmup-tap", type=float, default=None,
                    help="UE2 attach-hold tap (default: warmup_tap from channel_manifest.json, else 0.709496)")
parser.add_argument("--keep-stack", action="store_true",
                    help="reuse a running core+gNB+EdgeRIC stack with the same policy; recreate only the UEs; no teardown at the end")
parser.add_argument("--label", default="", help="free text recorded in run_args.txt")
# Application model for the UE traffic client (what restarts iperf after the UE's IP/session changes):
#   legacy = the original RLF-recovery watchdog (10 s poll, armed after 60 s)
#   mqtt   = Eclipse Paho style automatic reconnect: on connection loss wait the retry interval, try to
#            reconnect, double the interval after every failed attempt up to --app-retry-max, reset on success.
parser.add_argument("--app-model", default=os.environ.get("TT_APP_MODEL", "legacy"), choices=["legacy", "mqtt"])
parser.add_argument("--app-retry-start", type=float, default=float(os.environ.get("TT_APP_RETRY_START", "1")),
                    help="mqtt: retry interval (s) the client is at when the connection is lost "
                         "(1 = fresh Paho client; 120 = a client already backed off to its cap)")
parser.add_argument("--app-retry-max", type=float, default=float(os.environ.get("TT_APP_RETRY_MAX", "120")),
                    help="mqtt: maximum retry interval (s), Paho default 120")
parser.add_argument("--app-keepalive", type=float, default=float(os.environ.get("TT_APP_KEEPALIVE", "0")),
                    help="mqtt: keep-alive (s). The client pings the server about once a second and declares the "
                         "connection lost when no ping has been answered for this long. 0 = off (loss is only "
                         "noticed through the socket, i.e. when the IP changes)")
parser.add_argument("--list", action="store_true",
                    help="list the .txt files directly in channel/ and exit")
args = parser.parse_args()

if args.list:
    print("available channels in", CHAN_DIR_ALT)
    for p in sorted(glob.glob(os.path.join(CHAN_DIR_ALT, "*.txt"))):
        print("  ", os.path.basename(p))
    sys.exit(0)

if args.ue is None or args.tap is None:
    parser.error("ue and tap are required (unless --list)")

# This variant is fixed at 2 UEs: UE1 = the --channel route trace, UE2 = constant.
start_ue = 2
end_ue = 2

start_tap = args.tap
end_tap = args.tap

CHANNEL_FILE = resolve_channel(args.channel)

# UE2 constant tap for its target SNR, given the shared noise anchored at --snr.
UE2_TAP = 10.0 ** ((args.ue2_snr - args.snr) / 20.0)
# warmup tap = UE1's (~anchor-3 dB): this fork's initial cell search needs a
# strong SSB (~26-30 dB); a 15 dB warmup loops in "synch Failed" forever.
# UE2 attach hold = UE1's warmup (rows + tap) from the campaign manifest unless overridden
_man = os.path.join(os.path.dirname(CHANNEL_FILE), "channel_manifest.json")
_man = json.load(open(_man)) if os.path.isfile(_man) else {}
UE2_WARMUP_ROWS = args.ue2_warmup_rows or int(_man.get("warm_rows", UE2_WARMUP_ROWS))
UE1_WARMUP_TAP = args.ue2_warmup_tap or float(_man.get("warmup_tap", UE1_WARMUP_TAP))
UE2_WARMUP_TAP = max(UE2_TAP, UE1_WARMUP_TAP)
print(f"[tt] UE2 attach hold: {UE2_WARMUP_ROWS} rows @ tap {UE2_WARMUP_TAP:.4f}")
POLICY_MARK = "/tmp/tt_gnb_policy.txt"   # what policy the running gNB was launched with
POLICY_STR = f"{args.ric_policy}:{args.ric_gamma}:{args.ric_w1}"


def gnb_alive():
    return subprocess.run("docker exec tt-gnb pgrep -x nr-softmodem", shell=True,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def last_tti_count():
    # second-to-last line: the last one may still be half written (a cut-off number reads as a tiny TTI)
    out = os.popen(f"tail -c 100000 {LOGS_DIR}/snr.txt 2>/dev/null | grep 'TTI Count' | tail -2 | head -1").read().split()
    try:
        return int(out[-1])
    except (ValueError, IndexError):
        return 0


def last_tti_index():
    out = os.popen(f"tail -c 100000 {LOGS_DIR}/snr.txt 2>/dev/null | grep 'TTI Index' | tail -2 | head -1").read().split()
    try:
        return int(out[-1])
    except (ValueError, IndexError):
        return 0


# keep-stack: the gNB log keeps growing across reused runs; export only this run's part,
# with TTI Index / TTI Count rebased to 0 so every analysis script sees a fresh-gNB file
EXPORT_OFF = dict(bytes=0, idx=0, cnt=0)


def export_gnb_logs(out):
    os.makedirs(out, exist_ok=True)
    _byt, _idx, _cnt = EXPORT_OFF["bytes"], EXPORT_OFF["idx"], EXPORT_OFF["cnt"]
    os.system(f"cp {LOGS_DIR}/tti.txt {out}/tti.txt 2>/dev/null")
    try:
        with open(f"{LOGS_DIR}/snr.txt", "rb") as src, open(f"{out}/snr.txt", "w") as dst:
            src.seek(_byt)
            for raw in src:
                ln = raw.decode(errors="ignore")
                if _idx and ln.startswith("TTI Index:"):
                    try:
                        ln = f"TTI Index: {int(ln.split()[2]) - _idx}\n"
                    except (ValueError, IndexError):
                        pass
                elif _cnt and ln.startswith("TTI Count:"):
                    try:
                        ln = f"TTI Count: {int(ln.split()[2]) - _cnt}\n"
                    except (ValueError, IndexError):
                        pass
                dst.write(ln)
    except OSError as e:
        print(f"[tt] WARN export_gnb_logs: {e}")
print(f"[tt] 2-UE: UE1={os.path.basename(CHANNEL_FILE)} @ {args.snr} dB anchor, "
      f"UE2=const tap {UE2_TAP:.4f} -> {args.ue2_snr} dB "
      f"(warmup tap {UE2_WARMUP_TAP:.4f} -> ~{args.snr + 20*math.log10(UE2_WARMUP_TAP):.0f} dB)")

# iperf offered-rate flags. 'sat' saturates the link to find the max throughput:
#   UL is TCP  -> omit -b so congestion control climbs to capacity
#   DL is UDP  -> flood with a huge -b so the link (not iperf) is the bottleneck
_SAT = {"0", "sat", "max", "saturate"}
UL_B = "" if args.ul_rate.lower() in _SAT else f"-b {args.ul_rate}"
DL_B = "-b 1000M" if args.dl_rate.lower() in _SAT else f"-b {args.dl_rate}"
UL_U = "-u" if args.ul_proto == "udp" else ""   # UDP UL: no connection to reset


def mqtt_app_model(kk, ue_tun_ip, stop_evt, log_path):
    """Paho-style automatic reconnect for each UE's traffic client (thread; see --app-model).

    CONNECTED: every ~0.5 s check the client's socket: its iperf process is alive and the tunnel still has the IP
               the client is bound to. If not -> connection lost (this is the socket error an MQTT/TCP client gets
               when its local address disappears). The client stops sending.
    LOST:      wait the retry interval, then attempt to reconnect. An attempt succeeds if the tunnel has an IP and
               the server answers one ping through it within 1 s (stands in for TCP connect + MQTT CONNECT).
               Success -> start the traffic client on the current IP, interval back to 1 s.
               Failure -> interval = min(2 x interval, --app-retry-max).
    Every event goes to log_path with a wall-clock stamp."""
    import subprocess, threading
    def sh(cmd, timeout=5):
        try:
            return subprocess.run(cmd, shell=True, capture_output=True, text=True, timeout=timeout)
        except Exception:
            return None
    def log(ue, msg):
        line = f"{time.time():.3f} ue{ue} {msg}"
        with open(log_path, "a") as f:
            f.write(line + "\n")
        print(f"[app-mqtt] {line}", flush=True)
    st = {ue: {"state": "CONNECTED", "interval": args.app_retry_start, "next": 0.0, "lost_at": 0.0, "n": 0,
               "last_ok": time.time()}
          for ue in range(1, kk + 1)}
    for ue in st:
        log(ue, f"CONNECTED ip={ue_tun_ip[ue]} (model: retry start {args.app_retry_start:g} s, x2 per failure, max {args.app_retry_max:g} s, keep-alive {args.app_keepalive:g} s)")
    while not stop_evt.is_set():
        for ue, e in st.items():
            ik = 160 + ue
            now = time.time()
            if e["state"] == "CONNECTED":
                r = sh(f"docker exec tt-ue{ue} sh -c \"ip -4 -o addr show oaitun_ue1 2>/dev/null | awk '{{print \\$4}}' | cut -d/ -f1 | head -1; "
                       f"echo ---; pgrep -f 'iper[f] .*-c 192.168.70.135' | head -1\"")
                if r is None or r.returncode != 0:
                    continue
                parts = r.stdout.split("---")
                cur_ip = parts[0].strip(); alive = parts[1].strip() if len(parts) > 1 else ""
                why = None
                if not alive:
                    why = "client process gone"
                elif cur_ip != ue_tun_ip[ue]:
                    why = f"bound ip {ue_tun_ip[ue]} no longer on the tunnel (now '{cur_ip}')"
                elif args.app_keepalive > 0:
                    pr = sh(f"docker exec tt-ue{ue} ping -c 1 -W 1 -I oaitun_ue1 192.168.70.135", timeout=4)
                    if pr is not None and pr.returncode == 0:
                        e["last_ok"] = time.time()
                    elif time.time() - e["last_ok"] > args.app_keepalive:
                        why = f"keep-alive: no answer from the server for {time.time() - e['last_ok']:.1f} s"
                if why is None:
                    continue
                now = time.time()
                os.system(f"docker exec tt-ue{ue} pkill -9 iperf 2>/dev/null; true")
                os.system(f"docker exec oai-ext-dn pkill -9 -f 'iperf .*-c {ue_tun_ip[ue]}' 2>/dev/null; true")
                e.update(state="LOST", interval=args.app_retry_start, next=now + args.app_retry_start, lost_at=now, n=0)
                log(ue, f"CONNECTION_LOST {why}; first retry in {e['interval']:g} s")
            elif now >= e["next"]:
                e["n"] += 1
                r = sh(f"docker exec tt-ue{ue} sh -c \"ip -4 -o addr show oaitun_ue1 2>/dev/null | awk '{{print \\$4}}' | cut -d/ -f1 | head -1\"")
                cur_ip = r.stdout.strip() if r and r.returncode == 0 else ""
                ok = False
                if cur_ip:
                    pr = sh(f"docker exec tt-ue{ue} ping -c 1 -W 1 -I oaitun_ue1 192.168.70.135", timeout=4)
                    ok = pr is not None and pr.returncode == 0
                if ok:
                    os.system(f'docker exec -d tt-ue{ue} bash -c '
                              f'"stdbuf -oL iperf -s -u -i 1 -fk -B {cur_ip} >> /tmp/iperf_dl.txt 2>&1"')
                    os.system(f"docker exec -d oai-ext-dn iperf -u -t 86400 -i 1 -fk -B 192.168.70.135 {DL_B} -c {cur_ip}")
                    os.system(f"docker exec -d tt-ue{ue} iperf {UL_U} -t 86400 -i 1 -fk -c 192.168.70.135 {UL_B} -B {cur_ip} -p 52{ik-149}")
                    ue_tun_ip[ue] = cur_ip
                    log(ue, f"RECONNECTED attempt {e['n']} ip={cur_ip} {time.time() - e['lost_at']:.1f} s after the loss")
                    e.update(state="CONNECTED", interval=1.0, last_ok=time.time())
                else:
                    e["interval"] = min(2 * e["interval"], args.app_retry_max)
                    e["next"] = time.time() + e["interval"]
                    log(ue, f"ATTEMPT_FAILED attempt {e['n']} ({'no tunnel ip' if not cur_ip else 'no answer from the server on ' + cur_ip}); next retry in {e['interval']:g} s")
        stop_evt.wait(0.4)


def out_dir(kk, ktap):
    """Per-run output dir. --out overrides the default ./plot/ue<#>_<#>/;
    with a sweep + --out, ue/tap subdirs are appended to avoid collisions."""
    if args.out:
        n_combos = len(range(start_ue, end_ue + 1, 3)) * len(range(start_tap, end_tap + 1, 4))
        return args.out if n_combos == 1 else os.path.join(args.out, f"ue{kk}_{ktap}")
    return f"./plot/ue{kk}_{ktap}"

# ---------------------------------------------------------------------------
# Option 1: set rfsim channel noise power from Python ONLY (no conf edits).
#
# OAI applies, per sample (radio/rfsimulator/apply_channelmod.c):
#     pathLossLinear   = 10^(ploss_dB/20)              # amplitude gain
#     noise_per_sample = 10^(noise_power_dB/10) * 256
#     out = rx*pathLossLinear + noise_per_sample*gauss()   # gauss on I and Q
#
# For a single real tap h the received SNR works out to:
#     SNR_dB(h) = 20*log10(h) + ploss_dB - 2*noise_power_dB - 3.01
# so to anchor a reference tap to a target SNR:
#     noise_power_dB = (20*log10(h_ref) + ploss_dB - 3.01 - SNR_target) / 2
#
# We override the conf value on the UE command line via the config-lib path
#   channelmod.modellist_rfsimu_1.[0].noise_power_dB   ([0]=DL, [1]=UL)
# confirmed by config_userapi.c:167 -> sprintf(cfgpath, "%s.[%i]", ...).
#
# Signal power scales as h^2, so SNR follows 20*log10(h): a 30 dB anchor at
# tap=1 puts tap=0.1 at 30 - 20 = 10 dB, tap=0.01 at -10 dB, etc.
# ---------------------------------------------------------------------------
TARGET_SNR_DB = args.snr    # SNR assigned to the reference tap (default 30 dB,
                            # so tap=1 -> 30 dB, tap=0.1 -> 10 dB, tap=0.01 -> -10)
REF_TAP = 1.0               # channel tap value that maps to TARGET_SNR_DB
PLOSS_DB = 0.0              # ploss_dB in nrue.uicc.conf (0 on the new stack)
QUAD_OFFSET_DB = 3.01       # 2 noise quadratures vs complex signal power
MODELLIST = "modellist_rfsimu_1"   # channelmod.modellist in nrue.uicc.conf


def snr_to_noise_power_db(target_snr_db, tap_ref=REF_TAP, ploss_dB=PLOSS_DB,
                          quad_offset_dB=QUAD_OFFSET_DB):
    """Noise power (dB) that makes tap `tap_ref` sit at `target_snr_db`."""
    return (20.0 * np.log10(tap_ref) + ploss_dB - quad_offset_dB
            - target_snr_db) / 2.0


# DL = model index [0] (rfsimu_channel_enB0, UE-side).
# UL = model index [1] (rfsimu_channel_ue0, gNB-side); same magnitude as DL.
NOISE_DL_DB = snr_to_noise_power_db(TARGET_SNR_DB)
NOISE_UL_DB = NOISE_DL_DB
NOISE_OVERRIDE = (f"--channelmod.{MODELLIST}.[0].noise_power_dB {NOISE_DL_DB:.4f} "
                  f"--channelmod.{MODELLIST}.[1].noise_power_dB {NOISE_UL_DB:.4f}")
print(f"[tt] tap {REF_TAP} -> {TARGET_SNR_DB} dB  =>  "
      f"noise_power_dB DL={NOISE_DL_DB:.4f} UL={NOISE_UL_DB:.4f}  "
      f"(ploss={PLOSS_DB} dB)")
print(f"[tt] channel noise override: {NOISE_OVERRIDE}")

GNB_CPUS = os.environ.get("TT_GNB_CPUS", "15,16,17,18")   # gNB cores
UE_CPUS = os.environ.get("TT_UE_CPUS", "19")               # all UEs share these cores
start=f'''
services:
    tt-gnb:
        image: tt-gnb:v2
        container_name: tt-gnb
        privileged: true
        cpuset: "{GNB_CPUS}"
        cap_drop:
            - ALL
        cap_add:
            - NET_ADMIN  # for interface bringup
            - NET_RAW    # for ping
        volumes:
            - {TINYTWIN_OAI}:/opt/tt-ran/tt:rw
            - {GNB_CONF}:/opt/tt-ran/etc/gnb.conf
            # bind the real/imag tap files the rfsim C actually opens
            # (channel/ is the tinytwin-oai -> Tiny_Twin symlink); these are
            # (re)written each run by stage_channel() from the chosen channel file
            - {CHANNEL_REAL}:/opt/tt-ran/tt/channel/channel_real.txt
            - {CHANNEL_IMAG}:/opt/tt-ran/tt/channel/channel_imag.txt
            - {CHANNEL_REAL_2}:/opt/tt-ran/tt/channel/channel_real_2.txt
            - {CHANNEL_IMAG_2}:/opt/tt-ran/tt/channel/channel_imag_2.txt
            - {LOGS_GNB}:/opt/tt-ran/etc/logs
            - {RUN_SH}:/opt/tt-ran/run.sh
            - {STOP_SH}:/opt/tt-ran/stop.sh
            - {BUILD_SH}:/opt/tt-ran/build.sh
        # environment:
        #     USE_ADDITIONAL_OPTIONS: --rfsim -E --sa --rfsimulator.options chanmod -T 10 -O /opt/oai-gnb/etc/gnb.conf
        #     ASAN_OPTIONS: detect_leaks=0
        # entrypoint: >
        #     /bin/bash -c "pwd && cd tt/cmake_targets/ran_build/build/ &&
        #     ./nr-softmodem -O ../../../targets/PROJECTS/GENERIC-NR-5GC/CONF/gnb.sa.band78.fr1.106PRB.usrpb210.conf --rfsim -E --sa  --rfsimulator.options chanmod -TP 10 --TTI 1 --SNR 1
        #     exec /bin/bash"
        entrypoint: /bin/bash
        stdin_open: true  # docker run -i
        tty: true        # docker run -t
        # depends_on:
        #     - oai-ext-dn
        networks:
            public_net:
                ipv4_address: 192.168.70.140
        # healthcheck:
        #     test: /bin/bash -c "pgrep nr-softmodem"
        #     interval: 10s
        #     timeout: 5s
        #     retries: 5

'''
end='''
    edgeric:
        container_name: edgeric_v2_2
        # Build info
        image: edgeric/v2
        build:
            context: edgeric-v2
            dockerfile: ../Dockerfile-edgeric
            args:
                OS_VERSION: "24.04"
        # privileged mode is requred only for accessing usb devices
        privileged: true
        ports:
            - "7000:7000"
        # entrypoint: ["/home/EdgeRIC-A-real-time-RIC/srsran_entrypoint.sh"]
        # Extra capabilities always required
        cap_add:
            - SYS_NICE
            - CAP_SYS_PTRACE
        volumes:
            # - ${pwd}/radio_network:/home/EdgeRIC-A-real-time-RIC:rw
            - /tmp/.X11-unix:/tmp/.X11-unix:rw
            - /dev:/dev
            # - ${PWD:-.}:/home/EdgeRIC-A-real-time-RIC:rw
            - ./edgeric-v2:/home/EdgeRIC:rw
        # It creates a file/folder into /config_name inside the container
        # Its content would be the value of the file used to create the config
        # configs:
        #   - gnb_config.yml
        # Customize your desired network mode.
        # current netowrk configuration creastes a private netwoek with both containers attached
        # An alterantive would be `network: host"`. That would expose your host network into the container. It's the easiest to use if the 5gc is not in your PC
        networks:
            public_net:
                ipv4_address: 192.168.70.166
        # Start GNB container after 5gc is up and running
        # depends_on:
        #   gnb:
        #     condition: service_healthy


networks:
    public_net:
        driver: bridge
        external: true
        name:  oai-cn5g-public-net
'''
# edgeric-v2 build context + mount live in the original tti_experiments/ folder;
# point at them by absolute path (kept a plain string to preserve the ${PWD}
# comments above).
end = end.replace("context: edgeric-v2", f"context: {EDGERIC_DIR}")
end = end.replace("- ./edgeric-v2:/home/EdgeRIC:rw",
                  f"- {EDGERIC_DIR}:/home/EdgeRIC:rw")

flag=1

def read_starting(file_name):
    float_values = []
    with open(file_name, 'r') as f:
        for i, line in enumerate(f, start=1):
            # if (i-1) % 3 == 0:
            words = line.split()
            if len(words) >= 1:
                try:
                    float_value = float(words[0])  # Convert the 4th word to float
                    float_values.append(float_value)
                except ValueError:
                    print(f"Cannot convert '{words[0]}' to float on line {i}")
            else:
                print(f"Line {i} does not have 4 words")
    return float_values

def read_exec(file_name):
    float_values = []
    with open(file_name, 'r') as f:
        for i, line in enumerate(f, start=1):
            if i % 3 == 0:
                words = line.split()
                if len(words) >= 4:
                    try:
                        float_value = float(words[2])  # Convert the 4th word to float
                        float_values.append(float_value)
                    except ValueError:
                        print(f"Cannot convert '{words[3]}' to float on line {i}")
                else:
                    print(f"Line {i} does not have 4 words")
    return float_values    

def read_more(file_name):

    all_vals = {}

    ul_snr_values = []
    ul_mcs_values = []
    dl_mcs_values = []
    ul_tpt_values = []
    dl_tpt_values = []
    ul_cqi_values = []
    ul_ack_values = []
    dl_ack_values = []

    ul_snr_ttis = []
    ul_mcs_ttis = []
    dl_mcs_ttis = []
    ul_tpt_ttis = []
    dl_tpt_ttis = []
    ul_cqi_ttis = []
    ul_ack_ttis = []
    dl_ack_ttis = []

    all_metrics = [
    ul_snr_values, ul_mcs_values, dl_mcs_values, ul_tpt_values, dl_tpt_values,
    ul_cqi_values, ul_ack_values, dl_ack_values,
    ul_snr_ttis, ul_mcs_ttis, dl_mcs_ttis, ul_tpt_ttis, dl_tpt_ttis,
    ul_cqi_ttis, ul_ack_ttis, dl_ack_ttis
    ]

    previous_line = None

    with open(file_name, 'r') as f:
        for i, line in enumerate(f, start=1):
            # if (i-1) % 2 == 0:
            words = line.split()
            if len(words) >= 3:
                try:
                    float_value = float(words[2])  # Convert the last word to float
                    if words[0] == 'UL':
                        rnti = words[-1]
                        if rnti not in all_vals.keys():
                            # all_vals[rnti] = {name: [] for name in all_metrics}  # Initialize metric lists
                            all_vals[rnti] = {name: [] for name in [
                                'ul_snr_values', 'ul_mcs_values', 'dl_mcs_values', 'ul_tpt_values', 'dl_tpt_values',
                                'ul_cqi_values', 'ul_ack_values', 'dl_ack_values',
                                'ul_snr_ttis', 'ul_mcs_ttis', 'dl_mcs_ttis', 'ul_tpt_ttis', 'dl_tpt_ttis',
                                'ul_cqi_ttis', 'ul_ack_ttis', 'dl_ack_ttis'
                            ]}  # Initialize metric lists
                        
                        # while(1){    
                        #     rnti = float(words[4])
                        #     if rnti in all_vals.keys():
                        #         break
                        #     else:
                        #         all_vals[rnti] = {name: [] for name in all_metrics}    
                        # }

                        if words[1] == 'SNR:':
                            # refer to previous line
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['ul_snr_ttis'].append(tti)
                            all_vals[rnti]['ul_snr_values'].append(float_value)
                        elif words[1] == 'MCS:':
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['ul_mcs_ttis'].append(tti)
                            all_vals[rnti]['ul_mcs_values'].append(float_value)
                        elif words[1] == 'TPT:':
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['ul_tpt_ttis'].append(tti)
                            all_vals[rnti]['ul_tpt_values'].append(float_value)
                        elif words[1] == 'CQI:':
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['ul_cqi_ttis'].append(tti)
                            all_vals[rnti]['ul_cqi_values'].append(float_value)
                        elif words[1] == 'ACK:':
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['ul_ack_ttis'].append(tti)
                            all_vals[rnti]['ul_ack_values'].append(float_value)
                    elif words[0] == 'DL':
                        rnti = words[-1]
                        if rnti not in all_vals.keys():
                            all_vals[rnti] = {name: [] for name in [
                                'ul_snr_values', 'ul_mcs_values', 'dl_mcs_values', 'ul_tpt_values', 'dl_tpt_values',
                                'ul_cqi_values', 'ul_ack_values', 'dl_ack_values',
                                'ul_snr_ttis', 'ul_mcs_ttis', 'dl_mcs_ttis', 'ul_tpt_ttis', 'dl_tpt_ttis',
                                'ul_cqi_ttis', 'ul_ack_ttis', 'dl_ack_ttis'
                            ]}  # Initialize metric lists
                        if words[1] == 'MCS:':
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['dl_mcs_ttis'].append(tti)
                            all_vals[rnti]['dl_mcs_values'].append(float_value)
                        elif words[1] == 'TPT:':
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['dl_tpt_ttis'].append(tti)
                            all_vals[rnti]['dl_tpt_values'].append(float_value)
                        elif words[1] == 'ACK:':
                            if previous_line:
                                ttis = previous_line.split()
                                tti = int(ttis[2])
                                all_vals[rnti]['dl_ack_ttis'].append(tti)
                            all_vals[rnti]['dl_ack_values'].append(float_value)
                except ValueError:
                    print(f"Cannot convert '{words[-1]}' to float on line {i}")
            else:
                print(f"Line {i} does not have 1 word...")
            previous_line = line
    # return ul_snr_values, ul_snr_values, ul_cqi_values, ul_cqi_ttis, ul_mcs_values, ul_mcs_ttis, dl_mcs_values, dl_mcs_ttis, ul_tpt_values, ul_tpt_ttis, dl_tpt_values, dl_tpt_ttis, ul_ack_values, ul_ack_ttis, dl_ack_values, dl_ack_ttis
    return all_vals

def Convert(snr_ttis, snr_values):
    res_dct = {snr_ttis[i]: snr_values[i] for i in range(len(snr_ttis))}
    return res_dct

def create_docker(i, n_tap):
    # UE2 (and beyond) read a DIFFERENT channel: bind-mount the constant-tap
    # channel_real_2.txt OVER this UE's own channel_real.txt path, so UE2's
    # nr-uesoftmodem opens the constant trace while UE1 keeps the route trace.
    extra = ""
    if (i - 160) >= 2:
        extra = (f"\n            - {CHANNEL_REAL_2}:/opt/tt-ran/tt/channel/channel_real.txt"
                 f"\n            - {CHANNEL_IMAG_2}:/opt/tt-ran/tt/channel/channel_imag.txt")
    template=f'''
    tt-nrue{i-160}:
        image: tt-nrue:v2
        container_name: tt-ue{i-160}
        privileged: true
        environment:
            TT_AGC: "{os.environ.get('TT_AGC', '0')}"
            TT_AGC_MAX_DB: "{os.environ.get('TT_AGC_MAX_DB', '60')}"
        cpuset: "{UE_CPUS}"
        cap_drop:
            - ALL
        cap_add:
            - NET_ADMIN  # for interface bringup
            - NET_RAW    # for ping
        volumes:
            - {TINYTWIN_OAI}:/opt/tt-ran/tt:rw
            - {UE_CONF}:/opt/oai-nr-ue/etc/nr-ue.conf
            - {LOGS_UE}:/opt/oai-nr-ue/etc/logs{extra}
        entrypoint: >
            /bin/bash -c "ls && cd tt/cmake_targets/ran_build/build/ &&
            ./nr-uesoftmodem --uicc0.imsi 0010100000000{i-150} -C 3619200000 -r 106 --numerology 1 --ssb 516 -E --rfsim --rfsimulator.[0].options chanmod -O ../../../ci-scripts/conf_files/nrue.uicc.conf --TAP {n_tap} {NOISE_OVERRIDE} --rfsimulator.[0].serveraddr 192.168.70.140 &&
            exec /bin/bash"
        # entrypoint: /bin/bash
        stdin_open: true  
        tty: true        
        networks:
            public_net:
                ipv4_address: 192.168.70.{i-10}
        devices:
             - /dev/net/tun:/dev/net/tun
        healthcheck:
            test: /bin/bash -c "pgrep nr-uesoftmodem"
            interval: 10s
            timeout: 5s
            retries: 5
 
    '''
    return template

def autoUE():
    global flag
    flag=1
    for ktap in range(start_tap,end_tap+1,4):
        for kk in range(start_ue,end_ue+1,3):
            os.makedirs(out_dir(kk, ktap), exist_ok=True)
            # copy the chosen channel into channel_real.txt (+ zero imag)
            ts("driver_start")
            reuse_stack = False
            tti_offset = 0
            EXPORT_OFF.update(bytes=0, idx=0, cnt=0)
            if args.keep_stack and gnb_alive():
                mark = open(POLICY_MARK).read().strip() if os.path.isfile(POLICY_MARK) else ""
                if mark == POLICY_STR:
                    reuse_stack = True
                    tti_offset = last_tti_count()
                    EXPORT_OFF.update(bytes=os.path.getsize(f"{LOGS_DIR}/snr.txt") if os.path.exists(f"{LOGS_DIR}/snr.txt") else 0,
                                      idx=last_tti_index() or tti_offset, cnt=tti_offset)   # no UE attached -> no TTI Index lines; Count ~ Index
                    print(f"[tt] keep-stack: reusing running gNB (policy {mark}), TTI offset {tti_offset}")
                else:
                    print(f"[tt] keep-stack: running gNB has policy {mark!r} != {POLICY_STR!r} -> full restart")
                    os.system(f"docker exec tt-gnb chmod +x stop.sh; docker exec -d tt-gnb ./stop.sh"); time.sleep(5)
                    os.system(f"docker compose down 2>/dev/null")
            elif args.keep_stack:
                os.system(f"docker compose down 2>/dev/null")   # stale containers from a dead stack
            if reuse_stack:
                os.system("docker compose rm -sf tt-nrue1 tt-nrue2 2>/dev/null")
            stage_channel(CHANNEL_FILE)
            stage_channel_2(UE2_TAP, UE2_WARMUP_TAP)
            time.sleep(10)
            if not reuse_stack:
                ts("core_up_start")
                os.system(f"docker compose -f {OAI_CN_COMPOSE} up -d")
                os.system(f"docker compose -f {EDGERIC_PROM} up -d")
                os.system(f"docker compose -f {EDGERIC_GRAFANA} up -d")
            while flag == 0:
                time.sleep(2)
            

            file=""
            for i in range(161,161+kk):
                file=file+"\n"+create_docker(i,ktap)
            file = start+ file+ end
            print(file)

            
            with open("./docker-compose.yaml","+w") as f:
                f.write(file)
            if not reuse_stack:
                ts("gnb_container_up_start")
                os.system(f"docker compose up -d tt-gnb")
                time.sleep(10)
                os.system(f"docker compose up -d edgeric")
                print("set up ran")
                time.sleep(10)
                os.system(f"docker exec -d edgeric_v2_2 python3 ./muApp3/muApp3_monitor_grafana.py ")
                os.system(f"docker exec tt-gnb chmod +x run.sh build.sh")
                if args.ric_policy != "none":
                    # EdgeRIC closed loop (no rebuild): the agent is opt-in via TT_EDGERIC=1
                    # in the softmodem env; tt_policy.py (mounted at /home/EdgeRIC/muApp_tt)
                    # answers the per-slot metrics stream with per-RNTI RB-share weights.
                    # The policy process dies with the edgeric container at compose down.
                    ric_log = os.path.join(EDGERIC_DIR, "muApp_tt", "policy.log")
                    if os.path.exists(ric_log):
                        os.remove(ric_log)
                    os.system(f"docker exec -d edgeric_v2_2 python3 ./muApp_tt/tt_policy.py "
                              f"--policy {args.ric_policy} --gamma {args.ric_gamma} "
                              f"--w1 {args.ric_w1} {os.environ.get('TT_RIC_EXTRA', '')} --log ./muApp_tt/policy.log")
                    time.sleep(2)
                    os.system(f"docker exec -d -e TT_EDGERIC=1 tt-gnb ./run.sh ")
                else:
                    os.system(f"docker exec -d tt-gnb ./run.sh ")
                ts("gnb_started")
                with open(POLICY_MARK, "w") as fm:
                    fm.write(POLICY_STR + "\n")
            else:
                ts("gnb_reused")
            with open(os.path.join(out_dir(kk, ktap), "run_args.txt"), "w") as fa:
                fa.write(" ".join(sys.argv) + "\n" + repr(vars(args)) + "\n")
            with open(os.path.join(out_dir(kk, ktap), "tti_offset.txt"), "w") as fo:
                fo.write(f"{tti_offset}\n")
                fo.write("bytes=%d idx=%d cnt=%d\n" % (EXPORT_OFF["bytes"], EXPORT_OFF["idx"], EXPORT_OFF["cnt"]))
            #os.system(f"docker exec -d tt-gnb  cd /opt/tt-ran/tt/cmake_targets/ran_build/build/ && ./nr-softmodem -O /opt/tt-ran/tt/targets/PROJECTS/GENERIC-NR-5GC/CONF/gnb.sa.band78.fr1.106PRB.usrpb210.conf --rfsim -E --sa  --rfsimulator.options chanmod --TAP 1 --TTI 1 --SNR 1 --MCS 1 --CQI 1 --TPT 1")
            for i in range(161,161+kk):
                os.system(f"docker compose up -d tt-nrue{i-160}")
                ts(f"ue{i-160}_container_up")
                time.sleep(min((i-160)*12,15))
                #os.system(f"docker exec -it tt-ue{i} ifconfig oaitun_ue1| grep 'inet ' ")

            # for jk in range(161,161+kk): 
            #     os.system(f"""docker exec -d oai-ext-dn bash -c "ping 10.0.0.{jk-159} -c 50 > ./dl_ue{jk-160}.txt" """)
            #     os.system(f"""docker exec -d tt-ue{jk-160} bash -c "ping 10.0.0.1 -c 50 > ./ul_ue{jk-160}.txt" """)
            # time.sleep(1)
            # os.system(f"""top -bn6 > ./plot/ue{kk}_{ktap}/ping_cpumem.txt """)
            # time.sleep(6)


            # for jk in range(161,161+kk): 
            #     os.system(f"docker cp oai-ext-dn:/tmp/dl_ue{jk-160}.txt ./plot/ue{kk}_{ktap}/dl_ue{jk-160}.txt")
            #     os.system(f"docker cp tt-ue{jk-160}:/opt/tt-ran/ul_ue{jk-160}.txt ./plot/ue{kk}_{ktap}/ul_ue{jk-160}.txt")

            # Clear any stale iperf (client/server) from a prior scenario, then
            # WAIT for each UE's radio tunnel (oaitun_ue1 -> 10.0.0.x) to come up
            # before starting traffic. Without this, if the tunnel isn't ready the
            # DL server fails to bind 10.0.0.x (-> DL=0) and the UL client's
            # -B 10.0.0.x falls back to the docker bridge, logging a bogus
            # ~40 Gbit/s wire-speed flow instead of the real radio goodput.
            os.system("docker exec oai-ext-dn pkill -9 iperf 2>/dev/null; true")
            # The SMF does not always hand UE1 10.0.0.1 (a stale or replayed PDU
            # session advances the pool), so discover each UE's ACTUAL tunnel IP
            # instead of assuming 10.0.0.{ue}; everything downstream (DL server
            # bind, DL client target, UL client -B) uses the discovered IP.
            ue_tun_ip = {}
            for ik in range(161,161+kk):
                ue = ik-160
                os.system(f"docker exec tt-ue{ue} pkill -9 iperf 2>/dev/null; true")
                ip = ""
                for _ in range(40):
                    ip = os.popen(
                        f"docker exec tt-ue{ue} ip -4 addr show oaitun_ue1 2>/dev/null "
                        f"| awk '/inet 10\\.0\\.0\\./{{split($2,a,\"/\"); print a[1]; exit}}'"
                    ).read().strip()
                    if ip:
                        break
                    time.sleep(1)
                if ip:
                    ue_tun_ip[ue] = ip
                    print(f"[tt] tt-ue{ue} oaitun_ue1 = {ip} is UP -> iperf over radio")
                    ts(f"ue{ue}_tunnel_up")
                else:
                    ue_tun_ip[ue] = f"10.0.0.{ik-159}"
                    print(f"[tt] WARN tt-ue{ue} oaitun_ue1 did NOT come up in 40s; "
                          f"iperf may be unreliable for this scenario")
            for ik in range(161,161+kk):
                ue = ik-160
                # DL receiver (UDP, at the UE) and UL receiver (TCP, at oai-ext-dn).
                # stdbuf -oL => per-line flush so the .txt fills live; -fk => kbps.
                os.system(f'docker exec -d tt-ue{ue} bash -c '
                          f'"stdbuf -oL iperf -s -u -i 1 -fk -B {ue_tun_ip[ue]} > /tmp/iperf_dl.txt 2>&1"')
                os.system(f'docker exec -d oai-ext-dn bash -c '
                          f'"stdbuf -oL iperf -s {UL_U} -i 1 -fk -B 192.168.70.135 -p 52{ik-149} > /tmp/iperf_ul_ue{ue}.txt 2>&1"')
            time.sleep(2)
            for jk in range(161,161+kk):
                os.system(f"docker exec -d oai-ext-dn iperf -u -t 86400 -i 1 -fk -B 192.168.70.135 {DL_B} -c {ue_tun_ip[jk-160]}")
                os.system(f"docker exec -d tt-ue{jk-160} iperf {UL_U} -t 86400 -i 1 -fk -c 192.168.70.135 {UL_B} -B {ue_tun_ip[jk-160]} -p 52{jk-149}")
            time.sleep(5)
            ts(f"iperf_started gnb_tti={last_tti_count()}")
            app_stop = None
            if args.app_model == "mqtt":
                import threading
                os.makedirs(out_dir(kk, ktap), exist_ok=True)
                app_stop = threading.Event()
                threading.Thread(target=mqtt_app_model, daemon=True,
                                 args=(kk, ue_tun_ip, app_stop, os.path.join(out_dir(kk, ktap), "app_mqtt.log"))).start()
            os.system(f"""top -bn6 > {out_dir(kk, ktap)}/iperf_cpumem.txt """)
            #test
            # traffic window: plain sleep, or (with --coverage-tti) poll the
            # gNB's live snr.txt and stop once the channel has fully played.
            # The first 90 s are never trusted (file may briefly be stale from
            # the previous scenario before the fresh gNB rewrites it).
            if args.coverage_tti > 0:
                # grep 'TTI Count', not 'TTI Index': when the UL goes out of
                # sync only TTI Count / UL ACK lines keep appearing, and if the
                # gNB stops logging altogether the stall-break below ends the
                # window instead of burning the whole cap.
                t0 = time.time()
                last_tti, prev_tti, stall = 0, -1, 0
                iperf_restarts = 0
                while time.time() - t0 < args.duration:
                    time.sleep(10)
                    out = os.popen(f"tail -c 100000 {LOGS_DIR}/snr.txt 2>/dev/null "
                                   f"| grep 'TTI Count' | tail -1").read().split()
                    try:
                        last_tti = int(out[-1])
                    except (ValueError, IndexError):
                        last_tti = 0

                    # RLF-recovery watchdog: after an RRC re-establishment the
                    # UE's oaitun_ue1 is torn down and recreated (possibly with
                    # a new IP), which breaks the -B-bound iperf client so
                    # goodput stays 0 even though the radio recovered. Each
                    # poll, re-discover the tunnel IP and if the UL client died
                    # or the IP changed, restart iperf against the current IP
                    # so delivered throughput actually recovers from the RLF.
                    if args.app_model == "legacy" and time.time() - t0 > 60:
                        for ik in range(161, 161 + kk):
                            ue = ik - 160
                            cur_ip = os.popen(
                                f"docker exec tt-ue{ue} ip -4 addr show oaitun_ue1 "
                                f"2>/dev/null | awk '/inet 10\\.0\\.0\\./"
                                f"{{split($2,a,\"/\"); print a[1]; exit}}'"
                            ).read().strip()
                            if not cur_ip:
                                continue  # UE still down (outage) - nothing to do
                            alive = os.popen(
                                f"docker exec tt-ue{ue} pgrep -f "
                                f"'iperf .*-c 192.168.70.135' 2>/dev/null"
                            ).read().strip()
                            if alive and cur_ip == ue_tun_ip[ue]:
                                continue  # client running on the right IP
                            # restart UL (and DL) iperf against the current IP
                            os.system(f"docker exec tt-ue{ue} pkill -9 iperf 2>/dev/null; true")
                            os.system(f"docker exec oai-ext-dn pkill -9 -f 'iperf .*-c {ue_tun_ip[ue]}' 2>/dev/null; true")
                            os.system(f'docker exec -d tt-ue{ue} bash -c '
                                      f'"stdbuf -oL iperf -s -u -i 1 -fk -B {cur_ip} >> /tmp/iperf_dl.txt 2>&1"')
                            os.system(f"docker exec -d oai-ext-dn iperf -u -t 86400 -i 1 -fk -B 192.168.70.135 {DL_B} -c {cur_ip}")
                            os.system(f"docker exec -d tt-ue{ue} iperf {UL_U} -t 86400 -i 1 -fk -c 192.168.70.135 {UL_B} -B {cur_ip} -p 52{ik-149}")
                            ue_tun_ip[ue] = cur_ip
                            iperf_restarts += 1
                            print(f"[tt] RLF-recovery: restarted iperf for ue{ue} "
                                  f"on {cur_ip} (restart #{iperf_restarts}, TTI {last_tti})")

                    if time.time() - t0 <= 90:
                        continue
                    if last_tti - tti_offset >= args.coverage_tti:
                        print(f"[tt] coverage: TTI {last_tti} - offset {tti_offset} >= {args.coverage_tti} "
                              f"after {time.time()-t0:.0f}s -> ending traffic window")
                        ts(f"coverage_reached gnb_tti={last_tti}")
                        break
                    stall = stall + 10 if last_tti == prev_tti else 0
                    prev_tti = last_tti
                    if stall >= 180:
                        print(f"[tt] WARN gNB log stalled 180s at TTI {last_tti} "
                              f"(UL dead / gNB hung) -> ending traffic window early")
                        break
                if 0 < last_tti - tti_offset < args.coverage_tti and stall < 180:
                    print(f"[tt] WARN duration cap {args.duration}s hit at "
                          f"TTI {last_tti} < {args.coverage_tti} (route truncated)")
            else:
                time.sleep(args.duration) # traffic window (--duration)
            if app_stop is not None:
                app_stop.set()
            ts("traffic_end")
            if not args.keep_stack:
                print("kill gnb")
                os.system(f"docker exec tt-gnb chmod +x stop.sh ")
                os.system(f"docker exec -d tt-gnb ./stop.sh ")
                time.sleep(5)

            # pull iperf goodput-vs-time logs out before the containers are removed
            os.makedirs(out_dir(kk, ktap), exist_ok=True)
            for ik in range(161,161+kk):
                ue = ik-160
                os.system(f"docker cp tt-ue{ue}:/tmp/iperf_dl.txt {out_dir(kk, ktap)}/iperf_dl_ue{ue}.txt")
                os.system(f"docker cp oai-ext-dn:/tmp/iperf_ul_ue{ue}.txt {out_dir(kk, ktap)}/iperf_ul_ue{ue}.txt")
            if args.ric_policy != "none":
                os.system(f"cp {os.path.join(EDGERIC_DIR, 'muApp_tt', 'policy.log')} "
                          f"{out_dir(kk, ktap)}/ric_policy.log")
                os.system(f"grep -a EdgeRIC {TINYTWIN_OAI}/cmake_targets/ran_build/build/gnb.log "
                          f"> {out_dir(kk, ktap)}/gnb_edgeric.log")

            if args.keep_stack:
                # leave core+gNB+EdgeRIC running for the next run; drop the UEs and the UL servers
                os.system("docker compose rm -sf tt-nrue1 tt-nrue2 2>/dev/null")
                os.system("docker exec oai-ext-dn pkill -9 iperf 2>/dev/null; true")
            else:
                os.system(f"docker compose down")
                os.system(f"docker compose -f {EDGERIC_GRAFANA} down")
                os.system(f"docker compose -f {EDGERIC_PROM} down")
                os.system(f"docker compose -f {OAI_CN_COMPOSE} down")
            ts("teardown_done")


            flag=0
        
    

def processDATA():
    global flag
    time.sleep(2)

    # ul_snr_values_a = []
    # ul_mcs_values_a = []
    # dl_mcs_values_a = []
    # ul_tpt_values_a = []
    # dl_tpt_values_a = []
    # ul_cqi_values_a = []

    # ul_snr_ttis_a = []
    # ul_mcs_ttis_a = []
    # dl_mcs_ttis_a = []
    # ul_tpt_ttis_a = []
    # dl_tpt_ttis_a = []
    # ul_cqi_ttis_a = []

    for ktap in range(start_tap,end_tap+1,4):

        for kk in range(start_ue,end_ue+1,3):

            flag=1
            while flag == 1:
                time.sleep(2)

            # # read from TTI file
            # ### @ALI: change this to whatever file you would like to point
            # vals_tti = read_starting("../../../logs/tti.txt")
            # diff_tti = [vals_tti[i] - vals_tti[i - 1] for i in range(1, len(vals_tti))]
            # diff_tti = [diff_tti[i]/1000000000 for i in range(1, len(diff_tti))]

            # tti = np.array(diff_tti)
            # tti = [max(0, tti_val) for tti_val in tti]
            # # remove all zero values
            # tti = [tti_val for tti_val in tti if tti_val > 0]
            # mean_tti = np.mean(tti)

            # size = 100000

            # # CCDFs of various TTI times across 100,000 instances
            # tti = tti[:size]
            # sorted_tti = np.sort(tti)
            # p1 = np.linspace(0, 1, len(tti))

            # # 8 subplots
            # fig, axes = plt.subplots(2, 4, figsize=(20, 10), dpi=150)

            # # plot CCDF
            # ax1 = axes[0, 0]
            # ax1.plot(sorted_tti, 1 - p1, label='1 Tap', linewidth=2)

            # # add a red vertical line at x=0.001 --> 3GPP TTI timing
            # ax1.axvline(x=0.001, color='red', linestyle='--', linewidth=2)

            # ax1.set_xlabel('TTI Times (s)', fontsize=14)
            # ax1.set_ylabel('$CCDF$', fontsize=14)
            # ax1.set_title('TTI Variation With Number Of Taps (CCDF)', fontsize=16)

            # # Set x-axis limit
            # ax1.set_xlim(0, 0.01)

            # # Customize the grid
            # ax1.grid(True, which='both', linestyle='--', linewidth=0.7, color='gray')

            # # Add minor ticks for a finer grid
            # ax1.minorticks_on()
            # ax1.grid(which='minor', linestyle=':', linewidth=0.5, color='lightgray')

            # ax1.legend()  # Add legend

            # plt.savefig("tti_variation_ccdf.png", format="png", dpi=150)

            # ### read MAC metrics
            # # define all_vals

            # # ul_snr_values = []
            # # ul_mcs_values = []
            # # dl_mcs_values = []
            # # ul_tpt_values = []
            # # dl_tpt_values = []
            # # ul_cqi_values = []

            # # ul_snr_ttis = []
            # # ul_mcs_ttis = []
            # # dl_mcs_ttis = []
            # # ul_tpt_ttis = []
            # # dl_tpt_ttis = []
            # # ul_cqi_ttis = []

            # all_vals = read_more("../../../logs/snr.txt")

            # # ul_snr_values_a.append(ul_snr_values)
            # # ul_mcs_values_a.append(ul_mcs_values)
            # # dl_mcs_values_a.append(dl_mcs_values)
            # # ul_tpt_values_a.append(ul_tpt_values)
            # # dl_tpt_values_a.append(dl_tpt_values)
            # # ul_cqi_values_a.append(ul_cqi_values)

            # # ul_snr_ttis_a.append(ul_snr_ttis)
            # # ul_mcs_ttis_a.append(ul_mcs_ttis)
            # # dl_mcs_ttis_a.append(dl_mcs_ttis)
            # # ul_tpt_ttis_a.append(ul_tpt_ttis)
            # # dl_tpt_ttis_a.append(dl_tpt_ttis)
            # # ul_cqi_ttis_a.append(ul_cqi_ttis)

            # # Plot on the second subplot (0, 1)
            # ax2 = axes[0, 1]

            # for rnti in all_vals.keys():
            #     ax2.plot(all_vals[rnti]['ul_mcs_ttis'], all_vals[rnti]['ul_mcs_values'], label=f'{rnti} UL MCS')
            #     ax2.plot(all_vals[rnti]['dl_mcs_ttis'], all_vals[rnti]['dl_mcs_values'], label=f'{rnti} DL MCS')

            # # Adding labels and title
            # ax2.set_xlabel('(TTI) Index')
            # ax2.set_ylabel('MCS')
            # ax2.set_title('MCS Variation')

            # # Adding legend
            # ax2.legend()

            # # Displaying the plot
            # # plt.tight_layout()
            # # plt.show()

            # cumulative_dl_tpt_values = []
            # cumulative_ul_tpt_values = []

            # # # Plot on the third subplot (0, 2)
            # # ax3 = axes[0, 2]
            
            # # # ul_cumulative = []
            # # # dl_cumulative = []
            # # # for rnti in all_vals.keys():
            # # #     # Assuming tpt_ttis and tpt_values are already defined
            # # #     ul_tpt = Convert(all_vals[rnti]['ul_tpt_ttis'], all_vals[rnti]['ul_tpt_values'])
            # # #     dl_tpt = Convert(all_vals[rnti]['dl_tpt_ttis'], all_vals[rnti]['dl_tpt_values'])

            # # WINDOW_SIZE = 1000
            # # cumulative_tpt = 0

            # # # Iterate through the keys of tpt
            # # for key in ul_tpt:
            # #     for rnti in 
            # #     cumulative_tpt += ul_tpt[key]
            # #     if key % WINDOW_SIZE == 0:
            # #         cumulative_ul_tpt_values.append(cumulative_tpt)
            # #         cumulative_tpt = 0

            # #     cumulative_tpt = 0

            # #     # Iterate through the keys of tpt
            # #     for key in dl_tpt:
            # #         cumulative_tpt += dl_tpt[key]
            # #         if key % WINDOW_SIZE == 0:
            # #             cumulative_dl_tpt_values.append(cumulative_tpt)
            # #             cumulative_tpt = 0   




            # # # Plotting the cumulative TPT values
            # # ax3.plot(ul, label='UL TPT')
            # # ax3.plot(dl, label='DL TPT')

            # # # Adding labels and title
            # # ax3.set_xlabel('(TTI) Index')
            # # ax3.set_ylabel('TPT')
            # # ax3.set_title('UL and DL Traffic at capacity')

            # # # Adding legend
            # # ax3.legend()

            # # plotting on the fourth plot
            # ax4 = axes[0, 3]

            # for rnti in all_vals.keys():
            #     ax4.plot(all_vals[rnti]['ul_tpt_ttis'], all_vals[rnti]['ul_tpt_values'], label=f'{rnti} UL TPT')
            #     ax4.plot(all_vals[rnti]['dl_tpt_ttis'], all_vals[rnti]['dl_tpt_values'], label=f'{rnti} DL TPT')

            # # Adding labels and title
            # ax4.set_xlabel('(TTI) Index')
            # ax4.set_ylabel('Bytes')
            # ax4.set_title('Per UE Throughput Variation')

            # # Adding legend
            # ax4.legend()

            # ## plot on the 5th subplot
            # ax5 = axes[1, 0]

            # # Plotting the cumulative CQI values
            # for rnti in all_vals.keys():
            #     ax5.plot(all_vals[rnti]['ul_cqi_ttis'], all_vals[rnti]['ul_cqi_values'], label=f'{rnti} UL CQI')

            # # Adding labels and title
            # ax5.set_xlabel('(TTI) Index')
            # ax5.set_ylabel('CQI')
            # ax5.set_title('UL CQI Variation')

            # # Adding legend
            # ax5.legend()

            # # Displaying the plot
            # # plt.tight_layout()
            # # plt.show()

            # ## plot 6th subplot
            # ax6 = axes[1, 1]

            # # Plotting the cumulative SNR values
            # for rnti in all_vals.keys():
            #     ax6.plot(all_vals[rnti]['ul_snr_ttis'], all_vals[rnti]['ul_snr_values'], label=f'{rnti} UL SNR')
            #     # ax5.plot(ul_snr_values, label='UL SNR')

            # # Adding labels and title
            # ax6.set_xlabel('(TTI) Index')
            # ax6.set_ylabel('SNR')
            # ax6.set_title('UL SNR Variation')

            # # Adding legend
            # ax6.legend()

            # # Displaying the plot
            # # plt.tight_layout()
            # # plt.show()

            # ## plot 6th subplot
            # ax7 = axes[1, 2]

            # # Plotting the ACK status
            # for rnti in all_vals.keys():
            #     ax7.plot(all_vals[rnti]['ul_ack_ttis'], all_vals[rnti]['ul_ack_values'], label=f'{rnti} UL ACKs')
            #     ax7.plot(all_vals[rnti]['dl_ack_ttis'], all_vals[rnti]['dl_ack_values'], label=f'{rnti} DL ACKs')

            # # Adding labels and title
            # ax7.set_xlabel('(TTI) Index')
            # ax7.set_ylabel('ACKs')
            # ax7.set_title('ACK Status')

            # # Adding legend
            # ax7.legend()

            # # Displaying the plot
            # # plt.tight_layout()
            # # plt.show()

            # fig.savefig("plotting.png", format="png", dpi=150)

            #os.system(f"mkdir ./plot/ue{kk}_{sys.argv[2]}")
            
            os.makedirs(out_dir(kk, ktap), exist_ok=True)
            export_gnb_logs(out_dir(kk, ktap))
            # os.system(f"cp plotting.png ./plot/ue{kk}_{ktap}/plotting.png")

if __name__ == "__main__":
    

    thread_audoUE = threading.Thread(target=autoUE)

    thread_processDATA = threading.Thread(target=processDATA)

    thread_audoUE.start()
    thread_processDATA.start()

    thread_audoUE.join()
    thread_processDATA.join()

    print("Done!")