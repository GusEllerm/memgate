#!/usr/bin/env bash
# Run OpenViking (pinned in .venvs/openviking) with its model calls through the local ALCF gateway and its
# embeddings from the local bge-small server (smbench.embedserver, port 8412), so it uses the same LLM and
# embedder as every other system. One server per workspace: OPENVIKING_WORKSPACE (default
# results/openviking/default), OPENVIKING_PORT (default 1933). Dev mode: no root key, bound to 127.0.0.1.
set -euo pipefail
cd "$(dirname "$0")/.."
ws=$(mkdir -p "${OPENVIKING_WORKSPACE:-results/openviking/default}" && cd "${OPENVIKING_WORKSPACE:-results/openviking/default}" && pwd)
port=${OPENVIKING_PORT:-1933}
cat > "$ws/ov.conf" <<EOF
{
  "embedding": {"dense": {"provider": "openai", "model": "BAAI/bge-small-en-v1.5", "api_base": "${SMBENCH_EMBED:-http://127.0.0.1:8412/v1}",
                          "api_key": "local", "dimension": 384, "input": "text"}},
  "vlm": {"provider": "openai", "model": "${SMBENCH_MODEL:-openai/gpt-oss-120b}", "api_base": "${SMBENCH_GATEWAY:-http://127.0.0.1:8411/v1}",
          "api_key": "gateway", "temperature": 0, "max_tokens": ${SMBENCH_EXTRACT_MAX_TOKENS:-8000}, "max_retries": 3, "timeout": 600},
  "retrieval": {"enable_intent": false},
  "storage": {"workspace": "$ws/data"},
  "server": {"host": "127.0.0.1", "port": $port, "root_api_key": null},
  "memory": {"session_skill_extraction_enabled": false, "link_enabled": false},
  "log": {"level": "INFO"}
}
EOF
exec .venvs/openviking/bin/openviking-server --config "$ws/ov.conf"
