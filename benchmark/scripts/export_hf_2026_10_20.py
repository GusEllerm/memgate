#!/usr/bin/env python3
"""Build the Hugging Face release of the benchmark's per-question records (Gus, 2026-10-20; D145).

    python3 scripts/export_hf_2026_10_20.py [--out results/export/smbench-results]

Every run directory of LoCoMo, LongMemEval, HaluMem, BEAM and the selective-memory suite, as recorded (void and
superseded runs too; `index.jsonl` says which report uses each run and flags the ones known void), plus the reports,
the question subsets and exclusion lists, the deployment and second-judge checks, and the rows removed for garbled
model output. What each run holds: the questions with gold answers, the text each system's search returned and the
answer model saw, the answers, the judge's verdicts and raw replies, timings, and each system's finalize reports
(HaluMem: the memories each system listed after each session). JSONL is gzipped; local paths are replaced by paths
relative to `benchmark/`. Left out: the systems' own stores (40+ GB of databases, rebuildable from the code, FALDA's
with its local server tokens), job and server logs, the gateway's request log, the speed benchmark, and memgate's
gate state for the selective suite (its secret and registry). `MANIFEST.json` lists every file with its size and
sha256, and the source file's sha256, so the release can be checked against the repository and the reports.
Nothing is uploaded here.
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]                       # benchmark/
BENCHMARKS = ["locomo", "longmemeval", "halumem", "beam", "selective"]
SKIP_DIRS = {"gate", ".memgate-serve"}                            # memgate's state for the selective suite
SKIP_FILE = re.compile(r"(\.sqlite(-shm|-wal)?$|^secret$|\.bak|\.tmp$)")
CHECKS = ["second-judge-2026-10-11", "deployment-check-2026-10-11", "deployment-check-2026-10-19-minerva"]
TOP_FILES = ["garbled-2026-10-06-removed.jsonl", "garbled-2026-10-07-removed.jsonl", "garbled-2026-10-06.json",
             "garbled-2026-10-07.json", "extraction-check-2026-10-11.json", "extraction-check-2026-10-19-minerva.json"]
# Runs known void (left in, flagged): D118, D123
VOID = {
    "lme20dsum-2026-10-11-openviking-s0": "void: answered 10 questions from stores still being built; re-run as lme20dsum2 (D118)",
    "lme20dsum-2026-10-11-openviking-s1": "void: answered from stores still being built; re-run as lme20dsum2 (D118)",
    **{f"hm-2026-10-10-rag-plus-s{i}": "void: its search returned nothing for 1,293 questions (a stale turn index, fixed); "
                                       "re-run as hm-2026-10-12-rag-plus (D123)" for i in range(4)},
}
HOME = [(str(ROOT) + "/", ""), (str(ROOT.parent) + "/", ""), (str(Path.home()), "~")]
LICENSE = """# Licences

This dataset combines records derived from four public benchmarks with material created for this project. Each part
carries its own licence.

| Folder | Source | Licence |
|---|---|---|
| `locomo/` | LoCoMo (snap-research/locomo) | CC BY-NC 4.0, https://creativecommons.org/licenses/by-nc/4.0/ |
| `longmemeval/` | LongMemEval (xiaowu0162/LongMemEval) | MIT |
| `halumem/` | HaluMem (MemTensor/HaluMem) | CC BY-NC-ND 4.0, https://creativecommons.org/licenses/by-nc-nd/4.0/ |
| `beam/` | BEAM (Tavakoli et al., 2025) | CC BY-SA 4.0, https://creativecommons.org/licenses/by-sa/4.0/ |
| `selective/`, `reports/`, `datasets/`, `checks/` | this project | CC BY 4.0, https://creativecommons.org/licenses/by/4.0/ (Gus, 2026-10-20) |

Rows in `checks/` that quote items from LoCoMo, LongMemEval or HaluMem carry those items' licences.
"""


def scrub(text: str) -> str:
    for old, new in HOME:
        text = text.replace(old, new)
    return text


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def export_file(src: Path, dst: Path) -> Path:
    """JSONL to gzipped JSONL, JSON as JSON, local paths scrubbed in both."""
    text = scrub(src.read_text(errors="replace"))
    if src.suffix == ".jsonl":
        dst = dst.with_name(dst.name + ".gz")
        dst.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(dst, "wt", compresslevel=9) as f:
            f.write(text)
    else:
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(text)
    return dst


def report_runs() -> dict[str, list[str]]:
    """run directory name -> the reports that use it."""
    out: dict[str, list[str]] = {}
    add = lambda run, rep: out.setdefault(run, []).append(rep)  # noqa: E731
    for f in sorted((ROOT / "reports").glob("*.json")):
        d = json.loads(f.read_text())
        name = f.name
        if name.startswith("locomo-") and "prefix" in d:
            for key in d.get("systems", {}):
                system, _, prefix = key.partition("@")
                for run in (ROOT / "results/locomo").glob(f"{prefix or d['prefix']}-{system}-conv-*"):
                    add(run.name, name)
        elif name.startswith("longmemeval-") and "runs" in d:
            for runs in d["runs"].values():
                for r in runs:
                    for run in (ROOT / "results/longmemeval").glob(f"{r}-s*"):
                        add(run.name, name)
        elif name.startswith("halumem-"):
            for s in d.get("systems", {}).values():
                for r in s.get("runs", []):
                    add(r, name)
        elif name.startswith("selective-"):
            for key in d:
                add(key, name)
        elif name.startswith("beam-pilot"):
            for run in (ROOT / "results/beam").glob("beam-pilot-*"):
                add(run.name, name)
    return out


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", type=Path, default=ROOT / "results/export/smbench-results")
    args = p.parse_args()
    out = args.out
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    uses = report_runs()
    manifest, index = [], []

    def put(src: Path, dst: Path) -> dict:
        written = export_file(src, dst)
        row = {"path": str(written.relative_to(out)), "bytes": written.stat().st_size, "sha256": sha(written),
               "source": str(src.relative_to(ROOT)), "source_sha256": sha(src)}
        manifest.append(row)
        return row

    for bench in BENCHMARKS:
        for run in sorted(d for d in (ROOT / "results" / bench).iterdir() if d.is_dir() and d.name not in SKIP_DIRS):
            files = []
            for src in sorted(run.rglob("*")):
                rel = src.relative_to(run)
                if src.is_dir() or any(part in SKIP_DIRS for part in rel.parts) or SKIP_FILE.search(src.name):
                    continue
                files.append(put(src, out / bench / run.name / rel)["path"])
            if files:
                index.append({"benchmark": bench, "run": run.name, "files": files, "reports": sorted(set(uses.get(run.name, []))),
                              **({"status": VOID[run.name]} if run.name in VOID else {})})
    for name in CHECKS:
        for src in sorted((ROOT / "results" / name).rglob("*")):
            if src.is_file():
                put(src, out / "checks" / name / src.relative_to(ROOT / "results" / name))
    for name in TOP_FILES:
        if (ROOT / "results" / name).exists():
            put(ROOT / "results" / name, out / "checks" / name)
    for folder in ("reports", "datasets"):
        for src in sorted((ROOT / folder).rglob("*")):
            if src.is_file():
                put(src, out / folder / src.relative_to(ROOT / folder))
    shutil.copy(ROOT / "site/hf-dataset-card.md", out / "README.md")         # the dataset card
    (out / "LICENSE.md").write_text(LICENSE)
    with (out / "index.jsonl").open("w") as f:
        for row in index:
            f.write(json.dumps(row) + "\n")
    (out / "MANIFEST.json").write_text(json.dumps({"built": datetime.now().isoformat(timespec="seconds"), "files": manifest}, indent=1))
    total = sum(r["bytes"] for r in manifest)
    by = {}
    for r in manifest:
        by[r["path"].split("/")[0]] = by.get(r["path"].split("/")[0], 0) + r["bytes"]
    print(f"{len(manifest)} files, {total / 1e6:.1f} MB; runs indexed: {len(index)}")
    for k, v in sorted(by.items(), key=lambda kv: -kv[1]):
        print(f"  {k:14} {v / 1e6:8.1f} MB")


if __name__ == "__main__":
    main()
