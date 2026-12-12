# danisc4rp4 AI — Gemma Local Coding Engine & Custom Model Roadmap

Questa sezione estende il cluster Kubernetes `danisc4rp4` con un motore di generazione codice basato su **Google Gemma** (`gemma3:12b`) in esecuzione locale su **Apple Silicon (GPU Metal)**, orchestrato da un microservizio FastAPI deployato in **K3s + Flux CD**.

## Architettura

```
Browser / API Client
        │
        ▼
  K3s Cluster (danisc4rp4-apps)
  ┌─────────────────────────────────────────┐
  │  coder-ai (FastAPI · Zero-Downtime)     │
  │  • Prompt Templates (ai/prompts/*.md)   │
  │  • Streaming SSE + ADMIN_TOKEN auth     │
  │  • Prometheus /metrics → Grafana        │
  └──────────────────┬──────────────────────┘
                     │ HTTP (host.k3d.internal:11434)
                     ▼
  macOS Host (Apple M3 Pro · 18 GB · GPU Metal)
  ┌─────────────────────────────────────────┐
  │  Ollama + danisc4rp4-coder (gemma3:12b) │
  └─────────────────────────────────────────┘
```

## Quick Start

```bash
# 1. Installa Ollama, scarica gemma3:12b e crea il modello custom danisc4rp4-coder
make ai-setup

# 2. Testa subito da terminale
make ai-chat

# 3. Builda e importa l'immagine del microservizio coder-ai nel cluster K3s
make ai-deploy
```

## Struttura

- `scripts/02-ai-gemma.sh` — Installazione idempotente di Ollama + pull di `gemma3:12b` + build di `danisc4rp4-coder`.
- `ai/Modelfile.danisc4rp4-coder` — Definizione del modello personalizzato (parametri, contesto 8K, system prompt).
- `ai/prompts/` — Libreria versionata di prompt per generare codice coerente con lo stack `danisc4rp4`:
  - `system-coder.md` — Regole base di architettura, sicurezza e stile.
  - `fastapi-service.md` — Generazione microservizi FastAPI + asyncpg + unit test.
  - `k8s-flux-manifest.md` — Generazione manifest Kubernetes Zero-Downtime + Flux CD.
  - `code-review.md` — Audit, refactoring e hardening di codice esistente.
  - `nextjs-component.md` — Componenti Next.js / TypeScript puliti e multilingua.
- `services/coder-ai/` — Microservizio FastAPI + UI web + metriche Prometheus.

## Roadmap verso il tuo modello AI

1. **Fase 1 (Attiva):** Inferenza locale con **Gemma 3 (12B)** + prompt engineering versionato + microservizio K8s `coder-ai`.
2. **Fase 2:** RAG sul repository `danisc4rp4` usando `pgvector` dentro il PostgreSQL 16 del cluster.
3. **Fase 3:** Fine-tuning **LoRA** con Apple **MLX (`mlx-lm`)** su M3 Pro usando dataset di coppie *(prompt → codice)* del tuo stile.
4. **Fase 4:** Pre-training da zero di un **Mini-Transformer (SLM)** custom in PyTorch/MLX su un dominio specifico.
