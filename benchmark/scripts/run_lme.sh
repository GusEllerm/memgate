#!/usr/bin/env bash
# LongMemEval-S for one system over a subset, N processes at a time (each a shard with its own run id):
#   scripts/run_lme.sh <system> <prefix> <subset.json> [N]
# SMBENCH_VENV picks the environment when it isn't named after the system; SMBENCH_EXTRA_ARGS adds run.py flags.
# SMBENCH_STORE_FROM=<prefix> answers from that earlier run's stores, shard by shard (<prefix>-<system>-s<i>), no ingest;
# the shard count must match the earlier run's.
set -uo pipefail
cd "$(dirname "$0")/.."
system=$1 prefix=$2 subset=$3 n=${4:-3}
venv=${SMBENCH_VENV:-$system}
mkdir -p results/logs
for i in $(seq 0 $((n - 1))); do
  ( if .venvs/"$venv"/bin/python -m smbench.longmemeval.run --system "$system" --run-id "$prefix-$system-s$i" \
         --subset "$subset" --shard "$i" --shards "$n" ${SMBENCH_STORE_FROM:+--store-from $SMBENCH_STORE_FROM-$system-s$i} ${SMBENCH_EXTRA_ARGS:-} >> "results/logs/$prefix-$system-s$i.log" 2>&1
    then echo "done $system shard $i"; else echo "FAILED $system shard $i"; exit 1; fi ) &
done
fail=0
for job in $(jobs -p); do wait "$job" || fail=1; done
exit $fail
