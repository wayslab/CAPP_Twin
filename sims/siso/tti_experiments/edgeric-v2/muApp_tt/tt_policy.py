#!/usr/bin/env python3
"""tt_policy.py -- EdgeRIC muApp: per-RNTI RB-share weights for the TinyTwin gNB.

No gNB rebuild: the gNB (started with TT_EDGERIC=1) publishes per-UE metrics
every DL slot on tcp://192.168.70.140:5555 and, in the same slot, polls
tcp://192.168.70.166:5556 for a SchedulingWeights message.  The agent
normalises the received weights to sum 1 and caps each UE's UL/DL grant at
w_i * bwp_size PRBs (gNB_scheduler_{ul,dl}sch_default_policies.c).  Because the
agent CLEARS its weight map on every DL slot that brings no message, this
script answers EVERY metrics report with exactly one weight message
(rate-matched).  Do NOT send faster than the gNB reads: the gNB's SUB sets
ZMQ_CONFLATE after connect(), which is ineffective, so a faster sender builds
a FIFO backlog (zmq HWM + TCP buffers) and the gNB applies weights that are
tens of seconds to minutes old (seen in the first maxmin-g3 sweep: caps
engaged 50-130 s after the policy changed).  One reply per report keeps the
queue empty; a slot whose reply arrives late is simply uncapped for that slot.

Policies
  maxmin  w_i ∝ se_i^-gamma     se_i = effective spectral efficiency from the
                                UE's PUSCH SNR (EWMA).  gamma=1: equal UL rate
                                (max-min fair: the low-SNR UE takes PRBs until
                                both rates match); gamma=0: equal PRB split;
                                gamma>1: low-SNR UE takes even more.
  fixed   w = (w1, 1-w1)        by attach order (first-seen RNTI gets w1).
  pf      no weights sent       (control: stock PF, the agent falls through).

Usage (inside the edgeric container, cwd /home/EdgeRIC):
  python3 ./muApp_tt/tt_policy.py --policy maxmin --gamma 1 --log ./muApp_tt/policy.log
"""
import argparse
import math
import os
import sys
import threading
import time

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from edgeric_messenger import EdgericMessenger  # noqa: E402

ap = argparse.ArgumentParser()
ap.add_argument("--policy", default="maxmin", choices=["maxmin", "fixed", "pf"])
ap.add_argument("--gamma", type=float, default=1.0, help="maxmin exponent (1 = equal rate)")
ap.add_argument("--w1", type=float, default=0.3, help="fixed: share of the first-attached UE")
ap.add_argument("--se-eff", type=float, default=0.6, help="se = se_eff*log2(1+snr) (OAI-ish)")
ap.add_argument("--se-max", type=float, default=5.5, help="cap: MCS28 ~ 5.5 b/s/Hz")
ap.add_argument("--se-min", type=float, default=0.15)
ap.add_argument("--snr-alpha", type=float, default=0.05, help="EWMA of per-report PUSCH SNR")
ap.add_argument("--min-share", type=float, default=0.05, help="floor on any UE's share")
ap.add_argument("--stale", type=float, default=3.0, help="drop an RNTI not reported for this long (s)")
ap.add_argument("--grace", type=float, default=0.0,
                help="leave an RNTI out of the weight message for its first GRACE seconds, so the gNB does not cap it. "
                     "A re-established UE gets a new RNTI and must receive its RRCReconfiguration uncapped; with a small "
                     "share (the replaced RNTI keeps its share until --stale) the gNB sends it in 5-PRB pieces and can "
                     "deadlock. 0 = old behaviour. Use with a short --stale, e.g. 0.2.")
ap.add_argument("--log", default="./muApp_tt/policy.log")
args = ap.parse_args()

m = EdgericMessenger(socket_type="weights")
lock = threading.Lock()
ue = {}          # rnti -> dict(snr=ewma dB, cqi, rx, seen=wall, order=attach idx)
order_ctr = [0]
ran_tti = [0]
n_reports = [0]


def se_of(snr_db):
    se = args.se_eff * math.log2(1.0 + 10.0 ** (snr_db / 10.0))
    return min(max(se, args.se_min), args.se_max)


def ingest(tti, d):
    """fold one metrics report into the per-RNTI state."""
    now = time.time()
    with lock:
        ran_tti[0] = tti
        n_reports[0] += 1
        for rnti, v in d.items():
            e = ue.get(rnti)
            if e is None:
                e = ue[rnti] = {"snr": None, "cqi": 0, "rx": 0.0, "seen": now, "first": now, "order": order_ctr[0]}
                order_ctr[0] += 1
            e["seen"] = now
            e["cqi"] = v["cqi"]
            e["rx"] = v["rx_bytes"]
            s = v["snr"]
            if s and s > -20.0:                 # 0.0 = no PUSCH this slot -> keep last
                e["snr"] = s if e["snr"] is None else (1 - args.snr_alpha) * e["snr"] + args.snr_alpha * s
        for r in [r for r, e in ue.items() if now - e["seen"] > args.stale]:
            del ue[r]


def weights_now():
    """-> list [rnti, w, rnti, w, ...] (sum 1) or None."""
    now = time.time()
    with lock:
        live = {r: dict(e) for r, e in ue.items() if now - e["first"] >= args.grace}
    if not live:
        return None, {}
    rntis = sorted(live, key=lambda r: live[r]["order"])
    if args.policy == "fixed":
        raw = [args.w1 if i == 0 else (1 - args.w1) / max(1, len(rntis) - 1) for i in range(len(rntis))]
    else:  # maxmin
        raw = []
        for r in rntis:
            snr = live[r]["snr"]
            se = args.se_max if snr is None else se_of(snr)
            raw.append(se ** (-args.gamma))
    tot = sum(raw)
    w = [x / tot for x in raw]
    if len(w) > 1:
        w = [max(x, args.min_share) for x in w]
        tot = sum(w)
        w = [x / tot for x in w]
    out = []
    for r, x in zip(rntis, w):
        out += [r, x]
    return out, {r: (live[r]["snr"], x, live[r]["rx"]) for r, x in zip(rntis, w)}


def main():
    logf = open(args.log, "a", buffering=1)
    logf.write(f"# tt_policy start {time.strftime('%F %T')} args={vars(args)}\n")
    logf.write("# wall ran_tti sends/s reports/s | rnti snr_db share rx_ewma ...\n")
    n_send = 0
    last_log = time.time()
    last_reports = 0
    while True:
        tti, d = m.get_metrics(False)          # blocking recv, CONFLATE (set before connect) -> latest
        ingest(tti, d)
        if args.policy != "pf":
            w, info = weights_now()
            if w:
                m.send_scheduling_weight(tti, w, False)   # exactly one reply per report
                n_send += 1
        now = time.time()
        if now - last_log >= 1.0:
            with lock:
                nr = n_reports[0]
            _, info = weights_now()
            cells = " ".join(f"{r:04x} {('%.1f' % s) if s is not None else 'na'} {x:.3f} {rx:.0f}"
                             for r, (s, x, rx) in info.items())
            logf.write(f"{now:.3f} {ran_tti[0]} {n_send/(now-last_log):.0f} "
                       f"{(nr-last_reports)/(now-last_log):.0f} | {cells}\n")
            n_send = 0
            last_reports = nr
            last_log = now


if __name__ == "__main__":
    main()
