# danisc4rp4 — Local K3s Cluster on MacBook Pro + Terraform + Cloudflare Tunnel + Flux CD (€0)

Complete Infrastructure-as-Code & GitOps stack to run a multi-node **K3s (`k3d`)** cluster locally on an Apple Silicon MacBook Pro and expose workloads publicly with **automatic HTTPS and custom DNS at €0.00 cost** (no public IP or router port-forwarding needed).

## Architecture

```text
Internet Users (HTTPS)
        │
        ▼
Cloudflare Edge (DNS + Free TLS + DDoS Protection)
  ├── https://danisc4rp4.dpdns.org
  ├── https://app.danisc4rp4.dpdns.org
  └── https://whoami.danisc4rp4.dpdns.org
        ▲
        │ Outbound encrypted QUIC/HTTP2 tunnel (no open router ports)
        │
┌───────┴──────────────────────────────────────────────────────┐
│ MacBook Pro (Apple Silicon ARM64 — Colima + k3d K3s Cluster) │
│                                                              │
│  [cloudflared] (2 HA replicas, managed by Terraform)         │
│        │                                                     │
│        ▼                                                     │
│  [Traefik Ingress Controller] (kube-system)                  │
│        ├──► landing (Nginx 2 replicas)                       │
│        └──► whoami  (2 replicas, Pod/Headers inspector)      │
│                                                              │
│  [Flux CD] ◄── GitOps sync from GitHub (Danisc4rp4/danisc4rp4)│
└──────────────────────────────────────────────────────────────┘
```

---

## Repository Layout

```text
danisc4rp4/
├── Makefile                        # One-command shortcuts
├── scripts/
│   ├── 00-bootstrap-macos.sh       # Installs Brew, Colima, k3d, kubectl, Tofu/Terraform, Flux, cloudflared
│   └── 01-cluster.sh               # Creates/starts K3s cluster (1 server + 2 agents)
├── terraform/
│   ├── versions.tf                 # Provider versions (cloudflare, kubernetes, flux, github, tls)
│   ├── variables.tf                # Input variables
│   ├── providers.tf                # Provider wiring
│   ├── cloudflare_tunnel.tf        # Zero Trust Tunnel + CNAME DNS + K8s cloudflared deployment
│   ├── flux.tf                     # Automated GitHub deploy key + Flux CD bootstrap
│   ├── outputs.tf                  # Tunnel UUID & live HTTPS URLs
│   └── terraform.tfvars.example    # Template for your secrets (gitignored)
├── clusters/danisc4rp4/
│   └── apps.yaml                   # Flux Kustomization watching ./apps/danisc4rp4
└── apps/
    ├── base/                       # Namespace, landing web app, whoami service
    └── danisc4rp4/                 # Public + local Ingress rules
```

---

## Quick Start (Test Online in 2 Minutes — Before Domain Setup!)

1. **Install local toolchain on macOS** (asks for your Mac password once for Homebrew):
   ```bash
   make bootstrap
   ```

2. **Create the multi-node K3s cluster**:
   ```bash
   make cluster-up
   ```

3. **Test locally & expose instantly with a temporary URL**:
   ```bash
   make quick-tunnel
   ```
   `cloudflared` prints a live `https://<random-words>.trycloudflare.com` URL routed straight to your K3s cluster!

---

## Permanent €0 Domain + Cloudflare + Terraform Setup

### Step 1: Register your Free Domain (`danisc4rp4.dpdns.org`) + Cloudflare Zone
1. Create a free account on **[Cloudflare](https://dash.cloudflare.com/sign-up)**.
2. Click **Add a domain**, enter `danisc4rp4.dpdns.org` (or `.qzz.io`), choose the **Free (€0)** plan, and copy the **2 Cloudflare Nameservers** shown (e.g. `anna.ns.cloudflare.com`, `bob.ns.cloudflare.com`).
3. Register on **[DigitalPlat FreeDomain](https://dash.domain.digitalplat.org/)**, claim `danisc4rp4.dpdns.org` for free, and set those **2 Cloudflare Nameservers** on the domain.
4. Wait a few minutes until Cloudflare marks the zone **Active**, then note from the Cloudflare dashboard right sidebar:
   - **Zone ID**
   - **Account ID**

### Step 2: Create a Cloudflare API Token for Terraform
1. Go to **[Cloudflare API Tokens](https://dash.cloudflare.com/profile/api-tokens)** → **Create Token** → **Create Custom Token**.
2. Grant these 2 permissions:
   - **Account** → `Cloudflare Tunnel` → `Edit`
   - **Zone** → `DNS` → `Edit`
3. Copy the generated token.

### Step 3: Create the GitHub Repo & Run Terraform
1. Create an empty public or private repository `Danisc4rp4/danisc4rp4` on GitHub and push this folder:
   ```bash
   gh repo create Danisc4rp4/danisc4rp4 --public --source=. --remote=origin --push
   ```
2. Configure `terraform/terraform.tfvars`:
   ```bash
   cp terraform/terraform.tfvars.example terraform/terraform.tfvars
   # Edit terraform/terraform.tfvars with your Cloudflare IDs/token and GitHub PAT
   ```
   *(Tip: set **SSL/TLS encryption mode** in Cloudflare to **Full**).*
3. Provision everything (Cloudflare Tunnel + DNS records + K8s `cloudflared` pods + Flux CD GitOps):
   ```bash
   make tf-init
   make tf-apply
   ```

Within ~30 seconds your MacBook Pro K3s cluster will be live on:
- `https://danisc4rp4.dpdns.org`
- `https://app.danisc4rp4.dpdns.org`
- `https://whoami.danisc4rp4.dpdns.org`

---

## Keeping MacBook Online (Prevent Sleep)
When you want the cluster to stay reachable while the screen locks, run:
```bash
caffeinate -dimsu
```
