"""BEAM's evaluation prompts, read unmodified from the authors' checkout (data/beam/repo at b2da22e, MIT, pinned by
scripts/get_beam.sh), and the answer prompt.

Read with `ast`, without importing the authors' modules (they build LLM clients and load models at import):
  - `unified_llm_judge_base_prompt` (src/prompts.py): the rubric judge every ability uses, one call per rubric item,
    scoring 1.0, 0.5 or 0.0;
  - the binary "same event/fact" classifier inside `llm_equivalence` (src/evaluation/compute_metrics.py: a system
    message and an f-string user message), which aligns event-ordering answers with the reference order;
  - `answer_generation_for_rag` (src/prompts.py), the authors' answer prompt for their retrieval baselines, kept as an
    optional answer variant.

The judge is shown the question (`judge_prompt(..., question=...)`). The authors' prompt had a QUESTION line until
b2da22e, but their scorer never filled its "<question>" placeholder, so their judge saw the literal text; b2da22e
removed the line instead of filling it, while the prompt still tells the judge to score 0.0 a response that "does not
address the QUESTION". Shown, the line is the one the authors' prompt carried before b2da22e, inserted above the rubric
criterion, so the prompt is a hybrid: that earlier line with the pinned responsiveness wording ("A compliant response must
be **on-topic** and attempt to answer it"). `question=None` reproduces the pinned prompt exactly.

The checkout must be at the pinned commit (checked when it is a git checkout), and `authors()["sha256"]` hashes the
templates, so judged records name the prompts they were judged with.

Answers use the benchmark's shared answer prompt (LongMemEval's, also used for HaluMem): one prompt and one answer
model for every system, dated to the question.
"""

from __future__ import annotations

import ast
import hashlib
from functools import cache
from pathlib import Path

from smbench.longmemeval.prompts import ANSWER

REPO = Path("data/beam/repo")
COMMIT = "b2da22eac88bb0874c64665f13457eb99835774a"
JUDGE = "unified_llm_judge_base_prompt"
RAG_ANSWER = "answer_generation_for_rag"
QUESTION_LINE = "- QUESTION (what the user asked): <question>"         # the authors' line before b2da22e
CRITERION_LINE = "- RUBRIC CRITERION (what to check): <rubric_item>"


def _constants(path: Path, names: tuple[str, ...]) -> dict[str, str]:
    out = {}
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name) \
                and node.targets[0].id in names and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            out[node.targets[0].id] = node.value.value
    missing = set(names) - set(out)
    if missing:
        raise SystemExit(f"{path}: prompts not found: {sorted(missing)}")
    return out


def _template(node: ast.expr) -> tuple:
    """A string literal or f-string as a tuple of literal parts and ("name",) placeholders."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return (node.value,)
    if not isinstance(node, ast.JoinedStr):
        raise ValueError("not a string")
    parts: list = []
    for v in node.values:
        if isinstance(v, ast.Constant):
            parts.append(v.value)
        elif isinstance(v, ast.FormattedValue) and isinstance(v.value, ast.Name) and v.conversion == -1 and v.format_spec is None:
            parts.append((v.value.id,))
        else:
            raise ValueError("unsupported f-string part")
    return tuple(parts)


def render(template: tuple, **values: str) -> str:
    return "".join(p if isinstance(p, str) else values[p[0]] for p in template)


def _equivalence(path: Path) -> dict[str, tuple]:
    """The system and user message contents built in `llm_equivalence`, as templates."""
    for node in ast.parse(path.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef) and node.name == "llm_equivalence":
            msgs = {}
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Name) \
                        and stmt.targets[0].id in ("system_msg", "user_msg") and isinstance(stmt.value, ast.Dict):
                    fields = {k.value: v for k, v in zip(stmt.value.keys, stmt.value.values) if isinstance(k, ast.Constant)}
                    msgs[stmt.targets[0].id] = _template(fields["content"])
            if set(msgs) == {"system_msg", "user_msg"}:
                return msgs
    raise SystemExit(f"{path}: llm_equivalence messages not found")


def authors(repo: Path | None = None) -> dict:
    """The authors' prompts from `repo` (default: REPO, read when called)."""
    return _authors(Path(repo or REPO))


def head_commit(repo: Path) -> str | None:
    """The commit a git checkout is at (a detached HEAD, a loose ref or a packed ref); None if it isn't a git checkout."""
    git = repo / ".git"
    if not (git / "HEAD").exists():
        return None
    head = (git / "HEAD").read_text().strip()
    if not head.startswith("ref: "):
        return head
    ref = head[5:]
    if (git / ref).exists():
        return (git / ref).read_text().strip()
    packed = git / "packed-refs"
    for line in packed.read_text().splitlines() if packed.exists() else []:
        if line.endswith(" " + ref):
            return line.split()[0]
    return None


@cache
def _authors(repo: Path) -> dict:
    src = repo / "src" / "prompts.py"
    metrics = repo / "src" / "evaluation" / "compute_metrics.py"
    for f in (src, metrics):
        if not f.exists():
            raise SystemExit(f"{f} missing: run scripts/get_beam.sh")
    commit = head_commit(repo)
    if commit is not None and commit != COMMIT:
        raise SystemExit(f"{repo} is at {commit}, not the pinned {COMMIT}: run scripts/get_beam.sh")
    out = dict(_constants(src, (JUDGE, RAG_ANSWER)))
    if out[JUDGE].count(CRITERION_LINE) != 1:
        raise SystemExit(f"{src}: the judge prompt has changed (no single '{CRITERION_LINE}' line)")
    out["equivalence"] = _equivalence(metrics)
    out["sha256"] = hashlib.sha256(repr((out[JUDGE], out["equivalence"]["system_msg"], out["equivalence"]["user_msg"]))
                                   .encode("utf-8")).hexdigest()
    return out


def judge_prompt(rubric_item: str, response: str, question: str | None = None, repo: Path | None = None) -> str:
    """The authors' rubric judge for one item (their substitutions, in their order), with the question shown unless
    `question` is None."""
    prompt = authors(repo)[JUDGE]
    if question is not None:
        prompt = prompt.replace(CRITERION_LINE, f"{QUESTION_LINE}\n{CRITERION_LINE}").replace("<question>", question)
    return prompt.replace("<rubric_item>", rubric_item).replace("<llm_response>", response)


def equivalence_messages(reference: str, system: str, repo: Path | None = None) -> list[dict]:
    """The authors' classifier messages for one (reference item, answer line) pair, reference first as they call it."""
    t = authors(repo)["equivalence"]
    return [{"role": "system", "content": render(t["system_msg"])},
            {"role": "user", "content": render(t["user_msg"], first_paragraph=reference, second_paragraph=system)}]


CONFLICT_RULE = ("- If the memories conflict on what is asked, say so: give each version with when it was said, "
                 "rather than silently choosing one.\n")
# Gus, 2026-10-10 (D113): the shared prompt plus one line, so BEAM's contradiction-resolution rubric (flag the conflict)
# can be met while every other instruction stays as on LoCoMo and LongMemEval.
BEAM_ANSWER = ANSWER.replace("- Resolve relative dates", CONFLICT_RULE + "- Resolve relative dates", 1)
assert BEAM_ANSWER != ANSWER


def answer_prompt(memories: list[str], question: str, question_date: str, variant: str = "beam",
                  repo: Path | None = None) -> str:
    """`beam` (default): the benchmark's shared answer prompt, dated, plus one rule to say so when memories conflict
    (D113). `shared`: the shared prompt unchanged. `authors`: answer_generation_for_rag, undated."""
    context = "\n".join(memories) or "(none)"
    if variant == "beam":
        return BEAM_ANSWER.format(question_date=question_date, memories=context, question=question)
    if variant == "shared":
        return ANSWER.format(question_date=question_date, memories=context, question=question)
    if variant == "authors":
        return authors(repo)[RAG_ANSWER].replace("<context>", context).replace("<question>", question)
    raise ValueError(f"unknown answer prompt {variant!r}")
