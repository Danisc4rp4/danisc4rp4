# danisc4rp4 — Cloud-Native Portfolio & Local K3s Platform (Terraform + Cloudflare + Flux CD)

Complete Infrastructure-as-Code, GitOps, and Real-Time SSR Portfolio running on a multi-node **K3s (`k3d`)** cluster on Apple Silicon MacBook Pro, exposed globally at **€0.00 cost** via Cloudflare Zero Trust Tunnels.

## Architecture (Zero-Middleware Direct Routing + Granular SSR/SSE)

```text
Internet / Browser (HTTPS)
        │
        ▼
Cloudflare Edge (DNS + Free TLS + DDoS Protection)
        ▲
        │ Outbound encrypted QUIC/HTTP2 tunnel (cloudflared HA pods)
        │
┌───────┴─────────────────────────────────────────────────────────────────┐
│ MacBook Pro (Apple Silicon ARM64 — Colima + Multi-Node K3s Cluster)     │
│                                                                         │
│  [Traefik L7 Ingress Controller]  ── Direct split, zero BFF bottleneck! │
│     ├── /api/portfolio/* ──────► [portfolio-api] (Python FastAPI x2)    │
│     │                               ├── REST CRUD (Bearer ADMIN_TOKEN)  │
│     │                               └── SSE Stream (/events)            │
│     │                                       ▲                           │
│     │                                       │ LISTEN / NOTIFY trigger   │
│     │                                 [PostgreSQL 16 StatefulSet + PVC] │
│     │                                       ▲                           │
│     ├── /* & /admin ───────────► [portfolio-web] (Next.js 15 SSR x2)    │
│     │     └── Initial SSR calls portfolio-api directly over Cluster DNS │
│     │     └── Browser Redux Entity Adapters patch ONLY mutated UI frames│
│     │                                                                   │
│     └── /whoami ───────────────► [whoami] (Pod/Node telemetry x2)       │
└─────────────────────────────────────────────────────────────────────────┘
```

### Key Technical Highlights
- **Direct Microservice Access (No Middleware Bottleneck)**:
  - During initial page load, **Next.js Server Components** query internal services (`http://portfolio-api.danisc4rp4-apps.svc.cluster.local:8000`) directly over Kubernetes ClusterIP DNS for instant SSR HTML & SEO.
  - Once hydrated, the browser communicates **directly** with each backend service through Traefik L7 Ingress (`/api/portfolio/*` → FastAPI, `/whoami` → Whoami) without passing through a Node.js proxy/middleware.
- **Database-Level Change Detection & Frame-Level UI Patching**:
  - PostgreSQL `AFTER INSERT OR UPDATE OR DELETE` triggers emit `pg_notify('cv_changes', row_json)` across all FastAPI replicas.
  - FastAPI pushes `cv_patch` Server-Sent Events (`/api/portfolio/events`) directly to connected browsers.
  - **React + Redux Toolkit (`createEntityAdapter` + `React.memo`)** updates only the exact modified entity ID — re-rendering **only that single card/frame** with a live green sync pulse and zero page reload.
- **Built-in Admin Studio (`/admin`)**:
  - Protected by a 256-bit `ADMIN_TOKEN` encrypted with **SOPS + `age`** in Kubernetes Secret `portfolio-secrets` and stored locally in **macOS Keychain** (`make admin-copy`).
  - Live CRUD editor for Profile, Experience Timeline, Projects, Skills Matrix, and Education.

---

## Quick Commands

```bash
# 1. Build Python FastAPI + Next.js SSR containers, import into K3s, and deploy with PostgreSQL
make deploy-portfolio

# 2. Check all K3s nodes, PostgreSQL PVC, FastAPI & Next.js pods
make status

# 3. Expose online immediately via temporary HTTPS URL (*.trycloudflare.com)
make quick-tunnel
```

- **Local Portfolio CV**: http://localhost:8080
- **Local Admin Studio**: http://localhost:8080/admin *(retrieve token locally via `make admin-copy`)*
- **FastAPI OpenAPI Docs**: http://localhost:8080/api/portfolio/docs

---

## Permanent €0 Domain + Cloudflare + Terraform + Flux CD Setup

1. **Free Domain (`danisc4rp4.com`)**:
   - Add `danisc4rp4.com` to your free **[Cloudflare](https://dash.cloudflare.com/)** account and copy the 2 assigned Cloudflare nameservers.
   - Claim `danisc4rp4.com` on **[DigitalPlat FreeDomain](https://dash.domain.digitalplat.org/)** and delegate those 2 nameservers.
2. **Cloudflare API Token**:
   - Create a custom token at **[Cloudflare API Tokens](https://dash.cloudflare.com/profile/api-tokens)** with `Account -> Cloudflare Tunnel -> Edit` and `Zone -> DNS -> Edit`.
3. **Provision with Terraform**:
   ```bash
   cp terraform/terraform.tfvars.example terraform/terraform.tfvars
   # Fill in Cloudflare Account ID, Zone ID, API Token, and GitHub PAT
   make tf-init
   make tf-apply
   ```
