# 1. Generate a random 32-byte secret for the Cloudflare Tunnel
resource "random_id" "tunnel_secret" {
  byte_length = 35
}

# 2. Create the Cloudflare Zero Trust Tunnel
resource "cloudflare_zero_trust_tunnel_cloudflared" "k3s" {
  account_id = var.cloudflare_account_id
  name       = "${var.cluster_name}-k3s-macbook"
  secret     = random_id.tunnel_secret.b64_std
  config_src = "cloudflare"
}

# 3. Configure Tunnel public hostname routing -> K3s Traefik Ingress Controller
resource "cloudflare_zero_trust_tunnel_cloudflared_config" "k3s" {
  account_id = var.cloudflare_account_id
  tunnel_id  = cloudflare_zero_trust_tunnel_cloudflared.k3s.id

  config {
    dynamic "ingress_rule" {
      for_each = var.public_subdomains
      content {
        hostname = ingress_rule.value == "@" ? var.domain_name : "${ingress_rule.value}.${var.domain_name}"
        service  = local.traefik_internal_service
      }
    }

    # Catch-all rule required by Cloudflare Tunnel
    ingress_rule {
      service = "http_status:404"
    }
  }
}

# 4. Create proxied CNAME DNS records pointing each hostname to the Tunnel
resource "cloudflare_record" "public_dns" {
  for_each = toset(var.public_subdomains)

  zone_id         = var.cloudflare_zone_id
  name            = each.value
  content         = "${cloudflare_zero_trust_tunnel_cloudflared.k3s.id}.cfargotunnel.com"
  type            = "CNAME"
  proxied         = true
  allow_overwrite = true
  comment         = "Managed by Terraform (${var.cluster_name} K3s cluster)"
}

# 5. Deploy cloudflared namespace, token Secret, and HA Deployment inside K3s
resource "kubernetes_namespace" "cloudflared" {
  metadata {
    name = "cloudflared"
    labels = {
      "app.kubernetes.io/managed-by" = "terraform"
    }
  }
}

resource "kubernetes_secret" "cloudflared_token" {
  metadata {
    name      = "cloudflared-token"
    namespace = kubernetes_namespace.cloudflared.metadata[0].name
  }

  data = {
    TUNNEL_TOKEN = cloudflare_zero_trust_tunnel_cloudflared.k3s.tunnel_token
  }

  type = "Opaque"
}

resource "kubernetes_deployment" "cloudflared" {
  depends_on = [cloudflare_zero_trust_tunnel_cloudflared_config.k3s]

  metadata {
    name      = "cloudflared"
    namespace = kubernetes_namespace.cloudflared.metadata[0].name
    labels = {
      app = "cloudflared"
    }
  }

  spec {
    replicas = 2

    selector {
      match_labels = {
        app = "cloudflared"
      }
    }

    template {
      metadata {
        labels = {
          app = "cloudflared"
        }
        annotations = {
          "prometheus.io/scrape" = "true"
          "prometheus.io/port"   = "2000"
          "prometheus.io/path"   = "/metrics"
        }
      }

      spec {
        container {
          name  = "cloudflared"
          image = "cloudflare/cloudflared:latest"
          args = [
            "tunnel",
            "--no-autoupdate",
            "--metrics",
            "0.0.0.0:2000",
            "run"
          ]

          env {
            name = "TUNNEL_TOKEN"
            value_from {
              secret_key_ref {
                name = kubernetes_secret.cloudflared_token.metadata[0].name
                key  = "TUNNEL_TOKEN"
              }
            }
          }

          liveness_probe {
            http_get {
              path = "/ready"
              port = 2000
            }
            failure_threshold     = 3
            initial_delay_seconds = 10
            period_seconds        = 10
          }

          resources {
            requests = {
              cpu    = "50m"
              memory = "64Mi"
            }
            limits = {
              cpu    = "250m"
              memory = "192Mi"
            }
          }
        }
      }
    }
  }
}
