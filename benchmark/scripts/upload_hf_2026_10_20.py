#!/usr/bin/env python3
"""Upload the export (scripts/export_hf_2026_10_20.py) to a private Hugging Face dataset (Gus, 2026-10-20; D145).

    .venvs/mem0/bin/python -u scripts/upload_hf_2026_10_20.py GusEllerm/smbench-results            # create and upload
    .venvs/mem0/bin/python -u scripts/upload_hf_2026_10_20.py GusEllerm/smbench-results --update beam index.jsonl MANIFEST.json

Uses the token `hf auth login` saved. The dataset is created private and the upload stops unless the Hub reports it
private; making it public is done by hand in the dataset's settings. Without --update it refuses a dataset that
already exists; with --update it uploads only the paths named (e.g. BEAM's folder after its last runs), removing
files under them that the export no longer has.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from huggingface_hub import HfApi

EXPORT = Path(__file__).resolve().parents[1] / "results/export/smbench-results"


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("repo_id")
    p.add_argument("--update", nargs="+", metavar="PATH", help="upload only these paths of the export to an existing dataset")
    args = p.parse_args()
    api = HfApi()
    print("logged in as", api.whoami()["name"], flush=True)
    if not args.update:
        api.create_repo(args.repo_id, repo_type="dataset", private=True, exist_ok=False)
    if not api.repo_info(args.repo_id, repo_type="dataset").private:
        sys.exit(f"{args.repo_id} is not private: nothing uploaded")
    if args.update:
        for path in args.update:
            src = EXPORT / path
            if src.is_dir():
                api.upload_folder(repo_id=args.repo_id, repo_type="dataset", folder_path=src, path_in_repo=path,
                                  delete_patterns="*", commit_message=f"Update {path}")
            else:
                api.upload_file(repo_id=args.repo_id, repo_type="dataset", path_or_fileobj=src, path_in_repo=path,
                                commit_message=f"Update {path}")
            print("updated", path, flush=True)
    else:
        api.upload_folder(repo_id=args.repo_id, repo_type="dataset", folder_path=EXPORT,
                          commit_message="smbench per-question records, 2026-10-20")
    info = api.repo_info(args.repo_id, repo_type="dataset", files_metadata=False)
    print(f"done: https://huggingface.co/datasets/{args.repo_id} (private: {info.private}, files: {len(info.siblings or [])})", flush=True)


if __name__ == "__main__":
    main()
