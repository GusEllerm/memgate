"""Gateway tests against a fake upstream; no ALCF traffic."""

from __future__ import annotations

import asyncio
import json

import pytest
from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer

from smbench.alcf.gateway import HARD_LIMIT, MAX_CONCURRENCY, STATS_KEY, create_app


class FakeUpstream:
    def __init__(self, delay_s: float = 0.05):
        self.delay_s = delay_s
        self.current = 0
        self.max_seen = 0
        self.calls = 0
        self.fail_first = 0
        self.fail_status = 503
        self.fail_body = {"error": "not ready"}
        self.accept_token: str | None = None
        self.models: list[str] = []

    def app(self) -> web.Application:
        async def chat(request: web.Request) -> web.StreamResponse:
            self.calls += 1
            if self.accept_token and request.headers.get("Authorization") != f"Bearer {self.accept_token}":
                return web.json_response({"error": "bad token"}, status=401)
            if self.calls <= self.fail_first:
                return web.json_response(self.fail_body, status=self.fail_status)
            body = await request.json()
            self.models.append(body.get("model"))
            self.current += 1
            self.max_seen = max(self.max_seen, self.current)
            try:
                await asyncio.sleep(self.delay_s)
            finally:
                self.current -= 1
            if body.get("stream"):
                resp = web.StreamResponse(headers={"Content-Type": "text/event-stream"})
                await resp.prepare(request)
                for part in ("data: a\n\n", "data: b\n\n", "data: [DONE]\n\n"):
                    await resp.write(part.encode())
                await resp.write_eof()
                return resp
            return web.json_response({"choices": [{"message": {"content": "ok"}}],
                                      "usage": {"prompt_tokens": 3, "completion_tokens": 1}})

        app = web.Application()
        app.router.add_post("/v1/chat/completions", chat)
        return app


async def _run(fake: FakeUpstream, requests, *, token_fetch=lambda: "t", log_path=None, **kw):
    upstream = TestServer(fake.app())
    await upstream.start_server()
    gateway_app = create_app(routes={m: str(upstream.make_url("/v1")) for m in ("m", "minerva/gpt-oss-120b")},
                             token_fetch=token_fetch,
                             log_path=log_path, backoff_base_s=0.01, **kw)
    gateway = TestServer(gateway_app)
    await gateway.start_server()
    try:
        async with ClientSession() as client:
            return await requests(client, gateway.make_url("/v1/chat/completions")), gateway_app
    finally:
        await gateway.close()
        await upstream.close()


def _chat(model="m", **extra):
    return {"model": model, "messages": [{"role": "user", "content": "hi"}], **extra}


def test_caps_concurrency_at_the_default(tmp_path):
    fake = FakeUpstream(delay_s=0.1)

    async def burst(client, url):
        async def one(i):
            async with client.post(url, json=_chat(), headers={"X-Run-Id": "r1", "X-System": "s"}) as r:
                return r.status
        return await asyncio.gather(*(one(i) for i in range(20)))

    statuses, app = asyncio.run(_run(fake, burst, log_path=tmp_path / "log.jsonl"))
    assert statuses == [200] * 20
    assert fake.max_seen == MAX_CONCURRENCY
    assert app[STATS_KEY].max_in_flight == MAX_CONCURRENCY
    lines = [json.loads(l) for l in (tmp_path / "log.jsonl").read_text().splitlines()]
    assert len(lines) == 20
    assert all(l["run_id"] == "r1" and l["prompt_tokens"] == 3 for l in lines)


def test_refuses_concurrency_above_the_hard_limit():
    with pytest.raises(ValueError):
        create_app(token_fetch=lambda: "t", max_concurrency=HARD_LIMIT + 1)


def test_lower_concurrency_is_respected():
    fake = FakeUpstream(delay_s=0.05)

    async def burst(client, url):
        async def one(_):
            async with client.post(url, json=_chat()) as r:
                return r.status
        return await asyncio.gather(*(one(i) for i in range(8)))

    asyncio.run(_run(fake, burst, max_concurrency=2))
    assert fake.max_seen == 2


def test_retries_transient_503(tmp_path):
    fake = FakeUpstream()
    fake.fail_first = 2

    async def once(client, url):
        async with client.post(url, json=_chat()) as r:
            return r.status

    status, _ = asyncio.run(_run(fake, once, log_path=tmp_path / "log.jsonl"))
    assert status == 200
    assert json.loads((tmp_path / "log.jsonl").read_text())["attempts"] == 3


def test_gives_up_after_max_attempts():
    fake = FakeUpstream()
    fake.fail_first = 99

    async def once(client, url):
        async with client.post(url, json=_chat()) as r:
            return r.status

    status, _ = asyncio.run(_run(fake, once, max_attempts=3))
    assert status == 503
    assert fake.calls == 3


def test_refreshes_token_on_401():
    fake = FakeUpstream()
    fake.accept_token = "fresh"
    tokens = iter(["stale", "fresh"])

    async def once(client, url):
        async with client.post(url, json=_chat()) as r:
            return r.status

    status, _ = asyncio.run(_run(fake, once, token_fetch=lambda: next(tokens)))
    assert status == 200


def test_rejects_unknown_model():
    fake = FakeUpstream()

    async def once(client, url):
        async with client.post(url, json=_chat(model="nope")) as r:
            return r.status, await r.json()

    (status, body), _ = asyncio.run(_run(fake, once))
    assert status == 400
    assert "unknown model" in body["error"]["message"]
    assert fake.calls == 0


def test_streams_through():
    fake = FakeUpstream()

    async def once(client, url):
        async with client.post(url, json=_chat(stream=True)) as r:
            return r.status, await r.text()

    (status, text), _ = asyncio.run(_run(fake, once))
    assert status == 200
    assert text.endswith("data: [DONE]\n\n")


def test_max_tokens_is_trimmed_to_fit_the_context_and_only_then():
    """D133: BEAM's longest sessions plus a 32,000-token extraction limit exceeded gpt-oss-120b's context (500s)."""
    from smbench.alcf.gateway import CONTEXT, fit_max_tokens
    small = {"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": "x" * 1000}], "max_tokens": 32000}
    assert fit_max_tokens(small) is None and small["max_tokens"] == 32000
    big = {"model": "openai/gpt-oss-120b", "messages": [{"role": "user", "content": "x" * 330_000}], "max_tokens": 32000}
    old, new = fit_max_tokens(big)
    assert old == 32000 and new == big["max_tokens"] < 32000
    assert len(json.dumps(big["messages"])) / 3.0 + new <= CONTEXT["openai/gpt-oss-120b"]
    huge = {"model": "gpt-oss-120b", "messages": [{"role": "user", "content": "x" * 600_000}], "max_completion_tokens": 8000}
    assert fit_max_tokens(huge) == (8000, 1024)                                # the prompt alone overflows: a floor, not 0
    other = {"model": "nemotron-3-ultra", "messages": [{"role": "user", "content": "x" * 600_000}], "max_tokens": 32000}
    assert fit_max_tokens(other) is None                                       # unknown context: untouched


def test_alias_route_sends_the_clusters_model_name(tmp_path):
    fake = FakeUpstream()

    async def one(client, url):
        async with client.post(url, json=_chat("minerva/gpt-oss-120b"), headers={"X-Run-Id": "r"}) as r:
            return r.status

    status, _ = asyncio.run(_run(fake, one, log_path=tmp_path / "log.jsonl"))
    assert status == 200
    assert fake.models == ["gpt-oss-120b"]
    assert json.loads((tmp_path / "log.jsonl").read_text())["model"] == "minerva/gpt-oss-120b"


@pytest.mark.parametrize("code, retried", [("internal_error", True), ("internal_endpoint_error", False)])
def test_alcf_internal_error_500_is_retried_but_a_model_error_is_not(tmp_path, code, retried):
    fake = FakeUpstream()
    fake.fail_first, fake.fail_status = 1, 500
    fake.fail_body = {"error": {"code": code, "message": "Internal Server Error" if retried else "Input length (76346) exceeds"}}

    async def one(client, url):
        async with client.post(url, json=_chat()) as r:
            return r.status

    status, _ = asyncio.run(_run(fake, one, log_path=tmp_path / "log.jsonl"))
    assert status == (200 if retried else 500) and fake.calls == (2 if retried else 1)
