#!/usr/bin/env bash
set -euo pipefail

export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"

CLUSTER_NAME="${CLUSTER_NAME:-danisc4rp4}"
ACTION="${1:-up}"

case "$ACTION" in
  up)
    if ! colima status &>/dev/null; then
      echo "--- Starting Colima ---"
      colima start --cpu 4 --memory 6 --disk 40 --vm-type vz --vz-rosetta
    fi

    if k3d cluster list | grep -q "^${CLUSTER_NAME} "; then
      echo "--- Cluster '${CLUSTER_NAME}' already exists, ensuring it is started ---"
      k3d cluster start "${CLUSTER_NAME}"
      k3d kubeconfig merge "${CLUSTER_NAME}" --kubeconfig-switch-context >/dev/null
    else
      echo "--- Creating K3s cluster '${CLUSTER_NAME}' (1 server + 2 agents, Traefik Ingress on :8080/:8443) ---"
      k3d cluster create "${CLUSTER_NAME}" \
        --servers 1 \
        --agents 2 \
        --port "8080:80@loadbalancer" \
        --port "8443:443@loadbalancer" \
        --wait
    fi

    kubectl config use-context "k3d-${CLUSTER_NAME}"
    echo "--- Cluster nodes ---"
    kubectl get nodes -o wide
    ;;

  down)
    if k3d cluster list | grep -q "^${CLUSTER_NAME} "; then
      echo "--- Deleting K3s cluster '${CLUSTER_NAME}' ---"
      k3d cluster delete "${CLUSTER_NAME}"
    else
      echo "--- Cluster '${CLUSTER_NAME}' does not exist ---"
    fi
    ;;

  *)
    echo "Usage: $0 {up|down}"
    exit 1
    ;;
esac
