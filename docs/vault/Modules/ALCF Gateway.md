---
type: module
status: active
authority: describes
summary: "Local OpenAI-compatible gateway that every benchmark component uses to reach the ALCF inference service: a cap of 6 concurrent upstream requests (12 at weekends, by explicit setting), model-to-cluster routing, Globus token refresh, retries with backoff, and a JSON-lines request log."
created: 2026-09-28
updated: 2026-09-28
tags: [module, benchmark, alcf]
---

# ALCF Gateway

> [!abstract] Role
> The one door to ALCF: it keeps us within the agreed 6 concurrent requests, and records what every run cost.

Code: `benchmark/src/smbench/alcf/gateway.py`, with auth vendored in `benchmark/src/smbench/alcf/auth.py`. Decisions in [[Decision Log]]; plan in [[Benchmark Plan]].

## What it does

- **Serves** `/v1/chat/completions`, `/v1/completions`, `/v1/responses` and `/v1/embeddings` on `http://127.0.0.1:8411/v1`, plus `/v1/models` (ALCF doesn't serve that route) and `/health`.
- **Caps concurrency.** Every upstream request holds one of the gateway's slots in a single semaphore, so the cap covers every memory system and script sharing it. The default is `MAX_CONCURRENCY` (6, the agreed limit); `create_app` accepts up to `HARD_LIMIT` (12, allowed at weekends since 2026-10-04, see [[Decision Log]]) and refuses more.
- **Routes by model.** `ROUTES` maps each model to its cluster:
  - `openai/gpt-oss-120b`, gpt-oss-20b and Nemotron 3 Super go to Sophia vLLM (every benchmark run's answer and extraction model);
  - Nemotron 3 Ultra goes to Minerva;
  - `gpt-oss-120b` (no `openai/` prefix: the name ALCF's other clusters use) goes to Metis, the same model on SambaNova, added during Sophia's outage on 2026-10-11 for a check of whether the two deployments answer alike before any run uses it (D120 in [[2026-10-04 Benchmark breadth]]).
  - `Mistral-Large-3-675B-Instruct-2512` goes to Metis: the analysis plan's second judge (section 5.5 of [[smbench Analysis Plan]]; D122).
  - `minerva/gpt-oss-120b` goes to Minerva's deployment of the same model (vLLM, live from 2026-10-19 during Sophia's maintenance), for the same checks (D136). Minerva and Metis both call the model `gpt-oss-120b`, so this route is an alias: `UPSTREAM_MODEL` gives the name sent upstream, and the request log keeps the alias, telling the deployments apart.
  - An unknown model gets a 400 listing the known ones.
- **Handles the token.** `TokenCache` fetches a Globus access token through `get_access_token` and refreshes it after 60 s or on an upstream 401.
- **Fits max_tokens to the context.** `fit_max_tokens` lowers a gpt-oss request's `max_tokens` (or `max_completion_tokens`) so that the prompt, estimated at 3 characters a token, plus the output fits `CONTEXT` (131,072), keeping at least 1,024; each trim is logged (`max_tokens_trimmed`). Added because BEAM's longest sessions had failed upstream (D133 in [[2026-10-04 Benchmark breadth]]), but 131,072 is not Sophia's context: its deployment takes 65,536 tokens (no prompt over it has ever succeeded; prompt plus completion tops out at exactly 65,536), and vLLM stops generating at the context rather than refusing a large `max_tokens`, so on Sophia the trim never applies and what fails is a prompt over 65,536 tokens, which no output limit can fix (D138). Minerva's deployment takes the full 131,072 (a 128,078-token prompt, D136).
- **Retries** statuses in `RETRY_STATUSES` (502, 503, 504), ALCF's own 500 (`TRANSIENT_500`: code `internal_error`, 20–34% of Sophia's replies on 2026-10-20; a 500 the model raised, code `internal_endpoint_error`, is returned at once, D143) and connection errors, up to 4 attempts with exponential backoff. It sleeps *outside* the semaphore, so a retrying request doesn't hold a slot.
- **Logs** one line per request via `RequestLog`: run ID and system (from the `X-Run-Id` and `X-System` headers), model, status, attempts, queue wait, upstream time, and prompt and completion tokens.

## How to run

`uv run smbench-alcf-auth authenticate` once; then `uv run smbench-gateway`. Clients set `OPENAI_BASE_URL=http://127.0.0.1:8411/v1` and any API key.

## Tests

`benchmark/tests/test_gateway.py` runs against a fake upstream with no ALCF traffic. It covers:
- 20 simultaneous requests never exceed 6 upstream;
- the cap cannot be raised, and lower caps are respected;
- 503 retries, and giving up after the attempt limit;
- token refresh on 401;
- unknown-model rejection;
- streaming pass-through.

**Live check, 2026-09-28:** one request each to gpt-oss-120b (2.8 s upstream) and Nemotron 3 Ultra (0.2 s) through the gateway, both answered and logged.
