#!/usr/bin/env python3
"""generate_channels.py -- UE1 tap files for the asilomar2027 routes (all pairs, all routes by default).

Reads   source/pair_N/route_rK.csv   (column gt_path_gain_db, one point per 0.02 m)
Writes  channel_gt_pair_N_rK.txt     (one real tap per row, 2000 rows = 1 simulated second)
        channel_manifest.json        (everything the run scripts need)

Layout of every file:
  [warmup tap] x WARM_ROWS        attach at 35 dB
  dB-linear ramp x RAMP_ROWS      warmup level -> first route point (6 s)
  [tap(point)] x 200 rows         100 ms per route point (0.2 m/s)
  [last tap]                      until the pair's longest route ends + 20 s hold, then a safety tail

  tap = 10^((gt_path_gain_db - PG_REF) / 20), capped at 1.0
  SNR = ANCHOR + 20 log10(tap) = gt_path_gain_db + 97.51 dB, capped at 38 dB

Usage:
  python3 generate_channels.py                          # all 34 pairs, every route (124 files, about 500 MB)
  python3 generate_channels.py --pairs pair_14,pair_17  # some pairs, every route
  python3 generate_channels.py --routes pair_14:r0+r2+r3,pair_32:r0+r1   # explicit routes
  python3 generate_channels.py --t-warm 60              # longer attach hold (slower computer)
Each call replaces channel_manifest.json, so name everything you want in one call.
"""
import argparse, csv, glob, json, os
import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
ROW_S = 0.0005            # one row = 0.5 ms (2000 rows = 1 simulated second)
ROWS_PER_POINT = 200      # 100 ms per route point
ANCHOR = 38.0             # SNR (dB) at tap 1.0; the run scripts set the noise to match
PG_REF = -59.51           # path gain (dB) that maps to tap 1.0
TAP_CAP = 1.0             # taps above 1.0 (SNR > 38 dB) are clipped
WARMUP_TAP = 0.709496     # 35 dB: attach level that also works without the UE AGC
RAMP_S = 6.0              # descent from the warmup level to the first route point
HOLD_S = 20.0             # hold at the goal after the pair's longest route ends
COVER_MARGIN_S = 10.0     # extra time before the run script ends the traffic window
TAIL_ROWS = 120000        # safety tail so the file never runs out

ap = argparse.ArgumentParser()
ap.add_argument("--src", default=os.path.join(HERE, "source"), help="folder with pairs.csv and pair_N/route_rK.csv")
ap.add_argument("--out", default=HERE, help="output folder")
ap.add_argument("--t-warm", type=float, default=49.0, help="attach hold in seconds (49 on the reference computer)")
ap.add_argument("--pairs", default="all", help="comma list of pairs, or 'all'")
ap.add_argument("--routes", default=None, help="explicit routes, e.g. pair_14:r0+r2+r3,pair_32:r0+r1 (other pairs are left out)")
args = ap.parse_args()

explicit = {x.split(":")[0]: x.split(":")[1].split("+") for x in args.routes.split(",")} if args.routes else {}
source = [x["pair"] for x in csv.DictReader(open(os.path.join(args.src, "pairs.csv")))]
names = list(explicit) if explicit else (source if args.pairs == "all" else args.pairs.split(","))
bad = [n for n in names if n not in source]
if bad:
    raise SystemExit(f"not in {args.src}/pairs.csv: {bad}")

amp = lambda pg: min(TAP_CAP, 10.0 ** ((pg - PG_REF) / 20.0))
WARM_ROWS, RAMP_ROWS = int(round(args.t_warm / ROW_S)), int(round(RAMP_S / ROW_S))
HOLD_ROWS, MARGIN_ROWS = int(round(HOLD_S / ROW_S)), int(round(COVER_MARGIN_S / ROW_S))
os.makedirs(args.out, exist_ok=True)
manifest = dict(PG_REF=PG_REF, anchor_db=ANCHOR, tap_cap=TAP_CAP, row_s=ROW_S, rows_per_point=ROWS_PER_POINT,
                warmup_db=ANCHOR + 20 * np.log10(WARMUP_TAP), warmup_tap=WARMUP_TAP, t_warm_s=args.t_warm,
                warm_rows=WARM_ROWS, ramp_s=RAMP_S, ramp_rows=RAMP_ROWS, hold_s=HOLD_S, hold_rows=HOLD_ROWS,
                cover_margin_rows=MARGIN_ROWS, tail_rows=TAIL_ROWS, motion_start_row=WARM_ROWS + RAMP_ROWS,
                motion_start_s=args.t_warm + RAMP_S, ue2_db=20, pairs={})
n_files = 0
for pair in names:
    have = sorted(os.path.basename(f)[6:-4] for f in glob.glob(os.path.join(args.src, pair, "route_r*.csv")))
    routes = explicit.get(pair, have)
    missing = [r for r in routes if r not in have]
    if missing:
        raise SystemExit(f"{pair}: no such route(s) {missing}")
    pgs = {r: np.array([float(x["gt_path_gain_db"]) for x in csv.DictReader(open(os.path.join(args.src, pair, f"route_{r}.csv")))])
           for r in sorted(routes, key=lambda r: int(r[1:]))}
    longest = max(len(v) for v in pgs.values())
    window_rows = longest * ROWS_PER_POINT + HOLD_ROWS
    coverage = WARM_ROWS + RAMP_ROWS + window_rows + MARGIN_ROWS
    pm = dict(routes={}, longest_pts=longest, window_rows=window_rows, window_s=window_rows * ROW_S,
              coverage_tti=coverage, total_rows=coverage + TAIL_ROWS)
    for r, pg in pgs.items():
        taps = [amp(v) for v in pg]
        first_db, warm_db = 20 * np.log10(taps[0]), 20 * np.log10(WARMUP_TAP)
        out = [WARMUP_TAP] * WARM_ROWS
        out += [10 ** ((warm_db + (first_db - warm_db) * i / RAMP_ROWS) / 20) for i in range(RAMP_ROWS)]
        for t in taps:
            out.extend([t] * ROWS_PER_POINT)
        out += [taps[-1]] * (WARM_ROWS + RAMP_ROWS + window_rows - len(out) + MARGIN_ROWS + TAIL_ROWS)
        fn = f"channel_gt_{pair}_{r}.txt"
        with open(os.path.join(args.out, fn), "w") as f:
            f.writelines(f"{v:.6f}\n" for v in out)
        snr = np.minimum(ANCHOR + pg - PG_REF, ANCHOR + 20 * np.log10(TAP_CAP))
        lin = 10 * np.log10(np.mean(10 ** (snr / 10)))
        pm["routes"][r] = dict(file=fn, points=len(pg), motion_s=len(pg) * ROWS_PER_POINT * ROW_S, rows=len(out),
                               min_snr=float(snr.min()), max_snr=float(snr.max()), mean_snr_db=float(snr.mean()),
                               mean_snr_linear_db=float(lin), min_at_s=float(snr.argmin() * ROWS_PER_POINT * ROW_S),
                               first_snr=float(snr[0]), last_snr=float(snr[-1]))
        n_files += 1
        print(f"{fn:30s} {len(pg):5d} pts  motion {len(pg) * 0.1:6.1f} s  SNR min {snr.min():5.1f}  mean {lin:5.1f}  max {snr.max():5.1f} dB")
    manifest["pairs"][pair] = pm
json.dump(manifest, open(os.path.join(args.out, "channel_manifest.json"), "w"), indent=1)
print(f"wrote {n_files} channel files for {len(names)} pairs and channel_manifest.json in {args.out} "
      f"(warmup {args.t_warm:g} s, motion starts at row {WARM_ROWS + RAMP_ROWS})")
