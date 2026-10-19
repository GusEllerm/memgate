#!/usr/bin/env bash
# Run a self-hosted FALDA server (ryanchard/falda-hosted, built in FALDA_SRC) for the benchmark:
#   scripts/serve_falda.sh <shard>        # shard 0 listens on 8430, shard 1 on 8431, ...
#   SMBENCH_FALDA_PROFILE=science scripts/serve_falda.sh <shard>   # FALDA's science profile: 8440 + shard,
#                                          # its own stores under results/falda/science/ (docs/MODEL.md §8.11)
# Each shard is its own process with its own embedded Postgres (PGlite) under results/falda/shard<N>, because
# one FALDA process distils one store at a time; the adapter spreads conversations over the shards.
# Model calls go through the local ALCF gateway (gpt-oss-120b, as on the hosted service); embeddings come from
# the local bge-small server (384-d), the same embedder every system in the benchmark uses. Distillation runs
# only when the adapter asks for it (the background sweep is pushed out to 24.8 days, the longest a timer allows;
# each server start still runs one sweep, D106), so passes don't interleave.
set -euo pipefail
cd "$(dirname "$0")/.."
shard=${1:-0}
src=${FALDA_SRC:-$HOME/Projects/falda-hosted}
profile=${SMBENCH_FALDA_PROFILE:-default}
if [ "$profile" = science ]; then base=8440 dir="results/falda/science/shard$shard"; else base=8430 dir="results/falda/shard$shard"; fi
# SMBENCH_FALDA_PORT_BASE / SMBENCH_FALDA_ROOT_DIR: another set of servers beside these, e.g. for a second ingest
base=${SMBENCH_FALDA_PORT_BASE:-$base}
[ -n "${SMBENCH_FALDA_ROOT_DIR:-}" ] && dir="$SMBENCH_FALDA_ROOT_DIR/shard$shard"
root=$(mkdir -p "$dir" && cd "$dir" && pwd)
tokens="$root/tokens.json"
[ -f "$tokens" ] || printf '{"tokens": {"%s": {"tenants": ["*"], "pools": []}}}\n' "${FALDA_BENCH_TOKEN:-smbench-local}" > "$tokens"
unset FALDA_DATABASE_URL
if [ "$profile" = science ]; then export FALDA_PROFILE=science; else unset FALDA_PROFILE; fi
export FALDA_ROOT="$root" FALDA_TOKENS="$tokens" FALDA_PORT=$((base + shard)) FALDA_BIND=127.0.0.1
export FALDA_LLM_PROVIDER=openai FALDA_LLM_BASE_URL=${SMBENCH_GATEWAY:-http://127.0.0.1:8411/v1} FALDA_LLM_API_KEY=gateway
export FALDA_LLM_MODEL=${SMBENCH_MODEL:-openai/gpt-oss-120b} FALDA_LLM_TIMEOUT_MS=1200000   # time queued at the gateway counts
export FALDA_EMBED=remote FALDA_EMBED_STRICT=1 FALDA_EMBED_BASE_URL=${SMBENCH_EMBED:-http://127.0.0.1:8412/v1}
export FALDA_EMBED_MODEL=BAAI/bge-small-en-v1.5 FALDA_EMBED_API_KEY=local FALDA_DIM=384 FALDA_EMBED_TIMEOUT_MS=60000
export FALDA_RECALL_EMBED_TIMEOUT_MS=60000          # default 2.5 s falls back to lexical-only recall under load
export FALDA_SWEEP_INTERVAL_MS=2147483647 FALDA_DRAIN_INTERVAL_MS=1000 FALDA_JOB_MAX_AGE_MS=604800000   # longest a timer allows (24.8 days, D106)
export FALDA_LOG_EVENTS=1
# SMBENCH_FALDA_ARCHIVE: store keys archived (their queued jobs retired) before the server starts, e.g. the stores of
# BEAM conversations dropped for Argonne's firewall, whose queued passes FALDA otherwise retries for days (D137)
if [ -n "${SMBENCH_FALDA_ARCHIVE:-}" ]; then
  # shellcheck disable=SC2086
  FALDA_SRC="$src" node scripts/falda_retire_jobs.mjs "$root" $SMBENCH_FALDA_ARCHIVE --apply --archive
fi
exec node "$src/dist/server.js" --no-mcp
