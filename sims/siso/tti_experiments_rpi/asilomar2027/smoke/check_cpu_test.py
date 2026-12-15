#!/usr/bin/env python3
"""check_cpu_test.py -- did the uplink MCS follow the SNR ramp and reach 28?

  python3 check_cpu_test.py <run dir>        default: $CAPP_DATA/smoke/cpu_test

Reads the gNB's per-TTI metrics (snr.txt) of the run made by run_cpu_test.sh and the ramp timing from
channel/cpu_test/channel_manifest.json. Prints a table (4 simulated seconds per line), PASS/FAIL lines and writes
cpu_test.png into the run folder. Exit status 0 = all checks passed.

Checks:
  1. MCS reaches 28: at the top of the ramp (36 dB hold) the median UE1 uplink MCS is 27 or more and 28 occurs.
  2. MCS ramps:      along the ramp the 4 s medians start low (10 or less at 10 to 12 dB), end at 27 or more
                     and never fall by more than 3 from one step to the next.
  3. Speed:          the simulator runs at 1000 TTIs per wall-clock second or more (1600 = real time).
A computer that is too slow, or cores that are not isolated, shows as an MCS that stays low at high SNR.
"""
import json, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import runstats as rs  # noqa: E402

TT_ROOT = os.path.abspath(os.path.join(HERE, *[os.pardir] * 5))
DEFAULT = os.path.join(os.environ.get("CAPP_DATA") or os.path.join(os.path.dirname(os.path.dirname(TT_ROOT)),
                       "data", "tti_experiments_rpi", "asilomar2027"), "smoke", "cpu_test")
run = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
man = json.load(open(os.path.join(TT_ROOT, "channel", "cpu_test", "channel_manifest.json")))
seg = man["segments"]
a, r0, r1, b = seg["low"]["first_tti"], seg["ramp"]["first_tti"], seg["ramp"]["last_tti"], seg["high"]["last_tti"]
BIN = 4 * 1600                                                      # 4 simulated seconds


def chan_db(tti):                                                    # SNR the channel file gives UE1 at this TTI
    for s in seg.values():
        if s["first_tti"] <= tti < s["last_tti"]:
            return s["start_db"] + (s["end_db"] - s["start_db"]) * (tti - s["first_tti"]) / (s["last_tti"] - s["first_tti"])
    return seg["high"]["end_db"]


R = rs.parse_snr(run)
ue2, ue1 = rs.split_ues(R, a, b)
med = lambda v, lo, hi: float(np.median(v[(v[:, 0] >= lo) & (v[:, 0] < hi), 1])) if ((v[:, 0] >= lo) & (v[:, 0] < hi)).any() else float("nan")
print(f"run: {run}")
print(f"{'sim time s':>10s} {'channel dB':>10s} {'PUSCH SNR dB':>12s} {'UE1 MCS median':>14s} {'max':>4s}")
edges = np.arange(r0, b, BIN)
c_db, c_mcs = [], []
for lo in edges:
    hi = min(lo + BIN, b)
    m = ue1["mcs"][(ue1["mcs"][:, 0] >= lo) & (ue1["mcs"][:, 0] < hi), 1]
    cd = chan_db((lo + hi) / 2)
    print(f"{lo / 1600:5.0f}-{hi / 1600:4.0f} {cd:10.1f} {med(ue1['snr'], lo, hi):12.1f} {np.median(m) if len(m) else float('nan'):14.1f} {m.max() if len(m) else float('nan'):4.0f}")
    if hi <= r1 and len(m):
        c_db.append(cd); c_mcs.append(np.median(m))
top = ue1["mcs"][(ue1["mcs"][:, 0] >= seg["high"]["first_tti"]) & (ue1["mcs"][:, 0] < b), 1]
top_med, top_max = (float(np.median(top)), float(top.max())) if len(top) else (float("nan"), float("nan"))
drop = max([c_mcs[i] - c_mcs[i + 1] for i in range(len(c_mcs) - 1)] or [0])   # largest fall between two 4 s steps
try:
    rate = rs.tti_rate(run)[0]
except Exception:
    rate = float("nan")
ue2_mcs = med(R[ue2]["mcs"], r0, b)
iso = open("/sys/fs/cgroup/system.slice/cpuset.cpus.effective").read().strip() if os.path.exists("/sys/fs/cgroup/system.slice/cpuset.cpus.effective") else "?"
checks = [
    ("MCS reaches 28", top_med >= 27 and top_max >= 28, f"median {top_med:.0f}, max {top_max:.0f} at the 36 dB hold"),
    ("MCS ramps with the SNR", bool(c_mcs) and c_mcs[0] <= 10 and c_mcs[-1] >= 27 and drop <= 3,
     f"{c_mcs[0]:.0f} at {c_db[0]:.0f} dB -> {c_mcs[-1]:.0f} at {c_db[-1]:.0f} dB, largest fall between two steps {drop:.0f}" if c_mcs else "no UE1 MCS on the ramp"),
    ("simulator speed", rate >= 1000, f"{rate:.0f} TTIs per wall-clock second ({rate / 1600:.2f}x real time)"),
]
print(f"UE2 (constant 20 dB): median MCS {ue2_mcs:.0f}.  Host tasks are confined to cores {iso}.")
for name, ok, detail in checks:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

fig, (ax1, ax2) = plt.subplots(2, 1, figsize=(7, 5), sharex=True)
w = lambda v: v[(v[:, 0] >= a) & (v[:, 0] < b)]
s, m, m2 = w(ue1["snr"]), w(ue1["mcs"]), w(R[ue2]["mcs"])
tt = np.arange(a, b, 160)
ax1.plot(tt / 1600, [chan_db(t) for t in tt], color="#898781", lw=1.5, ls="--", label="channel file")
ax1.plot(s[:, 0] / 1600, s[:, 1], color="#08519c", lw=0.8, label="UE1 PUSCH SNR at the gNB")
ax1.set_ylabel("SNR (dB)"); ax1.legend(frameon=False, loc="upper left")
ax2.plot(m2[:, 0] / 1600, m2[:, 1], color="#c3c2b7", lw=0.8, label="UE2 (constant 20 dB)")
ax2.plot(m[:, 0] / 1600, m[:, 1], color="#08519c", lw=0.8, label="UE1")
ax2.axhline(28, color="#898781", lw=0.8, ls=":")
ax2.set_ylabel("Uplink MCS"); ax2.set_xlabel("Simulated time (s)"); ax2.set_ylim(-1, 30); ax2.legend(frameon=False, loc="lower right")
for ax in (ax1, ax2):
    ax.grid(color="#e1e0d9", lw=0.6); ax.spines[["top", "right"]].set_visible(False)
ok_all = all(ok for _, ok, _ in checks)
ax1.set_title(f"CPU smoke test: {'PASS' if ok_all else 'FAIL'}  ({rate:.0f} TTI/s, MCS {top_med:.0f} at 36 dB)", loc="left", fontsize=10)
fig.tight_layout(); fig.savefig(os.path.join(run, "cpu_test.png"), dpi=150)
print("wrote", os.path.join(run, "cpu_test.png"))
sys.exit(0 if ok_all else 1)
