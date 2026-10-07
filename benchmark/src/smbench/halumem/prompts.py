"""HaluMem's four evaluation prompts, read unmodified from the authors' repository (data/halumem/repo, pinned by
scripts/get_halumem.sh). They are module-level string constants in eval/eval_tools.py; parsing them with `ast`
reads them without importing that module (which needs the authors' LLM client and keys)."""

from __future__ import annotations

import ast
import json
import re
from functools import cache
from pathlib import Path

REPO = Path("data/halumem/repo")
NAMES = ("EVALUATION_PROMPT_FOR_MEMORY_INTEGRITY", "EVALUATION_PROMPT_FOR_MEMORY_ACCURACY",
         "EVALUATION_PROMPT_FOR_UPDATE_MEMORY", "EVALUATION_PROMPT_FOR_QUESTION")


@cache
def prompts(repo: Path = REPO) -> dict[str, str]:
    src = (repo / "eval" / "eval_tools.py")
    if not src.exists():
        raise SystemExit(f"{src} missing: run scripts/get_halumem.sh")
    out = {}
    for node in ast.parse(src.read_text()).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in NAMES and isinstance(node.value, ast.Constant):
            out[node.targets[0].id] = node.value.value
    missing = set(NAMES) - set(out)
    if missing:
        raise SystemExit(f"{src}: prompts not found: {sorted(missing)}")
    return out


def json_reply(text: str) -> dict | None:
    """The first JSON object in a judge reply (the prompts ask for a fenced JSON object)."""
    text = re.sub(r"^```(?:json)?\s*|\s*```\s*$", "", (text or "").strip(), flags=re.M)
    start = text.find("{")
    while start != -1:
        depth = 0
        for i in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[i], 0)
            if depth == 0:
                try:
                    return json.loads(text[start:i + 1])
                except ValueError:
                    break
        start = text.find("{", start + 1)
    return None
