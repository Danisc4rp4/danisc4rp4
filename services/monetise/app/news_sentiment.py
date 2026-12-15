"""Gemma News-Sentiment Engine for Monetise.

Fetches fresh headlines from public Google News RSS feeds (zero API keys, €0 cost)
and asks local Google Gemma (`gemma3:12b` on macOS Metal via Ollama) to score each
market topic from -10 (severe negative shock / crash risk) to +10 (strong bullish catalyst).

- Fail-silent: if Google News or Ollama is unreachable, returns neutral score 0.0.
- Cached in memory and refreshed every 20 minutes by `background_news_worker`.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import re
import urllib.parse
import xml.etree.ElementTree as ET
from typing import Any, Dict, List

import httpx

logger = logging.getLogger("monetise.news")

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://192.168.5.2:11434").rstrip("/")
NEWS_MODEL = os.getenv("NEWS_SENTIMENT_MODEL", "gemma3:12b")
REFRESH_INTERVAL_SEC = int(os.getenv("NEWS_REFRESH_SEC", "1200"))  # 20 minutes

NEWS_TOPICS: Dict[str, Dict[str, Any]] = {
    "energy_commodities": {
        "label": "Energia · Petrolio & Gas",
        "query": "crude oil OR natural gas OR OPEC OR refinery attack OR energy prices",
        "symbols": {"NGAS.MI", "CRUD.MI", "BRNT.MI", "ENI.MI", "TTE.PA", "XOM", "SHEL.AS"},
        "sectors": {"energy", "oil", "gas"},
    },
    "metals_commodities": {
        "label": "Metalli · Oro, Argento & Rame",
        "query": "gold price OR silver price OR copper price OR safe haven commodities",
        "symbols": {"4GLD.DE", "SGLD.MI", "PHAG.MI", "COPA.MI", "AIGI.MI"},
        "sectors": {"metals", "gold", "silver", "commodities"},
    },
    "semiconductors_ai": {
        "label": "Semiconduttori & AI",
        "query": "semiconductors OR Nvidia OR AMD OR Intel OR ASML OR AI chips stock",
        "symbols": {"SMH.MI", "XNAS.DE", "AIAA.MI", "ASML.AS", "NVDA", "AMD", "INTC", "INF.DE", "IFX.DE"},
        "sectors": {"semiconductors", "ai", "tech"},
    },
    "eu_banks_auto": {
        "label": "Banche & Auto Europa",
        "query": "ECB interest rates OR European banks OR Stellantis OR BMW OR Volkswagen",
        "symbols": {"EXV1.DE", "ISP.MI", "UCG.MI", "INGA.AS", "BNP.PA", "SAN.MC", "STLAM.MI", "BMW.DE", "MBG.DE", "VOW3.DE"},
        "sectors": {"banks", "auto", "finance", "automotive"},
    },
    "us_tech_consumer": {
        "label": "Big Tech & Mercato USA",
        "query": "Wall Street OR Federal Reserve OR Apple OR Microsoft OR Tesla OR Amazon OR PayPal stock",
        "symbols": {"AAPL", "MSFT", "TSLA", "AMZN", "META", "GOOGL", "PYPL", "F", "BAC", "DIS", "KO"},
        "sectors": {"us_tech", "consumer"},
    },
    "crypto": {
        "label": "Criptovalute (BTC, SOL, ETH, Altcoin)",
        "query": "Bitcoin OR Ethereum OR Solana OR crypto market OR crypto ETF OR crypto hack",
        "symbols": {"BTC", "ETH", "SOL", "ADA", "LINK", "SUI", "XRP", "DOGE", "AVAX", "DOT", "XLM", "LTC"},
        "sectors": {"crypto"},
    },
    "china_asia": {
        "label": "Cina & Asia (Tech, Stimoli, India, Giappone)",
        "query": "China stock market OR Alibaba OR China stimulus OR US China tariffs OR India stock OR Nikkei",
        "symbols": {"ICGA.DE", "KWBE.DE", "XCHA.DE", "QDV5.DE", "XDJP.DE", "IS3N.DE", "BABA", "PDD", "JD", "BIDU", "NIO"},
        "sectors": {"cina", "china", "asia", "cina/tech", "cina/ai", "cina/auto", "emergenti"},
    },
}

news_state: Dict[str, Any] = {
    "updated_at": None,
    "model": NEWS_MODEL,
    "status": "initializing",
    "topics": {},  # topic_id -> {score, reason, headlines, label}
}


async def _fetch_google_news_rss(client: httpx.AsyncClient, query: str, limit: int = 5) -> List[str]:
    q = urllib.parse.quote_plus(query)
    url = f"https://news.google.com/rss/search?q={q}&hl=en-US&gl=US&ceid=US:en"
    try:
        r = await client.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; MonetiseNewsBot/1.0)"},
        )
        if r.status_code != 200:
            return []
        root = ET.fromstring(r.text)
        titles: List[str] = []
        for item in root.findall(".//item")[:limit]:
            t = (item.findtext("title") or "").strip()
            if t:
                titles.append(t)
        return titles
    except Exception as exc:
        logger.warning("Google News RSS fetch failed for '%s': %s", query[:40], exc)
        return []


def _extract_json(raw: str) -> Dict[str, Any]:
    raw = raw.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL)
    cand = m.group(1) if m else raw
    s, e = cand.find("{"), cand.rfind("}")
    if s == -1 or e == -1:
        return {}
    return json.loads(cand[s : e + 1])


async def refresh_news_sentiment() -> Dict[str, Any]:
    """Fetch fresh Google News headlines for all 6 topics and score them in one single Gemma call."""
    headlines_by_topic: Dict[str, List[str]] = {}
    async with httpx.AsyncClient(timeout=12.0, follow_redirects=True) as client:
        tasks = {
            tid: _fetch_google_news_rss(client, cfg["query"], limit=5)
            for tid, cfg in NEWS_TOPICS.items()
        }
        results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        for tid, res in zip(tasks.keys(), results):
            headlines_by_topic[tid] = res if isinstance(res, list) else []

    if not any(headlines_by_topic.values()):
        news_state["status"] = "rss_unavailable"
        return news_state

    prompt = (
        "Sei un analista finanziario quantitativo. Analizza questi titoli freschi di Google News divisi per settore.\n"
        "Per OGNI settore assegna:\n"
        "- `score`: numero intero da -10 (shock gravissimo / crollo / hack / fallimento) a +10 (forte catalizzatore rialzista / scarsità offerta / trimestrale record). Usa 0 se le news sono neutre o miste.\n"
        "- `reason`: breve motivazione in italiano (max 90 caratteri).\n\n"
        "Esempio: attacco a raffinerie o taglio produzione petrolio -> `energy_commodities` score +7/+8 (previsione aumento prezzi energia).\n"
        "Restituisci SOLO un JSON valido con le stesse chiavi dei settori:\n"
        '{"energy_commodities": {"score": 0, "reason": "..."}, ...}\n\n'
        f"TITOLI GOOGLE NEWS:\n{json.dumps(headlines_by_topic, indent=2, ensure_ascii=False)}"
    )

    try:
        async with httpx.AsyncClient(timeout=90.0) as client:
            r = await client.post(
                f"{OLLAMA_BASE_URL}/api/chat",
                json={
                    "model": NEWS_MODEL,
                    "stream": False,
                    "format": "json",
                    "options": {"temperature": 0.15, "num_ctx": 8192},
                    "messages": [{"role": "user", "content": prompt}],
                },
            )
            if r.status_code != 200:
                news_state["status"] = f"ollama_http_{r.status_code}"
                return news_state
            content = ((r.json().get("message") or {}).get("content") or "").strip()
            parsed = _extract_json(content)
    except Exception as exc:
        logger.warning("Gemma news sentiment call failed (fail-silent): %s", exc)
        news_state["status"] = "ollama_offline"
        return news_state

    scored_topics: Dict[str, Any] = {}
    for tid, cfg in NEWS_TOPICS.items():
        entry = parsed.get(tid) if isinstance(parsed.get(tid), dict) else {}
        try:
            sc = float(entry.get("score", 0.0))
        except (TypeError, ValueError):
            sc = 0.0
        sc = round(max(-10.0, min(10.0, sc)), 1)
        reason = str(entry.get("reason") or "Nessun catalizzatore forte").strip()[:120]
        scored_topics[tid] = {
            "topic": tid,
            "label": cfg["label"],
            "score": sc,
            "reason": reason,
            "headlines": headlines_by_topic.get(tid, [])[:3],
        }

    news_state["topics"] = scored_topics
    news_state["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    news_state["status"] = "ok"
    summary = ", ".join(f"{k}={v['score']:+.1f}" for k, v in scored_topics.items())
    logger.info("📰 Gemma News Sentiment aggiornato: %s", summary)
    return news_state


def get_news_signal(symbol: str, sector: str = "", category: str = "") -> Dict[str, Any]:
    """Return {score, reason, topic} for a given asset symbol/sector/category."""
    topics = news_state.get("topics") or {}
    if not topics:
        return {"score": 0.0, "reason": "", "topic": ""}

    sym_u = (symbol or "").upper().strip()
    sec_l = (sector or "").lower().strip()
    cat_l = (category or "").lower().strip()

    # 1. Exact symbol match
    for tid, cfg in NEWS_TOPICS.items():
        if sym_u in cfg["symbols"] and tid in topics:
            t = topics[tid]
            return {"score": float(t["score"]), "reason": t["reason"], "topic": tid}

    # 2. Category / sector fallback
    if cat_l == "crypto" and "crypto" in topics:
        t = topics["crypto"]
        return {"score": float(t["score"]), "reason": t["reason"], "topic": "crypto"}
    if cat_l == "commodities":
        tid = "energy_commodities" if any(k in sym_u for k in ("GAS", "OIL", "CRUD", "BRNT")) else "metals_commodities"
        if tid in topics:
            t = topics[tid]
            return {"score": float(t["score"]), "reason": t["reason"], "topic": tid}
    if cat_l == "us_stocks" and "us_tech_consumer" in topics:
        t = topics["us_tech_consumer"]
        return {"score": float(t["score"]), "reason": t["reason"], "topic": "us_tech_consumer"}
    for tid, cfg in NEWS_TOPICS.items():
        if sec_l and any(s in sec_l for s in cfg["sectors"]) and tid in topics:
            t = topics[tid]
            return {"score": float(t["score"]), "reason": t["reason"], "topic": tid}
    return {"score": 0.0, "reason": "", "topic": ""}


def get_news_score(symbol: str, sector: str = "", category: str = "") -> float:
    return float(get_news_signal(symbol, sector=sector, category=category)["score"])


def get_news_snapshot() -> Dict[str, Any]:
    return {
        "updated_at": news_state.get("updated_at"),
        "model": news_state.get("model"),
        "status": news_state.get("status"),
        "topics": list((news_state.get("topics") or {}).values()),
    }


async def background_news_worker(stop_event: asyncio.Event) -> None:
    """Periodically fetch Google News RSS and score market sentiment with local Gemma."""
    await asyncio.sleep(5.0)
    while not stop_event.is_set():
        await refresh_news_sentiment()
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=float(REFRESH_INTERVAL_SEC))
        except asyncio.TimeoutError:
            continue
