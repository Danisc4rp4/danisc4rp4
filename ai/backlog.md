# Backlog Manuale Opzionale — Gemma (`danisc4rp4-coder`)

Di default Gemma scansiona automaticamente il repository (2/3 Profit-First, 1/3 file-per-file).
Quando qui sono presenti task aperti `- [ ]`, Gemma li esegue in ordine di priorità uno per PR e li spunta `- [x]`.

## Epic: Gemma News-Sentiment Engine (Google News RSS + Gemma Locale)

- [ ] `[profits]` Aggiungere il parametro opzionale `news_score: float = 0.0` (clamped `-10.0..+10.0`, default `0.0` retrocompatibile) a `compute_entry_score` in `services/monetise/app/quant_core.py` (aggiungendo `news_score * 3.0` allo score) e aggiungere unit test in `services/monetise/tests/test_quant_core.py` con `action: "append"`.
- [ ] `[monetise-engine]` Creare il nuovo modulo `services/monetise/app/news_sentiment.py` (con `action: "create"`, Python 3.12 + `httpx` + `xml.etree.ElementTree`) che scarica titoli recenti dai feed RSS pubblici di Google News (energia/petrolio/gas, oro/materie prime, semiconduttori/tech, banche/auto EU, cripto), chiede a Ollama/Gemma (`os.getenv("OLLAMA_BASE_URL", "http://192.168.5.2:11434")`, fail-silent) un JSON di score `-10..+10` + motivazione per settore/simbolo, mantiene una cache in memoria con TTL 20 minuti ed espone `get_news_score(symbol: str, sector: str = "") -> float` e `get_news_snapshot() -> dict`.
- [ ] `[monetise-engine]` Integrare `get_news_score` da `services/monetise/app/news_sentiment.py` nelle chiamate `compute_entry_score` di `services/monetise/app/stocks.py` e `services/monetise/app/bitcoin.py` (bloccando `is_dip` se `news_score <= -7.0` come scudo anti-trappola) e avviare il refresh periodico asincrono in `services/monetise/app/main.py`.
- [ ] `[monitoring]` Esporre `news_sentiment` in `/api/monetise/state` e la metrica Prometheus `monetise_news_sentiment_score{topic="..."}` in `services/monetise/app/main.py` per monitorare le analisi news di Gemma in Grafana.
