# Template — Manifest Kubernetes & Flux CD GitOps

Genera manifest YAML Kubernetes compatibili con **K3s (arm64)** e **Flux CD** nel namespace `danisc4rp4-apps`:

- `Deployment` con `strategy.type: RollingUpdate` (`maxSurge: 1`, `maxUnavailable: 0`).
- `readinessProbe`, `livenessProbe` e `lifecycle.preStop` (`sleep 3`) per Zero-Downtime rollout.
- `resources.requests` e `resources.limits` realistici per Apple Silicon locale.
- `imagePullPolicy: IfNotPresent` su immagini `ghcr.io/danisc4rp4/<service>:latest`.
- `Service` `ClusterIP` e annotazioni Prometheus (`prometheus.io/scrape: "true"`).
- Zero segreti in chiaro: referenzia solo `secretKeyRef` esistenti.

## Richiesta dell'utente
{{USER_PROMPT}}
