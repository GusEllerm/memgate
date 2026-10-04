# Environment shared by detached benchmark jobs (source from benchmark/): the package path, memgate's
# gate for the selective worlds and LoCoMo (world, registry, secret), and where the servers keep state.
B=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export PYTHONPATH=$B/src
export MEMGATE_WORLD=$B/results/selective/gate/world.json MEMGATE_REGISTRY=$B/results/selective/gate/registry.sqlite
export MEMGATE_SECRET=$(cat "$B/../memgate/.run/secret") MEMGATE_HINDSIGHT_URL=http://127.0.0.1:8890
export EVEROS_ROOT=$B/results/everos/main OPENVIKING_WORKSPACE=$B/results/openviking/main
