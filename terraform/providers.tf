locals {
  kube_context = "k3d-${var.cluster_name}"
  # K3s ships Traefik Ingress in kube-system by default
  traefik_internal_service = "http://traefik.kube-system.svc.cluster.local:80"
}

provider "cloudflare" {
  api_token = var.cloudflare_api_token
}

provider "kubernetes" {
  config_path    = pathexpand(var.kubeconfig_path)
  config_context = local.kube_context
}

provider "github" {
  owner = var.github_owner
  token = var.github_token
}

provider "flux" {
  kubernetes = {
    config_path    = pathexpand(var.kubeconfig_path)
    config_context = local.kube_context
  }
  git = {
    url = "ssh://git@github.com/${var.github_owner}/${var.github_repository}.git"
    ssh = {
      username    = "git"
      private_key = tls_private_key.flux.private_key_pem
    }
  }
}
