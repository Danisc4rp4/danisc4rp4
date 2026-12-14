# Backlog Autonomo — Gemma (`danisc4rp4-coder`)

Aggiungi o riordina qui le tue priorità con `- [ ]`.
Gemma prende automaticamente il **primo task aperto `[ ]`**, lo implementa su un branch `gemma/...`, esegue tutti i test, spunta `- [x]` e apre la Pull Request.
Quando tutti i task sono completati (`[x]`), Gemma torna in esplorazione libera ruotando su tutto il codebase.

## Priorità attive

- [ ] `[monitoring]` Aggiungere una metrica Prometheus `monetise_broker_cash_eur{broker="..."}` in `services/monetise/app/main.py` per tracciare in Grafana la liquidità EUR libera di Wise, Trading 212 e Kraken Pro.
- [ ] `[tests]` Aggiungere unit test in `services/monetise/tests/test_quant_core.py` per `can_open_additional_lot` (verifica soglia `-2.0%` Trading 212, `-4.0%` Kraken e limite massimo 2 lotti per simbolo).
- [ ] `[monitoring]` Aggiungere un pannello stat in `apps/monitoring/grafana-dashboard-monetise.yaml` che mostra la liquidità EUR residua per broker (`monetise_broker_cash_eur`) con soglie colore (rosso < €1.20, giallo < €3.00, verde ≥ €3.00).
- [ ] `[tests]` Aggiungere unit test in `services/monetise/tests/test_quant_core.py` per `is_rebound_ready` (verifica anti-falling-knife: scarta rossi, accetta rimbalzi verdi `+0.10%..+4.0%`, scarta spike eccessivi).
- [ ] `[devops-ai]` Aggiungere un pulsante "Copia codice" e un contatore caratteri nella UI di `services/coder-ai/app/static/index.html`.
- [ ] `[tests]` Aggiungere unit test in `services/monetise/tests/test_quant_core.py` per `compute_target_sell_price` e `compute_progress_pct` (incluso caso `inverse=True` per Wise FX).
- [ ] `[profits]` In `services/monetise/app/quant_core.py`, assicurare che `compute_entry_score` gestisca in sicurezza `percentile_90d` fuori range (`< 0` o `> 100`) e `req_move_pct <= 0` senza eccezioni, aggiungendo il relativo test.
- [ ] `[devops-ai]` Documentare in `ai/README.md` come usare `ai/backlog.md` e la nuova dashboard Grafana LGT (`https://grafana.danisc4rp4.com/d/danisc4rp4-ai-logs`).


- [x] `[monitoring]` Aggiungere una metrica Prometheus `monetise_broker_cash_eur{broker="..."}` in `services/monetise/app/main.py` per tracciare in Grafana la liquidità EUR libera di Wise, Trading 212 e Kraken Pro.
