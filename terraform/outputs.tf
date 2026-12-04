output "tunnel_id" {
  description = "Cloudflare Zero Trust Tunnel UUID"
  value       = cloudflare_zero_trust_tunnel_cloudflared.k3s.id
}

output "public_urls" {
  description = "Live HTTPS URLs routed to your local MacBook K3s cluster"
  value = [
    for sub in var.public_subdomains :
    sub == "@" ? "https://${var.domain_name}" : "https://${sub}.${var.domain_name}"
  ]
}
