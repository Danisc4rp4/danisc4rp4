# Template — Microservizio / Endpoint FastAPI

Scrivi un modulo Python 3.12 + FastAPI pronto per il repository `danisc4rp4` seguendo queste specifiche:

- Usa `from __future__ import annotations` e type hints completi.
- Usa `asyncpg` con query parametrizzate (`$1, $2, ...`) — mai string interpolation SQL.
- Espone `/health` (200 OK JSON) e metriche Prometheus su `/metrics`.
- Protegge eventuali endpoint `POST`/`PUT`/`DELETE` tramite header `Authorization: Bearer <ADMIN_TOKEN>`.
- Include un blocco di unit test indipendenti dalla rete e dal database.

## Richiesta dell'utente
{{USER_PROMPT}}
