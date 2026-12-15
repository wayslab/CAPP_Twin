# channel/

Channel files for the TinyTwin rfsim. A channel file has one real tap per row; the simulator reads 2000 rows per
simulated second (1.25 rows per 0.625 ms TTI). The run scripts set the noise so that tap 1.0 is 38 dB, so

    SNR(row) = 38 + 20 log10(tap)   (dB)

| folder | content | made by |
|---|---|---|
| `cpu_test/` | `channel_cpu_ramp.txt`: attach at 35 dB, drop to 10 dB, then a linear ramp from 10 to 36 dB at 0.5 dB/s. Used to check that the uplink MCS follows the SNR and reaches 28 | `python3 cpu_test/make_channel.py` |
| `agc_test/` | `channel_agc_fade.txt`: attach at 35 dB, settle at 15 dB, 5 s at -10 dB, back to 15 dB. Played without and with the UE AGC to show the reconnect | `python3 agc_test/make_channel.py` |
| `asilomar2027/` | `channel_gt_pair_N_rK.txt`: all 34 start/goal pairs, 124 routes (517 MB). `source/` holds the ray-traced route CSVs they are made from (see `source/README.md`) | `python3 asilomar2027/generate_channels.py` |

Every folder has a `channel_manifest.json` with what the run scripts need: the SNR of tap 1.0 (`anchor_db`), the
attach hold (`warm_rows`, `warmup_tap`) and the TTI at which the run may end (`coverage_tti`). For the routes it also
lists, per pair and route, the number of points, the duration and the minimum and mean SNR.

Layout of a route file: 49 s at 35 dB (attach), a 6 s ramp to the SNR of the first route point, then 100 ms per route
point (0.2 m/s), then the last point held. The route starts at row 110,000 (TTI 88,000).

How to run them: `sims/siso/tti_experiments_rpi/asilomar2027/README.md`.

`channel_real.txt`, `channel_imag.txt`, `channel_real_2.txt` and `channel_imag_2.txt` appear here during a run: the
driver copies the chosen file to these fixed names, which are the ones the simulator opens (UE1, and `_2` for UE2).
They are not tracked.
