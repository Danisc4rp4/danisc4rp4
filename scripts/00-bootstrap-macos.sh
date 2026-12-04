#!/usr/bin/env bash
set -euo pipefail

echo "=== [danisc4rp4] macOS Local Bootstrap ==="

# 1. Install Homebrew if missing (requires macOS sudo password once)
if ! command -v brew &>/dev/null && [ ! -x /opt/homebrew/bin/brew ]; then
    echo "--- Installing Homebrew ---"
    /bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
fi

if [ -x /opt/homebrew/bin/brew ]; then
    eval "$(/opt/homebrew/bin/brew shellenv)"
    if ! grep -q '/opt/homebrew/bin/brew shellenv' "$HOME/.zprofile" 2>/dev/null; then
        echo 'eval "$(/opt/homebrew/bin/brew shellenv)"' >> "$HOME/.zprofile"
    fi
fi

# 2. Install container runtime (Colima + Docker CLI) and K8s/IaC toolchain
echo "--- Installing Colima, Docker, k3d, kubectl, Helm, Terraform, Flux, and cloudflared ---"
brew install \
    colima \
    docker \
    docker-buildx \
    k3d \
    kubernetes-cli \
    helm \
    opentofu \
    fluxcd/tap/flux \
    cloudflared \
    gh

# Create a `terraform` symlink to `tofu` if HashiCorp terraform isn't installed
if ! command -v terraform &>/dev/null && command -v tofu &>/dev/null; then
    ln -sf "$(command -v tofu)" "$(brew --prefix)/bin/terraform"
fi

# 3. Start Colima lightweight Linux VM (Apple Silicon native VirtioFS /VZ)
if ! colima status &>/dev/null; then
    echo "--- Starting Colima VM (4 CPUs, 6 GB RAM, macOS Virtualization.framework) ---"
    colima start --cpu 4 --memory 6 --disk 40 --vm-type vz --vz-rosetta
else
    echo "--- Colima is already running ---"
fi

echo ""
echo "=== Bootstrap Complete! ==="
echo "Next steps:"
echo "  1. Start local K3s cluster:  make cluster-up"
echo "  2. Quick public preview URL: make quick-tunnel"
echo "  3. Full Terraform + GitOps:  cp terraform/terraform.tfvars.example terraform/terraform.tfvars && make tf-apply"
