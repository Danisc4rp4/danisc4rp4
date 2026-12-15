SHELL := /usr/bin/env bash
export PATH := /opt/homebrew/bin:/usr/local/bin:$(PATH)
CLUSTER_NAME ?= danisc4rp4
TF_DIR := terraform
API_IMAGE := ghcr.io/danisc4rp4/portfolio-api:latest
WEB_IMAGE := ghcr.io/danisc4rp4/portfolio-web:latest
MONETISE_IMAGE := ghcr.io/danisc4rp4/monetise:latest
CODER_AI_IMAGE := ghcr.io/danisc4rp4/coder-ai:latest
GH_FOLLOW_IMAGE := ghcr.io/danisc4rp4/github-follow-sync:latest

.PHONY: help bootstrap cluster-up cluster-down build-images apply-local deploy-portfolio quick-tunnel admin-copy admin-token wise-secret-set secret-set sops-edit tf-init tf-plan tf-apply tf-destroy status ai-setup ai-chat ai-deploy ai-autopilot ai-dry-run ai-watch gh-follow-secret-set gh-follow-run-now

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-18s\033[0m %s\n", $$1, $$2}'

bootstrap: ## Install Homebrew, Colima, k3d, kubectl, OpenTofu/Terraform, Flux, cloudflared
	./scripts/00-bootstrap-macos.sh

cluster-up: ## Start Colima and create/start the local K3s multi-node cluster
	CLUSTER_NAME=$(CLUSTER_NAME) ./scripts/01-cluster.sh up

cluster-down: ## Destroy the local K3s cluster
	CLUSTER_NAME=$(CLUSTER_NAME) ./scripts/01-cluster.sh down

build-images: cluster-up ## Build portfolio-api, portfolio-web & monetise and import into K3s
	docker build -t $(API_IMAGE) services/portfolio-api
	docker build -t $(WEB_IMAGE) services/portfolio-web
	docker build -t $(MONETISE_IMAGE) services/monetise
	k3d image import $(API_IMAGE) $(WEB_IMAGE) $(MONETISE_IMAGE) -c $(CLUSTER_NAME)

apply-local: cluster-up ## Ensure cluster is running, decrypt SOPS secrets in-memory, and apply manifests
	kubectl apply -f apps/base/namespace.yaml
	SOPS_AGE_KEY="$$(security find-generic-password -a "$$USER" -s "danisc4rp4-sops-age-key" -w)" \
	sops --decrypt apps/base/portfolio-secrets.sops.yaml | kubectl apply -f -
	kubectl apply -f apps/base/postgres.yaml -f apps/base/portfolio-api.yaml -f apps/base/portfolio-web.yaml -f apps/base/whoami.yaml -f apps/danisc4rp4/ingress.yaml

deploy-portfolio: build-images apply-local ## Build, import images into K3s, and roll out full CV workload
	kubectl -n danisc4rp4-apps rollout restart deployment/portfolio-api deployment/portfolio-web
	kubectl -n danisc4rp4-apps rollout status statefulset/postgres deployment/portfolio-api deployment/portfolio-web --timeout=120s

quick-tunnel: apply-local ## Expose local K3s cluster immediately via free *.trycloudflare.com URL
	cloudflared tunnel --url http://localhost:8080

admin-copy: ## Copy your secret ADMIN_TOKEN from macOS Keychain directly to clipboard (hidden)
	@security find-generic-password -a "$$USER" -s "danisc4rp4-admin-token" -w | tr -d '\n' | pbcopy && \
	echo "✓ ADMIN_TOKEN copied to clipboard! Paste it at https://danisc4rp4.com/admin or https://monetise.danisc4rp4.com/admin"

admin-token: ## Print your secret ADMIN_TOKEN from macOS Keychain in your local terminal
	@security find-generic-password -a "$$USER" -s "danisc4rp4-admin-token" -w

sops-edit: ## Edit encrypted Kubernetes Secrets (portfolio-secrets.sops.yaml) using age key from macOS Keychain
	SOPS_AGE_KEY="$$(security find-generic-password -a "$$USER" -s "danisc4rp4-sops-age-key" -w)" \
	sops apps/base/portfolio-secrets.sops.yaml

wise-secret-set: cluster-up ## Store Wise Read-Only Token ONLY in macOS Keychain & local K3s (never in Git)
	@read -r -s -p "Paste Wise Read-Only API Token: " wtok && echo "" && \
	security add-generic-password -a "$$USER" -s "danisc4rp4-wise-api-token" -w "$$wtok" -U && \
	kubectl -n danisc4rp4-apps create secret generic wise-local-secret --from-literal=WISE_API_TOKEN="$$wtok" --dry-run=client -o yaml | kubectl apply -f - && \
	kubectl -n danisc4rp4-apps rollout restart deployment/monetise && \
	echo "✓ Saved Wise token in macOS Keychain & injected into local K3s (zero trace in Git!)"

secret-set: ## Store Cloudflare API Token securely in macOS Encrypted Keychain (never on disk/Git)
	@read -r -s -p "Paste Cloudflare API Token: " tok && echo "" && \
	security add-generic-password -a "$$USER" -s "danisc4rp4-cloudflare-api-token" -w "$$tok" -U && \
	echo "✓ Saved in macOS Keychain (service: danisc4rp4-cloudflare-api-token)"

tf-init: ## Initialize Terraform / OpenTofu providers
	terraform -chdir=$(TF_DIR) init

tf-plan: cluster-up ## Preview Cloudflare Tunnel, DNS, K8s, and Flux changes (reads secrets from macOS Keychain)
	TF_VAR_cloudflare_api_token="$$(security find-generic-password -a "$$USER" -s "danisc4rp4-cloudflare-api-token" -w)" \
	GITHUB_TOKEN="$$(gh auth token)" \
	terraform -chdir=$(TF_DIR) plan

tf-apply: cluster-up ## Provision Cloudflare Tunnel, DNS records, cloudflared pods, and Flux CD
	TF_VAR_cloudflare_api_token="$$(security find-generic-password -a "$$USER" -s "danisc4rp4-cloudflare-api-token" -w)" \
	GITHUB_TOKEN="$$(gh auth token)" \
	terraform -chdir=$(TF_DIR) apply

tf-destroy: cluster-up ## Tear down Terraform-managed Cloudflare & K8s resources
	TF_VAR_cloudflare_api_token="$$(security find-generic-password -a "$$USER" -s "danisc4rp4-cloudflare-api-token" -w)" \
	GITHUB_TOKEN="$$(gh auth token)" \
	terraform -chdir=$(TF_DIR) destroy

ai-setup: ## Install Ollama + Google Gemma (gemma3:12b) and build danisc4rp4-coder on macOS GPU Metal
	./scripts/02-ai-gemma.sh

ai-chat: ## Open an interactive coding chat with your local danisc4rp4-coder (Gemma) model
	ollama run danisc4rp4-coder

ai-deploy: cluster-up ## Build coder-ai image (with ai/prompts/), import into K3s, and roll out Zero-Downtime
	docker build -f services/coder-ai/Dockerfile -t $(CODER_AI_IMAGE) .
	k3d image import $(CODER_AI_IMAGE) -c $(CLUSTER_NAME)
	kubectl -n danisc4rp4-apps rollout restart deployment/coder-ai || true
	kubectl -n danisc4rp4-apps rollout status deployment/coder-ai --timeout=90s || true

ai-autopilot: ## Run 1 Gemma autonomous cycle (checks open PR -> analyzes live Monetise/Grafana -> opens 1 tested PR)
	python3 ai/autonomous_loop.py

ai-dry-run: ## Preview what Gemma would propose without creating a branch or PR
	python3 ai/autonomous_loop.py --dry-run

ai-watch: ## Keep Gemma watching in Strict Quant-Only mode (profits/params only, every 60m)
	python3 -u ai/autonomous_loop.py --watch --auto-merge --interval-min 60

gh-follow-secret-set: cluster-up ## Store GitHub token (user:follow scope) in local K3s secret (never in Git)
	@read -r -s -p "Paste GitHub PAT (scope user:follow): " ghtok && echo "" && \
	kubectl -n danisc4rp4-apps create secret generic github-follow-secret --from-literal=GITHUB_TOKEN="$$ghtok" --dry-run=client -o yaml | kubectl apply -f - && \
	echo "✓ Saved github-follow-secret in local K3s (zero trace in Git!)"

gh-follow-run-now: cluster-up ## Trigger an immediate run of the github-follow-sync CronJob
	kubectl -n danisc4rp4-apps create job --from=cronjob/github-follow-sync github-follow-manual-$$(date +%H%M%S)

status: ## Check cluster nodes, tunnel pods, Flux sync, and Portfolio Pods/DB/Ingress
	@echo "=== Nodes ==="
	kubectl get nodes
	@echo "\n=== Cloudflare Tunnel Pods ==="
	kubectl get pods -n cloudflared || true
	@echo "\n=== Flux GitOps ==="
	flux get all || true
	@echo "\n=== Monitoring (Prometheus & Grafana) ==="
	kubectl get pods,sts,pvc,svc,ingress -n monitoring || true
	@echo "\n=== Portfolio Workloads, DB & Ingress ==="
	kubectl get pods,sts,pvc,svc,ingress -n danisc4rp4-apps || true
