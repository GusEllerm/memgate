#!/usr/bin/env bash
# Run EverOS (pinned in .venvs/everos) with its model calls through the local ALCF gateway and embeddings
# from the local bge-small server zero-padded to EverOS's fixed 1024-d column (smbench.embedserver
# --port 8413 --pad-to 1024; cosine similarity is unchanged by the padding). One server per root:
# EVEROS_ROOT (default results/everos/default), EVEROS_PORT (default 8420; 8000 is often taken).
#
# Strategies (written to <root>/ome.toml): profile clustering and user-profile extraction off (they span
# every session of an owner, so they would mix label sets, and no search used here returns profiles);
# reflection off (EverOS's default; it merges episodes across sessions); foresight off (its default).
set -euo pipefail
cd "$(dirname "$0")/.."
root=$(mkdir -p "${EVEROS_ROOT:-results/everos/default}" && cd "${EVEROS_ROOT:-results/everos/default}" && pwd)
[ -f "$root/everos.toml" ] || .venvs/everos/bin/everos init --root "$root" > /dev/null
cat > "$root/ome.toml" <<'EOF'
[strategies.trigger_profile_clustering]
enabled = false

[strategies.extract_user_profile]
enabled = false

[strategies.reflect_episodes]
enabled = false
EOF
export EVEROS_LLM__MODEL=${SMBENCH_MODEL:-openai/gpt-oss-120b}
export EVEROS_LLM__BASE_URL=${SMBENCH_GATEWAY:-http://127.0.0.1:8411/v1}
export EVEROS_LLM__API_KEY=gateway
export EVEROS_LLM__EXTRA="{\"max_tokens\": ${SMBENCH_EXTRACT_MAX_TOKENS:-8000}, \"temperature\": 0}"   # raised for BEAM (D115)
# EverOS's 60 s default counts time spent queued at the gateway (6 requests at a time, shared by every run);
# a request that waits there longer fails the add with HTTP 500.
export EVEROS_LLM__TIMEOUT_SECONDS=1200
# How long one /add or /flush may hold its session's lock (EverOS's default 360 s): BEAM's large batches make several
# model calls in a row, and with Sophia slow (replies of 1-2 minutes) one add ran past it four times and the shard
# stopped (2026-10-19 22:11, D139); in line with the per-call timeout above and Hindsight's 3600 s
export EVEROS_MEMORIZE__SESSION_LOCK_TIMEOUT_SECONDS=${EVEROS_MEMORIZE__SESSION_LOCK_TIMEOUT_SECONDS:-3600}
export EVEROS_EMBEDDING__MODEL=BAAI/bge-small-en-v1.5
export EVEROS_EMBEDDING__BASE_URL=${SMBENCH_EMBED_1024:-http://127.0.0.1:8413/v1}
export EVEROS_EMBEDDING__API_KEY=local
# LanceDB keeps a file open per table version; after a day of runs on one root the server held 4,153 files and
# its indexer failed with "Too many open files" (2026-10-04, D59), so the limit is set well above that.
ulimit -n 65536 || ulimit -n 16384 || true
exec .venvs/everos/bin/everos server start --root "$root" --port "${EVEROS_PORT:-8420}"
