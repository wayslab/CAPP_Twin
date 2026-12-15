#!/usr/bin/env python3
"""check_agc_test.py -- does UE1 reconnect after the fade, without and with the UE AGC?

  python3 check_agc_test.py <folder with agc_off/ and agc_on/>       default: $CAPP_DATA/smoke/agc_test

Reads the gNB's per-TTI metrics (snr.txt) of the two runs made by run_agc_test.sh and the fade timing from
channel/agc_test/channel_manifest.json. "Connected" means the gNB receives PUSCH from UE1; an outage is a gap of
more than 0.5 s. Prints one line per run, PASS/FAIL lines and writes agc_test.png. Exit status 0 = all checks passed.

Checks:
  1. Without the AGC, UE1 does not come back: no UE1 PUSCH in the last 20 s of the run.
  2. With the AGC, UE1 reconnects: UE1 PUSCH is back within 10 s after the channel returns to 15 dB and
     is there in the last 20 s of the run.
The UE's downlink copy of the channel file runs about 5 % ahead of the gNB's uplink copy, so the downlink fades
about 3 s earlier than the uplink and the link drops then.
"""
import json, os, sys
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import runstats as rs  # noqa: E402

TT_ROOT = os.path.abspath(os.path.join(HERE, *[os.pardir] * 5))
DEFAULT = os.path.join(os.environ.get("CAPP_DATA") or os.path.join(os.path.dirname(os.path.dirname(TT_ROOT)),
                       "data", "tti_experiments_rpi", "asilomar2027"), "smoke", "agc_test")
root = sys.argv[1] if len(sys.argv) > 1 else DEFAULT
man = json.load(open(os.path.join(TT_ROOT, "channel", "agc_test", "channel_manifest.json")))
seg = man["segments"]
a, f0, f1, b = seg["before"]["first_tti"], seg["fade_down"]["first_tti"], seg["fade_up"]["last_tti"], seg["after"]["last_tti"]
S = rs.TTI_PER_S
res = {}
print(f"Simulated time. Fade on the uplink copy of the channel: {f0 / S:.1f} to {f1 / S:.1f} s; on the downlink copy, which runs "
      f"about 5 % ahead: {f0 / rs.DL_AHEAD / S:.1f} to {f1 / rs.DL_AHEAD / S:.1f} s. The link drops when the downlink fades.")
for mode in ("off", "on"):
    d = os.path.join(root, f"agc_{mode}")
    if not os.path.isfile(os.path.join(d, "snr.txt")):
        continue
    R = rs.parse_snr(d)
    ue2, ue1 = rs.split_ues(R, a, b)
    t = ue1["snr"][:, 0]
    gaps = rs.outages(t, a, b)
    lost = gaps[gaps[:, 1] > f0]                                   # outages that reach into or past the fade
    back = float(lost[-1, 1]) if len(lost) else float("nan")       # TTI of the first PUSCH after the last outage
    alive_end = bool(((t > b - 20 * S) & (t < b)).any())
    tail = ue1["tpt"][(ue1["tpt"][:, 0] > b - 20 * S) & (ue1["tpt"][:, 0] < b), 1]
    head = ue1["tpt"][(ue1["tpt"][:, 0] > a) & (ue1["tpt"][:, 0] < f0 / rs.DL_AHEAD - S), 1]
    res[mode] = dict(lost_s=float(lost[0, 0] / S) if len(lost) else float("nan"), back_s=back / S if alive_end else float("nan"),
                     after_fade_s=(back - f1) / S if alive_end and len(lost) else float("nan"), alive_end=alive_end,
                     rate_end=float(tail.mean() / 1e6) if len(tail) else 0.0, rate_before=float(head.mean() / 1e6) if len(head) else 0.0, n_rnti=len(R) - 1, snr=ue1["snr"],
                     before=bool(((t > a) & (t < f0)).any()))
    r = res[mode]
    print(f"AGC {mode:3s}: UE1 PUSCH lost at {r['lost_s']:.1f} s, "
          + (f"back at {r['back_s']:.1f} s ({r['after_fade_s']:.1f} s after the uplink fade ended). UE1 rate scheduled by the gNB: "
             f"{r['rate_before']:.1f} Mb/s before the fade, {r['rate_end']:.1f} Mb/s in the last 20 s. {r['n_rnti']} UE1 RNTI(s)"
             if r["alive_end"] else f"never back before the run ended at {b / S:.0f} s"))
checks = []
if "off" in res:
    checks.append(("without AGC, UE1 stays lost", res["off"]["before"] and not res["off"]["alive_end"],
                   "connected before the fade, no PUSCH in the last 20 s" if res["off"]["before"] and not res["off"]["alive_end"]
                   else ("UE1 was not connected before the fade" if not res["off"]["before"] else f"UE1 came back at {res['off']['back_s']:.1f} s")))
if "on" in res:
    ok = res["on"]["before"] and res["on"]["alive_end"] and res["on"]["after_fade_s"] <= 10
    checks.append(("with AGC, UE1 reconnects", ok, f"back {res['on']['after_fade_s']:.1f} s after the fade ended" if res["on"]["alive_end"] else "UE1 did not come back"))
if not checks:
    sys.exit(f"no agc_off/ or agc_on/ run under {root}")
for name, ok, detail in checks:
    print(f"{'PASS' if ok else 'FAIL'}  {name}: {detail}")

import matplotlib  # noqa: E402
matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

fig, axes = plt.subplots(len(res), 1, figsize=(7, 2.6 * len(res)), sharex=True, squeeze=False)
for ax, (mode, r) in zip(axes[:, 0], res.items()):
    tt = np.arange(a, b, 160)
    prof = np.interp(tt, [a, f0, seg["fade"]["first_tti"], seg["fade"]["last_tti"], f1, b], [15, 15, -10, -10, 15, 15])
    ax.plot(tt / S, prof, color="#898781", lw=1.5, ls="--", label="channel file (uplink copy)")
    s = r["snr"][(r["snr"][:, 0] >= a) & (r["snr"][:, 0] < b)]
    brk = np.where(np.diff(s[:, 0]) > rs.GAP_TTI)[0] + 1            # do not draw a line across an outage
    for k, part in enumerate(np.split(s, brk)):
        ax.plot(part[:, 0] / S, part[:, 1], color="#08519c", lw=0.8, label="UE1 PUSCH SNR at the gNB" if k == 0 else None)
    ax.axvspan(f0 / rs.DL_AHEAD / S, f1 / rs.DL_AHEAD / S, color="#898781", alpha=0.15, lw=0, label="downlink fade (about 5 % ahead)")
    ax.axvspan(f0 / S, f1 / S, color="#cb181d", alpha=0.10, lw=0, label="uplink fade")
    ax.set_title(f"UE AGC {mode}: " + (f"UE1 back {r['after_fade_s']:.1f} s after the uplink fade" if r["alive_end"] else "UE1 does not come back"), loc="left", fontsize=10)
    ax.set_ylabel("SNR (dB)"); ax.set_ylim(-14, 30); ax.grid(color="#e1e0d9", lw=0.6); ax.spines[["top", "right"]].set_visible(False)
axes[0, 0].legend(frameon=False, loc="upper right", ncol=2, fontsize=7)
axes[-1, 0].set_xlabel("Simulated time (s)")
fig.tight_layout(); fig.savefig(os.path.join(root, "agc_test.png"), dpi=150)
print("wrote", os.path.join(root, "agc_test.png"))
sys.exit(0 if all(ok for _, ok, _ in checks) else 1)
