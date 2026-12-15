#!/usr/bin/env python3
"""plot_pair.py -- the figures of one start/goal pair, from the finished campaign runs.

  python3 plot_pair.py pair_14                    all routes of the pair that have runs
  python3 plot_pair.py pair_17:r1,r2,r5 pair_14   chosen routes
  python3 plot_pair.py                            every pair that has runs
  python3 plot_pair.py pair_14 --data <campaign data folder> --out <figure folder>

Reads  <data>/iterNN/<pf|maxmin>/<pair>/<route>/   (default <data>: $CAPP_DATA/campaign)
Writes <out>/<pair>/                               (default <out>: <data>/figures), pdf and png each:

  route_map                              the paths on the floor plan (dotted = under tables or seats)
  snr_per_point_routes                   SNR of the channel file at every route point
  pusch_snr_vs_time_x<N>_pf_maxmin       UE1 PUSCH SNR measured at the gNB (mean over the runs, band = 1 std)
  goodput_vs_time_x<N>_pf_maxmin         UE1 uplink goodput (mean over the runs, band = 1 std); dotted marks below
                                         zero = radio outage in at least half of the runs
  rlf_box_at_goodput_x<N>_side           outage per run (box) at the path's mean goodput, PF and max-min
  runs.csv, paths.csv                    the plotted per-run values and which route is which path

<N> is the number of runs per case. Everything is in route time: the x axis is seconds from the first route point at
the robot's speed, goodput is Mb per route second, and an outage is a stretch of more than 0.5 s without any UE1
PUSCH at the gNB.

Path names: Path 2 = the route with the highest mean SNR (linear average), Path 3 = of the others the one with the
highest minimum SNR, Path 1 = the remaining one (more routes become Path 4, 5, ...). With two routes: Path 2, Path 3.
"""
import argparse
import csv
import glob
import json
import os
import sys
from multiprocessing import Pool

import matplotlib
matplotlib.use("Agg")
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.patches import Patch

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import runstats as rs  # noqa: E402

TT_ROOT = os.path.abspath(os.path.join(HERE, *[os.pardir] * 5))
CHAN = os.path.join(TT_ROOT, "channel", "asilomar2027")
SRC = os.path.join(CHAN, "source")
MAN = json.load(open(os.path.join(CHAN, "channel_manifest.json")))
DEFAULT = os.path.join(os.environ.get("CAPP_DATA") or os.path.join(os.path.dirname(os.path.dirname(TT_ROOT)),
                       "data", "tti_experiments_rpi", "asilomar2027"), "campaign")
POINTS_PER_S = int(round(1 / (MAN["rows_per_point"] * MAN["row_s"])))        # 10 route points per second
SCHED = [("pf", "PF"), ("maxmin", "Max-min")]
FS = 26
NAMES3, COLORS3, SNR3 = ["Path 1", "Path 2", "Path 3"], ["#08519c", "#238b45", "#cb181d"], ["blue", "green", "red"]
MORE_COLORS, MORE_SNR = ["#6a3d9a", "#e08214", "#01665e", "#c51b7d", "#525252"], ["purple", "darkorange", "teal", "magenta", "dimgray"]
NAMES, COLORS, SNR_COLORS = NAMES3, COLORS3, SNR3                            # set per pair in figures()
BAND = "std"


# ---------------------------------------------------------------------------------------------- data
def route_snr(pair, ro):
    """SNR (dB) of the channel file at every route point."""
    pg = np.array([float(q["gt_path_gain_db"]) for q in csv.DictReader(open(os.path.join(SRC, pair, f"route_{ro}.csv")))])
    return np.minimum(MAN["anchor_db"] + pg - MAN["PG_REF"], MAN["anchor_db"])


def one_run(job):
    d, start = job
    it, sched, pair, ro = d.split(os.sep)[-4:]
    n = MAN["pairs"][pair]["routes"][ro]["points"]
    a = MAN["motion_start_row"] / rs.ROWS_PER_TTI
    b = a + n * MAN["rows_per_point"] / rs.ROWS_PER_TTI
    try:
        s = rs.route_stats(d, a, b, start)
    except Exception as e:
        print(f"skipped {d}: {e}")
        return None
    if not s["complete"]:
        print(f"skipped {d}: the iperf log ends before the route does")
        return None
    return dict(pair=pair, sched=sched, route=ro, iter=int(it[4:]), mbps=s["goodput_mbps"], outage_s=s["outage_s"], n_outage=s["n_outage"],
                longest_s=float((s["outages"][:, 1] - s["outages"][:, 0]).max()) if s["n_outage"] else 0.0, wall_per_route=rs.TTI_PER_S / s["tti_per_s"],
                lag_s=s["lag_s"], y=s["goodput_per_s"], snr=s["pusch_snr_per_s"], ep=s["outages"])


def load(data, pairs, jobs):
    dirs = sorted(d for d in glob.glob(os.path.join(data, "iter[0-9][0-9]", "*", "pair_*", "r*"))
                  if os.path.basename(d)[1:].isdigit() and d.split(os.sep)[-3] in ("pf", "maxmin")
                  and os.path.isfile(os.path.join(d, "snr.txt")) and os.path.isfile(os.path.join(d, "driver.log"))
                  and (not pairs or d.split(os.sep)[-2] in pairs))
    starts = rs.checked_start_ttis(dirs)
    with Pool(jobs) as pool:
        return [r for r in pool.map(one_run, [(d, starts.get(d)) for d in dirs], chunksize=4) if r]


def sel(runs, sched, k):
    return [r for r in runs if r["sched"] == sched and r["k"] == k]


# ---------------------------------------------------------------------------------------------- drawing helpers
def corner_label(ax, text, loc):
    """Small grey scheduler name in a corner of a panel."""
    y, va = (0.96, "top") if loc == "upper left" else (0.04, "bottom")
    return ax.text(0.015, y, text, transform=ax.transAxes, ha="left", va=va, fontsize=FS - 4, color="0.25", zorder=10)


def center_labels(axes, labels):
    """Centre every label where the widest one (Max-min) is centred."""
    boxes = [t.get_window_extent().transformed(ax.transAxes.inverted()) for ax, t in zip(axes, labels)]
    widest = max(boxes, key=lambda b: b.width)
    for t in labels:
        t.set(x=(widest.x0 + widest.x1) / 2, ha="center")


def grid_on(ax):
    ax.grid(True, ls="--", lw=0.8, alpha=0.6)
    ax.set_axisbelow(True)


def save(fig, out, name, dpi=200):
    for ext in ("pdf", "png"):
        fig.savefig(os.path.join(out, f"{name}.{ext}"), dpi=dpi, bbox_inches="tight")
    plt.close(fig)


def stacked(draw, legend, xlabel, ylabel, out, name):
    """PF above max-min with a shared x axis."""
    fig, axes = plt.subplots(2, 1, figsize=(14, 11), sharex=True, gridspec_kw={"hspace": 0.06})
    labels = []
    for ax, (sched, title) in zip(axes, SCHED):
        draw(ax, sched)
        labels.append(corner_label(ax, title, "upper left"))
    fig.canvas.draw()
    center_labels(axes, labels)
    axes[0].tick_params(axis="x", bottom=False, labelbottom=False)
    legend(axes[0])
    axes[1].set_xlabel(xlabel)
    fig.supylabel(ylabel, fontsize=FS + 2, x=0.04)
    save(fig, out, name)


def side_by_side(draw, legend, xlabel, ylabel, out, name):
    """Both schedulers in one row with a shared y axis."""
    fig, axes = plt.subplots(1, 2, figsize=(14, 6), sharey=True, gridspec_kw={"wspace": 0.09})
    labels = []
    for ax, (sched, title) in zip(axes, SCHED):
        draw(ax, sched)
        t = corner_label(ax, title, "upper left")
        t.set(x=0.04, fontsize=FS - 2)
        labels.append(t)
    fig.canvas.draw()
    center_labels(axes, labels)
    axes[1].tick_params(axis="y", left=False, labelleft=False)
    legend(axes[1])
    fig.supxlabel(xlabel, fontsize=FS + 2, y=-0.07)
    fig.supylabel(ylabel, fontsize=FS + 2, x=0.04)
    save(fig, out, name)


def band(Y):
    """Centre line and band of the per-run values Y (runs x seconds): mean +- 1 sample std, or (--band minmax) the
    lowest to the highest run. NaN = no value in that run and second."""
    with np.errstate(all="ignore"):
        import warnings
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            mu = np.nanmean(Y, 0)
            if BAND == "minmax":
                return mu, np.nanmin(Y, 0), np.nanmax(Y, 0)
            sd = np.nanstd(Y, 0, ddof=1) if len(Y) > 1 else np.zeros(Y.shape[1])
            sd = np.where(np.isnan(sd), 0.0, sd)
    return mu, mu - sd, mu + sd


def draw_goodput(ax, runs, sched, ymax, tmax):
    """Mean goodput per path with its band. Where at least half of the runs of a path are in a radio outage: a dotted
    mark in the path colour below zero, one lane per path so outages at the same time stay apart."""
    fine = np.arange(0, tmax, 0.05) + 0.025
    for k, c in enumerate(COLORS):
        R = sel(runs, sched, k)
        if not R:
            continue
        Y = np.vstack([r["y"] for r in R])
        t = np.arange(Y.shape[1]) + 0.5
        mu, lo, hi = band(Y)
        ax.fill_between(t, np.maximum(lo, 0), hi, color=c, alpha=0.18, lw=0)
        ax.plot(t, mu, color=c, lw=2.5, label=NAMES[k], zorder=4)
        frac = np.mean([np.any([(fine >= e0) & (fine < e1) for e0, e1 in r["ep"]] or [np.zeros(len(fine), bool)], axis=0) for r in R], axis=0)
        idx = np.where(frac >= 0.5)[0]
        y0 = -0.025 * ymax * k
        for run in np.split(idx, np.where(np.diff(idx) > 1)[0] + 1):
            if len(run):
                ax.plot([fine[run[0]] - 0.025, fine[run[-1]] + 0.025], [y0, y0], color=c, lw=4, ls=(0, (1, 1)), zorder=7, clip_on=False)
        ax.plot(t[-1], mu[-1], "o", ms=11, mfc=c, mec="k", mew=1.3, zorder=9, clip_on=False)       # path end
    ax.set_ylim(-0.025 * ymax * (len(COLORS) - 1) - 0.02 * ymax, ymax)
    ax.set_xlim(0, tmax)
    grid_on(ax)


def draw_pusch(ax, runs, sched, ylim, tmax):
    """Mean measured UE1 PUSCH SNR per path with its band; the line breaks where no run has PUSCH (radio outage)."""
    for k, c in enumerate(COLORS):
        R = sel(runs, sched, k)
        if not R:
            continue
        Y = np.vstack([r["snr"] for r in R])
        t = np.arange(Y.shape[1]) + 0.5
        mu, lo, hi = band(Y)
        ax.fill_between(t, lo, hi, color=c, alpha=0.18, lw=0)
        ax.plot(t, mu, color=c, lw=2.5, label=NAMES[k], zorder=4)
    ax.set_ylim(*ylim)
    ax.set_xlim(0, tmax)
    grid_on(ax)


# boxplot(vert=False) became orientation="horizontal" in matplotlib 3.10
HORIZ = dict(orientation="horizontal") if tuple(map(int, matplotlib.__version__.split(".")[:2])) >= (3, 10) else dict(vert=False)


def draw_box(ax, runs, sched, xmax, ylim):
    """One horizontal box per path: the outage of its runs, drawn at the path's mean goodput. The box height is fixed.
    Paths whose means are closer than one box height and whose outages overlap (typically two paths without an
    outage) share that height, stacked in order of their means, so both stay visible."""
    width = 0.045 * (ylim[1] - ylim[0])
    S = []
    for k in range(len(COLORS)):
        R = sel(runs, sched, k)
        if R:
            S.append(dict(k=k, x=np.array([r["outage_s"] for r in R]), ym=float(np.mean([r["mbps"] for r in R])), pos=None, w=width))
    todo = sorted(S, key=lambda q: q["ym"])
    while todo:
        g = [todo.pop(0)]
        while todo and todo[0]["ym"] - g[-1]["ym"] < width and todo[0]["x"].min() <= g[-1]["x"].max() + 0.3 and g[-1]["x"].min() <= todo[0]["x"].max() + 0.3:
            g.append(todo.pop(0))
        c0 = np.mean([q["ym"] for q in g])
        for i, q in enumerate(g):
            q["w"] = width / len(g)
            q["pos"] = c0 + (i - (len(g) - 1) / 2) * q["w"]
    for q in S:
        c, x = COLORS[q["k"]], q["x"]
        bp = ax.boxplot([x], positions=[q["pos"]], widths=q["w"], **HORIZ, whis=1.5, patch_artist=True, manage_ticks=False,
                        medianprops=dict(color="k", lw=3), whiskerprops=dict(lw=2, color=c), capprops=dict(lw=2, color=c))
        bp["boxes"][0].set(facecolor=c, alpha=0.45, edgecolor=c, lw=2)
        bp["fliers"][0].set(marker="o", markersize=9, markerfacecolor=c, markeredgecolor="k", markeredgewidth=0.8, alpha=0.8)
        q1, med, q3 = np.percentile(x, [25, 50, 75])
        if q3 - q1 < 0.02 * xmax:                             # collapsed box: keep it visible
            ax.plot([med, med], [q["pos"] - q["w"] / 2, q["pos"] + q["w"] / 2], color=c, lw=9, solid_capstyle="butt", zorder=5,
                    path_effects=[pe.Stroke(linewidth=12, foreground="k"), pe.Normal()])
    ax.set_xlim(-0.04 * xmax, xmax)
    ax.set_ylim(*ylim)
    grid_on(ax)


def path_legend(ax, handles=None, ncol=None):
    """Path legend inside the panel (upper right); with more than four paths, outside to the right so it hides no data."""
    kw = dict(handles=handles) if handles else {}
    if len(NAMES) > 4:
        ax.legend(loc="upper left", bbox_to_anchor=(1.02, 1.0), borderaxespad=0, fontsize=FS - 6, frameon=True, **kw)
    else:
        ax.legend(loc="upper right", ncol=ncol or 1, fontsize=FS - 6, frameon=True, **kw)


def box_legend(ax):
    path_legend(ax, [Patch(facecolor=c, edgecolor=c, alpha=0.45, label=n) for n, c in zip(NAMES, COLORS)])


# ---------------------------------------------------------------------------------------------- floor plan and map
# No floor plan raster ships with the routes, so it is rebuilt from the 34 source/pair_N/routes_map.png (same size
# and axes). Pixel centres of the axis ticks give the scale.
AP_XY = (10.4, -9.9)
PX0, PX_PER_M_X = 770.4, (1311 - 230) / 20                    # column of x = 0
PY0, PX_PER_M_Y = 186.2, (727 - 78) / 12                      # row of y = 0
AX_ROWS, AX_COLS = (35, 789), (63, 1412)                      # inside the axes frame
FLOOR_RGB = np.array([[255, 255, 255], [198, 198, 198], [0, 0, 0], [183, 214, 255]])


def floorplan():
    """-> (rgb image, extent in m). Per pixel, the most common floor colour over the 34 maps; route, A/B and legend
    pixels are not floor colours or are outvoted."""
    files = sorted(glob.glob(os.path.join(SRC, "pair_*", "routes_map.png")))
    (r0, r1), (c0, c1) = AX_ROWS, AX_COLS
    votes = np.zeros((r1 - r0, c1 - c0, len(FLOOR_RGB)), int)
    for f in files:
        im = plt.imread(f)
        assert im.shape[:2] == (825, 1430), f
        im = np.round(im[r0:r1, c0:c1, :3] * 255).astype(int)
        for i, rgb in enumerate(FLOOR_RGB):
            votes[..., i] += np.abs(im - rgb).max(-1) <= 3
    best = votes.argmax(-1)
    best[votes.sum(-1) == 0] = 0                              # never seen clean: free floor
    row = lambda y: int(round(PY0 - y * PX_PER_M_Y)) - r0
    col = lambda x: int(round(PX0 + x * PX_PER_M_X)) - c0
    best[:row(0.1), col(6.8):] = 1                            # legend box, outside the building
    best[row(AP_XY[1] + 0.4):row(AP_XY[1] - 0.4), col(AP_XY[0] - 0.4):col(AP_XY[0] + 0.4)] = 0   # AP marker
    extent = ((c0 - 0.5 - PX0) / PX_PER_M_X, (c1 - 0.5 - PX0) / PX_PER_M_X,
              -(r1 - 0.5 - PY0) / PX_PER_M_Y, -(r0 - 0.5 - PY0) / PX_PER_M_Y)
    img = FLOOR_RGB[best].astype(np.uint8)
    return img, extent


def plot_map(pair, order, out, floor):
    xy, s_m, under = [], [], []
    for ro in order:
        rows = list(csv.DictReader(open(os.path.join(SRC, pair, f"route_{ro}.csv"))))
        xy.append(np.array([[float(q["x_m"]), float(q["y_m"])] for q in rows]))
        s_m.append(np.array([float(q["s_m"]) for q in rows]))
        under.append(np.array([q["under"] == "1" for q in rows]))
    K = len(order)

    def segments(ax, k, mask, z):
        """Draw the stretches of path k where mask holds (dotted under tables or seats)."""
        for u, ls in ((False, "-"), (True, ":")):
            idx = np.where(mask & (under[k] == u))[0]
            for run in np.split(idx, np.where(np.diff(idx) > 1)[0] + 1):
                if len(run):
                    q = xy[k][run[0]:run[-1] + 2]             # +1 point so stretches join
                    ax.plot(q[:, 0], q[:, 1], ls=ls, color=COLORS[k], lw=4.5, zorder=z, solid_capstyle="butt", dash_capstyle="butt")

    img, extent = floor
    fig, ax = plt.subplots(figsize=(14, 8))
    ax.imshow(img, extent=extent, interpolation="nearest", zorder=0)
    near = [[np.linalg.norm(xy[k][:, None] - xy[j][None], axis=2) for j in range(K)] for k in range(K)]
    for k in range(K):
        segments(ax, k, np.ones(len(xy[k]), bool), 3 + k)
    for k in range(K):
        # shared stretches (paths within 6 cm): alternate the colours every 0.3 m
        share = np.stack([near[k][j].min(1) < 0.06 for j in range(K)], axis=1)
        mine = np.zeros(len(xy[k]), bool)
        for i in np.where(share.sum(1) > 1)[0]:
            js = np.where(share[i])[0]
            ref = s_m[js[0]][near[k][js[0]][i].argmin()]      # common arc length: lowest path
            mine[i] = js[int(ref / 0.3) % len(js)] == k
        segments(ax, k, mine, 3 + K)
    for (x, y), t in ((xy[0][0], "A"), (xy[0][-1], "B")):
        ax.plot(x, y, "o", ms=26, color="k", zorder=20)
        ax.text(x, y, t, color="w", ha="center", va="center_baseline", fontsize=FS - 9, weight="bold", zorder=21)
    ax.set_xlim(extent[0], extent[1])
    ax.set_ylim(extent[2], extent[3])
    ax.set_xticks([])
    ax.set_yticks([])
    for n, c in zip(NAMES, COLORS):
        ax.plot([], [], color=c, lw=4.5, label=n)
    ax.legend(loc="upper right", frameon=True, framealpha=1.0)
    fig.tight_layout()
    save(fig, out, "route_map", dpi=600)
    # the path legend on its own, to paste into a combined figure
    fig = plt.figure()
    leg = fig.legend(handles=[plt.Line2D([], [], color=c, lw=4.5, label=n) for n, c in zip(NAMES, COLORS)], loc="center", frameon=True, framealpha=1.0)
    box = leg.get_window_extent().transformed(fig.dpi_scale_trans.inverted()).padded(0.02)
    fig.savefig(os.path.join(out, "route_map_legend.pdf"), bbox_inches=box)
    fig.savefig(os.path.join(out, "route_map_legend.png"), dpi=600, bbox_inches=box)
    plt.close(fig)


# ---------------------------------------------------------------------------------------------- one pair
def figures(pair, ros, runs, floor, out_root):
    global NAMES, COLORS, SNR_COLORS
    S = {ro: route_snr(pair, ro) for ro in ros}
    lin = {ro: 10 * np.log10(np.mean(10 ** (S[ro] / 10))) for ro in ros}
    if len(ros) == 1:
        order, NAMES, COLORS, SNR_COLORS = list(ros), NAMES3[1:2], COLORS3[1:2], SNR3[1:2]
    else:
        p2 = max(ros, key=lin.get)
        p3 = max((ro for ro in ros if ro != p2), key=lambda ro: S[ro].min())
        if len(ros) == 2:                                   # two routes: Path 2 and Path 3 keep their names and colours
            order, NAMES, COLORS, SNR_COLORS = [p2, p3], NAMES3[1:], COLORS3[1:], SNR3[1:]
        else:
            rest = [ro for ro in ros if ro not in (p2, p3)]
            order = [rest[0], p2, p3] + rest[1:]
            n = len(order)
            NAMES = (NAMES3 + [f"Path {i + 1}" for i in range(3, n)])[:n]
            COLORS, SNR_COLORS = (COLORS3 + MORE_COLORS)[:n], (SNR3 + MORE_SNR)[:n]
    out = os.path.join(out_root, pair)
    os.makedirs(out, exist_ok=True)
    R = [dict(r, k=order.index(r["route"]), path=NAMES[order.index(r["route"])]) for r in runs if r["pair"] == pair and r["route"] in order]
    with open(os.path.join(out, "paths.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["path", "route", "points", "duration_s", "mean_snr_linear_db", "mean_snr_db_avg", "min_snr_db"])
        for k, ro in enumerate(order):
            w.writerow([NAMES[k], ro, len(S[ro]), len(S[ro]) / POINTS_PER_S, f"{lin[ro]:.2f}", f"{S[ro].mean():.2f}", f"{S[ro].min():.2f}"])
    cols = ["pair", "sched", "path", "route", "iter", "outage_s", "n_outage", "longest_s", "mbps", "wall_per_route", "lag_s"]
    with open(os.path.join(out, "runs.csv"), "w", newline="") as f:
        w = csv.DictWriter(f, cols, extrasaction="ignore")
        w.writeheader()
        for r in sorted(R, key=lambda r: (r["sched"], r["k"], r["iter"])):
            w.writerow({c: f"{r[c]:.3f}" if isinstance(r[c], float) else r[c] for c in cols})
    nit = max((len(sel(R, sc, k)) for sc, _ in SCHED for k in range(len(order))), default=0)
    for sc, _ in SCHED:
        for k, ro in enumerate(order):
            q = sel(R, sc, k)
            if q:
                o = [r["outage_s"] for r in q]
                print(f"{pair} {sc:6s} {NAMES[k]} = {ro}  mean SNR {lin[ro]:.1f} dB, min {S[ro].min():.1f} dB  n={len(q)}  "
                      f"goodput {np.mean([r['mbps'] for r in q]):.2f} Mb/s  outage median {np.median(o):.1f} s [{min(o):.1f}, {max(o):.1f}]")

    plot_map(pair, order, out, floor)

    # SNR of the channel file per route point, in route time (point i is held over [i, i+1) / POINTS_PER_S)
    tmax = max(len(S[ro]) for ro in order) / POINTS_PER_S
    fig, ax = plt.subplots(figsize=(14, 7))
    for k, ro in enumerate(order):
        ax.step(np.arange(len(S[ro]) + 1) / POINTS_PER_S, np.r_[S[ro], S[ro][-1]], where="post", lw=2.5, color=SNR_COLORS[k], label=NAMES[k])
    ax.set_xlim(0, tmax)
    ax.set_xlabel("Path duration (s)")
    ax.set_ylabel("SNR (dB)")
    grid_on(ax)
    ax.legend(loc="best", frameon=True)
    fig.tight_layout()
    save(fig, out, "snr_per_point_routes")
    if not R:
        print(f"{pair}: no finished runs, only the map and the channel SNR were written to {out}")
        return
    legend = lambda ax: path_legend(ax, ncol=len(order))

    # measured PUSCH SNR
    lo = min(np.nanmin(r["snr"]) for r in R if np.isfinite(r["snr"]).any())
    hi = max(np.nanmax(r["snr"]) for r in R if np.isfinite(r["snr"]).any())
    ylim = (np.floor(lo - 2), np.ceil(hi + 0.28 * (hi - lo)))                      # headroom for the legend and label
    stacked(lambda ax, sched: draw_pusch(ax, R, sched, ylim, tmax), legend, "Path duration (s)", "UE1 PUSCH SNR (dB)", out,
            f"pusch_snr_vs_time_x{nit}_pf_maxmin")

    # goodput against time
    top = 0
    for sc, _ in SCHED:
        for k in range(len(order)):
            if sel(R, sc, k):
                mu, _, h = band(np.vstack([r["y"] for r in sel(R, sc, k)]))
                top = max(top, np.nanmax(h))
    ymax = np.ceil(top * 1.25)
    stacked(lambda ax, sched: draw_goodput(ax, R, sched, ymax, tmax), legend, "Path duration (s)", "UL goodput (Mb/s)", out,
            f"goodput_vs_time_x{nit}_pf_maxmin")

    # outage box at the mean goodput, same axes for both schedulers
    xmax = max(1.08 * max(r["outage_s"] for r in R), 4.0)
    ym = [np.mean([r["mbps"] for r in sel(R, s, k)]) for s, _ in SCHED for k in range(len(order)) if sel(R, s, k)]
    ybox = (np.floor(min(ym) - 0.8), np.ceil(max(ym) + 0.8))
    side_by_side(lambda ax, sched: draw_box(ax, R, sched, xmax, ybox), box_legend, "Radio link failure outage (s)",
                 "Mean UL goodput (Mb/s)", out, f"rlf_box_at_goodput_x{nit}_side")
    print("wrote", out)


def main():
    global BAND
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pairs", nargs="*", help="pair or pair:r1,r2,r5 (default: every pair with runs)")
    ap.add_argument("--data", default=DEFAULT, help="campaign data folder (holds iterNN/)")
    ap.add_argument("--out", default=None, help="figure folder (default: <data>/figures)")
    ap.add_argument("--band", choices=["std", "minmax"], default="std", help="band around the mean: 1 std, or lowest to highest run")
    ap.add_argument("--jobs", type=int, default=6)
    a = ap.parse_args()
    BAND = a.band
    want = {x.split(":")[0]: (x.split(":")[1].split(",") if ":" in x else None) for x in a.pairs}
    runs = load(a.data, set(want), a.jobs)
    if not want:
        want = {p: None for p in sorted({r["pair"] for r in runs}, key=lambda p: int(p[5:]))}
    if not want:
        sys.exit(f"no finished runs under {a.data}")
    plt.rcParams.update({"font.size": FS, "axes.labelsize": FS + 2, "xtick.labelsize": FS - 2, "ytick.labelsize": FS - 2,
                         "legend.fontsize": FS - 6, "axes.linewidth": 2.0, "xtick.major.width": 2.0, "ytick.major.width": 2.0,
                         "xtick.major.size": 8, "ytick.major.size": 8, "pdf.fonttype": 42, "path.simplify": False})
    floor = floorplan()
    out_root = a.out or os.path.join(a.data, "figures")
    for pair, ros in want.items():
        if pair not in MAN["pairs"]:
            print(f"{pair}: not in the channel manifest")
            continue
        have = sorted({r["route"] for r in runs if r["pair"] == pair}, key=lambda r: int(r[1:]))
        ros = ros or have or sorted(MAN["pairs"][pair]["routes"], key=lambda r: int(r[1:]))
        bad = [ro for ro in ros if ro not in MAN["pairs"][pair]["routes"]]
        if bad:
            print(f"{pair}: no such route(s) {bad}")
            continue
        figures(pair, ros, runs, floor, out_root)


if __name__ == "__main__":
    main()
