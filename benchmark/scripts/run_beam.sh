#!/usr/bin/env bash
# BEAM's 100K tier for one system, N processes at a time (each a shard of the conversations with its own run id),
# each shard judged once its answers are in:
#   scripts/run_beam.sh <system> <prefix> [N]
# SMBENCH_VENV picks the environment when it isn't named after the system; SMBENCH_EXTRA_ARGS adds run.py flags (a pilot:
# SMBENCH_EXTRA_ARGS="--conversations 4 15"). SMBENCH_STORE_FROM=<prefix> answers from that earlier run's stores, shard by
# shard (<prefix>-<system>-s<i>), no ingest; the shard count must match the earlier run's. SMBENCH_JUDGE=0 skips judging;
# SMBENCH_JUDGE_WORKERS sets the judge's concurrency (default 2). A shard stopped by a pause file
# (results/jobs/pause-beam[-<system>]) reports "paused" and is not judged; run the script again to resume. The script
# exits 1 if any shard failed, else 75 if any paused, else 0.
set -uo pipefail
cd "$(dirname "$0")/.."
system=$1 prefix=$2 n=${3:-4}
venv=${SMBENCH_VENV:-$system}
mkdir -p results/logs
for i in $(seq 0 $((n - 1))); do
  ( run="$prefix-$system-s$i" log="results/logs/$prefix-$system-s$i.log"
    .venvs/"$venv"/bin/python -m smbench.beam.run --system "$system" --run-id "$run" --shard "$i" --shards "$n" \
      ${SMBENCH_STORE_FROM:+--store-from $SMBENCH_STORE_FROM-$system-s$i} ${SMBENCH_EXTRA_ARGS:-} >> "$log" 2>&1
    rc=$?
    if [ $rc -eq 75 ]; then echo "paused $system shard $i"; exit 75; fi
    if [ $rc -ne 0 ]; then echo "FAILED $system shard $i"; exit 1; fi
    if [ "${SMBENCH_JUDGE:-1}" = 1 ]; then
      .venvs/"$venv"/bin/python -m smbench.beam.judge "$run" --workers "${SMBENCH_JUDGE_WORKERS:-2}" >> "$log" 2>&1 \
        || { echo "FAILED judging $system shard $i"; exit 1; }
    fi
    echo "done $system shard $i" ) &
done
fail=0 paused=0
for job in $(jobs -p); do
  wait "$job"; rc=$?
  if [ $rc -eq 75 ]; then paused=1; elif [ $rc -ne 0 ]; then fail=1; fi
done
if [ $fail -eq 1 ]; then exit 1; fi
if [ $paused -eq 1 ]; then exit 75; fi
exit 0
