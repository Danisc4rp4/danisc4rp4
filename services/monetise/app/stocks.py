import asyncio
import base64
import datetime as dt
import json
import math
import os
from typing import Any, Dict, List

import asyncpg
import httpx

# Curated liquid EUR-denominated European blue-chip stocks.
# Trading EUR stocks on a €0-commission EUR fractional broker (e.g. Trading 212 Invest / Demo)
# has €0.00 trading fee and €0.00 FX fee — so €1.00 -> €1.01 requires only +1.05%!
STOCK_UNIVERSE: List[Dict[str, str]] = [
    {"symbol": "ENEL.MI", "t212": "ENELm_EQ", "name": "Enel", "exchange": "Milano", "sector": "Energia"},
    {"symbol": "ISP.MI", "t212": "ISPm_EQ", "name": "Intesa Sanpaolo", "exchange": "Milano", "sector": "Banche"},
    {"symbol": "UCG.MI", "t212": "UCGm_EQ", "name": "UniCredit", "exchange": "Milano", "sector": "Banche"},
    {"symbol": "STLAM.MI", "t212": "STLAPp_EQ", "name": "Stellantis", "exchange": "Milano/Parigi", "sector": "Auto"},
    {"symbol": "RACE.MI", "t212": "RACEm_EQ", "name": "Ferrari", "exchange": "Milano", "sector": "Lusso/Auto"},
    {"symbol": "SAP.DE", "t212": "SAPd_EQ", "name": "SAP", "exchange": "Francoforte", "sector": "Tech"},
    {"symbol": "SIE.DE", "t212": "SIEd_EQ", "name": "Siemens", "exchange": "Francoforte", "sector": "Industria"},
    {"symbol": "ASML.AS", "t212": "ASMLa_EQ", "name": "ASML", "exchange": "Amsterdam", "sector": "Semiconduttori"},
    {"symbol": "MC.PA", "t212": "MCp_EQ", "name": "LVMH", "exchange": "Parigi", "sector": "Lusso"},
    {"symbol": "AIR.PA", "t212": "AIRp_EQ", "name": "Airbus", "exchange": "Parigi", "sector": "Aerospazio"},
]

STOCK_MAP: Dict[str, Dict[str, str]] = {s["symbol"]: s for s in STOCK_UNIVERSE}

TRADING212_CREDS = (
    os.getenv("TRADING212_CREDS", "").strip()
    or os.getenv("TRADING212_API_KEY", "").strip()
)
TRADING212_ENV = os.getenv("TRADING212_ENV", "live").strip().lower()
MAX_STOCK_ORDER_EUR = 1.15  # Strict hard safety cap per real Trading 212 order
TRADING212_BASE = (
    "https://live.trading212.com/api/v0"
    if TRADING212_ENV == "live"
    else "https://demo.trading212.com/api/v0"
)

stock_market_state: Dict[str, Any] = {
    "quotes": {},       # symbol -> {price, prev_close, change_pct, high_90d, low_90d, sma20, percentile_90d, history}
    "updated_at": None,
    "source": "Yahoo Finance Live (EUR Stocks · 90g)",
    "t212_connected": False,
    "t212_last_poll_ok": False,
    "t212_env": TRADING212_ENV,
    "t212_positions": [],
    "t212_cash_eur": None,
    "t212_total_eur": None,
    "last_auto_attempt_ts": 0.0,
    "last_order_error": "",
}


def _t212_auth_header() -> str | None:
    if not TRADING212_CREDS:
        return None
    if ":" in TRADING212_CREDS:
        b64 = base64.b64encode(TRADING212_CREDS.encode("utf-8")).decode("utf-8")
        return f"Basic {b64}"
    return TRADING212_CREDS


T212_TICKER_ALIASES: Dict[str, str] = {
    "STLAP": "STLAM.MI",
    "STLA": "STLAM.MI",
}


def _match_t212_ticker(t212_ticker: str) -> Dict[str, str]:
    """Map Trading 212 ticker (e.g. STLAPp_EQ, ENELm_EQ, SAPd_EQ, ASMLa_EQ, MCp_EQ) to our universe."""
    raw = str(t212_ticker or "").strip()
    prefix = raw.split("_")[0]
    upper_prefix = prefix.upper()
    # Try exact base match (stripping trailing lowercase exchange suffix like 'm', 'd', 'p', 'a', 'l')
    stripped = prefix[:-1].upper() if len(prefix) > 2 and prefix[-1].islower() else upper_prefix
    if stripped in T212_TICKER_ALIASES:
        return STOCK_MAP[T212_TICKER_ALIASES[stripped]]
    if upper_prefix in T212_TICKER_ALIASES:
        return STOCK_MAP[T212_TICKER_ALIASES[upper_prefix]]
    for s in STOCK_UNIVERSE:
        sym_base = s["symbol"].split(".")[0].upper()
        if sym_base in (upper_prefix, stripped):
            return s
    return {"symbol": raw, "name": stripped or raw, "exchange": "Trading 212", "sector": "Azioni"}


def _empirical_hit_stats(series: List[float], target: float, direction: str) -> Dict[str, Any]:
    if not series:
        return {"hits_90d": 0, "total_days": 0, "hit_rate_pct": 0, "est_days": None}
    if direction == "gte":
        hits = sum(1 for v in series if v >= target)
    else:
        hits = sum(1 for v in series if v <= target)
    total = len(series)
    rate_pct = int(round((hits / total) * 100)) if total > 0 else 0
    est_days = max(2, int(round(total / max(1, hits)))) if hits > 0 else None
    return {
        "hits_90d": hits,
        "total_days": total,
        "hit_rate_pct": rate_pct,
        "est_days": est_days,
    }


def _percentile_rank(series: List[float], value: float) -> int:
    if not series:
        return 50
    below = sum(1 for x in series if x <= value)
    return int(round((below / len(series)) * 100))


async def init_stock_tables(conn: asyncpg.Connection) -> None:
    await conn.execute(
        """
        CREATE TABLE IF NOT EXISTS monetise_stock_mission (
            id INTEGER PRIMARY KEY CHECK (id = 1),
            status TEXT NOT NULL DEFAULT 'IDLE',
            symbol TEXT NOT NULL DEFAULT '',
            name TEXT NOT NULL DEFAULT '',
            shares DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            entry_price_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            initial_eur DOUBLE PRECISION NOT NULL DEFAULT 1.00,
            goal_eur DOUBLE PRECISION NOT NULL DEFAULT 1.01,
            started_at TIMESTAMPTZ,
            completed_steps_json TEXT NOT NULL DEFAULT '[]',
            recalc_count INTEGER NOT NULL DEFAULT 0,
            recalc_reason TEXT NOT NULL DEFAULT '',
            last_t212_snapshot_json TEXT NOT NULL DEFAULT '{}',
            last_event_message TEXT NOT NULL DEFAULT '',
            completed_missions_count INTEGER NOT NULL DEFAULT 0,
            total_realized_gain_eur DOUBLE PRECISION NOT NULL DEFAULT 0.0,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        );
        """
    )
    await conn.execute(
        "INSERT INTO monetise_stock_mission (id) VALUES (1) ON CONFLICT (id) DO NOTHING"
    )
    await conn.execute(
        "ALTER TABLE monetise_stock_mission ADD COLUMN IF NOT EXISTS auto_trade_enabled BOOLEAN NOT NULL DEFAULT TRUE"
    )
    await conn.execute(
        "ALTER TABLE monetise_stock_mission ADD COLUMN IF NOT EXISTS t212_ticker TEXT NOT NULL DEFAULT ''"
    )


async def fetch_single_stock(client: httpx.AsyncClient, meta_info: Dict[str, str]) -> Dict[str, Any] | None:
    symbol = meta_info["symbol"]
    url = f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?range=3mo&interval=1d"
    try:
        r = await client.get(url)
        if r.status_code != 200:
            return None
        data = r.json()
        res_list = data.get("chart", {}).get("result") or []
        if not res_list:
            return None
        res = res_list[0]
        meta = res.get("meta", {})
        closes_raw = (res.get("indicators", {}).get("quote") or [{}])[0].get("close") or []
        closes = [round(float(c), 4) for c in closes_raw if c is not None and float(c) > 0]
        price = float(meta.get("regularMarketPrice") or (closes[-1] if closes else 0.0))
        if price <= 0:
            return None
        prev_close = float(meta.get("chartPreviousClose") or meta.get("previousClose") or (closes[-2] if len(closes) >= 2 else price))
        change_pct = ((price - prev_close) / prev_close * 100.0) if prev_close > 0 else 0.0
        high_90d = max(closes + [price]) if closes else price
        low_90d = min(closes + [price]) if closes else price
        sma20 = sum(closes[-20:]) / len(closes[-20:]) if closes else price
        pct_rank = _percentile_rank(closes, price)
        return {
            "symbol": symbol,
            "name": meta_info["name"],
            "exchange": meta_info["exchange"],
            "sector": meta_info["sector"],
            "currency": meta.get("currency", "EUR"),
            "price": round(price, 4),
            "prev_close": round(prev_close, 4),
            "change_pct": round(change_pct, 2),
            "high_90d": round(high_90d, 4),
            "low_90d": round(low_90d, 4),
            "sma20": round(sma20, 4),
            "percentile_90d": pct_rank,
            "history": closes[-65:],
        }
    except Exception:
        return None


async def refresh_stock_quotes() -> None:
    headers = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"}
    async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
        tasks = [fetch_single_stock(client, item) for item in STOCK_UNIVERSE]
        results = await asyncio.gather(*tasks, return_exceptions=True)

    updated = 0
    for item in results:
        if isinstance(item, dict) and item.get("symbol"):
            stock_market_state["quotes"][item["symbol"]] = item
            updated += 1
    if updated > 0:
        stock_market_state["updated_at"] = dt.datetime.now(dt.timezone.utc).isoformat()


async def poll_trading212_positions(include_summary: bool = False) -> None:
    """Sync with Trading 212 API (Demo or Live) using HTTP Basic Auth, respecting rate limits."""
    stock_market_state["t212_last_poll_ok"] = False
    auth_hdr = _t212_auth_header()
    if not auth_hdr:
        stock_market_state["t212_connected"] = False
        return
    try:
        async with httpx.AsyncClient(
            timeout=8.0,
            headers={"Authorization": auth_hdr, "Accept": "application/json"},
        ) as client:
            r_port = await client.get(f"{TRADING212_BASE}/equity/portfolio")
            if r_port.status_code == 200:
                positions = r_port.json() if isinstance(r_port.json(), list) else []
                stock_market_state["t212_connected"] = True
                stock_market_state["t212_last_poll_ok"] = True
                stock_market_state["t212_positions"] = positions
            elif r_port.status_code == 429:
                # Temporary rate limit — keep existing connection status & positions, NEVER trigger close detection
                pass
            else:
                stock_market_state["t212_connected"] = False

            if include_summary:
                r_sum = await client.get(f"{TRADING212_BASE}/equity/account/summary")
                if r_sum.status_code == 200:
                    sdata = r_sum.json()
                    stock_market_state["t212_connected"] = True
                    stock_market_state["t212_cash_eur"] = round(
                        float((sdata.get("cash") or {}).get("availableToTrade", 0.0)), 2
                    )
                    stock_market_state["t212_total_eur"] = round(float(sdata.get("totalValue", 0.0)), 2)
    except Exception:
        pass


async def place_t212_market_order(t212_ticker: str, quantity: float) -> Dict[str, Any]:
    """Execute a market order on Trading 212 (Live or Demo), auto-adapting to exact instrument quantity precision."""
    auth_hdr = _t212_auth_header()
    if not auth_hdr:
        return {"ok": False, "error": "Credenziali Trading 212 non configurate."}
    headers = {
        "Authorization": auth_hdr,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    # Start with 2 decimals for EU fractional stocks (positive rounds UP to guarantee >= €1, negative rounds toward zero)
    def _fmt_qty(q: float, prec: int) -> float:
        factor = 10 ** prec
        if q >= 0:
            return math.ceil(q * factor) / factor
        return -math.floor(abs(q) * factor) / factor

    prec = 2
    try:
        async with httpx.AsyncClient(timeout=10.0, headers=headers) as client:
            for _attempt in range(2):
                payload = {"ticker": t212_ticker, "quantity": _fmt_qty(float(quantity), prec)}
                r = await client.post(f"{TRADING212_BASE}/equity/orders/market", json=payload)
                if r.status_code in (200, 201):
                    stock_market_state["last_order_error"] = ""
                    return {"ok": True, "order": r.json(), "executed_qty": payload["quantity"]}
                err_txt = r.text[:220]
                # Auto-adapt if Trading 212 specifies exact precision (e.g. "invalid quantity precision 4")
                if "invalid quantity precision" in err_txt and _attempt == 0:
                    digits = [int(tok) for tok in err_txt.replace('"', " ").split() if tok.isdigit()]
                    if digits and 0 <= digits[-1] <= 6:
                        prec = digits[-1]
                        continue
                stock_market_state["last_order_error"] = f"HTTP {r.status_code}: {err_txt}"
                return {"ok": False, "status_code": r.status_code, "error": err_txt}
    except Exception as exc:
        stock_market_state["last_order_error"] = str(exc)
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": "Ordine non eseguito"}


async def detect_t212_changes(pool: asyncpg.Pool) -> Dict[str, Any]:
    """Auto-detect buys/sells on Trading 212 (Demo or Live) ONLY from confirmed HTTP 200 portfolio snapshots."""
    if not stock_market_state.get("t212_connected") or not stock_market_state.get("t212_last_poll_ok"):
        return {"detected": False}
    positions = stock_market_state.get("t212_positions") or []
    curr_map: Dict[str, Dict[str, float]] = {}
    for p in positions:
        ticker = str(p.get("ticker", ""))
        qty = float(p.get("quantity", 0.0))
        avg_p = float(p.get("averagePrice", 0.0))
        cur_p = float(p.get("currentPrice", avg_p))
        if qty > 0:
            curr_map[ticker] = {
                "quantity": round(qty, 6),
                "averagePrice": round(avg_p, 4),
                "currentPrice": round(cur_p, 4),
            }

    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_stock_mission WHERE id = 1")
        if not row:
            return {"detected": False}
        prev_map: Dict[str, Any] = json.loads(row["last_t212_snapshot_json"] or "{}")
        status = row["status"]
        env_label = "Trading 212 Demo" if TRADING212_ENV != "live" else "Trading 212"

        # 1. Detect a new position (or first position when IDLE)
        for ticker, info in curr_map.items():
            prev_qty = float((prev_map.get(ticker) or {}).get("quantity", 0.0))
            if info["quantity"] > prev_qty + 1e-6 and status == "IDLE":
                matched = _match_t212_ticker(ticker)
                sym = matched["symbol"]
                name = matched["name"]
                price = info["averagePrice"] or info["currentPrice"] or (
                    stock_market_state["quotes"].get(sym, {}).get("price", 1.0)
                )
                lot_eur = max(0.50, round(info["quantity"] * price, 2))
                goal_eur = round(lot_eur + 0.01, 2)
                step = {
                    "step_num": 1,
                    "status": "DONE",
                    "action": "BUY",
                    "symbol": sym,
                    "name": name,
                    "amount_eur": lot_eur,
                    "shares": round(info["quantity"], 5),
                    "price_eur": round(price, 4),
                    "instruction": f"Comprato €{lot_eur:.2f} di {name} ({sym}) su {env_label}",
                    "detail": f"Rilevato in automatico: {info['quantity']:.5f} azioni a €{price:.2f}.",
                    "progress_pct": 100,
                }
                msg = f"Rilevato acquisto su {env_label}: €{lot_eur:.2f} di {name}!"
                await conn.execute(
                    """
                    UPDATE monetise_stock_mission
                    SET status = 'HOLDING', symbol = $1, name = $2, shares = $3,
                        entry_price_eur = $4, initial_eur = $5, goal_eur = $6,
                        started_at = NOW(), completed_steps_json = $7,
                        recalc_count = 0, recalc_reason = '',
                        last_t212_snapshot_json = $8, last_event_message = $9, updated_at = NOW()
                    WHERE id = 1
                    """,
                    sym, name, info["quantity"], price, lot_eur, goal_eur,
                    json.dumps([step]), json.dumps(curr_map), msg,
                )
                return {"detected": True, "message": msg}

        # 2. Detect closed position when HOLDING
        if status == "HOLDING":
            held_sym = row["symbol"]
            base_held = held_sym.split(".")[0].upper()
            still_held = any(_match_t212_ticker(k)["symbol"].split(".")[0].upper() == base_held for k in curr_map.keys())
            was_held = any(_match_t212_ticker(k)["symbol"].split(".")[0].upper() == base_held for k in prev_map.keys())
            if was_held and not still_held:
                q = stock_market_state["quotes"].get(held_sym, {})
                exit_price = float(q.get("price") or row["entry_price_eur"] or 1.0)
                exit_eur = round(float(row["shares"]) * exit_price, 2)
                gain = round(exit_eur - float(row["initial_eur"]), 2)
                msg = f"Vendita {row['name']} rilevata su {env_label}! Risultato: €{exit_eur:.2f} ({gain:+.2f}€)."
                await conn.execute(
                    """
                    UPDATE monetise_stock_mission
                    SET status = 'IDLE', symbol = '', name = '', shares = 0.0,
                        entry_price_eur = 0.0, completed_steps_json = '[]',
                        recalc_count = 0, recalc_reason = '',
                        completed_missions_count = completed_missions_count + 1,
                        total_realized_gain_eur = total_realized_gain_eur + $1,
                        last_t212_snapshot_json = $2, last_event_message = $3, updated_at = NOW()
                    WHERE id = 1
                    """,
                    gain, json.dumps(curr_map), msg,
                )
                await conn.execute(
                    """
                    INSERT INTO monetise_cycle_history (section, venue, asset, start_eur, exit_eur, gain_eur, note)
                    VALUES ('stocks', $1, $2, $3, $4, $5, $6)
                    """,
                    env_label, f"{row['name']} ({held_sym})", float(row["initial_eur"]), exit_eur, gain, msg,
                )
                return {"detected": True, "message": msg}

        await conn.execute(
            "UPDATE monetise_stock_mission SET last_t212_snapshot_json = $1, updated_at = NOW() WHERE id = 1",
            json.dumps(curr_map),
        )
    return {"detected": False}


def _score_buy_candidates(lot_eur: float) -> List[Dict[str, Any]]:
    """Rank EUR stocks by realistic 90-day reachability of +€0.01 net gain on a €1.00 lot."""
    lot = max(1.00, round(float(lot_eur), 2))
    # Add tiny safety margin (+1.05% for €1.00 -> €1.0105) so broker cent-rounding guarantees ≥ €1.01
    goal_eur = round(lot + 0.01, 2)
    safe_goal_eur = goal_eur + 0.001

    candidates: List[Dict[str, Any]] = []
    for meta in STOCK_UNIVERSE:
        q = stock_market_state["quotes"].get(meta["symbol"])
        if not q or q.get("price", 0) <= 0:
            continue
        price = float(q["price"])
        history = list(q.get("history") or [])
        shares = lot / price
        target_price = round(safe_goal_eur / shares, 4)
        req_move_pct = ((target_price - price) / price) * 100.0
        stats = _empirical_hit_stats(history, target_price, "gte")
        pct_rank = int(q.get("percentile_90d", 50))

        # Good dip entry: currently cheap vs 90d range (bottom 45%) AND target was hit >= 8 days in 90d
        is_dip = pct_rank <= 45 and stats["hits_90d"] >= 8
        # Score favors lower percentile (cheaper today) + higher empirical hits above target
        score = stats["hits_90d"] * 2.0 + (100 - pct_rank) * 0.8
        candidates.append({
            "symbol": meta["symbol"],
            "name": meta["name"],
            "exchange": meta["exchange"],
            "sector": meta["sector"],
            "price": price,
            "change_pct": q["change_pct"],
            "high_90d": q["high_90d"],
            "low_90d": q["low_90d"],
            "percentile_90d": pct_rank,
            "shares": round(shares, 5),
            "target_price": target_price,
            "req_move_pct": round(req_move_pct, 2),
            "hits_90d": stats["hits_90d"],
            "total_days": stats["total_days"],
            "est_days": stats["est_days"],
            "is_dip": is_dip,
            "score": round(score, 2),
        })

    candidates.sort(key=lambda c: (c["is_dip"], c["score"]), reverse=True)
    return candidates


def build_stock_guided_plan(
    lot_eur: float,
    mission: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    lot = max(1.00, round(float(lot_eur), 2))
    goal_eur = round(lot + 0.01, 2)
    candidates = _score_buy_candidates(lot)

    # --- CASE A: HOLDING A STOCK ---
    if mission and mission.get("status") == "HOLDING" and mission.get("symbol"):
        sym = mission["symbol"]
        name = mission.get("name") or sym
        shares = float(mission.get("shares") or 0.0)
        entry_price = float(mission.get("entry_price_eur") or 1.0)
        start_eur = float(mission.get("initial_eur") or lot)
        m_goal_eur = round(start_eur + 0.01, 2)
        completed_steps = list(mission.get("completed_steps") or [])

        q = stock_market_state["quotes"].get(sym)
        t212_pos = next(
            (p for p in (stock_market_state.get("t212_positions") or [])
             if _match_t212_ticker(p.get("ticker", ""))["symbol"] == sym),
            None,
        )
        # Always trust Trading 212's real execution averagePrice, quantity, currentPrice, and ppl when available!
        if t212_pos and float(t212_pos.get("quantity") or 0) > 0:
            shares = float(t212_pos["quantity"])
            if float(t212_pos.get("averagePrice") or 0) > 0:
                entry_price = float(t212_pos["averagePrice"])
                start_eur = round(shares * entry_price, 2)
                m_goal_eur = round(start_eur + 0.01, 2)
            live_price = float(t212_pos.get("currentPrice") or entry_price)
            t212_ppl = float(t212_pos.get("ppl") or 0.0)
        else:
            live_price = float(q["price"]) if q else entry_price
            t212_ppl = None

        history = list(q.get("history") or []) if q else []
        current_value_eur = round(shares * live_price, 4)
        display_value_eur = round(current_value_eur, 2)
        pnl_pct = ((live_price - entry_price) / entry_price * 100.0) if entry_price > 0 else 0.0

        # Target sell price with +€0.015 buffer above real cost to clear bid-ask spread & guarantee >= +€0.01 net!
        target_sell_price = round((start_eur + 0.015) / shares, 4) if shares > 0 else entry_price * 1.015
        exit_stats = _empirical_hit_stats(history, target_sell_price, "gte")

        # 1. Target reached right now -> SELL ONLY when real net profit >= +€0.01 (never round-up break-even!)
        ready_to_sell = (
            (t212_ppl >= 0.01 and current_value_eur >= start_eur + 0.015)
            if t212_ppl is not None
            else (current_value_eur >= start_eur + 0.015)
        )
        if ready_to_sell:
            step_sell = {
                "step_num": len(completed_steps) + 1,
                "status": "ACTION_NOW",
                "action": "SELL",
                "symbol": sym,
                "name": name,
                "amount_eur": display_value_eur,
                "shares": round(shares, 5),
                "live_price": round(live_price, 4),
                "target_price": target_sell_price,
                "instruction": f"VENDI tutte le azioni di {name} ({sym})",
                "detail": f"Incassi €{display_value_eur:.2f} netti (+€{display_value_eur - start_eur:.2f} di guadagno reale!).",
                "progress_pct": 100,
                "hits_90d": exit_stats["hits_90d"],
            }
            return {
                "mode": "ACTIVE_MISSION",
                "action_status": "ACTION_NOW",
                "action_type": "SELL",
                "headline": f"VENDI ADESSO: {name} ({sym}) → €{display_value_eur:.2f}",
                "subheadline": f"Obiettivo raggiunto! Vendendo ora chiudi il programma a €{display_value_eur:.2f} (+€{display_value_eur - start_eur:.2f} netti).",
                "symbol": sym,
                "name": name,
                "action_amount_eur": display_value_eur,
                "shares": round(shares, 5),
                "live_price": round(live_price, 4),
                "target_price": target_sell_price,
                "start_eur": start_eur,
                "goal_eur": m_goal_eur,
                "current_value_eur": display_value_eur,
                "pnl_pct": round(pnl_pct, 2),
                "recalculated": False,
                "recalc_reason": "",
                "steps": completed_steps + [step_sell],
                "stocks": candidates,
                "t212_connected": stock_market_state["t212_connected"],
                "t212_env": stock_market_state["t212_env"],
                "updated_at": stock_market_state["updated_at"],
                "last_event_message": mission.get("last_event_message", ""),
                "completed_missions_count": mission.get("completed_missions_count", 0),
                "total_realized_gain_eur": mission.get("total_realized_gain_eur", 0.0),
            }

        # 2. Check if stock dropped significantly (>3.5%) AND another EUR dip stock is much more reachable -> REROUTE!
        recalculated = False
        recalc_reason = ""
        best_alt = None
        if pnl_pct <= -3.5 and current_value_eur >= 0.50:
            for cand in candidates:
                if cand["symbol"] == sym or not cand["is_dip"]:
                    continue
                alt_shares = current_value_eur / cand["price"]
                alt_target = round((m_goal_eur + 0.001) / alt_shares, 4)
                alt_hist = list((stock_market_state["quotes"].get(cand["symbol"]) or {}).get("history") or [])
                alt_stats = _empirical_hit_stats(alt_hist, alt_target, "gte")
                if alt_stats["hits_90d"] > max(exit_stats["hits_90d"] + 5, 10):
                    best_alt = {**cand, "alt_shares": round(alt_shares, 5), "alt_target": alt_target, "alt_stats": alt_stats}
                    break

        if best_alt is not None:
            recalculated = True
            recalc_reason = (
                f"{name} è scesa del {pnl_pct:.1f}% rispetto all'acquisto. "
                f"Spostare €{display_value_eur:.2f} su {best_alt['name']} ({best_alt['symbol']}) "
                f"offre un target già toccato {best_alt['alt_stats']['hits_90d']} volte in 90 giorni."
            )
            step_switch = {
                "step_num": len(completed_steps) + 1,
                "status": "ACTION_NOW",
                "action": "SWITCH",
                "symbol": best_alt["symbol"],
                "name": best_alt["name"],
                "amount_eur": display_value_eur,
                "shares": best_alt["alt_shares"],
                "live_price": best_alt["price"],
                "target_price": best_alt["price"],
                "instruction": f"Vendi {name} e compra €{display_value_eur:.2f} di {best_alt['name']} ({best_alt['symbol']})",
                "detail": f"Ricalcolo automatico: {best_alt['name']} è ai minimi recenti (percentile {best_alt['percentile_90d']}%).",
                "progress_pct": 100,
                "hits_90d": best_alt["alt_stats"]["hits_90d"],
            }
            step_final = {
                "step_num": len(completed_steps) + 2,
                "status": "UPCOMING",
                "action": "SELL",
                "symbol": best_alt["symbol"],
                "name": best_alt["name"],
                "amount_eur": m_goal_eur,
                "shares": best_alt["alt_shares"],
                "live_price": best_alt["price"],
                "target_price": best_alt["alt_target"],
                "instruction": f"Quando {best_alt['name']} sale a ≥ €{best_alt['alt_target']:.2f}, vendi tutto",
                "detail": f"Incassi ≥ €{m_goal_eur:.2f} netti (target toccato {best_alt['alt_stats']['hits_90d']} giorni su {best_alt['alt_stats']['total_days']} negli ultimi 90g).",
                "progress_pct": 0,
                "hits_90d": best_alt["alt_stats"]["hits_90d"],
            }
            return {
                "mode": "ACTIVE_MISSION",
                "action_status": "RECALCULATED",
                "action_type": "SWITCH",
                "headline": f"PIANO RICALCOLATO: sposta da {name} a {best_alt['name']}",
                "subheadline": recalc_reason,
                "symbol": best_alt["symbol"],
                "name": best_alt["name"],
                "action_amount_eur": display_value_eur,
                "shares": best_alt["alt_shares"],
                "live_price": best_alt["price"],
                "target_price": best_alt["alt_target"],
                "start_eur": start_eur,
                "goal_eur": m_goal_eur,
                "current_value_eur": display_value_eur,
                "pnl_pct": round(pnl_pct, 2),
                "recalculated": True,
                "recalc_reason": recalc_reason,
                "steps": completed_steps + [step_switch, step_final],
                "stocks": candidates,
                "t212_connected": stock_market_state["t212_connected"],
                "t212_env": stock_market_state["t212_env"],
                "updated_at": stock_market_state["updated_at"],
                "last_event_message": mission.get("last_event_message", ""),
                "completed_missions_count": mission.get("completed_missions_count", 0),
                "total_realized_gain_eur": mission.get("total_realized_gain_eur", 0.0),
            }

        # 3. Otherwise HOLD & WAIT for target_sell_price
        span = max(1e-6, target_sell_price - entry_price)
        progress = int(max(0, min(99, round(((live_price - entry_price) / span) * 100))))
        recalc_threshold_pct = 3.5
        drawdown = max(0.0, -pnl_pct)
        recalc_checks_done = int(drawdown // recalc_threshold_pct)
        # Reset the drawdown bar after each confirmed hold recalculation so it tracks the NEXT -3.5% step
        rem_drawdown = drawdown - (recalc_checks_done * recalc_threshold_pct)
        recalc_used_pct = int(max(0, min(99, round((rem_drawdown / recalc_threshold_pct) * 100))))
        missing_pct = max(0.0, ((target_sell_price - live_price) / live_price) * 100.0) if live_price > 0 else 0.0
        est_txt = f" (~{exit_stats['est_days']}g stimati)" if exit_stats.get("est_days") else ""
        step_wait = {
            "step_num": len(completed_steps) + 1,
            "status": "WAITING",
            "action": "SELL",
            "symbol": sym,
            "name": name,
            "amount_eur": m_goal_eur,
            "shares": round(shares, 5),
            "live_price": round(live_price, 4),
            "target_price": target_sell_price,
            "instruction": f"Quando {name} ({sym}) sale a ≥ €{target_sell_price:.2f}, vendi tutto",
            "detail": f"Prezzo attuale €{live_price:.2f} (manca +{missing_pct:.2f}%). Toccato {exit_stats['hits_90d']} giorni su {exit_stats['total_days']} negli ultimi 90g{est_txt}.",
            "progress_pct": progress,
            "pnl_pct": round(pnl_pct, 2),
            "recalc_threshold_pct": recalc_threshold_pct,
            "recalc_used_pct": recalc_used_pct,
            "hits_90d": exit_stats["hits_90d"],
        }
        hold_recalc_note = (
            f"Ricalcolo #{recalc_checks_done} confermato ({pnl_pct:.2f}%): tenere {name} resta la scelta migliore "
            f"(target €{target_sell_price:.2f} toccato {exit_stats['hits_90d']} giorni su {exit_stats['total_days']} negli ultimi 90g). "
            f"Barra resettata sul prossimo -3.5%."
            if recalc_checks_done >= 1
            else ""
        )
        return {
            "mode": "ACTIVE_MISSION",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "headline": f"ASPETTA: tieni {name} ({sym}) fino a €{target_sell_price:.2f}",
            "subheadline": f"Valore attuale €{display_value_eur:.2f} ({pnl_pct:+.2f}%). Manca solo +{missing_pct:.2f}% per chiudere a ≥ €{m_goal_eur:.2f}.",
            "symbol": sym,
            "name": name,
            "action_amount_eur": display_value_eur,
            "shares": round(shares, 5),
            "live_price": round(live_price, 4),
            "target_price": target_sell_price,
            "start_eur": start_eur,
            "goal_eur": m_goal_eur,
            "current_value_eur": display_value_eur,
            "pnl_pct": round(pnl_pct, 2),
            "recalculated": bool(hold_recalc_note),
            "recalc_reason": hold_recalc_note,
            "steps": completed_steps + [step_wait],
            "stocks": candidates,
            "t212_connected": stock_market_state["t212_connected"],
            "t212_env": stock_market_state["t212_env"],
            "updated_at": stock_market_state["updated_at"],
            "last_event_message": mission.get("last_event_message", ""),
            "completed_missions_count": mission.get("completed_missions_count", 0),
            "total_realized_gain_eur": mission.get("total_realized_gain_eur", 0.0),
        }

    # --- CASE B: IDLE (READY TO START A €1.00 -> €1.01 STOCK MISSION) ---
    if not candidates:
        return {
            "mode": "READY_TO_START",
            "action_status": "WAIT",
            "action_type": "WAIT",
            "headline": "Caricamento prezzi di Borsa in corso...",
            "subheadline": "Sto scaricando i prezzi live e lo storico a 90 giorni delle azioni europee in Euro.",
            "symbol": "",
            "name": "",
            "action_amount_eur": lot,
            "shares": 0.0,
            "live_price": 0.0,
            "target_price": 0.0,
            "start_eur": lot,
            "goal_eur": goal_eur,
            "current_value_eur": lot,
            "pnl_pct": 0.0,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [],
            "stocks": [],
            "t212_connected": stock_market_state["t212_connected"],
            "t212_env": stock_market_state["t212_env"],
            "updated_at": stock_market_state["updated_at"],
            "last_event_message": (mission or {}).get("last_event_message", ""),
            "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
            "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
        }

    best = candidates[0]
    if best["is_dip"]:
        est_txt = f" (~{best['est_days']}g stimati)" if best.get("est_days") else ""
        step1 = {
            "step_num": 1,
            "status": "ACTION_NOW",
            "action": "BUY",
            "symbol": best["symbol"],
            "name": best["name"],
            "amount_eur": lot,
            "shares": best["shares"],
            "live_price": best["price"],
            "target_price": best["price"],
            "instruction": f"Compra €{lot:.2f} di {best['name']} ({best['symbol']}) in frazione",
            "detail": f"Prezzo live €{best['price']:.2f} ({best['shares']:.5f} azioni). Oggi è più conveniente del {100 - best['percentile_90d']}% degli ultimi 90 giorni. Fee €0.00 in EUR.",
            "progress_pct": 100 - best["percentile_90d"],
            "hits_90d": best["hits_90d"],
        }
        step2 = {
            "step_num": 2,
            "status": "UPCOMING",
            "action": "SELL",
            "symbol": best["symbol"],
            "name": best["name"],
            "amount_eur": goal_eur,
            "shares": best["shares"],
            "live_price": best["price"],
            "target_price": best["target_price"],
            "instruction": f"Quando {best['name']} sale a ≥ €{best['target_price']:.2f} (+{best['req_move_pct']:.2f}%), vendi tutto",
            "detail": f"Incassi ≥ €{goal_eur:.2f} netti (+€0.01 minimo). Prezzo già toccato {best['hits_90d']} giorni su {best['total_days']} negli ultimi 90g{est_txt}.",
            "progress_pct": 0,
            "hits_90d": best["hits_90d"],
        }
        return {
            "mode": "READY_TO_START",
            "action_status": "ACTION_NOW",
            "action_type": "BUY",
            "headline": f"COMPRA ADESSO: €{lot:.2f} di {best['name']} ({best['symbol']})",
            "subheadline": (
                f"Azione europea in EUR (zero commissioni di cambio). Serve solo un +{best['req_move_pct']:.2f}% per passare da €{lot:.2f} a ≥ €{goal_eur:.2f} "
                f"(prezzo già toccato {best['hits_90d']} volte negli ultimi 90 giorni)."
            ),
            "symbol": best["symbol"],
            "name": best["name"],
            "action_amount_eur": lot,
            "shares": best["shares"],
            "live_price": best["price"],
            "target_price": best["target_price"],
            "start_eur": lot,
            "goal_eur": goal_eur,
            "current_value_eur": lot,
            "pnl_pct": 0.0,
            "recalculated": False,
            "recalc_reason": "",
            "steps": [step1, step2],
            "stocks": candidates,
            "t212_connected": stock_market_state["t212_connected"],
            "t212_env": stock_market_state["t212_env"],
            "updated_at": stock_market_state["updated_at"],
            "last_event_message": (mission or {}).get("last_event_message", ""),
            "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
            "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
        }

    # No stock is on a dip right now -> WAIT honestly!
    step_watch = {
        "step_num": 1,
        "status": "WAITING",
        "action": "BUY",
        "symbol": best["symbol"],
        "name": best["name"],
        "amount_eur": lot,
        "shares": best["shares"],
        "live_price": best["price"],
        "target_price": round(best["low_90d"] + (best["high_90d"] - best["low_90d"]) * 0.35, 2),
        "instruction": f"Aspetta un piccolo calo su {best['name']} ({best['symbol']}) o un'altra azione EUR",
        "detail": f"In questo momento tutte le azioni monitorate sono vicine ai massimi degli ultimi 90 giorni. Comprare sui massimi aumenta il rischio.",
        "progress_pct": max(5, 100 - best["percentile_90d"]),
        "hits_90d": best["hits_90d"],
    }
    return {
        "mode": "READY_TO_START",
        "action_status": "WAIT",
        "action_type": "WAIT",
        "headline": "ASPETTA: nessuna azione è a sconto in questo momento",
        "subheadline": "I titoli europei monitorati sono tutti vicini ai massimi a 90 giorni. Appena uno scende in zona sconto, questa pagina ti dirà esattamente quale comprare.",
        "symbol": best["symbol"],
        "name": best["name"],
        "action_amount_eur": lot,
        "shares": best["shares"],
        "live_price": best["price"],
        "target_price": best["target_price"],
        "start_eur": lot,
        "goal_eur": goal_eur,
        "current_value_eur": lot,
        "pnl_pct": 0.0,
        "recalculated": False,
        "recalc_reason": "",
        "steps": [step_watch],
        "stocks": candidates,
        "t212_connected": stock_market_state["t212_connected"],
        "t212_env": stock_market_state["t212_env"],
        "updated_at": stock_market_state["updated_at"],
        "last_event_message": (mission or {}).get("last_event_message", ""),
        "completed_missions_count": (mission or {}).get("completed_missions_count", 0),
        "total_realized_gain_eur": (mission or {}).get("total_realized_gain_eur", 0.0),
    }


async def get_stock_plan_snapshot(pool: asyncpg.Pool, lot_eur: float) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_stock_mission WHERE id = 1")
    mission: Dict[str, Any] | None = None
    auto_enabled = True
    if row:
        auto_enabled = bool(row["auto_trade_enabled"])
        mission = {
            "status": row["status"],
            "symbol": row["symbol"],
            "t212_ticker": row["t212_ticker"],
            "name": row["name"],
            "shares": float(row["shares"]),
            "entry_price_eur": float(row["entry_price_eur"]),
            "initial_eur": float(row["initial_eur"]),
            "goal_eur": float(row["goal_eur"]),
            "completed_steps": json.loads(row["completed_steps_json"] or "[]"),
            "recalc_count": int(row["recalc_count"]),
            "recalc_reason": row["recalc_reason"],
            "last_event_message": row["last_event_message"],
            "completed_missions_count": int(row["completed_missions_count"]),
            "total_realized_gain_eur": round(float(row["total_realized_gain_eur"]), 2),
        }
    plan = build_stock_guided_plan(lot_eur=lot_eur, mission=mission)
    plan["auto_trade_enabled"] = auto_enabled
    plan["t212_cash_eur"] = stock_market_state.get("t212_cash_eur")
    plan["t212_total_eur"] = stock_market_state.get("t212_total_eur")
    plan["last_order_error"] = stock_market_state.get("last_order_error", "")
    return plan


async def set_stock_auto_trade(pool: asyncpg.Pool, enabled: bool) -> None:
    msg = (
        "🤖 Auto-Pilot Trading 212 Demo ATTIVO: compro e vendo €1 → €1.01 in automatico."
        if enabled
        else "⏸️ Auto-Pilot Trading 212 Demo in PAUSA (solo monitoraggio)."
    )
    async with pool.acquire() as conn:
        await conn.execute(
            "UPDATE monetise_stock_mission SET auto_trade_enabled = $1, last_event_message = $2, updated_at = NOW() WHERE id = 1",
            bool(enabled), msg,
        )


async def run_t212_demo_autopilot(pool: asyncpg.Pool, lot_eur: float = 1.00, force: bool = False) -> Dict[str, Any]:
    """Automatically execute BUY / SELL / SWITCH market orders on Trading 212 (Live or Demo) with strict €1.15 safety cap."""
    if not stock_market_state.get("t212_connected"):
        return {"executed": False, "reason": "Trading 212 non connesso"}
    env_label = "Trading 212 Live" if TRADING212_ENV == "live" else "Trading 212 Demo"

    now_ts = dt.datetime.now(dt.timezone.utc).timestamp()
    if not force and (now_ts - float(stock_market_state.get("last_auto_attempt_ts", 0.0))) < 60.0:
        return {"executed": False, "reason": "cooldown"}

    plan = await get_stock_plan_snapshot(pool, lot_eur)
    if not force and not plan.get("auto_trade_enabled", True):
        return {"executed": False, "reason": "auto_trade_disabled"}

    action_type = plan.get("action_type")
    if action_type not in ("BUY", "SELL", "SWITCH"):
        return {"executed": False, "reason": "no_action_needed"}

    stock_market_state["last_auto_attempt_ts"] = now_ts

    # --- 1. AUTO BUY (€1.00+ fractional shares) ---
    if action_type == "BUY":
        # HARD SAFETY GUARD: never buy if ANY real position is already open on Trading 212!
        if stock_market_state.get("t212_positions"):
            return {"executed": False, "reason": "Posizione già aperta su Trading 212 — doppio acquisto bloccato"}
        sym = plan.get("symbol", "")
        meta = STOCK_MAP.get(sym)
        if not meta or not meta.get("t212"):
            return {"executed": False, "reason": f"Ticker T212 non mappato per {sym}"}
        price = float(plan.get("live_price") or 0.0)
        if price <= 0:
            return {"executed": False, "reason": "Prezzo non disponibile"}
        lot = max(1.00, round(float(plan.get("action_amount_eur") or lot_eur), 2))
        # Round UP to 4 decimals with tiny +€0.02 buffer so Trading 212 never rejects < €1.00 min order
        qty = math.ceil(((lot + 0.02) / price) * 10000.0) / 10000.0
        est_cost = round(qty * price, 2)
        if est_cost > MAX_STOCK_ORDER_EUR:
            return {"executed": False, "error": f"Costo €{est_cost:.2f} supera il tetto di sicurezza €{MAX_STOCK_ORDER_EUR:.2f}"}
        res = await place_t212_market_order(meta["t212"], qty)
        if not res.get("ok"):
            err = res.get("error", "Errore ordine")
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE monetise_stock_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                    f"⚠️ Ordine {env_label} non eseguito ({meta['name']}): {err[:140]}",
                )
            return {"executed": False, "error": err}

        actual_qty = float(res.get("executed_qty") or qty)
        actual_eur = round(actual_qty * price, 2)
        goal_eur = round(actual_eur + 0.01, 2)
        step1 = {
            "step_num": 1,
            "status": "DONE",
            "action": "BUY",
            "symbol": sym,
            "name": meta["name"],
            "amount_eur": actual_eur,
            "shares": round(actual_qty, 5),
            "live_price": round(price, 4),
            "target_price": round(price, 4),
            "instruction": f"🤖 Comprato in automatico €{actual_eur:.2f} di {meta['name']} ({meta['t212']})",
            "detail": f"Ordine market eseguito su {env_label}: {actual_qty:.4f} azioni a €{price:.2f}.",
            "progress_pct": 100,
        }
        msg = f"🤖 Acquisto automatico eseguito su {env_label}: {actual_qty:.4f} {meta['name']} (€{actual_eur:.2f})! Target vendita ≥ €{goal_eur:.2f}."
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE monetise_stock_mission
                SET status = 'HOLDING', symbol = $1, t212_ticker = $2, name = $3, shares = $4,
                    entry_price_eur = $5, initial_eur = $6, goal_eur = $7,
                    started_at = NOW(), completed_steps_json = $8,
                    recalc_count = 0, recalc_reason = '',
                    last_event_message = $9, updated_at = NOW()
                WHERE id = 1
                """,
                sym, meta["t212"], meta["name"], actual_qty, price, actual_eur, goal_eur,
                json.dumps([step1]), msg,
            )
        return {"executed": True, "action": "BUY", "message": msg, "order": res.get("order")}

    # --- 2. AUTO SELL (close entire held position at >= €1.01) ---
    if action_type == "SELL":
        sym = plan.get("symbol", "")
        meta = STOCK_MAP.get(sym)
        t212_pos = next(
            (p for p in (stock_market_state.get("t212_positions") or [])
             if _match_t212_ticker(p.get("ticker", ""))["symbol"] == sym),
            None,
        )
        t212_ticker = (t212_pos.get("ticker") if t212_pos else None) or (meta.get("t212") if meta else "")
        sell_qty = float(t212_pos["quantity"]) if t212_pos else float(plan.get("shares") or 0.0)
        if not t212_ticker or sell_qty <= 0:
            return {"executed": False, "reason": "Posizione non trovata su Trading 212 Demo"}

        res = await place_t212_market_order(t212_ticker, -sell_qty)
        if not res.get("ok"):
            err = res.get("error", "Errore vendita")
            async with pool.acquire() as conn:
                await conn.execute(
                    "UPDATE monetise_stock_mission SET last_event_message = $1, updated_at = NOW() WHERE id = 1",
                    f"⚠️ Vendita automatica non eseguita ({plan.get('name')}): {err[:140]}",
                )
            return {"executed": False, "error": err}

        exit_eur = float(plan.get("current_value_eur") or plan.get("goal_eur") or 1.01)
        gain = round(exit_eur - float(plan.get("start_eur") or 1.00), 2)
        msg = f"🎉 Vendita automatica eseguita su {env_label}: {plan.get('name')} → €{exit_eur:.2f} ({gain:+.2f}€)!"
        async with pool.acquire() as conn:
            await conn.execute(
                """
                UPDATE monetise_stock_mission
                SET status = 'IDLE', symbol = '', t212_ticker = '', name = '', shares = 0.0,
                    entry_price_eur = 0.0, completed_steps_json = '[]',
                    recalc_count = 0, recalc_reason = '',
                    completed_missions_count = completed_missions_count + 1,
                    total_realized_gain_eur = total_realized_gain_eur + $1,
                    last_event_message = $2, updated_at = NOW()
                WHERE id = 1
                """,
                gain, msg,
            )
            await conn.execute(
                """
                INSERT INTO monetise_cycle_history (section, venue, asset, start_eur, exit_eur, gain_eur, note)
                VALUES ('stocks', $1, $2, $3, $4, $5, $6)
                """,
                env_label, f"{plan.get('name')} ({sym})", float(plan.get("start_eur") or 1.0), exit_eur, gain, msg,
            )
        return {"executed": True, "action": "SELL", "message": msg, "order": res.get("order")}

    # --- 3. AUTO SWITCH (recalculated reroute: sell old -> buy new) ---
    if action_type == "SWITCH":
        async with pool.acquire() as conn:
            row = await conn.fetchrow("SELECT * FROM monetise_stock_mission WHERE id = 1")
        old_sym = row["symbol"] if row else ""
        t212_pos = next(
            (p for p in (stock_market_state.get("t212_positions") or [])
             if _match_t212_ticker(p.get("ticker", ""))["symbol"] == old_sym),
            None,
        )
        if t212_pos and float(t212_pos.get("quantity", 0)) > 0:
            await place_t212_market_order(t212_pos["ticker"], -float(t212_pos["quantity"]))
        new_sym = plan.get("symbol", "")
        meta = STOCK_MAP.get(new_sym)
        if meta and meta.get("t212"):
            price = float(plan.get("live_price") or 1.0)
            amt = max(1.00, float(plan.get("action_amount_eur") or lot_eur))
            qty = math.ceil(((amt + 0.02) / price) * 10000.0) / 10000.0
            res = await place_t212_market_order(meta["t212"], qty)
            if res.get("ok"):
                msg = f"🔄 Ricalcolo eseguito in automatico su Trading 212 Demo: spostato su {meta['name']} ({qty:.4f} azioni)!"
                async with pool.acquire() as conn:
                    await conn.execute(
                        """
                        UPDATE monetise_stock_mission
                        SET symbol = $1, t212_ticker = $2, name = $3, shares = $4,
                            entry_price_eur = $5, recalc_count = recalc_count + 1,
                            last_event_message = $6, updated_at = NOW()
                        WHERE id = 1
                        """,
                        new_sym, meta["t212"], meta["name"], qty, price, msg,
                    )
                return {"executed": True, "action": "SWITCH", "message": msg}
    return {"executed": False, "reason": "unhandled"}


async def confirm_stock_buy(pool: asyncpg.Pool, symbol: str, amount_eur: float = 1.00) -> Dict[str, Any]:
    meta = STOCK_MAP.get(symbol)
    q = stock_market_state["quotes"].get(symbol)
    if not meta or not q or q.get("price", 0) <= 0:
        raise ValueError(f"Titolo non disponibile: {symbol}")
    price = float(q["price"])
    lot = max(1.00, round(float(amount_eur), 2))
    goal = round(lot + 0.01, 2)
    shares = lot / price
    step1 = {
        "step_num": 1,
        "status": "DONE",
        "action": "BUY",
        "symbol": symbol,
        "name": meta["name"],
        "amount_eur": lot,
        "shares": round(shares, 5),
        "live_price": round(price, 4),
        "target_price": round(price, 4),
        "instruction": f"Comprato €{lot:.2f} di {meta['name']} ({symbol})",
        "detail": f"Registrato acquisto di {shares:.5f} azioni a €{price:.2f}.",
        "progress_pct": 100,
    }
    msg = f"Acquisto registrato: €{lot:.2f} di {meta['name']} a €{price:.2f}. Ora monitoro quando vendere a ≥ €{goal:.2f}!"
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE monetise_stock_mission
            SET status = 'HOLDING', symbol = $1, t212_ticker = $2, name = $3, shares = $4,
                entry_price_eur = $5, initial_eur = $6, goal_eur = $7,
                started_at = NOW(), completed_steps_json = $8,
                recalc_count = 0, recalc_reason = '',
                last_event_message = $9, updated_at = NOW()
            WHERE id = 1
            """,
            symbol, meta.get("t212", ""), meta["name"], shares, price, lot, goal, json.dumps([step1]), msg,
        )
    return await get_stock_plan_snapshot(pool, lot)


async def confirm_stock_sell(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        row = await conn.fetchrow("SELECT * FROM monetise_stock_mission WHERE id = 1")
        if not row or row["status"] != "HOLDING":
            return await get_stock_plan_snapshot(pool, lot_eur)
        sym = row["symbol"]
        q = stock_market_state["quotes"].get(sym)
        exit_price = float(q["price"]) if q else float(row["entry_price_eur"])
        exit_eur = round(float(row["shares"]) * exit_price, 2)
        gain = round(exit_eur - float(row["initial_eur"]), 2)
        msg = f"Missione completata! Venduto {row['name']} a €{exit_price:.2f} → €{exit_eur:.2f} ({gain:+.2f}€)."
        await conn.execute(
            """
            UPDATE monetise_stock_mission
            SET status = 'IDLE', symbol = '', t212_ticker = '', name = '', shares = 0.0,
                entry_price_eur = 0.0, completed_steps_json = '[]',
                recalc_count = 0, recalc_reason = '',
                completed_missions_count = completed_missions_count + 1,
                total_realized_gain_eur = total_realized_gain_eur + $1,
                last_event_message = $2, updated_at = NOW()
            WHERE id = 1
            """,
            gain, msg,
        )
    return await get_stock_plan_snapshot(pool, lot_eur)


async def reset_stock_mission(pool: asyncpg.Pool, lot_eur: float = 1.00) -> Dict[str, Any]:
    async with pool.acquire() as conn:
        await conn.execute(
            """
            UPDATE monetise_stock_mission
            SET status = 'IDLE', symbol = '', t212_ticker = '', name = '', shares = 0.0,
                entry_price_eur = 0.0, completed_steps_json = '[]',
                recalc_count = 0, recalc_reason = '',
                last_event_message = 'Missione azioni azzerata.', updated_at = NOW()
            WHERE id = 1
            """
        )
    return await get_stock_plan_snapshot(pool, lot_eur)


async def background_stock_worker(pool: asyncpg.Pool, stop_event: asyncio.Event, broadcast_fn) -> None:
    await refresh_stock_quotes()
    await poll_trading212_positions(include_summary=True)
    await detect_t212_changes(pool)
    await run_t212_demo_autopilot(pool, lot_eur=1.00, force=False)
    await broadcast_fn()
    tick = 0
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=30.0)
        except asyncio.TimeoutError:
            tick += 1
            if tick % 2 == 0:
                await refresh_stock_quotes()
            await poll_trading212_positions(include_summary=(tick % 2 == 0))
            await detect_t212_changes(pool)
            await run_t212_demo_autopilot(pool, lot_eur=1.00, force=False)
            await broadcast_fn()
