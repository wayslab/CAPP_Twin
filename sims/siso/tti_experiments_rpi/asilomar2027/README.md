# asilomar2027: route runs on the network digital twin

Part of CAPP_Twin, a fork of [TinyTwin](https://github.com/ucsdwcsng/Tiny_Twin), the network digital twin of UC San
Diego's WCSNG group.

Every run here starts the same stack in Docker: the OAI 5G core, one gNB, EdgeRIC and two UEs over the TinyTwin
rfsim. **UE1** plays a channel file (a robot route, or a test profile). **UE2** holds a constant 20 dB and competes
for the uplink. Both UEs send saturating UDP uplink traffic (15 Mb/s offered each).

| run | command | time | what it shows |
|---|---|---|---|
| [CPU smoke test](#1-cpu-smoke-test) | `smoke/run_cpu_test.sh` | 5 min | the computer is fast enough and its cores are isolated: the uplink MCS follows a linear SNR ramp and reaches 28 |
| [AGC smoke test](#2-agc-smoke-test) | `smoke/run_agc_test.sh` | 10 min | the same 5 s fade without and with the UE AGC: without it UE1 never comes back, with it UE1 reconnects |
| [Route test](#3-route-test) | `smoke/run_route_test.sh` | 12 min | one campaign route under PF and under max-min: the whole chain works |
| [Campaign](#4-campaign) | `campaign/run_campaign.sh` | 5 days | every route of all 34 pairs, PF and max-min, 5 iterations |
| [Post-processing](#5-post-processing) | `postprocess/plot_pair.py pair_14` | 1 min per pair | route map, PUSCH SNR, goodput and outage figures of a pair |

Run the smoke tests in this order before the campaign. All commands below are meant to be pasted as they are.

## Files

| file | role |
|---|---|
| `common.sh` | settings of every run and the helpers the run scripts share |
| `tti_experiment.py` | the driver: one 2-UE run (starts the stack, plays the channel, runs iperf, saves the logs) |
| `run_gnb.sh` | gNB launcher, mounted into the gNB container |
| `build_oai.sh` | compiles the gNB, the UE and the rfsim library inside the `tt-gnb:v2` image |
| `stop_run.sh` | stops a run and removes its containers |
| `runstats.py` | reads a run folder: per-TTI gNB metrics, iperf goodput, radio outages |
| `smoke/run_cpu_test.sh`, `smoke/check_cpu_test.py` | CPU smoke test and its check |
| `smoke/run_agc_test.sh`, `smoke/check_agc_test.py` | AGC smoke test and its check |
| `smoke/run_route_test.sh` | one route under both schedulers |
| `smoke/reference/` | the two smoke-test figures from the reference computer |
| `campaign/run_campaign.sh` | the campaign |
| `campaign/the_set.py` | which pairs and routes the campaign runs (`all` or `ran`) |
| `campaign/summarize.py` | goodput and radio outage per route and scheduler, from the finished runs |
| `postprocess/plot_pair.py` | figures per pair: route map, channel SNR, measured PUSCH SNR, goodput against time, outage against goodput |

Channel files are in `<repo>/channel/` (`cpu_test/`, `agc_test/`, `asilomar2027/`); see `channel/README.md`.

## Setup (once)

Reference computer: NVIDIA DGX Spark (aarch64, 20 cores, 121 GB RAM), Ubuntu 24.04, Docker 29 with the compose
plugin. Other computers are untested. You need Docker usable without `sudo`, `sudo` without a password prompt (the
run scripts use it for the CPU isolation and the gNB priority), about 40 GB of disk for images and build, and no
other OAI stack running (the runs use the subnet 192.168.70.128/26 and ports 7000 and 9090).

**Step 1. Clone and set two variables** (repeat the two `export` lines in every new shell):

```bash
git clone <this repository> ~/repos/CAPP_Twin
export TT=~/repos/CAPP_Twin
export EXP=$TT/sims/siso/tti_experiments_rpi/asilomar2027
```

**Step 2. Python environment** (numpy and matplotlib; the run scripts use `$TT/.venv` if it exists):

```bash
python3 -m venv $TT/.venv
$TT/.venv/bin/pip install numpy matplotlib
```

**Step 3. Docker images.** `tt-gnb:v2` and `tt-nrue:v2` only supply the toolchain and libraries; the binaries that
run come from step 4. Their Dockerfiles are on the `main` branch of TinyTwin, not in this repository:

```bash
git clone --branch main https://github.com/ucsdwcsng/Tiny_Twin.git ~/repos/Tiny_Twin_main
cd ~/repos/Tiny_Twin_main
docker build --target tt-gnb  -f docker/tinytwin/Dockerfile.TTgNB.ubuntu22  -t tt-gnb:v2  .
docker build --target tt-nrue -f docker/tinytwin/Dockerfile.TTnrUE.ubuntu22 -t tt-nrue:v2 .

cd $TT/sims/siso/tti_experiments
docker build -f Dockerfile-edgeric --build-arg OS_VERSION=24.04 -t edgeric/v2 edgeric-v2
cd $TT/sims/oai-cn && docker compose pull          # 5G core
docker images | grep -E 'tt-gnb|tt-nrue|edgeric|oai-amf'
```

**Step 4. Compile OAI from this repository** (4 min on the reference computer; repeat after any C change):

```bash
cd $EXP && ./build_oai.sh        # must end with "build ok"
```

**Step 5. Channel files.** They are in the repository. To make them again (identical files):

```bash
python3 $TT/channel/cpu_test/make_channel.py
python3 $TT/channel/agc_test/make_channel.py
$TT/.venv/bin/python3 $TT/channel/asilomar2027/generate_channels.py      # 124 files, 517 MB, 1 min
```

**CPU isolation** is switched on by the run scripts when it is not active (it is lost at every reboot). By hand:

```bash
sudo $TT/sims/siso/tti_experiments_rpi/setup_cpu_isolation.sh
cat /sys/fs/cgroup/system.slice/cpuset.cpus.effective        # must print 0-4,10-14
```

The gNB container is pinned to cores 15-18 and the two UEs to core 19; host tasks and interrupts are moved to cores
0-4 and 10-14. For another core layout see [Other computers](#other-computers).

## Where runs are saved

Outside the repository, in `$CAPP_DATA`. If you do not set it, it is the folder `data/tti_experiments_rpi/asilomar2027`
next to the folder that holds the clone. For the clone of step 1 (`~/repos/CAPP_Twin`) that is:

```
~/data/tti_experiments_rpi/asilomar2027/
    smoke/cpu_test/                                  CPU smoke test run, cpu_test.png
    smoke/agc_test/agc_off/, agc_on/, agc_test.png   AGC smoke test
    smoke/route_test/iter01/<pf|maxmin>/<pair>/<route>/
    campaign/campaign.log
    campaign/iterNN/<pf|maxmin>/<pair>/<route>/      one folder per campaign run (about 80 MB each)
    campaign/runs.csv                                written by campaign/summarize.py
    campaign/figures/<pair>/                         written by postprocess/plot_pair.py
```

To save somewhere else: `export CAPP_DATA=/some/folder` before any command (run scripts and post-processing read
it). A smoke test that is run again keeps the previous run as `..._old<time>`. All 1240 campaign runs take about
100 GB. Nothing is written into the repository except `docker-compose.yaml` in this folder and the staged channel
and log files listed in `.gitignore`.

## 1. CPU smoke test

```bash
cd $EXP/smoke && ./run_cpu_test.sh
```

UE1 plays `channel/cpu_test/channel_cpu_ramp.txt`: attach at 35 dB, drop to 10 dB, then a linear ramp from 10 to
36 dB at 0.5 dB per second and a 10 s hold. Stock scheduler (PF), AGC on. The script then runs
`check_cpu_test.py`, which reads the gNB's per-TTI log and prints a table and three checks:

| check | passes when | reference computer |
|---|---|---|
| MCS reaches 28 | median UE1 uplink MCS at the 36 dB hold is 27 or more, and 28 occurs | median 28 |
| MCS ramps with the SNR | the 4 s medians start at 10 or less, end at 27 or more, and never fall by more than 3 | 1 at 11 dB, 21 at 21 dB, 28 from 27 dB |
| simulator speed | 1000 TTIs per wall-clock second or more (1600 is real time) | 1212 |

The MCS does not rise evenly: it stays near 1 to 4 below about 19 dB and jumps to about 21 at 20 dB. That is the
normal link adaptation of this stack. **A failure looks different: the MCS stays low (about 6) at 30 dB and above.**
That means the gNB misses its deadlines: check the CPU isolation, other load on the gNB cores, and the speed line.

![CPU smoke test on the reference computer](smoke/reference/cpu_test.png)

Output: `$CAPP_DATA/smoke/cpu_test/` with `cpu_test.png` (SNR and MCS against simulated time). To repeat only the
check: `$TT/.venv/bin/python3 check_cpu_test.py`.

## 2. AGC smoke test

```bash
cd $EXP/smoke && ./run_agc_test.sh
```

Two runs of the same file, `channel/agc_test/channel_agc_fade.txt`: attach at 35 dB, settle at 15 dB, 5 s at
-10 dB, back to 15 dB for 45 s. The first run has `TT_AGC=0`, the second `TT_AGC=1`. `check_agc_test.py` then
looks for UE1's PUSCH at the gNB:

| check | passes when | reference computer |
|---|---|---|
| without AGC, UE1 stays lost | UE1 is connected before the fade and sends nothing in the last 20 s | PUSCH lost at 67.0 s, never back (run ends at 121 s) |
| with AGC, UE1 reconnects | UE1's PUSCH is back within 10 s after the channel returns to 15 dB | lost at 67.2 s, back at 76.1 s, 0.1 s after the uplink fade ended |

Why: the simulated UE has no gain control, so a weak channel gives it small samples. Its cell search then fails
below about 31 dB at this noise level, although 15 dB is plenty to hold a connection once attached. So a UE that
loses the cell in a fade cannot find it again until the channel is strong. `TT_AGC=1` scales the downlink signal
and noise together to a constant level in the rfsim (`radio/rfsimulator/apply_channelmod.c`); the SNR is unchanged.

Two things to know when reading the result:

- **The link drops about 3 s before the fade in the file (70 to 76 s).** The UE's downlink copy of the channel file
  runs about 5 % ahead of the gNB's uplink copy, so the downlink fades at 66.7 s. The UE can send again only when
  the uplink copy is back, at 76 s.
- **After the reconnect UE1 carries less than before the fade** (1.8 against 6.6 Mb/s scheduled at the same 15 dB
  on the reference computer). A UE that attaches at a low SNR stays at a low MCS (about 4), while one that came
  down from 35 dB keeps about 16. This is the link adaptation of this stack, not a failure of the test.

![AGC smoke test on the reference computer](smoke/reference/agc_test.png)

Output: `$CAPP_DATA/smoke/agc_test/agc_off/`, `agc_on/` and `agc_test.png` (UE1 PUSCH SNR against simulated time,
both runs). One run only: `./run_agc_test.sh on`.

## 3. Route test

```bash
cd $EXP/smoke && ./run_route_test.sh                  # pair_14 r3
cd $EXP/smoke && ./run_route_test.sh pair_17 r1       # any pair and route
```

One campaign route, once under PF and once under EdgeRIC max-min, with the campaign settings. It ends with the
campaign summary for these two runs. For the default route (pair_14 r3, minimum SNR 0.9 dB) expect two link losses
of about 2.3 s and 1.5 s in each run, and UE1 traffic again after each.

Result on the reference computer (one run each; the 10 paper runs of this route gave 12.4 and 8.5 Mb/s on average):

```
pair     route SNR mean/min dB sched  runs         goodput Mb/s           outage s
pair_14  r3        27.6 /  0.9 pf        1   12.36 (12.36-12.36)     3.8 (3.8-3.8)
pair_14  r3        27.6 /  0.9 maxmin    1    8.35 (8.35-8.35)     3.8 (3.8-3.8)
```

Output: `$CAPP_DATA/smoke/route_test/iter01/<pf|maxmin>/<pair>/<route>/`.

## 4. Campaign

Every route is run under two uplink schedulers: `pf` (the gNB's own proportional fair) and `maxmin` (EdgeRIC
max-min policy, gamma 3), 5 iterations each.

```bash
cd $EXP/campaign
python3 the_set.py count all        # 34 pairs, 124 routes
python3 the_set.py count ran        # 13 pairs, 50 routes

# all 34 pairs, every route, 5 iterations: 1240 runs, about 5 days
setsid nohup ./run_campaign.sh > /dev/null 2>&1 < /dev/null &

# only the 13 pairs and 50 routes that were run 5 times for the paper: 500 runs, about 2 days
SET=ran setsid nohup ./run_campaign.sh > /dev/null 2>&1 < /dev/null &

# list what a command would run, without running anything
DRY_RUN=1 ./run_campaign.sh | tail -1

# some pairs, or fewer iterations or one scheduler
setsid nohup ./run_campaign.sh pair_14 pair_17 > /dev/null 2>&1 < /dev/null &
ITERS="1" POLICIES="pf" ./run_campaign.sh pair_14

tail -f ~/data/tti_experiments_rpi/asilomar2027/campaign/campaign.log      # progress
cd $EXP && ./stop_run.sh                                                   # stop
```

**The all-pairs campaign has not been run.** What was run 5 times (set `ran`; pair_14 10 times) with these
settings and these channel files:

| pair | routes | pair | routes |
|---|---|---|---|
| pair_1 | r0 r1 r2 | pair_28 | r0 to r7 |
| pair_5 | r0 r1 r2 r3 r4 | pair_29 | r1 r3 r5 |
| pair_6 | r0 r1 r3 | pair_31 | r0 r3 r4 r5 r7 |
| pair_14 | r0 r2 r3 | pair_32 | r0 r1 |
| pair_17 | r1 r2 r5 | pair_33 | r0 r1 r2 |
| pair_21 | r0 r1 r2 r3 | pair_39 | r0 r1 r2 r3 r4 |
| pair_25 | r1 r4 r5 | | |

Those runs were made with an earlier version of these scripts, with the same settings and a different folder
layout. The other 21 pairs were run once.

- **Order:** iteration, then pair, then scheduler, then route. One run takes about 6 minutes.
- **Resume:** start the same command again. A run counts as finished when its `driver.log` has `coverage_reached`
  and `iperf_ul_ue1.txt` is not empty; finished runs are skipped, an unfinished one is kept aside as `_partial<time>`.
- **Stuck runs:** if UE1 carries no traffic in the last 60 s of a run, the run is kept aside as `_stuck<N>` and
  repeated, at most twice.
- **Saved in:** `$CAPP_DATA/campaign/iterNN/<pf|maxmin>/<pair>/<route>/`.

Numbers, at any time (also while the campaign runs; figures are in [Post-processing](#5-post-processing)):

```bash
cd $EXP/campaign && $TT/.venv/bin/python3 summarize.py
```

This prints one line per route and scheduler and writes `runs.csv` into the campaign folder. Both numbers are over
the route's own duration, from its first to its last point:

- **goodput**: megabits received from UE1 by the iperf server per route second;
- **outage**: seconds without any UE1 PUSCH at the gNB (gaps longer than 0.5 s).

## 5. Post-processing

```bash
cd $EXP/postprocess
$TT/.venv/bin/python3 plot_pair.py pair_14                 # all routes of pair_14 that have runs
$TT/.venv/bin/python3 plot_pair.py pair_17:r1,r2,r5        # chosen routes
$TT/.venv/bin/python3 plot_pair.py                         # every pair that has runs
$TT/.venv/bin/python3 plot_pair.py pair_14 --data ~/data/tti_experiments_rpi/asilomar2027/smoke/route_test   # the route test
```

It reads the finished runs in `$CAPP_DATA/campaign/` (or `--data <folder that holds iterNN/>`) and writes, per pair,
into `$CAPP_DATA/campaign/figures/<pair>/` (or `--out`), each as pdf and png:

| file | figure |
|---|---|
| `route_map` | the paths on the floor plan, start A and goal B; dotted where the robot is under tables or seats |
| `snr_per_point_routes` | SNR of the channel file at every route point |
| `pusch_snr_vs_time_x<N>_pf_maxmin` | UE1 PUSCH SNR measured at the gNB, PF above max-min: mean over the runs, band = 1 standard deviation; the line breaks where no run has PUSCH |
| `goodput_vs_time_x<N>_pf_maxmin` | UE1 uplink goodput, PF above max-min: mean over the runs, band = 1 standard deviation; dotted marks below zero show a radio outage in at least half of the runs |
| `rlf_box_at_goodput_x<N>_side` | one box per path: outage per run (x) at the path's mean goodput (y), PF beside max-min |
| `runs.csv`, `paths.csv` | the plotted per-run values, and which route is which path with its mean and minimum SNR |

`<N>` is the number of runs per case. It works while the campaign is still running and with a single run per case
(then without bands).

- **Route time.** The x axis is seconds from the first route point at the robot's speed (10 points per second).
  Goodput is megabits per route second, and an outage is a stretch of more than 0.5 s without any UE1 PUSCH at the gNB.
- **Path names.** Path 2 is the route with the highest mean SNR (linear average, the route a planner that only
  knows the SNR would take). Path 3 is, of the others, the one with the highest minimum SNR. Path 1 is the remaining
  one; further routes become Path 4, 5 and so on. With two routes the names are Path 2 and Path 3.
- **Floor plan.** It is rebuilt from the `routes_map.png` files in `channel/asilomar2027/source/`.
- `--band minmax` draws the lowest to the highest run instead of the standard deviation.

## Settings of every run

Set in `common.sh`; each can be overridden from the environment.

| setting | value | meaning |
|---|---|---|
| `TT_AGC`, `TT_AGC_MAX_DB` | `1`, `60` | UE downlink AGC in the rfsim, at most 60 dB of gain |
| `TT_APP_MODEL` | `mqtt` | application reconnect model (MQTT client style): the sender stops when its IP address disappears from the UE, then retries after 1 s, doubling the wait after each failed attempt |
| `TT_RIC_EXTRA` | `--stale 0.2 --grace 1.0` | max-min policy fix: an identity (RNTI) not reported for 0.2 s is dropped from the shares, and a new one is left uncapped for its first second. Without it a UE that re-establishes can end up stuck with no traffic |
| `UL_RATE`, `DL_RATE` | `15M`, `1M` | offered UDP rate per UE |
| `UE2_DB` | `20` | constant SNR of UE2 (dB) |
| `RIC_GAMMA` | `3` | max-min exponent |
| `CAP` | `1200` | wall-clock limit of one run (s) |
| SNR of tap 1.0 | 38 dB | from the channel folder's `channel_manifest.json` |

## What a run folder contains

| file | content |
|---|---|
| `snr.txt` | gNB log per TTI and UE (RNTI): PUSCH SNR, MCS, BLER, HARQ, scheduled rate |
| `iperf_ul_ue1.txt`, `iperf_ul_ue2.txt` | uplink goodput per wall-clock second, at the server |
| `iperf_dl_ue1.txt`, `iperf_dl_ue2.txt` | downlink, at the UE |
| `app_mqtt.log` | application model: connection lost and reconnected, with times |
| `driver.log` | driver output; the `[ts]` lines stamp each phase with the wall-clock time and the gNB TTI |
| `gnb_softmodem.log`, `docker_tt-ue1.log`, `docker_tt-ue2.log`, `docker_oai-smf.log` | gNB, UE and core logs |
| `ric_policy.log`, `gnb_edgeric.log` | max-min runs only: the policy's shares and the gNB's EdgeRIC lines |
| `run_args.txt` | the driver's arguments |

**Two clocks.** The radio runs in simulated time, counted in TTIs: 1600 TTIs are one simulated second, and the
channel file advances 1.25 rows per TTI. iperf and the application run on the wall clock. The simulator is slower
than real time (0.76x on the reference computer), so one route second takes about 1.3 wall-clock seconds.
`runstats.py` converts between the two with the `[ts]` stamps. TTI times refer to the gNB's uplink copy of the
channel file; the UE's downlink copy runs about 5 % ahead.

## Other computers

- **Cores:** set `TT_GNB_CPUS` (default `15,16,17,18`), `TT_UE_CPUS` (`19`), `ISOLATED` (`5-9,15-19`) and
  `HOUSEKEEPING` (`0-4,10-14`) in the environment before any run script.
- **Attach time:** the channel files hold 35 dB for 49 s so both UEs attach before the test starts. On a slower
  computer, make them again with a longer hold, for example `--t-warm 70` on all three generators of step 5.
- **Kernel booted with `isolcpus=`:** also run `sudo $TT/sims/siso/tti_experiments_rpi/spread_gnb_threads.sh` in a
  second terminal during runs (its header explains why).

## Troubleshooting

| symptom | cause and fix |
|---|---|
| `... is missing: run ./build_oai.sh` | step 4 was not done or failed; see `$TT/oai_build.log` |
| `another gNB or UE is running` | `./stop_run.sh`, or `../oai_preflight.sh` to see what it is |
| `tt-ue1` exits with `band is not existing: 0` | the binaries were built from another source tree: repeat step 4 |
| `oaitun_ue1 did NOT come up` in `driver.log` | the UE did not attach: look at `docker_tt-ue1.log`; on a slow computer lengthen the attach hold |
| CPU smoke test fails on "MCS reaches 28" | CPU isolation is off or the gNB cores are busy |
| CPU smoke test fails on speed only | the computer is slow; runs still work but take longer, and the 1200 s limit may cut long routes (`CAP=2400`) |
| network `oai-cn5g-public-net` not found | the 5G core did not start: `cd $TT/sims/oai-cn && docker compose up -d` and read its errors |
| port 9090 already in use | only the monitoring (Prometheus) is affected |
