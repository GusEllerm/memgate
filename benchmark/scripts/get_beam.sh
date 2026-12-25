#!/usr/bin/env bash
# Fetch BEAM's 100K tier (Tavakoli et al., "Beyond a Million Tokens", ICLR 2026; arXiv 2510.27246) into data/beam/:
# the parquet and dataset card from Hugging Face (Mohammadta/BEAM) with the parquet's hash checked, and the authors'
# repository at a pinned commit, whose judge prompts the harness reads at run time (smbench.beam.prompts). Then convert
# the parquet, unchanged, to data/beam/100K.json for the runners: only .venvs/everos has pyarrow
# (SMBENCH_PARQUET_PYTHON picks another interpreter with it).
# Licences: the dataset is CC BY-SA 4.0 (attribution; anything adapted from it is shared under the same licence), the
# code MIT. data/ is gitignored, so neither is committed here; reports carry scores, not the data.
set -euo pipefail
cd "$(dirname "$0")/.."
mkdir -p data/beam
curl -fsSL -o data/beam/100K.parquet \
  https://huggingface.co/datasets/Mohammadta/BEAM/resolve/main/data/100K-00000-of-00001.parquet
curl -fsSL -o data/beam/README.md https://huggingface.co/datasets/Mohammadta/BEAM/resolve/main/README.md
echo "c0519be25907005ba873c927c50877471d550873039d96c041554d0075a78ace  data/beam/100K.parquet" | shasum -a 256 -c -
if [ ! -d data/beam/repo/.git ]; then
  git clone -q https://github.com/mohammadtavakoli78/BEAM.git data/beam/repo
fi
git -C data/beam/repo fetch -q origin b2da22eac88bb0874c64665f13457eb99835774a 2>/dev/null || true
git -C data/beam/repo checkout -q b2da22eac88bb0874c64665f13457eb99835774a
PYTHONPATH=src "${SMBENCH_PARQUET_PYTHON:-.venvs/everos/bin/python}" -m smbench.beam.data --convert
echo "BEAM ready: data/beam/100K.parquet (CC BY-SA 4.0) -> data/beam/100K.json; repo at $(git -C data/beam/repo rev-parse --short HEAD) (MIT)"
echo "Cite: Tavakoli, Salemi, Ye, Abdalla, Zamani, Mitchell, arXiv 2510.27246. Do not commit data/beam/."
