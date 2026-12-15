#!/usr/bin/env python3
"""make_channel.py -- one deep fade for the AGC smoke test.

UE1 attaches at 35 dB, settles at 15 dB, loses the channel for 5 s (-10 dB) and gets 15 dB back.
The same file is played twice: without the UE AGC the UE cannot find the cell again at 15 dB, because the cell
search of the simulated UE needs about 31 dB at this noise level; with the AGC (TT_AGC=1) it reconnects about
one second after the fade.

Writes channel_agc_fade.txt (one real tap per row, 2000 rows = 1 simulated second, SNR = 38 + 20 log10(tap))
and channel_manifest.json.   python3 make_channel.py [--t-warm 49]
"""
import argparse, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
ANCHOR, RPS, ROWS_PER_TTI, TAIL_ROWS = 38.0, 2000, 1.25, 200000
ap = argparse.ArgumentParser()
ap.add_argument("--t-warm", type=float, default=49.0, help="attach hold in seconds")
a = ap.parse_args()
# (name, seconds, start dB, end dB)
SEG = [("warmup", a.t_warm, 35, 35), ("descent", 6, 35, 15), ("before", 15, 15, 15), ("fade_down", 0.5, 15, -10),
       ("fade", 5, -10, -10), ("fade_up", 0.5, -10, 15), ("after", 45, 15, 15)]
snr, segments = [], {}
for name, sec, d0, d1 in SEG:
    n = int(sec * RPS)
    segments[name] = dict(first_row=len(snr), rows=n, start_db=d0, end_db=d1,
                          first_tti=int(len(snr) / ROWS_PER_TTI), last_tti=int((len(snr) + n) / ROWS_PER_TTI))
    snr += [d0 + (d1 - d0) * i / n for i in range(n)]
rows = snr + [snr[-1]] * TAIL_ROWS
with open(os.path.join(HERE, "channel_agc_fade.txt"), "w") as f:
    f.writelines(f"{10 ** ((s - ANCHOR) / 20):.6f}\n" for s in rows)
man = dict(anchor_db=ANCHOR, warm_rows=int(a.t_warm * RPS), warmup_tap=round(10 ** ((35 - ANCHOR) / 20), 6),
           coverage_tti=int(len(snr) / ROWS_PER_TTI), rows=len(rows), rows_per_tti=ROWS_PER_TTI, segments=segments,
           files={"agc_fade": "channel_agc_fade.txt"})
json.dump(man, open(os.path.join(HERE, "channel_manifest.json"), "w"), indent=1)
print(f"channel_agc_fade.txt: {len(rows)} rows, fade to -10 dB over TTI {segments['fade_down']['first_tti']} to "
      f"{segments['fade_up']['last_tti']}, run ends at TTI {man['coverage_tti']}")
