#!/usr/bin/env bash
# Fetch HaluMem (MemTensor/HaluMem; arXiv 2511.03506) into data/halumem/: the Medium split from Hugging Face
# (IAAR-Shanghai/HaluMem) with its hash checked, and the authors' repository at a pinned commit, whose evaluation
# prompts the harness reads at run time. Data and code are both CC BY-NC-ND 4.0, so neither is committed here,
# and the prompts are used unmodified from the checkout (smbench.halumem.prompts).
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/halumem
curl -sSL -o data/halumem/HaluMem-Medium.jsonl \
  https://huggingface.co/datasets/IAAR-Shanghai/HaluMem/resolve/main/HaluMem-Medium.jsonl
echo "486fbc130a5c8781a2af27ffa508a1d7855245137aa449c193ac4d29c45634e7  data/halumem/HaluMem-Medium.jsonl" | shasum -a 256 -c -
if [ ! -d data/halumem/repo/.git ]; then
  git clone -q https://github.com/MemTensor/HaluMem.git data/halumem/repo
fi
git -C data/halumem/repo fetch -q origin 718f16ff0c83413b1c86fa83fc13cc1a639871f9 2>/dev/null || true
git -C data/halumem/repo checkout -q 718f16ff0c83413b1c86fa83fc13cc1a639871f9
echo "HaluMem ready: data/halumem/HaluMem-Medium.jsonl, repo at $(git -C data/halumem/repo rev-parse --short HEAD)"
