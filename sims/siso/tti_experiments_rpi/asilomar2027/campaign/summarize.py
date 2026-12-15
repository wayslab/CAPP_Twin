#!/usr/bin/env python3
"""summarize.py -- goodput and radio outage of UE1 per route and scheduler, over all finished campaign runs.

  python3 summarize.py [campaign data folder]     default: $CAPP_DATA/campaign, or the default data folder
  python3 summarize.py --pairs pair_14,pair_17

Per run, over the route's own duration (from the first to the last route point):
  goodput   Mb per route second received by the iperf server from UE1
  outage    seconds without any UE1 PUSCH at the gNB (gaps longer than 0.5 s)
Writes runs.csv in the data folder and prints one line per route and scheduler (mean and range over the runs).
"""
import argparse, csv, glob, json, os, sys
from multiprocessing import Pool
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import runstats as rs  # noqa: E402

TT_ROOT = os.path.abspath(os.path.join(HERE, *[os.pardir] * 5))
MAN = json.load(open(os.path.join(TT_ROOT, "channel", "asilomar2027", "channel_manifest.json")))
DEFAULT = os.path.join(os.environ.get("CAPP_DATA") or os.path.join(os.path.dirname(os.path.dirname(TT_ROOT)),
                       "data", "tti_experiments_rpi", "asilomar2027"), "campaign")


def one(job):
    d, start = job
    it, pol, pair, ro = d.split(os.sep)[-4:]
    r = MAN["pairs"][pair]["routes"][ro]
    a = MAN["motion_start_row"] / rs.ROWS_PER_TTI
    b = a + r["points"] * MAN["rows_per_point"] / rs.ROWS_PER_TTI
    try:
        s = rs.route_stats(d, a, b, start)
    except Exception as e:                       # unfinished or broken run
        return dict(pair=pair, route=ro, sched=pol, iter=it, error=str(e))
    return dict(pair=pair, route=ro, sched=pol, iter=it, goodput_mbps=round(s["goodput_mbps"], 3), outage_s=round(s["outage_s"], 2),
                n_outage=s["n_outage"], route_s=round(s["route_s"], 1), tti_per_s=round(s["tti_per_s"]),
                mean_snr_db=round(r["mean_snr_linear_db"], 1), min_snr_db=round(r["min_snr"], 1), error="" if s["complete"] else "iperf log ends early")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("data", nargs="?", default=DEFAULT)
    ap.add_argument("--pairs", default="")
    ap.add_argument("--jobs", type=int, default=4)
    a = ap.parse_args()
    dirs = sorted(d for d in glob.glob(os.path.join(a.data, "iter*", "*", "pair_*", "r*"))
                  if os.path.basename(d)[1:].isdigit() and os.path.isfile(os.path.join(d, "snr.txt"))
                  and os.path.isfile(os.path.join(d, "driver.log")) and (not a.pairs or d.split(os.sep)[-2] in a.pairs.split(",")))
    if not dirs:
        sys.exit(f"no finished runs under {a.data}")
    starts = rs.checked_start_ttis(dirs)
    with Pool(a.jobs) as pool:
        rows = pool.map(one, [(d, starts.get(d)) for d in dirs])
    cols = ["pair", "route", "sched", "iter", "goodput_mbps", "outage_s", "n_outage", "route_s", "tti_per_s", "mean_snr_db", "min_snr_db", "error"]
    with open(os.path.join(a.data, "runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, cols); w.writeheader(); w.writerows(rows)
    good = [r for r in rows if "goodput_mbps" in r]
    print(f"{'pair':8s} {'route':5s} {'SNR mean/min dB':>15s} {'sched':6s} {'runs':>4s} {'goodput Mb/s':>20s} {'outage s':>18s}")
    for pair in sorted({r["pair"] for r in good}, key=lambda p: int(p[5:])):
        for ro in sorted({r["route"] for r in good if r["pair"] == pair}, key=lambda r: int(r[1:])):
            for pol in ("pf", "maxmin"):
                v = [r for r in good if (r["pair"], r["route"], r["sched"]) == (pair, ro, pol)]
                if not v:
                    continue
                g, o = np.array([r["goodput_mbps"] for r in v]), np.array([r["outage_s"] for r in v])
                print(f"{pair:8s} {ro:5s} {v[0]['mean_snr_db']:8.1f} /{v[0]['min_snr_db']:5.1f} {pol:6s} {len(v):4d} "
                      f"{g.mean():7.2f} ({g.min():.2f}-{g.max():.2f}) {np.median(o):7.1f} ({o.min():.1f}-{o.max():.1f})")
    bad = [r for r in rows if r.get("error")]
    for r in bad:
        print(f"note: {r['iter']} {r['sched']} {r['pair']} {r['route']}: {r['error']}")
    print("wrote", os.path.join(a.data, "runs.csv"))
