SHELL := /usr/bin/env bash
export PATH := /opt/homebrew/bin:/usr/local/bin:$(PATH)
CLUSTER_NAME ?= danisc4rp4
TF_DIR := terraform

.PHONY: help bootstrap cluster-up cluster-down apply-local quick-tunnel tf-init tf-plan tf-apply tf-destroy status

help: ## Show available commands
	@grep -E '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*?## "}; {printf "\033[36m%-16s\033[0m %s\n", $$1, $$2}'

bootstrap: ## Install Homebrew, Colima, k3d, kubectl, OpenTofu/Terraform, Flux, cloudflared
	./scripts/00-bootstrap-macos.sh

cluster-up: ## Start Colima and create/start the local K3s multi-node cluster
	CLUSTER_NAME=$(CLUSTER_NAME) ./scripts/01-cluster.sh up

cluster-down: ## Destroy the local K3s cluster
	CLUSTER_NAME=$(CLUSTER_NAME) ./scripts/01-cluster.sh down

apply-local: cluster-up ## Ensure cluster is running and apply Kustomize apps
	kubectl apply -k apps/danisc4rp4

quick-tunnel: apply-local ## Expose local K3s cluster immediately via free *.trycloudflare.com URL (no account needed!)
	cloudflared tunnel --url http://localhost:8080

tf-init: ## Initialize Terraform / OpenTofu providers
	terraform -chdir=$(TF_DIR) init

tf-plan: ## Preview Cloudflare Tunnel, DNS, K8s, and Flux changes
	terraform -chdir=$(TF_DIR) plan

tf-apply: ## Provision Cloudflare Tunnel, DNS records, cloudflared pods, and Flux CD
	terraform -chdir=$(TF_DIR) apply

tf-destroy: ## Tear down Terraform-managed Cloudflare & K8s resources
	terraform -chdir=$(TF_DIR) destroy

status: ## Check cluster nodes, tunnel pods, Flux sync, and Ingress routes
	@echo "=== Nodes ==="
	kubectl get nodes
	@echo "\n=== Cloudflare Tunnel Pods ==="
	kubectl get pods -n cloudflared || true
	@echo "\n=== Flux GitOps ==="
	flux get all || true
	@echo "\n=== Workload Pods & Ingress ==="
	kubectl get pods,svc,ingress -n danisc4rp4-apps || true
