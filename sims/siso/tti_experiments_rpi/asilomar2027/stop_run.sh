#!/bin/bash
# stop_run.sh -- stop whatever run of this folder is going on and remove its containers.
#   ./stop_run.sh
# Ends the run script first (so it does not start the next run), then the driver, then the gNB/UE/EdgeRIC containers
# and the 5G core. A campaign can be started again afterwards: it continues with the first unfinished run.
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TT_ROOT="$(cd "$HERE/../../../.." && pwd)"
# only a bash process whose script is one of the run scripts (not a shell that merely mentions the name)
pkill -f "^([^ ]*/)?bash [^ -][^ ]*(run_campaign|run_cpu_test|run_agc_test|run_route_test)[.]sh( |$)" && echo "stopped the run script"
pkill -f "[ ]tti_experiment[.]py 2 1 --channel" && echo "stopped the driver"
pkill -f "docker logs -f -t (tt-ue|oai-)" 2>/dev/null
"$HERE/../oai_preflight.sh" --stop | tail -1
E="$TT_ROOT/sims/siso/tti_experiments/edgeric-v2/muApp3/docker"
docker compose -f "$E/grafana/docker-compose.yml" down >/dev/null 2>&1
docker compose -f "$E/prometheus/docker-compose.yml" down >/dev/null 2>&1
docker compose -f "$TT_ROOT/sims/oai-cn/docker-compose.yaml" down >/dev/null 2>&1
echo "5G core, monitoring and RAN containers are down"
