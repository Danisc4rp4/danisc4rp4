"""Gemma Trading Brain — Episodic Memory & Active Trade Decision Engine for Monetise.

Transforms local Google Gemma (`gemma3:12b` on macOS Metal via Ollama) from a passive
news scorer into an active trading strategist that:
1. Remembers past closed trades (wins & losses) as structured lessons in PostgreSQL.
2. Evaluates the top-3 quantitative buy candidates right before opening a real position,
   approving the best setup or issuing a WAIT veto with a clear Italian explanation.
3. Generates live portfolio reflections on demand (or periodically) visible in the
   "🧠 Mente di Gemma" dashboard panel.

Strict safety guarantees:
- Gemma can ONLY pick from pre-screened quantitative candidates (never invents tickers).
- Never bypasses cash guards, hard EUR caps, or Stop-Loss / Trailing Take-Profit rules.
- Fail-silent: if Ollama is busy or unreachable, Monetise falls back cleanly to quant #1.
"""
from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import os
import re
import time
from typing import Any, Dict, List, Optional

import asyncpg
import httpx

logger = logging.getLogger("monetise.gemma_brain")

OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://192.168.5.2:11434").rstrip("/")
BRAIN_MODEL = os.getenv("GEMMA_BRAIN_MODEL", os.getenv("NEWS_SENTIMENT_MODEL", "gemma3:12b"))
DECISION_CACHE_SEC = int(os.getenv("GEMMA_DECISION_CACHE_SEC", "300"))  # 5 min per category
REFLECTION_INTERVAL_SEC = int(os.getenv("GEMMA_REFLECTION_SEC", "1800"))  # 30 min

# In-memory cache so we don't hammer Ollama every 15s for the exact same candidate set
_decision_cache: Dict[str, Dict[str, Any]] = {}
brain_runtime: Dict[str, Any] = {
    "status": "ready",
    "model": BRAIN_MODEL,
    "last_thought_at": None,
    "last_reflection": None,
    "buy_approvals": 0,
    "wait_vetoes": 0,
    "fallbacks": 0,
}


def _extract_json_obj(raw: str) -> Dict[str, Any]:
    raw = (raw or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL)
    cand = m.group(1) if m else raw
    s, e = cand.find("{"), cand.rfind("}")
    if s == -1 or e == -1:
        return {}
    try:
        obj = json.loads(cand[s : e + 1])
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def parse_buy_decision(raw: str, allowed_symbols: List[str]) -> Dict[str, Any]:
    """Validate and sanitize Gemma's JSON buy/wait decision against allowed candidates."""
    parsed = _extract_json_obj(raw)
    if not parsed:
        return {
            "action": "BUY",
            "symbol": allowed_symbols[0] if allowed_symbols else None,
            "confidence": 50,
            "reasoning": "Fallback quantitativo (risposta AI non strutturata).",
            "fallback": True,
        }
    action = str(parsed.get("action") or "WAIT").strip().upper()
    if action not in ("BUY", "WAIT"):
        action = "WAIT"
    sym = str(parsed.get("symbol") or "").strip()
    if action == "BUY":
        if sym not in allowed_symbols:
            # Try case-insensitive match
            upper_map = {a.upper(): a for a in allowed_symbols}
            sym = upper_map.get(sym.upper(), allowed_symbols[0] if allowed_symbols else "")
    else:
        sym = sym if sym in allowed_symbols else (allowed_symbols[0] if allowed_symbols else "")
    try:
        conf = max(0, min(100, int(round(float(parsed.get("confidence", 60))))))
    except Exception:
        conf = 60
    reason = str(parsed.get("reasoning") or "").strip()[:220]
    if not reason:
        reason = (
            f"Conferma acquisto {sym} per momentum e valutazione favorevole."
            if action == "BUY"
            else "Attesa prudenziale: rapporto rischio/rendimento non ottimale."
        )
    return {
        "action": action,
        "symbol": sym or None,
        "confidence": conf,
        "reasoning": reason,
        "fallback": False,
    }


async def init_brain_db(pool: asyncpg.Pool) -> None:
    """Create episodic memory table and seed initial lessons from past closed trades."""
    async with pool.acquire() as conn:
        await conn.execute(
            """
            CREATE TABLE IF NOT EXISTS monetise_gemma_memory (
                id SERIAL PRIMARY KEY,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                kind TEXT NOT NULL,
                venue TEXT NOT NULL DEFAULT 'global',
                category TEXT NOT NULL DEFAULT 'all',
                symbol TEXT,
                action TEXT NOT NULL DEFAULT 'NOTE',
                confidence INT NOT NULL DEFAULT 70,
                reasoning TEXT NOT NULL,
                gain_eur NUMERIC(14, 4),
                meta JSONB NOT NULL DEFAULT '{}'::jsonb
            );
            CREATE INDEX IF NOT EXISTS idx_gemma_memory_kind_ts
                ON monetise_gemma_memory (kind, created_at DESC);
            """
        )
        existing_lessons = await conn.fetchval(
            "SELECT COUNT(*) FROM monetise_gemma_memory WHERE kind = 'lesson'"
        )
        if not existing_lessons:
            await _seed_initial_lessons(conn)


async def _seed_initial_lessons(conn: asyncpg.Connection) -> None:
    """Bootstrap Gemma's memory from already-closed trades so she learns immediately."""
    try:
        rows = await conn.fetch(
            """
            SELECT section, asset AS symbol, gain_eur, completed_at
            FROM monetise_cycle_history
            WHERE gain_eur IS NOT NULL
            ORDER BY completed_at DESC
            LIMIT 30
            """
        )
    except Exception:
        rows = []

    if not rows:
        await conn.execute(
            """
            INSERT INTO monetise_gemma_memory (kind, venue, category, symbol, action, confidence, reasoning)
            VALUES (
                'lesson', 'global', 'all', NULL, 'LESSON', 80,
                'Memoria inizializzata: privilegia titoli su minimi 90g in rimbalzo verde ed evita ingressi quando le news di settore sono <= -7.'
            )
            """
        )
        return

    wins = [r for r in rows if float(r["gain_eur"] or 0) > 0]
    losses = [r for r in rows if float(r["gain_eur"] or 0) < 0]
    win_syms = sorted({str(r["symbol"]) for r in wins})[:6]
    loss_syms = sorted({str(r["symbol"]) for r in losses})[:6]
    win_sum = sum(float(r["gain_eur"] or 0) for r in wins)
    loss_sum = sum(float(r["gain_eur"] or 0) for r in losses)

    if wins:
        await conn.execute(
            """
            INSERT INTO monetise_gemma_memory (kind, venue, category, symbol, action, confidence, reasoning, gain_eur)
            VALUES ('lesson', 'global', 'all', $1, 'LESSON', 85, $2, $3)
            """,
            win_syms[0] if win_syms else None,
            f"Storico positivo: {len(wins)} cicli vincenti (+€{win_sum:.2f}) su {', '.join(win_syms)}. Il Trailing TP su rimbalzi verdi da minimi 90g funziona bene.",
            round(win_sum, 4),
        )
    if losses:
        await conn.execute(
            """
            INSERT INTO monetise_gemma_memory (kind, venue, category, symbol, action, confidence, reasoning, gain_eur)
            VALUES ('lesson', 'kraken', 'crypto', $1, 'LESSON', 90, $2, $3)
            """,
            loss_syms[0] if loss_syms else None,
            f"Attenzione perdite: {len(losses)} stop-loss (€{loss_sum:.2f}) su {', '.join(loss_syms)}. Evita ingressi su altcoin quando il sentiment news crypto è negativo.",
            round(loss_sum, 4),
        )


async def _fetch_recent_memory(pool: asyncpg.Pool, category: str) -> Dict[str, List[str]]:
    async with pool.acquire() as conn:
        lessons = await conn.fetch(
            """
            SELECT symbol, category, gain_eur, reasoning
            FROM monetise_gemma_memory
            WHERE kind = 'lesson'
            ORDER BY (CASE WHEN category = $1 THEN 0 ELSE 1 END), created_at DESC
            LIMIT 10
            """,
            category,
        )
        decisions = await conn.fetch(
            """
            SELECT symbol, action, confidence, reasoning, created_at
            FROM monetise_gemma_memory
            WHERE kind = 'decision' AND category = $1
            ORDER BY created_at DESC
            LIMIT 5
            """,
            category,
        )
    return {
        "lessons": [
            f"[{r['category']}/{r['symbol'] or 'ALL'}] "
            + (f"(P&L €{float(r['gain_eur']):+.2f}) " if r["gain_eur"] is not None else "")
            + str(r["reasoning"])
            for r in lessons
        ],
        "decisions": [
            f"{r['action']} {r['symbol'] or '-'} ({r['confidence']}%): {r['reasoning']}"
            for r in decisions
        ],
    }


async def _ollama_chat_json(prompt: str, timeout_sec: float = 45.0) -> str:
    async with httpx.AsyncClient(timeout=timeout_sec) as client:
        r = await client.post(
            f"{OLLAMA_BASE_URL}/api/chat",
            json={
                "model": BRAIN_MODEL,
                "stream": False,
                "format": "json",
                "options": {"temperature": 0.2, "num_ctx": 4096},
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        r.raise_for_status()
        return str(((r.json().get("message") or {}).get("content") or "")).strip()


def _market_clock_line() -> str:
    try:
        from .stocks import get_market_hours_summary
        return str(get_market_hours_summary().get("summary") or "")
    except Exception:
        return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


async def evaluate_buy_candidates(
    pool: asyncpg.Pool,
    *,
    venue: str,
    category: str,
    candidates: List[Dict[str, Any]],
    cash_eur: float,
    open_symbols: List[str],
) -> Dict[str, Any]:
    """Ask Gemma to choose the best candidate among top-3 quant picks, or WAIT."""
    if not candidates:
        return {"action": "WAIT", "symbol": None, "confidence": 100, "reasoning": "Nessun candidato idoneo."}

    top3 = candidates[:3]
    allowed = [str(c.get("symbol")) for c in top3 if c.get("symbol")]
    cache_key = f"{venue}:{category}:{'|'.join(allowed)}"
    now = time.time()
    cached = _decision_cache.get(cache_key)
    if cached and (now - cached["ts"]) < DECISION_CACHE_SEC:
        return cached["decision"]

    mem = await _fetch_recent_memory(pool, category)
    compact_cands = [
        {
            "symbol": c.get("symbol"),
            "name": c.get("name"),
            "price": c.get("price"),
            "change_today_pct": c.get("change_24h_pct") if c.get("change_24h_pct") is not None else c.get("change_pct"),
            "percentile_90d": c.get("percentile_90d"),
            "score": c.get("score"),
            "news_score": c.get("news_score", 0.0),
            "news_reason": c.get("news_reason", ""),
        }
        for c in top3
    ]

    prompt = (
        "Sei Gemma, la mente quantitativa di Monetise focalizzata sull'INCASSO NETTO reale.\n"
        f"ORARIO & BORSE ADESSO: {_market_clock_line()}\n"
        "Devi decidere se APPROVARE l'acquisto di UNO dei 3 migliori candidati già filtrati dall'algoritmo "
        "(o dire WAIT se il momento è troppo rischioso / pessimo).\n\n"
        f"SEZIONE: {category} ({venue}) · CASSA LIBERA: €{cash_eur:.2f}\n"
        f"POSIZIONI GIÀ APERTE IN SEZIONE: {open_symbols or 'nessuna'}\n"
        f"CANDIDATI TOP 3:\n{json.dumps(compact_cands, ensure_ascii=False)}\n\n"
        f"TUE LEZIONI APPRESE DAI TRADE PASSATI:\n"
        + ("\n".join(f"- {l}" for l in mem["lessons"]) or "- Nessuna ancora")
        + "\n\n"
        "REGOLE (MODALITÀ INCASSO ATTIVO):\n"
        "- Il tuo obiettivo è FARE INCASSI CONCRETI, non restare ferma ad aspettare la perfezione.\n"
        "- APPROVA (BUY) il miglior candidato in rimbalzo verde da percentili bassi/medi (<= 55) anche se le news di settore sono leggermente negative (-1..-5): i rimbalzi tecnici producono profitti rapidi con il Trailing TP!\n"
        "- Dì WAIT SOLO in caso di pericolo grave e immediato (es. crollo in corso, scandalo diretto sulla singola azienda o news <= -9.5). Non sprecare buone opportunità con troppi WAIT!\n"
        "- Restituisci SOLO JSON valido:\n"
        '{"action": "BUY" | "WAIT", "symbol": "<simbolo esatto tra i candidati>", "confidence": 0-100, "reasoning": "spiegazione chiara in italiano max 160 caratteri"}'
    )

    try:
        raw = await _ollama_chat_json(prompt, timeout_sec=45.0)
        decision = parse_buy_decision(raw, allowed)
        brain_runtime["status"] = "active"
        brain_runtime["last_thought_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    except Exception as exc:
        logger.warning("Gemma Brain buy eval failed (fail-silent -> quant #1): %s: %s", type(exc).__name__, exc)
        decision = {
            "action": "BUY",
            "symbol": allowed[0],
            "confidence": 55,
            "reasoning": f"Fallback quantitativo su {allowed[0]} (Gemma occupata).",
            "fallback": True,
        }
        brain_runtime["fallbacks"] += 1

    if decision["action"] == "BUY":
        brain_runtime["buy_approvals"] += 1
    else:
        brain_runtime["wait_vetoes"] += 1

    _decision_cache[cache_key] = {"ts": now, "decision": decision}

    # Persist to PostgreSQL memory (avoid duplicating identical WAIT within 10 min)
    try:
        async with pool.acquire() as conn:
            recent_same = await conn.fetchval(
                """
                SELECT id FROM monetise_gemma_memory
                WHERE kind = 'decision' AND category = $1 AND action = $2 AND symbol = $3
                  AND created_at > NOW() - INTERVAL '10 minutes'
                LIMIT 1
                """,
                category,
                decision["action"],
                decision["symbol"],
            )
            if not recent_same:
                await conn.execute(
                    """
                    INSERT INTO monetise_gemma_memory
                        (kind, venue, category, symbol, action, confidence, reasoning, meta)
                    VALUES ('decision', $1, $2, $3, $4, $5, $6, $7::jsonb)
                    """,
                    venue,
                    category,
                    decision["symbol"],
                    decision["action"],
                    int(decision["confidence"]),
                    decision["reasoning"],
                    json.dumps({"candidates": allowed, "cash_eur": round(cash_eur, 2)}),
                )
    except Exception as exc:
        logger.warning("Failed to persist Gemma decision: %s", exc)

    return decision


async def evaluate_section_deadlock(
    pool: asyncpg.Pool,
    *,
    venue: str,
    category: str,
    open_slots: List[Dict[str, Any]],
    waiting_candidates: List[Dict[str, Any]],
    max_loss_pct: float = 2.0,
    min_age_hours: float = 0.5,
) -> Dict[str, Any]:
    """Detect stagnant red slots in a full section while green opportunities wait, and let Gemma decide to UNBLOCK immediately (zero cooldown)."""
    if not open_slots or not waiting_candidates:
        return {"action": "HOLD", "symbol": None, "reasoning": "Nessun blocco rilevato."}

    # Eligible stagnant slots: negative (between -max_loss_pct% and -0.5%), not trailing, open >= min_age_hours
    eligible = [
        s for s in open_slots
        if not s.get("trailing_armed")
        and -abs(max_loss_pct) <= float(s.get("pnl_pct") or -99.0) <= -0.5
        and float(s.get("age_hours") if s.get("age_hours") is not None else min_age_hours) >= min_age_hours
    ]
    if not eligible:
        return {"action": "HOLD", "symbol": None, "reasoning": "Nessun lotto fermo da sbloccare."}
    eligible.sort(key=lambda s: float(s.get("pnl_pct") or -99.0), reverse=True)  # least negative first
    eligible = eligible[:3]
    allowed = [str(s["symbol"]) for s in eligible]

    # Short 60s cache only for identical HOLD set (zero cooldown after UNBLOCK!)
    cache_key = f"deadlock:{venue}:{category}:{'|'.join(allowed)}"
    now = time.time()
    cached = _decision_cache.get(cache_key)
    if cached and (now - cached["ts"]) < 60:
        return cached["decision"]

    mem = await _fetch_recent_memory(pool, category)
    compact_stuck = [
        {
            "symbol": s.get("symbol"),
            "name": s.get("name"),
            "pnl_pct": s.get("pnl_pct"),
            "loss_eur": round(float(s.get("current_value_eur") or 0) - float(s.get("start_eur") or 0), 2),
            "age_hours": s.get("age_hours"),
        }
        for s in eligible
    ]
    compact_wait = [
        {
            "symbol": c.get("symbol"),
            "name": c.get("name"),
            "change_pct": c.get("change_pct") if c.get("change_pct") is not None else c.get("change_24h_pct"),
            "percentile_90d": c.get("percentile_90d"),
            "news_score": c.get("news_score", 0.0),
        }
        for c in waiting_candidates[:3]
    ]

    prompt = (
        "Sei Gemma, la mente trading di Monetise focalizzata sull'INCASSO NETTO.\n"
        f"ORARIO & BORSE ADESSO: {_market_clock_line()}\n"
        f"DEADLOCK RILEVATO nella sezione '{category}' ({venue}): TUTTI gli slot ({len(open_slots)}) sono bloccati in rosso "
        "e impediscono di comprare forti titoli verdi pronti a partire.\n\n"
        f"LOTTI MENO NEGATIVI SBLOCCABILI (perdita minima):\n{json.dumps(compact_stuck, ensure_ascii=False)}\n\n"
        f"OPPORTUNITÀ VERDI IN ATTESA FUORI:\n{json.dumps(compact_wait, ensure_ascii=False)}\n\n"
        f"LEZIONI PASSATE:\n" + ("\n".join(f"- {l}" for l in mem["lessons"][:5]) or "- Nessuna") + "\n\n"
        "DECISIONE:\n"
        "- Rispondi UNBLOCK (scegliendo 1 solo simbolo tra i lotti sbloccabili) se sacrificare 2-3 centesimi libera spazio per un'opportunità verde molto più forte.\n"
        "- Rispondi HOLD se pensi che i lotti attuali stiano per recuperare da soli e le opportunità fuori siano deboli.\n"
        'Restituisci SOLO JSON valido: {"action": "UNBLOCK" | "HOLD", "symbol": "<simbolo esatto tra gli sbloccabili o null>", "confidence": 0-100, "reasoning": "spiegazione semplice in italiano max 160 caratteri"}'
    )

    try:
        raw = await _ollama_chat_json(prompt, timeout_sec=45.0)
        parsed = _extract_json_obj(raw)
        action = str(parsed.get("action") or "HOLD").strip().upper()
        if action not in ("UNBLOCK", "HOLD"):
            action = "HOLD"
        sym = str(parsed.get("symbol") or "").strip()
        if action == "UNBLOCK":
            if sym not in allowed:
                upper_map = {a.upper(): a for a in allowed}
                sym = upper_map.get(sym.upper(), allowed[0])
        else:
            sym = allowed[0]
        conf = max(0, min(100, int(round(float(parsed.get("confidence", 70))))))
        reason = str(parsed.get("reasoning") or "").strip()[:220] or (
            f"Sblocco {sym} per liberare spazio ai titoli verdi in attesa."
            if action == "UNBLOCK"
            else "Preferisco attendere il recupero dei lotti attuali."
        )
        decision = {"action": action, "symbol": sym, "confidence": conf, "reasoning": reason}
        brain_runtime["last_thought_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    except Exception as exc:
        logger.warning("Gemma deadlock eval failed (fail-silent -> HOLD): %s: %s", type(exc).__name__, exc)
        decision = {"action": "HOLD", "symbol": None, "confidence": 50, "reasoning": "Gemma occupata: mantengo le posizioni."}

    _decision_cache[cache_key] = {"ts": now, "decision": decision}

    if decision["action"] == "UNBLOCK":
        try:
            async with pool.acquire() as conn:
                await conn.execute(
                    """
                    INSERT INTO monetise_gemma_memory
                        (kind, venue, category, symbol, action, confidence, reasoning, meta)
                    VALUES ('decision', $1, $2, $3, 'UNBLOCK', $4, $5, $6::jsonb)
                    """,
                    venue,
                    category,
                    decision["symbol"],
                    int(decision["confidence"]),
                    decision["reasoning"],
                    json.dumps({"waiting": [c.get("symbol") for c in waiting_candidates[:3]]}),
                )
        except Exception as exc:
            logger.warning("Failed to persist Gemma UNBLOCK decision: %s", exc)

    return decision


async def evaluate_sell_candidate(
    pool: asyncpg.Pool,
    *,
    venue: str,
    category: str,
    symbol: str,
    name: str,
    gain_eur: float,
    pnl_pct: float,
    exit_reason: str,
    hold_hours: Optional[float] = None,
    news_score: float = 0.0,
) -> Dict[str, Any]:
    """Let Gemma approve (SELL) or temporarily block (HOLD_SELL) a non-emergency sell signal."""
    # Emergency stop-loss (-10%) and tight Trailing Take-Profit peak locks are NEVER delayed/vetoed
    if exit_reason in ("emergency_stop_loss", "trailing_trigger", "floor_lock"):
        return {"action": "SELL", "confidence": 100, "reasoning": f"Esecuzione immediata ({exit_reason}): proteggo ogni centesimo."}

    cache_key = f"sell_eval:{venue}:{category}:{symbol}:{exit_reason}"
    now = time.time()
    cached = _decision_cache.get(cache_key)
    if cached and (now - cached["ts"]) < 300:
        return cached["decision"]

    mem = await _fetch_recent_memory(pool, category)
    hold_str = f"{hold_hours:.1f}h" if hold_hours is not None else "n/d"
    prompt = (
        "Sei Gemma, la mente trading di Monetise focalizzata sull'INCASSO NETTO.\n"
        f"ORARIO & BORSE ADESSO: {_market_clock_line()}\n"
        f"SEGNALE DI VENDITA su {name} ({symbol}) · Sezione: {category} ({venue})\n"
        f"- Motivo trigger: {exit_reason} · Durata: {hold_str}\n"
        f"- Risultato attuale se vendi ora: €{gain_eur:+.2f} ({pnl_pct:+.2f}%) · News score: {news_score:+.1f}\n\n"
        f"TUE LEZIONI PASSATE:\n" + ("\n".join(f"- {l}" for l in mem["lessons"][:6]) or "- Nessuna") + "\n\n"
        "DECISIONE:\n"
        "- Rispondi SELL per confermare la vendita e mettere al sicuro il profitto (o chiudere a pareggio).\n"
        "- Rispondi HOLD_SELL (blocca temporaneamente la vendita) SOLO se pensi chiaramente che il titolo possa ancora salire bene (news positive, profitto appena nato) o che vendere adesso sia prematuro.\n"
        'Restituisci SOLO JSON valido: {"action": "SELL" | "HOLD_SELL", "confidence": 0-100, "reasoning": "spiegazione chiara in italiano max 150 caratteri"}'
    )

    try:
        raw = await _ollama_chat_json(prompt, timeout_sec=35.0)
        parsed = _extract_json_obj(raw)
        action = str(parsed.get("action") or "SELL").strip().upper()
        if action not in ("SELL", "HOLD_SELL"):
            action = "SELL"
        conf = max(0, min(100, int(round(float(parsed.get("confidence", 75))))))
        reason = str(parsed.get("reasoning") or "").strip()[:220] or (
            f"Confermo vendita {symbol} ({exit_reason})."
            if action == "SELL"
            else f"Blocco vendita {symbol}: margine di ulteriore salita."
        )
        decision = {"action": action, "confidence": conf, "reasoning": reason}
        brain_runtime["last_thought_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    except Exception as exc:
        logger.warning("Gemma sell eval failed (fail-silent -> SELL): %s: %s", type(exc).__name__, exc)
        decision = {"action": "SELL", "confidence": 60, "reasoning": "Fallback quantitativo: confermo vendita."}

    _decision_cache[cache_key] = {"ts": now, "decision": decision}

    if decision["action"] == "HOLD_SELL":
        try:
            async with pool.acquire() as conn:
                recent_same = await conn.fetchval(
                    """
                    SELECT id FROM monetise_gemma_memory
                    WHERE kind = 'decision' AND category = $1 AND action = 'HOLD_SELL' AND symbol = $2
                      AND created_at > NOW() - INTERVAL '15 minutes'
                    LIMIT 1
                    """,
                    category,
                    symbol,
                )
                if not recent_same:
                    await conn.execute(
                        """
                        INSERT INTO monetise_gemma_memory
                            (kind, venue, category, symbol, action, confidence, reasoning, gain_eur, meta)
                        VALUES ('decision', $1, $2, $3, 'HOLD_SELL', $4, $5, $6, $7::jsonb)
                        """,
                        venue,
                        category,
                        symbol,
                        int(decision["confidence"]),
                        decision["reasoning"],
                        round(gain_eur, 4),
                        json.dumps({"exit_reason": exit_reason, "pnl_pct": pnl_pct}),
                    )
        except Exception as exc:
            logger.warning("Failed to persist Gemma HOLD_SELL decision: %s", exc)

    return decision


async def record_trade_lesson(
    pool: asyncpg.Pool,
    *,
    venue: str,
    category: str,
    symbol: str,
    name: str,
    gain_eur: float,
    exit_reason: str,
    hold_hours: Optional[float] = None,
    news_score: float = 0.0,
) -> None:
    """After a real trade closes, log the SELL event and ask Gemma to evaluate the sell timing & distill 1 concrete lesson."""
    outcome = "GUADAGNO" if gain_eur > 0 else ("PAREGGIO" if abs(gain_eur) < 0.005 else "PERDITA")
    hold_str = f"{hold_hours:.1f}h" if hold_hours is not None else "n/d"
    prompt = (
        "Sei Gemma, la mente trading di Monetise. Si è appena chiusa una VENDITA reale:\n"
        f"- Titolo: {name} ({symbol}) · Sezione: {category} ({venue})\n"
        f"- Esito vendita: {outcome} (€{gain_eur:+.2f})\n"
        f"- Motivo uscita: {exit_reason} · Durata: {hold_str} · News score: {news_score:+.1f}\n\n"
        "Valuta criticamente QUESTA VENDITA (siamo usciti al momento giusto, troppo presto o troppo tardi?) "
        "e scrivi UNA lezione operativa concreta in italiano (max 150 caratteri) da ricordare per le prossime vendite e acquisti.\n"
        'Restituisci SOLO JSON: {"sell_verdict": "breve commento sulla vendita max 120 caratteri", "lesson": "..."}'
    )
    lesson_text = ""
    sell_verdict = ""
    try:
        raw = await _ollama_chat_json(prompt, timeout_sec=45.0)
        parsed = _extract_json_obj(raw)
        lesson_text = str(parsed.get("lesson") or "").strip()[:220]
        sell_verdict = str(parsed.get("sell_verdict") or "").strip()[:200]
    except Exception as exc:
        logger.warning("Gemma lesson generation fallback: %s: %s", type(exc).__name__, exc)

    if not sell_verdict:
        sell_verdict = f"Vendita chiusa ({exit_reason}) in {hold_str}: esito €{gain_eur:+.2f}."
    if not lesson_text:
        if gain_eur > 0:
            lesson_text = f"Vendita {symbol} ({category}) +€{gain_eur:.2f} in {hold_str} ({exit_reason}): tempismo di uscita efficace."
        elif abs(gain_eur) < 0.005:
            lesson_text = f"Vendita {symbol} ({category}) in pareggio dopo {hold_str} ({exit_reason}): slot liberato senza perdite."
        else:
            lesson_text = f"Vendita {symbol} ({category}) in perdita €{gain_eur:.2f} ({exit_reason}, news {news_score:+.1f}): rivedere ingresso e soglia di uscita."

    try:
        async with pool.acquire() as conn:
            # 1. Record SELL in decisions timeline so UI shows both BUY and SELL reasoning
            await conn.execute(
                """
                INSERT INTO monetise_gemma_memory
                    (kind, venue, category, symbol, action, confidence, reasoning, gain_eur, meta)
                VALUES ('decision', $1, $2, $3, 'SELL', $4, $5, $6, $7::jsonb)
                """,
                venue,
                category,
                symbol,
                90 if gain_eur >= 0 else 75,
                sell_verdict,
                round(gain_eur, 4),
                json.dumps({"exit_reason": exit_reason, "hold_hours": hold_hours, "news_score": news_score}),
            )
            # 2. Record distilled lesson in episodic memory
            await conn.execute(
                """
                INSERT INTO monetise_gemma_memory
                    (kind, venue, category, symbol, action, confidence, reasoning, gain_eur, meta)
                VALUES ('lesson', $1, $2, $3, 'LESSON', $4, $5, $6, $7::jsonb)
                """,
                venue,
                category,
                symbol,
                85 if gain_eur >= 0 else 90,
                lesson_text,
                round(gain_eur, 4),
                json.dumps({"exit_reason": exit_reason, "hold_hours": hold_hours, "news_score": news_score}),
            )
        brain_runtime["last_thought_at"] = dt.datetime.now(dt.timezone.utc).isoformat()
    except Exception as exc:
        logger.warning("Failed to save Gemma sell/lesson: %s", exc)


async def generate_portfolio_reflection(
    pool: asyncpg.Pool,
    snapshot_summary: Dict[str, Any],
) -> Dict[str, Any]:
    """Generate a fresh strategic reflection on the whole portfolio and store it."""
    mem = await _fetch_recent_memory(pool, "all")
    prompt = (
        "Sei Gemma, la mente strategica di Monetise focalizzata sull'INCASSO NETTO.\n"
        f"ORARIO & BORSE ADESSO: {_market_clock_line()}\n"
        "Analizza lo stato attuale del portafoglio reale di Daniela e le tue lezioni passate:\n"
        f"PORTAFOGLIO LIVE:\n{json.dumps(snapshot_summary, ensure_ascii=False)}\n\n"
        f"LEZIONI PASSATE:\n"
        + ("\n".join(f"- {l}" for l in mem["lessons"][:6]) or "- Avvio iniziale")
        + "\n\n"
        "Scrivi un pensiero operativo sintetico in italiano (max 240 caratteri) su:\n"
        "1) quale sezione o titolo ha il miglior potenziale di incasso nelle prossime ore,\n"
        "2) dove conviene stare prudenti adesso.\n"
        'Restituisci SOLO JSON: {"focus": "titolo o sezione", "mood": "OFFENSIVA" | "PRUDENTE" | "EQUILIBRATA", "thought": "..."}'
    )
    try:
        raw = await _ollama_chat_json(prompt, timeout_sec=25.0)
        parsed = _extract_json_obj(raw)
        thought = str(parsed.get("thought") or "").strip()[:320]
        mood = str(parsed.get("mood") or "EQUILIBRATA").strip().upper()
        if mood not in ("OFFENSIVA", "PRUDENTE", "EQUILIBRATA"):
            mood = "EQUILIBRATA"
        focus = str(parsed.get("focus") or "Multi-Asset").strip()[:60]
        if not thought:
            raise ValueError("empty thought")
    except Exception as exc:
        logger.warning("Gemma reflection fallback: %s", exc)
        mood = "PRUDENTE"
        focus = "Multi-Asset"
        thought = "Monitoraggio attivo su tutte le 6 sezioni: privilegio rimbalzi verdi con news positive e proteggo la cassa sui settori in pressione."

    now_iso = dt.datetime.now(dt.timezone.utc).isoformat()
    brain_runtime["last_reflection"] = {
        "mood": mood,
        "focus": focus,
        "thought": thought,
        "ts": now_iso,
    }
    brain_runtime["last_thought_at"] = now_iso
    brain_runtime["status"] = "active"

    try:
        async with pool.acquire() as conn:
            await conn.execute(
                """
                INSERT INTO monetise_gemma_memory
                    (kind, venue, category, symbol, action, confidence, reasoning, meta)
                VALUES ('market_note', 'global', 'all', $1, $2, 80, $3, $4::jsonb)
                """,
                focus,
                mood,
                thought,
                json.dumps({"mood": mood}),
            )
    except Exception as exc:
        logger.warning("Failed to persist Gemma reflection: %s", exc)

    return brain_runtime["last_reflection"]


async def get_gemma_brain_state(pool: Optional[asyncpg.Pool]) -> Dict[str, Any]:
    """Return live Gemma Brain state for `/api/monetise/gemma` and `/api/monetise/state`."""
    if pool is None:
        return {**brain_runtime, "decisions": [], "lessons": [], "reflections": []}
    try:
        async with pool.acquire() as conn:
            decisions = await conn.fetch(
                """
                SELECT id, created_at, venue, category, symbol, action, confidence, reasoning, gain_eur
                FROM monetise_gemma_memory
                WHERE kind = 'decision'
                ORDER BY created_at DESC
                LIMIT 16
                """
            )
            lessons = await conn.fetch(
                """
                SELECT id, created_at, venue, category, symbol, gain_eur, reasoning
                FROM monetise_gemma_memory
                WHERE kind = 'lesson'
                ORDER BY created_at DESC
                LIMIT 12
                """
            )
            reflections = await conn.fetch(
                """
                SELECT id, created_at, symbol AS focus, action AS mood, reasoning AS thought
                FROM monetise_gemma_memory
                WHERE kind = 'market_note'
                ORDER BY created_at DESC
                LIMIT 5
                """
            )
            counts = await conn.fetchrow(
                """
                SELECT
                    COUNT(*) FILTER (WHERE kind = 'decision' AND action = 'BUY') AS buys,
                    COUNT(*) FILTER (WHERE kind = 'decision' AND action = 'SELL') AS sells,
                    COUNT(*) FILTER (WHERE kind = 'decision' AND action = 'WAIT') AS waits,
                    COUNT(*) FILTER (WHERE kind = 'decision' AND action = 'HOLD_SELL') AS hold_sells,
                    COUNT(*) FILTER (WHERE kind = 'lesson') AS lessons_cnt
                FROM monetise_gemma_memory
                """
            )
    except Exception as exc:
        logger.warning("get_gemma_brain_state error: %s", exc)
        return {**brain_runtime, "decisions": [], "lessons": [], "reflections": []}

    latest_ref = (
        {
            "focus": reflections[0]["focus"],
            "mood": reflections[0]["mood"],
            "thought": reflections[0]["thought"],
            "ts": reflections[0]["created_at"].isoformat(),
        }
        if reflections
        else brain_runtime.get("last_reflection")
    )
    return {
        "status": brain_runtime.get("status", "ready"),
        "model": BRAIN_MODEL,
        "last_thought_at": latest_ref["ts"] if latest_ref else brain_runtime.get("last_thought_at"),
        "latest_reflection": latest_ref,
        "stats": {
            "buy_approvals": int(counts["buys"] or 0) if counts else 0,
            "sells_logged": int(counts["sells"] or 0) if counts else 0,
            "wait_vetoes": int(counts["waits"] or 0) if counts else 0,
            "sell_vetoes": int(counts["hold_sells"] or 0) if counts else 0,
            "lessons_count": int(counts["lessons_cnt"] or 0) if counts else 0,
        },
        "decisions": [
            {
                "id": r["id"],
                "ts": r["created_at"].isoformat(),
                "venue": r["venue"],
                "category": r["category"],
                "symbol": r["symbol"],
                "action": r["action"],
                "confidence": int(r["confidence"] or 0),
                "reasoning": r["reasoning"],
                "gain_eur": float(r["gain_eur"]) if r["gain_eur"] is not None else None,
            }
            for r in decisions
        ],
        "lessons": [
            {
                "id": r["id"],
                "ts": r["created_at"].isoformat(),
                "venue": r["venue"],
                "category": r["category"],
                "symbol": r["symbol"],
                "gain_eur": float(r["gain_eur"]) if r["gain_eur"] is not None else None,
                "reasoning": r["reasoning"],
            }
            for r in lessons
        ],
        "reflections": [
            {
                "id": r["id"],
                "ts": r["created_at"].isoformat(),
                "focus": r["focus"],
                "mood": r["mood"],
                "thought": r["thought"],
            }
            for r in reflections
        ],
    }


def summarize_snapshot_for_gemma(snap: Dict[str, Any]) -> Dict[str, Any]:
    """Compact summary of live portfolio state for Gemma's strategic reflection."""
    e = snap.get("earnings") or {}
    secs = []
    for s in e.get("sections") or []:
        secs.append({
            "section": s.get("title"),
            "realized_eur": s.get("realized_gain_eur"),
            "unrealized_eur": s.get("unrealized_pnl_eur"),
            "open": s.get("open_asset"),
        })
    return {
        "gross_gains_eur": e.get("gross_gains_eur"),
        "gross_losses_eur": e.get("gross_losses_eur"),
        "net_eur": e.get("net_history_gain_eur"),
        "win_cycles": e.get("win_cycles"),
        "loss_cycles": e.get("loss_cycles"),
        "t212_cash_eur": (snap.get("stock_plan") or {}).get("t212_cash_eur"),
        "kraken_cash_eur": (snap.get("btc_plan") or {}).get("kraken_eur_cash"),
        "sections": secs,
    }


async def background_brain_worker(
    pool: asyncpg.Pool,
    stop_event: asyncio.Event,
    snapshot_fn,
) -> None:
    """Periodically generate a live strategic reflection on the whole portfolio."""
    try:
        await asyncio.wait_for(stop_event.wait(), timeout=25.0)
        return
    except asyncio.TimeoutError:
        pass
    while not stop_event.is_set():
        try:
            snap = await snapshot_fn()
            summary = summarize_snapshot_for_gemma(snap)
            await generate_portfolio_reflection(pool, summary)
        except Exception as exc:
            logger.warning("background_brain_worker error: %s", exc)
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=REFLECTION_INTERVAL_SEC)
        except asyncio.TimeoutError:
            pass
