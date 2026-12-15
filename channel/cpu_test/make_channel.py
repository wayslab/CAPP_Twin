#!/usr/bin/env python3
"""make_channel.py -- linear SNR ramp for the CPU smoke test.

UE1 attaches at 35 dB, drops to 10 dB, then climbs 0.5 dB per second to 36 dB. On a computer that is fast enough
and has its cores isolated, the uplink MCS follows the SNR up and reaches 28. If the gNB misses its deadlines,
the MCS stays low (about 6) whatever the SNR.

Writes channel_cpu_ramp.txt (one real tap per row, 2000 rows = 1 simulated second, SNR = 38 + 20 log10(tap))
and channel_manifest.json.   python3 make_channel.py [--t-warm 49]
"""
import argparse, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
ANCHOR, RPS, ROWS_PER_TTI, TAIL_ROWS = 38.0, 2000, 1.25, 200000
ap = argparse.ArgumentParser()
ap.add_argument("--t-warm", type=float, default=49.0, help="attach hold in seconds")
a = ap.parse_args()
# (name, seconds, start dB, end dB)
SEG = [("warmup", a.t_warm, 35, 35), ("descent", 6, 35, 10), ("low", 4, 10, 10), ("ramp", 52, 10, 36), ("high", 10, 36, 36)]
snr, segments = [], {}
for name, sec, d0, d1 in SEG:
    n = int(sec * RPS)
    segments[name] = dict(first_row=len(snr), rows=n, start_db=d0, end_db=d1,
                          first_tti=int(len(snr) / ROWS_PER_TTI), last_tti=int((len(snr) + n) / ROWS_PER_TTI))
    snr += [d0 + (d1 - d0) * i / n for i in range(n)]
rows = snr + [snr[-1]] * TAIL_ROWS
with open(os.path.join(HERE, "channel_cpu_ramp.txt"), "w") as f:
    f.writelines(f"{10 ** ((s - ANCHOR) / 20):.6f}\n" for s in rows)
man = dict(anchor_db=ANCHOR, warm_rows=int(a.t_warm * RPS), warmup_tap=round(10 ** ((35 - ANCHOR) / 20), 6),
           coverage_tti=int(len(snr) / ROWS_PER_TTI), rows=len(rows), rows_per_tti=ROWS_PER_TTI, segments=segments,
           files={"cpu_ramp": "channel_cpu_ramp.txt"})
json.dump(man, open(os.path.join(HERE, "channel_manifest.json"), "w"), indent=1)
print(f"channel_cpu_ramp.txt: {len(rows)} rows, ramp 10 -> 36 dB over TTI {segments['ramp']['first_tti']} to "
      f"{segments['ramp']['last_tti']}, run ends at TTI {man['coverage_tti']}")
