# Dedicated ED25519 SSH key for Flux CD GitOps synchronization
resource "tls_private_key" "flux" {
  algorithm = "ED25519"
}

resource "github_repository_deploy_key" "flux" {
  count      = var.enable_flux_bootstrap ? 1 : 0
  title      = "flux-${var.cluster_name}-k3s"
  repository = var.github_repository
  key        = tls_private_key.flux.public_key_openssh
  read_only  = false
}

resource "flux_bootstrap_git" "this" {
  count      = var.enable_flux_bootstrap ? 1 : 0
  depends_on = [github_repository_deploy_key.flux]

  path = "clusters/${var.cluster_name}"
}
