# tti_experiments_rpi

| path | what |
|---|---|
| `asilomar2027/` | the runs: smoke tests and the route campaign. **Start with `asilomar2027/README.md`.** |
| `setup_cpu_isolation.sh` | moves interrupts and host tasks off the gNB and UE cores; once per boot (the run scripts call it) |
| `oai_preflight.sh` | lists (and with `--stop` removes) leftover gNB/UE containers or processes that would disturb a run |
| `spread_gnb_threads.sh` | only for a kernel booted with `isolcpus=`: spreads the gNB threads over its cores |
| `build.sh`, `run.sh`, `stop.sh` | mounted into the gNB container by the driver (`stop.sh` ends the gNB) |
