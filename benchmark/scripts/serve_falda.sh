#!/usr/bin/env bash
# Run a self-hosted FALDA server (ryanchard/falda-hosted, built in FALDA_SRC) for the benchmark:
#   scripts/serve_falda.sh <shard>        # shard 0 listens on 8430, shard 1 on 8431, ...
# Each shard is its own process with its own embedded Postgres (PGlite) under results/falda/shard<N>, because
# one FALDA process distils one store at a time; the adapter spreads conversations over the shards.
# Model calls go through the local ALCF gateway (gpt-oss-120b, as on the hosted service); embeddings come from
# the local bge-small server (384-d), the same embedder every system in the benchmark uses. Distillation runs
# only when the adapter asks for it (the background sweep is pushed out to a day), so passes don't interleave.
set -euo pipefail
cd "$(dirname "$0")/.."
shard=${1:-0}
src=${FALDA_SRC:-$HOME/Projects/falda-hosted}
root=$(mkdir -p "results/falda/shard$shard" && cd "results/falda/shard$shard" && pwd)
tokens="$root/tokens.json"
[ -f "$tokens" ] || printf '{"tokens": {"%s": {"tenants": ["*"], "pools": []}}}\n' "${FALDA_BENCH_TOKEN:-smbench-local}" > "$tokens"
unset FALDA_DATABASE_URL
export FALDA_ROOT="$root" FALDA_TOKENS="$tokens" FALDA_PORT=$((8430 + shard)) FALDA_BIND=127.0.0.1
export FALDA_LLM_PROVIDER=openai FALDA_LLM_BASE_URL=${SMBENCH_GATEWAY:-http://127.0.0.1:8411/v1} FALDA_LLM_API_KEY=gateway
export FALDA_LLM_MODEL=${SMBENCH_MODEL:-openai/gpt-oss-120b} FALDA_LLM_TIMEOUT_MS=1200000   # time queued at the gateway counts
export FALDA_EMBED=remote FALDA_EMBED_STRICT=1 FALDA_EMBED_BASE_URL=${SMBENCH_EMBED:-http://127.0.0.1:8412/v1}
export FALDA_EMBED_MODEL=BAAI/bge-small-en-v1.5 FALDA_EMBED_API_KEY=local FALDA_DIM=384 FALDA_EMBED_TIMEOUT_MS=60000
export FALDA_RECALL_EMBED_TIMEOUT_MS=60000          # default 2.5 s falls back to lexical-only recall under load
export FALDA_SWEEP_INTERVAL_MS=86400000 FALDA_DRAIN_INTERVAL_MS=1000 FALDA_JOB_MAX_AGE_MS=604800000
export FALDA_LOG_EVENTS=1
exec node "$src/dist/server.js" --no-mcp
