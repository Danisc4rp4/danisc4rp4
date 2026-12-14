from __future__ import annotations

import json
import os
import pathlib
import time
from typing import Any, AsyncIterator, Dict, List

import httpx
from fastapi import FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from prometheus_client import Counter, Histogram, generate_latest
from pydantic import BaseModel, Field

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://host.k3d.internal:11434").rstrip("/")
DEFAULT_MODEL = os.getenv("CODER_AI_MODEL", "danisc4rp4-coder")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "").strip()
PROMPTS_DIR = pathlib.Path(os.getenv("PROMPTS_DIR", "/app/prompts"))
STATIC_DIR = pathlib.Path(__file__).parent / "static"

REQ_COUNTER = Counter(
    "coder_ai_requests_total",
    "Total coding generation requests",
    ["template", "status"],
)
TOKEN_COUNTER = Counter(
    "coder_ai_tokens_total",
    "Total generated tokens from local Gemma model",
    ["model"],
)
LATENCY_HIST = Histogram(
    "coder_ai_latency_seconds",
    "Generation latency in seconds",
    ["model"],
)

app = FastAPI(title="danisc4rp4 Coder AI (Gemma Local)", version="1.0.0")


class GenerateRequest(BaseModel):
    prompt: str = Field(..., min_length=1, max_length=12000)
    template: str = Field(default="fastapi-service")
    model: str | None = None


def _load_prompts() -> Dict[str, str]:
    out: Dict[str, str] = {}
    if PROMPTS_DIR.exists():
        for p in sorted(PROMPTS_DIR.glob("*.md")):
            out[p.stem] = p.read_text(encoding="utf-8")
    return out


def _require_admin(authorization: str | None) -> None:
    if not ADMIN_TOKEN:
        return
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="ADMIN_TOKEN richiesto")
    token = authorization.removeprefix("Bearer ").strip()
    if token != ADMIN_TOKEN:
        raise HTTPException(status_code=403, detail="ADMIN_TOKEN non valido")


async def _check_ollama() -> Dict[str, Any]:
    try:
        async with httpx.AsyncClient(timeout=180.0) as client:
            r = await client.get(f"{OLLAMA_BASE_URL}/api/tags")
            if r.status_code == 200:
                models = [m.get("name", "") for m in (r.json().get("models") or [])]
                return {"connected": True, "models": models}
            return {"connected": False, "models": [], "error": f"HTTP {r.status_code}"}
    except Exception as exc:
        return {"connected": False, "models": [], "error": str(exc)[:140]}


@app.get("/", response_class=HTMLResponse)
async def home() -> str:
    return (STATIC_DIR / "index.html").read_text(encoding="utf-8")


@app.get("/api/ai/health")
async def health() -> Dict[str, Any]:
    ollama = await _check_ollama()
    return {
        "status": "ok",
        "service": "coder-ai",
        "default_model": DEFAULT_MODEL,
        "ollama_url": OLLAMA_BASE_URL,
        "ollama_connected": ollama["connected"],
        "available_models": ollama["models"],
        "templates": [k for k in _load_prompts().keys() if k != "system-coder"],
    }


@app.get("/api/ai/prompts")
async def list_prompts() -> Dict[str, Any]:
    prompts = _load_prompts()
    items: List[Dict[str, str]] = []
    for key, text in prompts.items():
        if key == "system-coder":
            continue
        first_line = text.splitlines()[0].lstrip("# ").strip() if text else key
        items.append({"id": key, "title": first_line, "body": text})
    return {"system_loaded": "system-coder" in prompts, "templates": items}


@app.post("/api/ai/generate")
async def generate_code(
    req: GenerateRequest,
    authorization: str | None = Header(default=None),
) -> StreamingResponse:
    _require_admin(authorization)
    prompts = _load_prompts()
    system_prompt = prompts.get("system-coder", "Sei un assistente senior di programmazione.")
    tpl = prompts.get(req.template, "{{USER_PROMPT}}")
    user_message = tpl.replace("{{USER_PROMPT}}", req.prompt) if "{{USER_PROMPT}}" in tpl else f"{tpl}\n\n{req.prompt}"
    model = (req.model or DEFAULT_MODEL).strip()

    async def event_stream() -> AsyncIterator[str]:
        t0 = time.monotonic()
        tokens = 0
        payload = {
            "model": model,
            "stream": True,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
        }
        try:
            async with httpx.AsyncClient(timeout=180.0) as client:
                async with client.stream("POST", f"{OLLAMA_BASE_URL}/api/chat", json=payload) as resp:
                    if resp.status_code != 200:
                        body_txt = (await resp.aread()).decode("utf-8", errors="ignore")[:200]
                        REQ_COUNTER.labels(template=req.template, status="error").inc()
                        err_msg = f"Ollama HTTP {resp.status_code}: {body_txt}"
                        yield f"data: {json.dumps({'error': err_msg})}\n\n"
                        return
                    async for line in resp.aiter_lines():
                        if not line:
                            continue
                        chunk = json.loads(line)
                        delta = (chunk.get("message") or {}).get("content", "")
                        if delta:
                            tokens += 1
                            yield f"data: {json.dumps({'delta': delta})}\n\n"
                        if chunk.get("done"):
                            eval_count = int(chunk.get("eval_count") or tokens)
                            TOKEN_COUNTER.labels(model=model).inc(eval_count)
                            LATENCY_HIST.labels(model=model).observe(time.monotonic() - t0)
                            REQ_COUNTER.labels(template=req.template, status="ok").inc()
                            yield f"data: {json.dumps({'done': True, 'tokens': eval_count, 'elapsed_s': round(time.monotonic() - t0, 2)})}\n\n"
        except Exception as exc:
            REQ_COUNTER.labels(template=req.template, status="error").inc()
            yield f"data: {json.dumps({'error': f'Ollama non raggiungibile su {OLLAMA_BASE_URL} (esegui make ai-setup sul Mac): {exc}'})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@app.get("/metrics")
async def metrics() -> PlainTextResponse:
    return PlainTextResponse(generate_latest().decode("utf-8"), media_type="text/plain")
