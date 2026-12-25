"""A local OpenAI-compatible embeddings endpoint serving the shared embedder (BAAI/bge-small-en-v1.5).

Memory systems that only speak to an embeddings API (OpenAI-style `POST /v1/embeddings`) are pointed
here, so every system in the benchmark embeds with the same model and none of these calls reach ALCF.

    PYTHONPATH=src .venvs/mem0/bin/python -m smbench.embedserver        # http://127.0.0.1:8412/v1

`--pad-to N` zero-pads every vector to N dimensions for systems with a fixed vector width (EverOS: 1024);
padding with zeros leaves every dot product and norm, so every cosine similarity, unchanged.

Accepts a string or a list of strings as `input`, any `model` name (the one model is always used), and
`encoding_format` "float" or "base64" (the OpenAI Python client asks for base64 unless told otherwise).
Texts are embedded as given, with no instruction prefix, as Mem0's fastembed embedder does (newlines
flattened). `GET /v1/models` lists the model; `GET /health` reports requests served.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import struct
import threading

from aiohttp import web

from smbench.adapters import EMBEDDER, EMBEDDING_DIMS


def create_app(pad_to: int | None = None) -> web.Application:
    from fastembed import TextEmbedding
    model = TextEmbedding(model_name=EMBEDDER)
    lock = threading.Lock()
    stats = {"requests": 0, "texts": 0}

    def embed(texts: list[str]) -> list[list[float]]:
        with lock:
            vectors = [v.tolist() for v in model.embed([t.replace("\n", " ") for t in texts])]
        if pad_to:
            vectors = [v + [0.0] * (pad_to - len(v)) for v in vectors]
        return vectors

    async def embeddings(request: web.Request) -> web.Response:
        body = await request.json()
        raw = body.get("input", [])
        texts = [raw] if isinstance(raw, str) else list(raw)
        if texts and not all(isinstance(t, str) for t in texts):
            return web.json_response({"error": {"message": "input must be a string or a list of strings"}}, status=400)
        vectors = await asyncio.get_running_loop().run_in_executor(None, embed, texts)
        b64 = body.get("encoding_format") == "base64"
        data = [{"object": "embedding", "index": i,
                 "embedding": base64.b64encode(struct.pack(f"<{len(v)}f", *v)).decode() if b64 else v}
                for i, v in enumerate(vectors)]
        stats["requests"] += 1
        stats["texts"] += len(texts)
        tokens = sum(len(t.split()) for t in texts)
        return web.json_response({"object": "list", "data": data, "model": EMBEDDER,
                                  "usage": {"prompt_tokens": tokens, "total_tokens": tokens}})

    async def models(request: web.Request) -> web.Response:
        return web.json_response({"object": "list", "data": [{"id": EMBEDDER, "object": "model", "owned_by": "local",
                                                              "dimensions": EMBEDDING_DIMS}]})

    async def health(request: web.Request) -> web.Response:
        return web.json_response({"model": EMBEDDER, "dimensions": pad_to or EMBEDDING_DIMS, **stats})

    app = web.Application(client_max_size=64 * 1024 * 1024)
    app.add_routes([web.post("/v1/embeddings", embeddings), web.post("/embeddings", embeddings),
                    web.get("/v1/models", models), web.get("/health", health)])
    return app


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8412)
    p.add_argument("--pad-to", type=int, help="zero-pad vectors to this many dimensions")
    args = p.parse_args()
    web.run_app(create_app(args.pad_to), host=args.host, port=args.port, print=None)


if __name__ == "__main__":
    main()
