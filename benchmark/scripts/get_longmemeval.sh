#!/usr/bin/env bash
# Download LongMemEval-S, the 2025-09 cleaned release (xiaowu0162/longmemeval-cleaned, MIT), into data/longmemeval/
# and check its hash. The dataset is never committed; subsets (question IDs) live in datasets/longmemeval/.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/longmemeval
curl -sSL -o data/longmemeval/longmemeval_s_cleaned.json \
  https://huggingface.co/datasets/xiaowu0162/longmemeval-cleaned/resolve/main/longmemeval_s_cleaned.json
echo "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442  data/longmemeval/longmemeval_s_cleaned.json" | shasum -a 256 -c -
