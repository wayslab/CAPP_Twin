"""runstats.py -- read one run folder: gNB per-TTI metrics (snr.txt), iperf goodput, driver time stamps.

Two clocks. The radio runs in simulated time, counted in TTIs (1600 TTIs = 1 simulated second, 1.25 channel rows
per TTI). iperf and the application run on the wall clock. The simulator is slower than real time, and the driver
stamps the gNB TTI at two wall-clock moments (iperf start, end of the channel), which gives the rate between them.
"""
import os, re
import numpy as np

TTI_PER_S = 1600.0        # TTIs per simulated second
ROWS_PER_TTI = 1.25       # channel rows consumed per TTI
GAP_TTI = 800             # 0.5 s without any UE1 PUSCH at the gNB = radio outage
DL_AHEAD = 1.05           # the UE's downlink copy of the channel file runs about 5 % ahead of the gNB's uplink copy


def parse_snr(run_dir):
    """snr.txt -> {rnti: {"snr": [[tti, dB]], "mcs": [[tti, mcs]], "tpt": [[tti, bit/s]]}} (numpy arrays)."""
    tti, out = 0, {}
    keys = {"PU": "snr", "MC": "mcs", "TP": "tpt"}   # "UL PUSCH_SNR:", "UL MCS:", "UL TPT:"
    with open(os.path.join(run_dir, "snr.txt"), errors="ignore") as f:
        for ln in f:
            c = ln[3:5]
            if c == " I":                                  # "TTI Index: n"
                try:
                    tti = int(ln[11:])
                except ValueError:
                    pass
            elif c in keys:
                q = ln.split()
                if len(q) >= 5:
                    try:
                        out.setdefault(q[-1], {"snr": [], "mcs": [], "tpt": []})[keys[c]].append((tti, float(q[2])))
                    except ValueError:
                        pass
    return {r: {k: np.array(v, dtype=float).reshape(-1, 2) for k, v in d.items()} for r, d in out.items() if len(d["snr"]) > 20}


def split_ues(R, a, b):
    """UE2 is the RNTI that is present over the whole window [a, b] (TTI) with the flattest PUSCH SNR.
    Every other RNTI is UE1 (a re-established UE gets a new RNTI). Returns (ue2 rnti, {key: UE1 samples sorted by TTI})."""
    full = [r for r, d in R.items() if d["snr"][0, 0] < a + 1600 and d["snr"][-1, 0] > b - 1600]
    if not full:
        raise ValueError("no UE is connected over the whole window")
    sd = lambda r: R[r]["snr"][(R[r]["snr"][:, 0] >= a) & (R[r]["snr"][:, 0] <= b), 1].std()
    ue2 = min(full, key=sd)
    ue1 = {}
    for k in ("snr", "mcs", "tpt"):
        v = [d[k] for r, d in R.items() if r != ue2 and len(d[k])]
        v = np.concatenate(v) if v else np.zeros((0, 2))
        ue1[k] = v[np.argsort(v[:, 0], kind="stable")]
    return ue2, ue1


def outages(tti, a, b, gap=GAP_TTI):
    """Stretches inside [a, b] (TTI) with no sample for more than `gap` TTIs, as an array of (start, end)."""
    t = np.r_[a, tti[(tti > a) & (tti < b)], b]
    i = np.where(np.diff(t) > gap)[0]
    return np.c_[t[i], t[i + 1]]


TS = re.compile(r"^\[ts\] (\S+)(?: gnb_tti=(\d+))? ([\d.]+) ")


def parse_ts(driver_log):
    """driver.log -> ({event: wall-clock time}, {event: gNB TTI})."""
    ev, tti = {}, {}
    for ln in open(driver_log, errors="replace"):
        m = TS.match(ln)
        if m:
            ev[m.group(1)] = float(m.group(3))
            if m.group(2):
                tti[m.group(1)] = int(m.group(2))
    return ev, tti


def start_tti(run_dir):
    """gNB TTI stamped by the driver when iperf had started."""
    return parse_ts(os.path.join(run_dir, "driver.log"))[1]["iperf_started"]


def checked_start_ttis(run_dirs):
    """{run dir: iperf start TTI}. Every run of a set starts iperf at about the same TTI, so a stamp below half the
    median of the set is a misread (older driver versions could read a half-written log line) and is replaced by the median."""
    s = {}
    for d in run_dirs:
        try:
            s[d] = start_tti(d)
        except (KeyError, OSError):
            pass
    if s:
        med = float(np.median(list(s.values())))
        s = {d: (v if v >= 0.5 * med else med) for d, v in s.items()}
    return s


def tti_rate(run_dir, start=None):
    """(TTIs per wall-clock second between the iperf start and the end of the channel, iperf start TTI). 1600 = real time."""
    ev, tti = parse_ts(os.path.join(run_dir, "driver.log"))
    s = tti["iperf_started"] if start is None else start
    return (tti["coverage_reached"] - s) / (ev["coverage_reached"] - ev["iperf_started"]), s


HDR = re.compile(r"\[\s*(\d+)\]\s+local\s+\S+\s+port\s+\d+\s+connected with\s+([\d.]+)\s+port\s+(\d+)")
DAT = re.compile(r"\[\s*(\d+)\]\s+([\d.]+)-\s*([\d.]+)\s+sec.*?([\d.]+)\s+([KMGT]?)bits/sec")
UNIT = {"K": 1e-3, "M": 1.0, "G": 1e3, "T": 1e6, "": 1e-6}


def iperf_seconds(path):
    """Uplink iperf server log -> goodput (Mb/s) per wall-clock second, y[i] = second (i-1, i], zero where nothing arrived.
    A client that restarts opens a new connection whose time restarts at 0; it is placed at the wall time of its header.
    Flows that did not come over the radio (docker bridge address) are left out."""
    radio = lambda ip: ip == "192.168.70.134" or ip.startswith("10.0.0.")
    ip_of, base, series, last = {}, {}, {}, 0.0
    for line in open(path, errors="ignore"):
        h = HDR.search(line)
        if h:
            ip_of[h.group(1)], base[h.group(1)] = h.group(2), last
            continue
        d = DAT.search(line)
        if not d:
            continue
        cid, t0, t1 = d.group(1), float(d.group(2)), float(d.group(3))
        if not 0.5 <= t1 - t0 <= 1.5:
            continue
        wall = base.get(cid, 0.0) + t1
        last = max(last, wall)
        if radio(ip_of.get(cid, "")):
            series[wall] = max(series.get(wall, 0.0), float(d.group(4)) * UNIT[d.group(5)])
    y = np.zeros(int(round(max(series))) + 1 if series else 1)
    for t, v in series.items():
        i = min(int(round(t)), len(y) - 1)
        y[i] = max(y[i], v)
    return y


def route_stats(run_dir, a, b, start=None):
    """UE1 over the route window [a, b] (TTI): radio outages, goodput and PUSCH SNR in route time.
    Goodput is Mb per route second: what the iperf server received while UE1 was on the route, per second of the
    route's own duration. The driver starts iperf about 5 s before it stamps the TTI, so the offset of the iperf log
    is measured per run: the lag (0 to 15 s) at which the goodput lines up best with the rate the gNB scheduled for UE1.
    `start` replaces the stamped iperf start TTI (see checked_start_ttis)."""
    R = parse_snr(run_dir)
    ue2, ue1 = split_ues(R, a, b)
    gaps = (outages(ue1["snr"][:, 0], a, b) - a) / TTI_PER_S          # route seconds
    rate, s = tti_rate(run_dir, start)
    ratio = TTI_PER_S / rate                                         # wall-clock s per route s
    y = iperf_seconds(os.path.join(run_dir, "iperf_ul_ue1.txt"))
    tw = np.arange(len(y), dtype=float)
    tp = ue1["tpt"]
    bins = (tp[:, 0] // 400).astype(int)                             # 0.25 simulated s
    n, sm = np.bincount(bins), np.bincount(bins, weights=tp[:, 1])
    ok = n > 0
    gw, gv = ((np.arange(len(n))[ok] + 0.5) * 400 - s) / rate, sm[ok] / n[ok] / 1e6
    best = (-2.0, 0.0)
    for lag in np.arange(0, 15.01, 0.25):
        x = np.interp(tw - 0.5 - lag, gw, gv, left=np.nan, right=np.nan)
        k = ~np.isnan(x)
        if k.sum() > 30 and x[k].std() > 0 and y[k].std() > 0:
            c = np.corrcoef(x[k], y[k])[0, 1]
            if c > best[0]:
                best = (c, lag)
    t0, t1 = (a - s) / rate + best[1], (b - s) / rate + best[1]      # the route in iperf seconds
    w = (tw - 0.5 >= t0) & (tw - 0.5 < t1)
    dur = (b - a) / TTI_PER_S
    grid = np.arange(0.5, dur, 1.0)                                  # centre of every route second
    y_route = np.interp(t0 + grid * ratio + 0.5, tw, y) * ratio      # y[i] is centred on i - 0.5
    sec = ((ue1["snr"][:, 0] - a) // TTI_PER_S).astype(int)
    snr_route = np.full(len(grid), np.nan)
    for i in np.unique(sec[(sec >= 0) & (sec < len(grid))]):
        snr_route[i] = np.median(ue1["snr"][sec == i, 1])
    return dict(goodput_mbps=float(y[w].mean() * ratio) if w.any() else float("nan"), outage_s=float((gaps[:, 1] - gaps[:, 0]).sum()),
                n_outage=len(gaps), outages=gaps, route_s=dur, tti_per_s=rate, complete=bool(len(y) - 0.5 >= t1),
                lag_s=float(best[1]), goodput_per_s=y_route, pusch_snr_per_s=snr_route)
