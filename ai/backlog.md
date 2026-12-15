# Backlog Manuale Opzionale — Gemma (`danisc4rp4-coder`)

## Epic: Gemma News-Sentiment Engine (Google News RSS + Gemma Locale) — COMPLETATA ✅

- [x] `[profits]` Aggiungere `news_score: float = 0.0` (`-10..+10`) a `compute_entry_score` in `services/monetise/app/quant_core.py` + unit test.
- [x] `[monetise-engine]` Creare `services/monetise/app/news_sentiment.py` (Google News RSS → Gemma locale `gemma3:12b` su `192.168.5.2:11434`, cache 20 min, fail-silent).
- [x] `[monetise-engine]` Integrare `get_news_signal` in `stocks.py` e `bitcoin.py` (boost rialzista + scudo anti-trappola `news_score <= -7.0`) + refresh asincrono in `main.py` + cash guard `est_cost <= cash - 0.05`.
- [x] `[monitoring]` Esporre `GET /api/monetise/news`, metrica Prometheus `monetise_news_sentiment_score{topic="..."}` e badge `📰` nella UI.
