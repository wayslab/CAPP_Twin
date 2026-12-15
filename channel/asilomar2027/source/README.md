# Routes for TinyTwin: AI53_017, 34 start/goal pairs, ground truth only

Scene AI53_017 (interior door open). One access point at [10.4, -9.9, 1.8] m: vertical half-wave dipole,
3.5 GHz, 20 dBm. Receiver at 0.30 m height (low robot, radius 0.2 m, body 0.02-0.35 m, so it can
drive under tables and seats). Glass 5 mm per face.

Routes are RF-blind (planned on the floor plan only; up to 1.5x the shortest length) and were then
ray-traced. 34 pairs, 124 routes, 99344 points.

## Folders

One folder per pair (`pair_N/`):

- `route_<r>.csv`: one route, one row per point, ordered from A to B, ~0.02 m steps along the route.
- `all_routes.csv`: all route files of the pair stacked, with a `route` column.
- `routes_map.png`: the floor plan with the routes, A, B and the AP. Dotted = under tables/seats.
- `routes_rss_profiles.png`: ground-truth RSS along all routes in one plot, one colour per route (dotted = under tables/seats).
- `manifest.json`: scenario, start/goal and per-route summary (length, stretch, min/mean RSS, ...).

`pairs.csv` lists all pairs.

## Columns

| column | meaning |
|---|---|
| `idx`, `x_m`, `y_m`, `z_m` | point index and position (m) |
| `s_m` | distance along the route from A (m), for mapping points to time at a chosen speed |
| `gt_rss_dbm` | ground truth RSS: Sionna PathSolver at the exact point, incoherent sum of all path powers, 20 dBm transmit power |
| `gt_path_gain_db` | the same, power-independent (= `gt_rss_dbm` - 20) |
| `under` | 1 if the robot is under a table/seat at this point, else 0 |

Solver: Sionna RT 2.0.1 PathSolver, max depth 8, LoS + specular reflection +
refraction, no diffuse scattering, no diffraction, 64 x 1e+06 rays.
Without diffraction, RSS can step by 10-18 dB between neighbouring points at shadow boundaries.
Only ground truth is provided (no GS/KNN predictions).

## Our link budget, for reference

SNR = RSS + 2.15 dBi - 2 dB - (-67.0 dBm). Throughput is 0 below SNR -6 dB (RSS about
-73.15 dBm). TinyTwin should apply its own.
